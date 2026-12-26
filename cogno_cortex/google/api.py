"""Reading a Google API with ONE company's token: GET requests, closed refusals, bounded lists.

Nothing here writes to Google: there is no other method. What a host hands over, and what is held for it:

* **The connection is a parameter.** ``http`` opens it (:func:`google_http` is the ready one, over
  ``httpx``), so a test passes a double and no test reaches the network by leaving something out.
* **The token goes to Google and to nobody else.** The ready connection takes no proxy and no
  certificate from the environment, and follows no redirect.
* **What a grant allows is asked before anything is sent** (:class:`ScopeRules`). A feature nobody declared,
  a grant nobody could read and a scope that was not ticked are all a no.
* **A failure is a code.** :class:`GoogleError` carries one word of a closed set and nothing else: not the
  answer, not the address that was asked, which for a calendar holds an e-mail address, and not the exception
  behind it.
* **An answer that cannot be read is a failure**, never an empty list.
* **A list stops** at ``max_pages`` and one client at ``max_requests``, and :attr:`GoogleClient.truncated`
  says that it did.

``httpx`` writes a log line of its own for each request, with the whole address in it. See ``LOGGING.md``.

Requires the ``web`` extra (``pip install "cogno-cortex[web]"``).
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, AsyncContextManager, Optional

try:
    import anyio            # httpx's own dependency: whoever has the client has it
except ImportError as exc:
    raise ImportError("cogno_cortex.google needs httpx: pip install \"cogno-cortex[web]\"") from exc

__all__ = [
    "CALENDAR_API", "CLASSROOM_API", "DRIVE_API", "GOOGLE_FORBIDDEN", "GOOGLE_NOT_CONNECTED",
    "GOOGLE_UNAVAILABLE", "NEEDS_RECONSENT", "NOT_ALLOWED", "GoogleClient", "GoogleError", "GoogleUsage",
    "HttpFactory", "ScopeRules", "error_code", "google_http", "positive",
]

CLASSROOM_API = "https://classroom.googleapis.com/v1"
CALENDAR_API = "https://www.googleapis.com/calendar/v3"
DRIVE_API = "https://www.googleapis.com/drive/v3"

#: The refusals every reader shares. Each module adds its own and closes the set.
GOOGLE_NOT_CONNECTED = "google_not_connected"    # no company, no grant or no token
NEEDS_RECONSENT = "needs_reconsent"              # the grant lacks a scope, or Google no longer honours it
GOOGLE_UNAVAILABLE = "google_unavailable"        # no answer, or one that cannot be read
GOOGLE_FORBIDDEN = "google_forbidden"            # the connected account may not read that
NOT_ALLOWED = "not_allowed"                      # whoever asks may not

#: How much of an error's body is looked at.
_MAX_ERROR = 20_000

#: Opens one connection: given the seconds a request may take, an async context manager whose value has
#: ``httpx.AsyncClient``'s ``get`` and ``stream``.
HttpFactory = Callable[[float], AsyncContextManager[Any]]


def google_http(*, transport: Any = None, settings_from_environment: bool = False) -> HttpFactory:
    """The connection over ``httpx``. ``transport`` is ``httpx``'s own.

    ``settings_from_environment``: UNSAFE on a machine whose environment is not the application's alone. Only
    ``True`` arms it, and ``httpx`` then takes from there the proxy (``HTTPS_PROXY`` and its like) and the
    certificates it trusts (``SSL_CERT_FILE``, ``SSL_CERT_DIR``). Whoever sets both can read the token."""
    def connect(timeout_s: float) -> "AsyncContextManager[Any]":
        import httpx
        return httpx.AsyncClient(timeout=timeout_s, transport=transport, follow_redirects=False,
                                 trust_env=settings_from_environment is True)
    return connect


class GoogleError(Exception):
    """A refusal, already one word of a closed set (``code``). It is never chained to what caused it."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class GoogleUsage:
    """One operation that Google received: which, and in how many requests. Nothing of what was read."""

    operation: str
    requests: int


def positive(name: str, value: Any, *, whole: bool = True) -> None:
    """``ValueError`` unless ``value`` is a number above zero: a whole one, or any that is finite."""
    kinds: Any = int if whole else (int, float)
    if isinstance(value, bool) or not isinstance(value, kinds) or not 0 < value or (
            isinstance(value, float) and not math.isfinite(value)):
        raise ValueError(f"{name} is a {'whole ' if whole else ''}number above zero")


@dataclass(frozen=True)
class ScopeRules:
    """Which scopes a feature needs, in the host's own table: the one its consent screen is built from.

    * ``needs``: the scopes of each feature. ALL of them have to be in the grant. A feature that is not here,
      or needs nothing, is refused: an empty list is a table somebody did not finish.
    * ``wider``: for a scope, the others that read everything it reads. Written out one by one, because the
      names do not tell: ``calendar`` reads what ``calendar.readonly`` does and ``calendar.events`` does not.
    """

    needs: "Mapping[str, tuple[str, ...]]"
    wider: "Mapping[str, tuple[str, ...]]" = field(default_factory=dict)

    def __post_init__(self) -> None:
        for name in ("needs", "wider"):
            table: "dict[str, tuple[str, ...]]" = {}
            for key, given in dict(getattr(self, name)).items():
                scopes = tuple(given)
                if isinstance(given, str) or not all(isinstance(s, str) and s.strip() for s in scopes):
                    raise TypeError(f"{name} goes from a name to a sequence of scopes")
                table[key] = scopes
            object.__setattr__(self, name, MappingProxyType(table))

    def allow(self, feature: str, granted: Any) -> bool:
        """Does a grant that holds the set ``granted`` cover ``feature``? Anything but a set is a no: the
        text ``"a b"`` holds ``"a"`` too, and that is not how a scope is held."""
        needed = self.needs.get(feature)
        if not needed or not isinstance(granted, (set, frozenset)):
            return False
        return all(s in granted or any(w in granted for w in self.wider.get(s, ())) for s in needed)


def error_code(status: int, body: str, missing: str) -> str:
    """The code of an answer that is not a 200. ``missing`` is what a 404 means to the caller.

    A 401 is a grant Google no longer honours, and a 403 that names the scopes is one that lacks them: both
    are cured by consenting again. Any other 403 is the connected account not being allowed."""
    if status == 401:
        return NEEDS_RECONSENT
    if status == 403:
        text = str(body or "").lower()
        if "insufficient" in text and "scope" in text:
            return NEEDS_RECONSENT
        return GOOGLE_FORBIDDEN
    return missing if status == 404 else GOOGLE_UNAVAILABLE


class GoogleClient:
    """One Google API with one token, for one operation: ``async with GoogleClient(…) as google``.

    ``timeout_s`` bounds each request whole, its last byte included. ``explain`` turns a status and a body
    into a code (:func:`error_code`, with the caller's own meaning of a 404)."""

    def __init__(self, token: str, *, base: str, http: HttpFactory, timeout_s: float,
                 explain: "Callable[[int, str], str]", page_size: int = 1, max_pages: int = 1,
                 max_requests: int = 1, page_param: str = "pageSize") -> None:
        self._token = token
        self._base = base
        self._http = http
        self._timeout_s = timeout_s
        self._explain = explain
        self._page_size = page_size
        self._max_pages = max_pages
        self._max_requests = max_requests
        self._page_param = page_param
        self._opened: Any = None
        self._session: Any = None
        #: Did ANY list of this client stop with more behind it? It stays so: an answer built from several
        #: lists is incomplete whichever of them was cut.
        self.truncated = False
        #: The requests SENT. One that failed on the way counts: Google may have received it.
        self.requests = 0

    async def __aenter__(self) -> "GoogleClient":
        try:
            opened = self._http(self._timeout_s)
            self._session = await opened.__aenter__()
            self._opened = opened
        except Exception:  # noqa: BLE001 (its text may hold an address; the code is said below)
            self._session = None
        if self._session is None:
            raise GoogleError(GOOGLE_UNAVAILABLE)
        return self

    async def __aexit__(self, *exc: Any) -> None:
        opened, self._opened, self._session = self._opened, None, None
        try:
            await opened.__aexit__(*exc)
        except Exception:  # noqa: BLE001 (what was read was read)
            return

    def _headers(self) -> "dict[str, str]":
        return {"Authorization": f"Bearer {self._token}"}

    async def _get(self, path: str, params: "Mapping[str, Any]") -> "dict[str, Any]":
        self.requests += 1
        status, body, data = 0, "", None
        try:
            with anyio.fail_after(self._timeout_s):
                answer = await self._session.get(f"{self._base}/{path}", params=dict(params),
                                                 headers=self._headers())
            if answer.status_code == 200:
                data = answer.json()
            else:
                body = str(answer.text)[:_MAX_ERROR]
            status = answer.status_code
        except Exception:  # noqa: BLE001 (whatever it was, there is no answer: raised below, unchained)
            status = 0
        if status != 200:
            raise GoogleError(self._explain(status, body))
        if not isinstance(data, dict):
            raise GoogleError(GOOGLE_UNAVAILABLE)
        return data

    async def read_one(self, path: str, params: "Optional[Mapping[str, Any]]" = None) -> "dict[str, Any]":
        """One resource."""
        return await self._get(path, params or {})

    async def read_all(self, path: str, key: str,
                       params: "Optional[Mapping[str, Any]]" = None) -> "list[dict[str, Any]]":
        """The rows under ``key``, page after page. Google leaves the key out when there are none."""
        rows: "list[dict[str, Any]]" = []
        page = ""
        for _ in range(self._max_pages):
            if self.requests >= self._max_requests:
                break
            asked = {self._page_param: self._page_size, **(params or {})}
            if page:
                asked["pageToken"] = page
            data = await self._get(path, asked)
            found = data.get(key) or []
            if not isinstance(found, list) or not all(isinstance(row, dict) for row in found):
                raise GoogleError(GOOGLE_UNAVAILABLE)
            rows += found
            page = str(data.get("nextPageToken") or "")
            if not page:
                return rows
        self.truncated = True
        return rows

    async def download(self, path: str, params: "Mapping[str, Any]", *, max_bytes: int, too_large: str,
                       refused_conversion: str = "") -> bytes:
        """A body, cut off at the first byte past ``max_bytes``: that is ``too_large``, and the rest is never
        read. With ``refused_conversion``, a 400 is that code: Google does not offer the conversion asked."""
        self.requests += 1
        status, whole = 0, bytearray()
        try:
            with anyio.fail_after(self._timeout_s):
                async with self._session.stream("GET", f"{self._base}/{path}", params=dict(params),
                                                headers=self._headers()) as answer:
                    enough = max_bytes if answer.status_code == 200 else _MAX_ERROR
                    async for piece in answer.aiter_bytes():
                        whole += piece
                        if len(whole) > enough:
                            break
                    status = answer.status_code
        except Exception:  # noqa: BLE001 (as in `_get`)
            status = 0
        if status == 400 and refused_conversion:
            raise GoogleError(refused_conversion)
        if status != 200:
            raise GoogleError(self._explain(status, whole.decode("utf-8", "replace")))
        if len(whole) > max_bytes:
            raise GoogleError(too_large)
        return bytes(whole)
