"""A search engine for ``web_search`` and the daily allowance in front of it.

The skill (:mod:`cogno_cortex.skills.web_search`) holds no key and speaks no engine's API: it needs
one object with ``async search(query, n)``. A host may write its own; this module is a ready one.
Nothing here is imported by the skill, no environment variable is read, and the key, the ceiling
and the store of the count all arrive from the host:

* :class:`BraveSearchProvider` — the Brave Search API (``/res/v1/web/search``), ``httpx``, ONE
  attempt, an 8 s timeout, the key sent in the ``X-Subscription-Token`` header and nowhere else.
  No retry on purpose: a provider bills the request it received, and a retry on a timeout can
  pay twice for one answer nobody sees.
* :class:`DailySearchQuota` — a counter per tenant and per UTC day, in this process's memory, with a
  ceiling. It is TAKEN before the provider is called, so a refused call costs nothing.
* :class:`PersistedSearchQuota` — the SAME allowance over a store the host injects, so a restart does
  not start the day again and two processes share one count. When the store does not answer, the
  call is NOT refused: it is counted in memory instead, still under the ceiling, and the host is
  told (``on_store_unavailable``), because an outage must not be a silent choice.
* :class:`QuotaSearchProvider` — the wrapper a turn hands the skill: it takes one unit of the
  tenant's allowance and then asks the provider, or raises
  :class:`~cogno_cortex.skills.web_search.SearchQuotaExceeded`, which the skill turns into "the
  daily limit was reached".
* :func:`probe_brave_key` — is a key one Brave accepts? For the moment somebody saves it.

A ``tenant_id`` is an opaque string: whoever the calls are counted against.

**Personal data never reaches this module.** The skill refuses a query that carries any before it
calls the provider; this module does not repeat the check (one definition, in the skill), and it
never logs a query: its lines carry the provider's name, an HTTP status and an exception CLASS.

**The HTTP client has a log of its own.** ``httpx`` writes one INFO line per request with the whole
URL, and the query is in the URL. A host whose root logger is at INFO silences it:
``logging.getLogger("httpx").setLevel(logging.WARNING)``. The key travels in a header and is not in
that line.

Requires the ``web`` extra (``pip install "cogno-cortex[web]"``) for ``httpx``.
"""

from __future__ import annotations

import inspect
import logging
import re
import time
from datetime import date, datetime, timezone
from typing import Any, Callable, Optional, Union

from cogno_cortex.skills.web_search import SearchHit, SearchQuotaExceeded

try:
    import anyio            # httpx's own dependency: whoever has the client has it
    import httpx
except ImportError as exc:  # pragma: no cover — exercised only in an install without the extra
    raise ImportError("cogno_cortex.skills.web_search_provider needs httpx: "
                      "pip install \"cogno-cortex[web]\"") from exc

log = logging.getLogger(__name__)

__all__ = [
    "BRAVE_ENDPOINT", "BRAVE_INVALID_TOKEN_CODE", "DEFAULT_DAILY_MAX", "DEFAULT_TIMEOUT_S",
    "PROBE_QUERY", "PROVIDER_BRAVE", "VALID_PROVIDERS", "BraveSearchProvider", "DailySearchQuota",
    "PersistedSearchQuota", "QuotaSearchProvider", "SearchQuota", "build_provider",
    "note_quota_store_unavailable", "probe_brave_key",
]

#: The provider names :func:`build_provider` can build.
PROVIDER_BRAVE = "brave"
VALID_PROVIDERS: "frozenset[str]" = frozenset({PROVIDER_BRAVE})

BRAVE_ENDPOINT = "https://api.search.brave.com/res/v1/web/search"
#: Seconds for the WHOLE request: the connection, the wait and the last byte of the answer.
DEFAULT_TIMEOUT_S = 8.0
#: Calls per tenant and per UTC day when the host sets no ceiling.
DEFAULT_DAILY_MAX = 200

_TAG = re.compile(r"<[^>]+>")


def _plain(text: Any) -> str:
    """Brave marks the matched words with ``<strong>``; a snippet is text, not markup."""
    return " ".join(_TAG.sub("", str(text or "")).split())


async def _get(endpoint: str, *, params: "dict[str, str]", headers: "dict[str, str]",
               timeout_s: float, transport: Any) -> httpx.Response:
    """One GET, all of it within ``timeout_s``. ``httpx``'s own timeout is per phase, so an answer
    that trickles in never reaches it: the deadline around the whole call is what bounds a turn. Past
    it, ``httpx.TimeoutException``, the family a caller of ``httpx`` already handles.

    ``anyio.fail_after`` and not ``asyncio.wait_for``: before Python 3.12 the latter drops a
    cancellation that arrives together with the answer."""
    try:
        with anyio.fail_after(timeout_s):
            async with httpx.AsyncClient(timeout=timeout_s, trust_env=False,
                                         transport=transport) as client:
                return await client.get(endpoint, params=params, headers=headers)
    except TimeoutError:
        raise httpx.TimeoutException("no whole answer in time") from None


class BraveSearchProvider:
    """``SearchProvider`` over the Brave Search API. ONE attempt; raises on any failure.
    ``timeout_s`` bounds the whole request.

    ``transport`` is an ``httpx`` transport for tests (``httpx.MockTransport``); production
    passes none, and the client then reads no proxy or ``.netrc`` from the environment
    (``trust_env=False``), so the key goes to Brave and to nobody else."""

    name = PROVIDER_BRAVE

    def __init__(self, api_key: str, *, timeout_s: float = DEFAULT_TIMEOUT_S,
                 endpoint: str = BRAVE_ENDPOINT, transport: Any = None) -> None:
        if not str(api_key or "").strip():
            raise ValueError("BraveSearchProvider needs an API key")
        self._key = str(api_key).strip()
        self._timeout = float(timeout_s)
        self._endpoint = endpoint
        self._transport = transport

    def __repr__(self) -> str:                    # never the key, in a log or a traceback
        return f"BraveSearchProvider(endpoint={self._endpoint!r})"

    async def search(self, query: str, n: int) -> "list[SearchHit]":
        headers = {"Accept": "application/json", "X-Subscription-Token": self._key}
        params = {"q": query, "count": str(max(1, int(n)))}
        try:
            response = await _get(self._endpoint, params=params, headers=headers,
                                  timeout_s=self._timeout, transport=self._transport)
            response.raise_for_status()
            data = response.json()
        except httpx.HTTPStatusError as exc:
            log.warning("event=web_search_provider_failed provider=%s status=%d error=%s",
                        self.name, exc.response.status_code, type(exc).__name__)
            raise
        except Exception as exc:
            log.warning("event=web_search_provider_failed provider=%s status=- error=%s",
                        self.name, type(exc).__name__)
            raise
        results = ((data or {}).get("web") or {}).get("results") or []
        hits: "list[SearchHit]" = []
        for item in results if isinstance(results, list) else []:
            if not isinstance(item, dict):
                continue
            hits.append(SearchHit(title=_plain(item.get("title")), url=str(item.get("url") or ""),
                                  snippet=_plain(item.get("description"))))
        return hits[:max(1, int(n))]


def _utc_day(now: float) -> str:
    return datetime.fromtimestamp(now, timezone.utc).strftime("%Y-%m-%d")


def _utc_date(now: float) -> date:
    return datetime.fromtimestamp(now, timezone.utc).date()


def _valid_max(max_per_day: Any) -> int:
    if isinstance(max_per_day, bool) or not isinstance(max_per_day, int) or max_per_day < 0:
        raise ValueError("max_per_day must be a non-negative int")
    return max_per_day


class DailySearchQuota:
    """Calls per (tenant, UTC day), in process memory. ``take`` is atomic within one event loop
    (no ``await`` between the read and the write)."""

    def __init__(self, max_per_day: int = DEFAULT_DAILY_MAX, *,
                 clock: Callable[[], float] = time.time) -> None:
        self.max_per_day = _valid_max(max_per_day)
        self._clock = clock
        self._used: "dict[tuple[str, str], int]" = {}

    def used(self, tenant_id: str) -> int:
        return self._used.get((tenant_id, _utc_day(self._clock())), 0)

    def take(self, tenant_id: str) -> bool:
        """One unit of today's allowance, or ``False`` when it is spent (nothing is counted)."""
        day = _utc_day(self._clock())
        key = (tenant_id, day)
        used = self._used.get(key, 0)
        if used >= self.max_per_day:
            return False
        # Keep only today's counters: yesterday's can never be read again.
        if used == 0:
            for stale in [k for k in self._used if k[1] != day]:
                del self._used[stale]
        self._used[key] = used + 1
        return True


def note_quota_store_unavailable(tenant_id: str, exc: BaseException) -> None:
    """The default notice of :class:`PersistedSearchQuota`: the allowance's store did not answer and
    the call is counted in memory instead. One WARNING with the tenant and the exception's CLASS,
    never a query and never the store's message. A host that keeps its own record of what degraded
    passes its own function, and this line is then not written."""
    log.warning("event=web_quota_store_unavailable tenant=%s error=%s", tenant_id,
                type(exc).__name__)


class PersistedSearchQuota:
    """Calls per (tenant, UTC day), kept by ``store``: anything with ``async take(tenant_id,
    utc_day, max_per_day) -> bool``, where ``utc_day`` is a :class:`datetime.date`. The ceiling is
    exact only if that take is ONE atomic step (count it unless the day is spent, and say which).

    ``take`` has the in-memory one's name, argument and answer (``True`` = one unit taken,
    ``False`` = the day is spent and nothing was counted), and is awaited.

    **When the store fails, the call is not refused**: it is taken from ``fallback`` — a
    :class:`DailySearchQuota` with the same ceiling and clock — so a store outage costs at most one
    ceiling per process and per day, never an unbounded spend, and never a paid tool switched off
    for every tenant. Each of those calls is counted in :attr:`unavailable` and told to
    ``on_store_unavailable(tenant_id, exc)`` (default: :func:`note_quota_store_unavailable`, one
    WARNING). A notice that raises is ignored: it must not refuse the search either."""

    def __init__(self, store: Any, max_per_day: int = DEFAULT_DAILY_MAX, *,
                 clock: Callable[[], float] = time.time,
                 fallback: "Optional[DailySearchQuota]" = None,
                 on_store_unavailable: "Optional[Callable[[str, BaseException], None]]" = None,
                 ) -> None:
        if store is None:
            raise ValueError("a persisted allowance needs its store")
        self.max_per_day = _valid_max(max_per_day)
        self._store = store
        self._clock = clock
        self._fallback = fallback if fallback is not None else DailySearchQuota(
            self.max_per_day, clock=clock)
        self._notice = on_store_unavailable or note_quota_store_unavailable
        self.unavailable = 0

    async def take(self, tenant_id: str) -> bool:
        if self.max_per_day <= 0:
            return False
        try:
            return bool(await self._store.take(tenant_id, _utc_date(self._clock()),
                                               self.max_per_day))
        except Exception as exc:  # noqa: BLE001 — fail-OPEN, counted
            self.unavailable += 1
            try:
                self._notice(tenant_id, exc)
            except Exception:  # noqa: BLE001 — see the class docstring
                pass
            return self._fallback.take(tenant_id)


#: Either allowance; :class:`QuotaSearchProvider` awaits the persisted one's answer.
SearchQuota = Union[DailySearchQuota, PersistedSearchQuota]


class QuotaSearchProvider:
    """What a turn hands the skill: the tenant's allowance first, then the provider."""

    def __init__(self, inner: Any, quota: SearchQuota, tenant_id: str) -> None:
        if not str(tenant_id or "").strip():
            raise ValueError("a web search needs the tenant it is counted against")
        self._inner = inner
        self._quota = quota
        self._tenant = str(tenant_id)

    async def search(self, query: str, n: int) -> "list[SearchHit]":
        allowed: Any = self._quota.take(self._tenant)
        if inspect.isawaitable(allowed):
            allowed = await allowed
        if not allowed:
            log.warning("event=web_search_quota_exceeded tenant=%s max=%d", self._tenant,
                        self._quota.max_per_day)
            raise SearchQuotaExceeded()
        return list(await self._inner.search(query, n))


#: The query of the key probe: a fixed word, never anything a contact wrote.
PROBE_QUERY = "test"
#: Brave's body code for a token it does not know, answered with HTTP 422. Not measured by this
#: repository (its tests use no network): read from the provider's error shape and pinned over a
#: mock transport. Any other 422 stays inconclusive.
BRAVE_INVALID_TOKEN_CODE = "SUBSCRIPTION_TOKEN_INVALID"


async def probe_brave_key(api_key: str, *, transport: Any = None, endpoint: str = BRAVE_ENDPOINT,
                          timeout_s: float = DEFAULT_TIMEOUT_S) -> bool:
    """Is ``api_key`` a Brave Search key Brave accepts?

    Brave has no free authenticated endpoint, so the probe is the smallest real request: ONE
    search for :data:`PROBE_QUERY` with ``count=1`` — it counts as one call on the plan of whoever
    owns the key. The bias is that of ``cogno-synapse``'s key probe: only a statement about THIS
    credential makes a key invalid — a 401, a 403, or Brave's own invalid-token code on a 422 —
    and everything else (no network, a timeout, a 429, a 5xx) is inconclusive and reads ``True``
    for a non-empty key, logged, because a good key wrongly branded invalid locks its owner out
    with no way to tell why. A blank key is never valid. The key travels in the header only
    and appears in no log line: they carry the provider, a status and an exception CLASS."""
    key = str(api_key or "").strip()
    if not key:
        return False
    headers = {"Accept": "application/json", "X-Subscription-Token": key}
    try:
        response = await _get(endpoint, params={"q": PROBE_QUERY, "count": "1"}, headers=headers,
                              timeout_s=float(timeout_s), transport=transport)
    except Exception as exc:  # noqa: BLE001 — a network error must not brand a legit key invalid
        log.warning("event=byok_probe_error provider=%s error=%s", PROVIDER_BRAVE,
                    type(exc).__name__)
        return True
    status = response.status_code
    if status in (401, 403):
        return False
    if status == 422 and _brave_error_code(response) == BRAVE_INVALID_TOKEN_CODE:
        return False
    if status >= 400:
        log.warning("event=byok_probe_inconclusive provider=%s status=%d", PROVIDER_BRAVE, status)
    return True


def _brave_error_code(response: Any) -> str:
    try:
        body = response.json()
    except Exception:  # noqa: BLE001 — an unreadable body is not a statement about the key
        return ""
    error = body.get("error") if isinstance(body, dict) else None
    return str(error.get("code") or "") if isinstance(error, dict) else ""


def build_provider(name: str, api_key: str, *, transport: Any = None) -> Optional[Any]:
    """The provider ``name`` names, or ``None`` when it cannot be built (no key, unknown name).

    ``None`` is not an error: it is a host without a search key, which offers no ``web_search`` at
    all (``web_fetch`` needs no key and is unaffected)."""
    name = str(name or "").strip().lower()
    if name not in VALID_PROVIDERS:
        if name:
            log.warning("event=web_search_provider_unknown known=%s",
                        ",".join(sorted(VALID_PROVIDERS)))
        return None
    if not str(api_key or "").strip():
        return None
    return BraveSearchProvider(api_key, transport=transport)
