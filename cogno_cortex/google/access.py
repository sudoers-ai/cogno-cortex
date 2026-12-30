"""What ONE person of ONE company may read in the company's Google account, and how the answer is written.

The host builds a :class:`WorkspaceAccess` on every turn and the tool takes everything from it: the company
whose token is asked for, the role it resolved, what an administrator wrote down about this person, the clock,
the time zone, the numbers and the words. Nothing in it comes from the model, and there is no permissive value
to forget: a role outside ``roles`` reads nothing, no grant is «not connected», and the zone has no default,
because the machine's own is nobody's.
"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, tzinfo
from typing import Any, Optional, Union

from cogno_anima.security.prompt_guard import FENCE_TAGS, sanitize_untrusted

from cogno_cortex.google.api import GOOGLE_NOT_CONNECTED, GoogleError, HttpFactory, ScopeRules, positive
from cogno_cortex.google.names import NameSearches, SearchName
from cogno_cortex.google.people import Fold, name_set
from cogno_cortex.google.texts import WorkspaceTexts

__all__ = ["CALENDAR", "CLASSROOM", "GOOGLE_WORKSPACE", "OK", "PARTIAL", "Answer", "Listing", "Page",
           "WorkspaceAccess", "WorkspaceLimits", "WorkspaceRoles", "company_token", "plain", "table", "with_ids"]

#: The name of the tool.
GOOGLE_WORKSPACE = "google_workspace"

#: The two features, as ``ScopeRules.needs`` names them.
CLASSROOM = "classroom"
CALENDAR = "calendar"

#: The two outcomes of a call that read: all that was asked for, or some of it. A call that left out a page, a
#: row or the end of a text is never ``ok``.
OK = "ok"
PARTIAL = "partial"

_BLANKS = re.compile(r"\s+")
#: The key of a call written as JSON. Its last quote is looked at and not taken: it may open the key again.
_CALL_KEY = re.compile(r'"tool(?=")')


@dataclass(frozen=True)
class WorkspaceRoles:
    """Who reads what. ``everything``: the roles that read every course and calendar of the connected account.
    ``own_only``: the ones that read the courses they teach and the calendar linked to them. A role is
    compared as it is written, and one in neither set, or that is not text, reads nothing."""

    everything: "frozenset[str]"
    own_only: "frozenset[str]"

    def __post_init__(self) -> None:
        for name in ("everything", "own_only"):
            object.__setattr__(self, name, name_set(name, getattr(self, name)))
        if self.everything & self.own_only:
            raise ValueError("a role reads everything or only its own, not both")

    def reads(self, role: Any) -> Optional[bool]:
        """``True`` for everything, ``False`` for its own only, ``None`` for nothing."""
        if not isinstance(role, str):
            return None
        return True if role in self.everything else False if role in self.own_only else None


@dataclass(frozen=True, kw_only=True)
class WorkspaceLimits:
    """How much one call reads and one answer shows. Every number is the host's; none has a default."""

    #: Rows of one page, pages of one list, requests of one call.
    page_size: int
    max_pages: int
    max_requests: int
    #: Seconds one request may take, whole.
    timeout_s: float
    #: Rows one answer lists, and names one sentence does.
    max_rows: int
    max_names: int
    #: Characters of those rows together, and of those names. The host's own sentences around them are not
    #: counted.
    max_answer_chars: int
    #: Names suggested for one that was not found.
    max_close: int
    #: Characters of an announcement, of any name or title, and of a place.
    max_text_chars: int
    max_name_chars: int
    max_place_chars: int
    #: Days of the agenda: when no end is given, and at most.
    default_days: int
    max_days: int

    def __post_init__(self) -> None:
        for name, value in vars(self).items():
            positive(name, value, whole=name != "timeout_s")
        if self.default_days > self.max_days:
            raise ValueError("default_days is more than max_days")


@dataclass(frozen=True, kw_only=True)
class WorkspaceAccess:
    """One person's turn.

    * ``company_id``: whose account it is. ``token`` is asked with it, every call, for a valid access token;
      blank text or an exception is «not connected», and so is a blank company.
    * ``granted``: the SET of scopes of the company's grant, ``None`` when it has none, or when nobody could
      read it. ``scopes`` says what each feature needs.
    * ``role``: the person's, resolved by the host; ``roles`` says what it reads.
    * ``teacher_key``, ``calendar_key``: what an ADMINISTRATOR wrote down about this person
      (:mod:`~cogno_cortex.google.people`). Never a value the person can change. Only ``own_only`` roles are
      matched by them, and blank reads nothing.
    * ``clock`` gives the present instant, with its zone; ``zone`` is where the company's days begin and end.
    * ``fold`` puts two spellings of one full name together, for ``teacher_key``. ``None`` compares the
      letters. ``name_order`` is the key the students are listed by; ``None`` is their folded names.
    * ``search_name`` finds a course, an assignment, a student or a calendar by name
      (:mod:`~cogno_cortex.google.names`): one rule, or a :class:`~cogno_cortex.google.names.NameSearches`.
      ``said`` is what the person wrote, for a course the model named in another language.
    * ``other_tools``: the names of the turn's other tools, which no text of Google's may call. It has no
      default: an empty set says that there are none.
    * ``records`` receives one :class:`~cogno_cortex.google.workspace.GoogleRecord` for each call that sent a
      request.
    * ``every_matching_student``: UNSAFE. A name that fits two students asks which one, and nobody's grades
      are read. ``True``, and nothing else, reads the grades of each student that fits.
    * ``announcement_days_in_utc``: an announcement is dated in ``zone``. ``True`` keeps Google's UTC day,
      which near midnight is another one.
    * ``every_assignment_read``: an answer that is full asks Google for the grades of no other assignment.
      ``True``, and nothing else, asks for those of every one: all are named, every submission is counted, and
      only the grades that have no room are left out. Who reads them does not change."""

    company_id: str
    role: Optional[str]
    roles: WorkspaceRoles
    granted: "Optional[frozenset[str]]"
    scopes: ScopeRules
    token: "Callable[[str], Awaitable[str]]" = field(repr=False)
    http: HttpFactory = field(repr=False)
    clock: "Callable[[], datetime]" = field(repr=False)
    zone: tzinfo
    limits: WorkspaceLimits
    texts: WorkspaceTexts = field(repr=False)
    other_tools: "frozenset[str]"
    teacher_key: str = field(default="", repr=False)
    calendar_key: str = field(default="", repr=False)
    fold: Optional[Fold] = field(default=None, repr=False)
    name_order: "Optional[Callable[[str], Any]]" = field(default=None, repr=False)
    search_name: "Union[SearchName, NameSearches, None]" = field(default=None, repr=False)
    said: str = field(default="", repr=False)
    records: "list[Any]" = field(default_factory=list, repr=False)
    every_matching_student: bool = False
    announcement_days_in_utc: bool = False
    every_assignment_read: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.zone, tzinfo):
            raise TypeError("zone is a tzinfo: the machine's own zone is nobody's")
        if not isinstance(self.texts, WorkspaceTexts) or not isinstance(self.records, list):
            raise TypeError("texts is a WorkspaceTexts and records a list")
        object.__setattr__(self, "other_tools", name_set("other_tools", self.other_tools))
        object.__setattr__(self, "search_name", NameSearches.of(self.search_name))

    @property
    def names(self) -> NameSearches:
        return NameSearches.of(self.search_name)

    def now(self) -> datetime:
        """The present instant in ``zone``. A clock without a zone of its own is a ``ValueError``."""
        at = self.clock()
        if at.utcoffset() is None:
            raise ValueError("the clock has no time zone")
        return at.astimezone(self.zone)


async def company_token(token: "Callable[[str], Awaitable[str]]", company_id: Any) -> str:
    """The access token of ``company_id``, or :data:`~cogno_cortex.google.api.GOOGLE_NOT_CONNECTED`. A company
    that is not said is nobody's, and nobody is asked for its token."""
    got: Any = None
    if isinstance(company_id, str) and company_id.strip():
        try:
            got = await token(company_id)
        except Exception:  # noqa: BLE001 (its text may hold the credential; the refusal is raised below)
            got = None
    if not isinstance(got, str) or not got.strip():
        raise GoogleError(GOOGLE_NOT_CONNECTED)
    return got


def plain(value: Any) -> str:
    """A field of Google's as trimmed text: text or a whole number, and ``""`` for anything else."""
    if isinstance(value, int) and not isinstance(value, bool):
        value = str(value)
    return value.strip() if isinstance(value, str) else ""


@dataclass(frozen=True)
class Answer:
    """What one call ends with. ``outcome`` is a word of a closed set and ``count`` how many rows there were.
    ``read`` is ``False`` when nothing was read, which the caller gets as an error."""

    outcome: str
    count: int
    text: str = field(repr=False)
    read: bool = True


class Listing:
    """Rows as they come, until there are ``most`` of them or ``max_chars`` in all. The first that has no room
    closes it, so what is ``kept`` is always a beginning, and ``left`` counts the others.

    ``titles`` are lines that stand among the rows and are none (:meth:`next_title`). Their characters are set
    aside first, so that no row takes the room of a title. When the titles alone are more than ``max_chars``,
    there is no room for a row: it could stand under the title of others."""

    def __init__(self, most: int, max_chars: int, titles: "Sequence[str]" = ()) -> None:
        self.kept: "list[str]" = []
        self.left = 0
        self._most = most
        self._titles, self._title_room = iter(titles), max_chars
        self._room = max_chars - sum(map(len, titles))
        self.full = self._room < 0

    def add(self, row: str) -> None:
        self._room -= len(row)
        if self.full or self._room < 0:
            self.full = True
            self.left += 1
            return
        self.kept.append(row)
        self.full = len(self.kept) >= self._most or not self._room

    def next_title(self) -> None:
        """The next of the ``titles`` has its place here, though the rows be over."""
        title = next(self._titles)
        self._title_room -= len(title)
        if self._title_room < 0:
            self.left += 1
            return
        self.kept.append(title)
        self._most += 1


class Page:
    """The text of ONE answer: the host's sentences with Google's values in them.

    Every value goes through :meth:`show`, so that a course, a person or an event cannot write a line of the
    prompt, call a tool or fill the answer. The answer goes through :meth:`guard` once it is written, because
    two values may hold one half of a call each. ``whole`` becomes ``False`` as soon as something is left
    out."""

    def __init__(self, access: WorkspaceAccess) -> None:
        self._texts = access.texts
        self.limits = access.limits
        self._tools = access.other_tools | {GOOGLE_WORKSPACE}
        tools, tags = ("|".join(map(re.escape, sorted(names))) for names in (self._tools, FENCE_TAGS))
        #: What opens a call or a fence, closed or not: another value could bring the end of it.
        self._openers = re.compile(rf"\[(?=(?:{tools}))|<(?=/?(?:{tags}))", re.IGNORECASE)
        self.whole = True

    def say(self, row: str, **values: Any) -> str:
        return self._texts.say(row, **values)

    def show(self, value: Any, max_chars: int = 0) -> str:
        """One value of Google's: on one line, cut to ``max_chars`` (a name's limit without it) and with
        nothing in it that reads as a tool call or as the prompt around it."""
        text = " ".join(plain(value).split())
        limit = max_chars or self.limits.max_name_chars
        mark = ""
        if len(text) > limit:
            text, mark, self.whole = text[:limit], self.say("cut_mark"), False
        return _BLANKS.sub(" ", self._openers.sub("(", self.guard(text))) + mark

    def guard(self, text: str) -> str:
        """``text`` with nothing in it that a reader could take for a tool call or for the prompt itself. A
        text that has no such thing comes back as it is.

        The key ``"tool"`` is broken wherever it is, before anybody looks for a call: a text with one in every
        word is then read in the time of any other as long as it."""
        return sanitize_untrusted(_CALL_KEY.sub('"tool ', text), self._tools)

    def listing(self, most: int = 0, titles: "Sequence[str]" = ()) -> Listing:
        """An empty list with the limits of an answer, or for ``most`` names."""
        return Listing(most or self.limits.max_rows, self.limits.max_answer_chars, titles)

    def names(self, labels: "Iterable[str]") -> str:
        """Labels already shown, as one list inside a sentence."""
        named = self.listing(self.limits.max_names)
        for label in labels:
            named.add(self.say("name", name=label))
        if not named.kept and not named.left:
            return self.say("no_names")
        text = self.say("name_separator").join(named.kept)
        return text + self.say("names_more", count=named.left) if named.left else text

    def close(self, labels: "Iterable[str]") -> str:
        """The first of the names that are only near, as one list."""
        return self.names(list(labels)[:self.limits.max_close])

    def lines(self, head: str, rows: "Iterable[str]", total: int, more: str, *after: str) -> str:
        """``head``, the rows, the row that says how many of ``total`` were left out, and ``after``."""
        listing = self.listing()
        for row in rows:
            listing.add(row)
        return self.listed(head, listing, total, more, *after)

    def listed(self, head: str, listing: Listing, total: int, more: str, *after: str) -> str:
        """The same for rows that are in a :class:`Listing` already, its titles among them."""
        out = [head, *listing.kept]
        if total > len(listing.kept):
            self.whole = False
            if left := self.say(more, count=total - len(listing.kept)):
                out.append(left)
        return "\n".join([*out, *after])


def table(value: Any) -> "Mapping[str, Any]":
    """A field of Google's that is an object, or an empty one."""
    return value if isinstance(value, Mapping) else {}


def with_ids(page: Page, rows: "Iterable[Mapping[str, Any]]", field_name: str = "id") -> "dict[str, Any]":
    """The rows by their id, in their order. One without an id can be neither asked for nor told from another,
    so it is left out, and the answer is not whole."""
    out: "dict[str, Any]" = {}
    for row in rows:
        id_ = plain(row.get(field_name))
        if id_:
            out[id_] = row
        else:
            page.whole = False
    return out
