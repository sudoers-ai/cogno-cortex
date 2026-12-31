"""What ONE public GitHub profile shows, read with no key: whose page it is, what its bio says, and whether it
follows one account and starred one repository.

Not a skill: no tool, no manifest, nothing a model calls and nothing registers it. An application that promised
something to whoever follows its account asks :class:`PublicProfileReader` and decides by itself.

**A fact is ``None`` until it is measured**, and ``None`` is never a "no". A failure keeps the facts already read,
and ``ProfileRead.reason`` says why the others are missing. :meth:`PublicProfileReader.read` never raises.

**The careful part.** Somebody the application does not know chooses which page is read, so:

* one fixed host (:data:`HOST`). The only text of a person that is ever put in an address is a login, checked by its
  form before anything is counted or opened;
* **the connection is the host's**: ``transport`` is required, a factory of ``httpx`` transports, and the host hands
  the one that refuses private addresses. There is no default, so a reader without that check is not built by
  leaving something out;
* no redirect is followed and no compressed answer is opened (a small one can be a very large one). The bytes, the
  seconds and the pages have ceilings, which are constants of this module;
* no key, no cookie, not even one that the site gives, and nothing of the environment (``trust_env=False``): no
  proxy and no ``.netrc``;
* the questions of an hour have a ceiling in all, and a person has a ceiling of reads. Both are the host's. The site
  itself answers 60 an hour to an address with no key. When it says that its own limit is over, nothing is asked
  until the hour it gives.

The counts are in memory and belong to the reader: keep ONE for the process. A restart forgets them, and the site's
own limit is what holds then.

**What the page says is data.** ``bio`` is text of somebody nobody knows, up to ``max_bio`` characters and as they
wrote it: it is to be compared with what the application expects there, and never read as anything else.

**It writes no log line**, and a login is in no repr and in no exception. ``httpx`` has a line of its own at INFO with
the whole address, and there the login: see ``LOGGING.md``.

Requires the ``web`` extra (``pip install "cogno-cortex[web]"``) for ``httpx``. Contract: ``docs/WEB_TOOLS.md``.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from http.cookiejar import CookieJar, DefaultCookiePolicy
from typing import Any, Optional

try:
    import httpx
except ImportError as exc:  # pragma: no cover — exercised only in an install without the extra
    raise ImportError("cogno_cortex.public_profile needs httpx: "
                      "pip install \"cogno-cortex[web]\"") from exc

__all__ = ["BODY_MAX", "HOST", "HOUR_S", "PAGE", "PAGES", "QUESTIONS", "READ_S", "REQUEST_S", "ProfileRead",
           "PublicProfileReader"]

#: The one address. The only text ever added to it is a login that has its form, and the host's own account.
HOST = "https://api.github.com"
#: The largest answer, in bytes on the wire; the seconds of one question; the seconds of one read.
BODY_MAX, REQUEST_S, READ_S = 1_000_000, 4.0, 12.0
#: How many stars a page has and how many pages are read, the most recent stars first.
PAGE, PAGES = 50, 4
#: The span both limits are counted in, and the ordinary questions of a read, which does not start without them.
HOUR_S, QUESTIONS = 3600.0, 3
#: How long nothing is asked after the site says that its limit is over: at least, at most, and when it does not say
#: until when.
_CLOSED_MIN_S, _CLOSED_MAX_S, _CLOSED_UNKNOWN_S = 60.0, HOUR_S, 300.0

_LOGIN = re.compile(r"\A(?!-)(?!.*--)[A-Za-z0-9-]{1,39}(?<!-)\Z", re.ASCII)
_REPOSITORY = re.compile(r"\A[A-Za-z0-9._-]{1,100}\Z", re.ASCII)
_AGENT = re.compile(r"\A[!-~](?:[ -~]*[!-~])?\Z", re.ASCII)


def _is_login(value: object) -> bool:
    return isinstance(value, str) and _LOGIN.match(value) is not None


def _is_repository(value: object) -> bool:
    owner, _, name = value.partition("/") if isinstance(value, str) else ("", "", "")
    return _is_login(owner) and _REPOSITORY.match(name) is not None and name not in (".", "..")


class _NotRead(Exception):
    """A fact that was not measured. Its one argument is a closed word: never a login, never what the site said."""


@dataclass(frozen=True)
class ProfileRead:
    """What one read got. Every fact is ``None`` until it is measured.

    ``person``: there is such an account, and it is a person's (an organization's is ``False``, and so is an account
    that does not exist). ``profile``: the number of the account, which stays when its owner changes the login.
    ``bio``: ``""`` when they wrote none. ``follows`` and ``starred``: the account and the repository of the reader.

    ``reason`` is ``"-"`` when everything that was asked for was measured. Else it is one closed word (``login``,
    ``person_limit`` for the reads of one person, ``limit``, ``redirect``, ``refused``, ``encoded``, ``too_big``,
    ``malformed``, ``timeout``) or the CLASS of an exception. ``requests``: how many questions the site was asked.
    ``star_beyond``: the star is not among the most recent ones, and there are older ones that nobody read.

    ``bio`` and ``profile`` are not in the repr."""

    person: "Optional[bool]" = None
    profile: "Optional[int]" = field(default=None, repr=False)
    bio: "Optional[str]" = field(default=None, repr=False)
    follows: "Optional[bool]" = None
    starred: "Optional[bool]" = None
    reason: str = "-"
    requests: int = 0
    star_beyond: bool = False


class _Read:
    """A read under way, and how many questions it has asked."""

    asked = 0


def _recent(times: "deque[float]", now: float) -> int:
    """How many of ``times`` are of the last hour. The older ones are dropped."""
    while times and now - times[0] >= HOUR_S:
        times.popleft()
    return len(times)


def _at_least(value: Any, least: int, what: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < least:
        raise ValueError(f"{what} must be an int of {least} or more")
    return value


class PublicProfileReader:
    """Reads what a public profile shows, and keeps nothing of it.

    * ``account``: the login whose followers are looked for. ``repository``: ``owner/name``, the one whose star is.
      Each is refused with a ``ValueError`` when it has not its form.
    * ``user_agent``: who asks. The site refuses a request without one.
    * ``transport``: a factory, called once per read: it returns a NEW ``httpx`` transport, which the reader closes,
      and which looks at the address it connects to, when it connects, and goes to public ones only.
    * ``all_per_hour``: the questions of any hour, of everybody together, and at least :data:`QUESTIONS`.
      ``person_per_hour``: the reads of any hour of one ``who``.
    * ``max_bio``: a bio longer than this was not read.
    * ``now`` counts the seconds of the limits; ``wall`` is only for the hour the site gives, in epoch seconds."""

    def __init__(self, account: str, repository: str, *, user_agent: str, transport: "Callable[[], Any]",
                 all_per_hour: int, person_per_hour: int, max_bio: int,
                 now: "Callable[[], float]" = time.monotonic, wall: "Callable[[], float]" = time.time) -> None:
        if not _is_login(account):
            raise ValueError("account must have the form of a login, with no @ and no address")
        if not _is_repository(repository):
            raise ValueError("repository must have the form owner/name")
        if not isinstance(user_agent, str) or not _AGENT.match(user_agent):
            raise ValueError("user_agent must be a line of printable ASCII")
        if not callable(transport):
            raise TypeError("transport must be a factory of httpx transports")
        self._account, self._repository = account, repository.lower()
        self._all_per_hour = _at_least(all_per_hour, QUESTIONS, "all_per_hour")
        self._person_per_hour = _at_least(person_per_hour, 1, "person_per_hour")
        self._max_bio = _at_least(max_bio, 1, "max_bio")
        self._headers = {"User-Agent": user_agent, "Accept": "application/vnd.github+json",
                         "X-GitHub-Api-Version": "2022-11-28", "Accept-Encoding": "identity"}
        self._transport, self._now, self._wall = transport, now, wall
        self._asked: "deque[float]" = deque()
        self._reads: "dict[str, deque[float]]" = {}
        self._under_way: "set[_Read]" = set()
        self._closed_until = float("-inf")

    async def read(self, login: str, *, who: str, profile_only: bool = False) -> ProfileRead:
        """The facts of ``login``. ``who`` is the digest that the reads of one person are counted by. It has no default:
        ``""`` counts none, and is only for a read that nobody outside asked for. ``profile_only``: whose page it is and
        nothing else, with ONE question. Never raises: a fact nobody could read is ``None``, and ``reason`` says why."""
        got: "dict[str, Any]" = {}
        this, reason = _Read(), "-"
        try:
            if not _is_login(login):
                raise _NotRead("login")
            self._start(who)
            self._under_way.add(this)
            await asyncio.wait_for(self._profile(login, got, this, profile_only), READ_S)
        except _NotRead as exc:
            reason = str(exc)
        except (asyncio.TimeoutError, httpx.TimeoutException):
            reason = "timeout"
        except (ValueError, TypeError, LookupError, AttributeError, RecursionError):
            reason = "malformed"
        except Exception as exc:  # noqa: BLE001 — a doubt is «not measured»; the class says which
            reason = type(exc).__name__
        finally:
            self._under_way.discard(this)
        return ProfileRead(**got, reason=reason, requests=this.asked)

    def _left(self) -> int:
        """How many questions may still be asked now."""
        now = self._now()
        return 0 if now < self._closed_until else self._all_per_hour - _recent(self._asked, now)

    def _start(self, who: str) -> None:
        """Count one more read of ``who``. One that does not start is not counted."""
        now = self._now()
        for key in [key for key, times in self._reads.items() if not _recent(times, now)]:
            del self._reads[key]
        if len(self._reads.get(who, ())) >= self._person_per_hour:
            raise _NotRead("person_limit")
        promised = sum(max(0, QUESTIONS - other.asked) for other in self._under_way)
        if self._left() - promised < QUESTIONS:
            raise _NotRead("limit")
        if who != "":                      # a digest that came out as None is somebody: they share one ceiling
            self._reads.setdefault(who, deque()).append(now)

    def _close(self, headers: Any) -> None:
        """The site said that its limit is over: nothing is asked until the hour it gives."""
        left = _CLOSED_UNKNOWN_S
        for name, start in (("x-ratelimit-reset", self._wall()), ("retry-after", 0.0)):
            try:
                left = int(headers.get(name, "")) - start
            except (ValueError, OverflowError):              # no number, or one that no clock can hold
                continue
        self._closed_until = max(self._closed_until,
                                 self._now() + min(max(left, _CLOSED_MIN_S), _CLOSED_MAX_S))

    async def _get(self, client: Any, path: str, this: _Read) -> "tuple[int, bytes]":
        """One question: ``200`` with its body, ``204`` or ``404``. Anything else raises."""
        if self._left() < 1:
            raise _NotRead("limit")
        self._asked.append(self._now())
        this.asked += 1
        async with client.stream("GET", HOST + path) as answer:
            refused = answer.status_code in (403, 429)
            if refused or answer.headers.get("x-ratelimit-remaining", "").strip() == "0":
                self._close(answer.headers)
            if refused:
                raise _NotRead("limit")
            if answer.status_code not in (200, 204, 404):
                raise _NotRead("redirect" if answer.is_redirect else "refused")
            if answer.status_code != 200:
                return answer.status_code, b""
            # Looked at before a byte of the body: a small compressed answer can be a very large one.
            if answer.headers.get("content-encoding", "").strip().lower() not in ("", "identity"):
                raise _NotRead("encoded")
            body = bytearray()
            async for chunk in answer.aiter_raw():
                body += chunk
                if len(body) > BODY_MAX:
                    raise _NotRead("too_big")
            return 200, bytes(body)

    def _connection(self) -> Any:
        """The host's transport for one read. ``None`` is refused: ``httpx`` would take it for «open your own», which
        connects to any address."""
        transport = self._transport()
        if transport is None:
            raise RuntimeError("the factory gave no transport")
        return transport

    async def _profile(self, login: str, got: "dict[str, Any]", this: _Read, profile_only: bool) -> None:
        """Fill ``got`` with the facts, one at a time, so that a failure keeps those already read."""
        nobody = CookieJar(DefaultCookiePolicy(allowed_domains=()))           # keeps no cookie of anybody
        async with httpx.AsyncClient(transport=self._connection(), trust_env=False, follow_redirects=False,
                                     timeout=REQUEST_S, headers=self._headers, cookies=nobody) as client:
            async def ask(path: str) -> "tuple[int, bytes]":
                return await asyncio.wait_for(self._get(client, path, this), REQUEST_S)

            status, body = await ask(f"/users/{login}")
            if status == 404:
                got["person"] = False
                return
            person = json.loads(body)
            number, kind, bio = person["id"], person["type"], person["bio"]
            if (person["login"].lower() != login.lower() or type(number) is not int or number <= 0
                    or not isinstance(kind, str) or not isinstance(bio, (str, type(None)))
                    or len(bio or "") > self._max_bio):
                raise _NotRead("malformed")
            if kind != "User":                               # it exists, and it is nobody's: an organization's
                got.update(person=False, profile=number)
                return
            got.update(person=True, profile=number, bio=bio or "")
            if profile_only:
                return

            status, _ = await ask(f"/users/{login}/following/{self._account}")
            if status == 200:
                raise _NotRead("malformed")
            got["follows"] = status == 204

            for page in range(1, PAGES + 1):
                status, body = await ask(f"/users/{login}/starred?per_page={PAGE}&page={page}"
                                         "&sort=created&direction=desc")
                if status == 404 and page == 1:              # a profile that shows its stars to nobody
                    break
                rows = json.loads(body)
                if not isinstance(rows, list):
                    raise _NotRead("malformed")
                if any(str(row["full_name"]).lower() == self._repository for row in rows):
                    got["starred"] = True
                    return
                if len(rows) < PAGE:
                    break
            else:
                got["star_beyond"] = True
            got["starred"] = False
