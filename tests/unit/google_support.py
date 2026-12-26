"""An invented account of Google and the parameters of an invented company, for the ``test_google_*`` files.

No test here opens a connection: :class:`FakeGoogle` is the ``http`` a host would hand over. It answers from
tables and keeps what it was asked.
"""

from __future__ import annotations

import json
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from cogno_cortex.base import ToolContext
from cogno_cortex.google.access import WorkspaceAccess, WorkspaceLimits, WorkspaceRoles
from cogno_cortex.google.api import CALENDAR_API, CLASSROOM_API, DRIVE_API, ScopeRules
from cogno_cortex.google.texts import REPORT_TEXTS, WORKSPACE_TEXTS, ReportTexts, WorkspaceTexts
from cogno_cortex.google.workspace import META_GOOGLE_ACCESS, OUTCOMES, REFUSALS, GoogleWorkspaceTool

POTTERY, RIVAL = "pottery-co", "rival-co"
TOKENS = {POTTERY: "tok-pottery", RIVAL: "tok-rival"}

SCOPES = ScopeRules(needs={"classroom": ("read.courses", "read.people"), "calendar": ("read.agenda",),
                           "drive": ("read.files",)},
                    wider={"read.agenda": ("every.agenda",)})
GRANTED = frozenset({"read.courses", "read.people", "read.agenda", "read.files"})
ROLES = WorkspaceRoles(everything=frozenset({"CHIEF"}), own_only=frozenset({"COACH"}))
#: Where the invented company is: no zone a test machine is likely to have.
ZONE = timezone(timedelta(hours=-3, minutes=-30))
NOW = datetime(2031, 3, 5, 1, 0, tzinfo=timezone.utc)          # the 4th, still, in ZONE


def invented(rows) -> "dict[str, str]":
    """A table nobody would ship: each text is its row's name and its values, ``row|value|value``."""
    return {row: "|".join([row, *(f"{{{name}}}" for name in names)]) for row, names in rows.items()}


TEXTS = WorkspaceTexts({**invented(WORKSPACE_TEXTS), "name": "<{name}>", "name_separator": " ", "no_names": "none",
                        "course_with_section": "{name}/{section}", "cut_mark": "~", "names_more": "+{count}"})
REPORT = ReportTexts(invented(REPORT_TEXTS))

LIMITS = dict(page_size=50, max_pages=4, max_requests=40, timeout_s=5.0, max_rows=20, max_names=10, max_close=3,
              max_answer_chars=4000, max_text_chars=60, max_name_chars=60, max_place_chars=30, default_days=7, max_days=31)


def person(user_id: str, name: str, email: str = "") -> dict:
    profile: dict = {"name": {"fullName": name}} if name else {}
    return {"userId": user_id, "profile": {**profile, **({"emailAddress": email} if email else {})}}


class Touched(BaseException):
    """Somebody was asked who should not have been. No ``except Exception`` takes it for a failure."""


def never(*args, **kwargs):
    raise Touched


class Answer:
    """What ``httpx`` gives back, as far as it is read."""

    def __init__(self, status: int = 200, data=None, text: str = "", content: bytes = b"") -> None:
        self.status_code = status
        self.text = text if data is None else json.dumps(data)
        self.content = content or self.text.encode()
        self.taken = 0

    def json(self):
        return json.loads(self.text)

    async def aiter_bytes(self):
        for at in range(0, len(self.content), 4):
            self.taken = at + 4
            yield self.content[at:at + 4]


class FakeGoogle:
    """The three APIs, from tables. ``lists[path] = (key, rows)`` is served ``page`` rows at a time and
    ``answers[path]`` as it is; an exception among the answers is raised. Another path is a 404."""

    def __init__(self, page: int = 100) -> None:
        self.page = page
        self.lists: dict = {}
        self.answers: dict = {}
        self.asked: "list[SimpleNamespace]" = []
        self.timeouts: "list[float]" = []
        self.open = 0

    @asynccontextmanager
    async def __call__(self, timeout_s: float):
        self.timeouts.append(timeout_s)
        self.open += 1
        try:
            yield self
        finally:
            self.open -= 1

    @property
    def paths(self) -> "list[str]":
        return [asked.path for asked in self.asked]

    def _answer(self, url: str, params: dict, headers: dict) -> Answer:
        api = next(base for base in (CLASSROOM_API, CALENDAR_API, DRIVE_API) if url.startswith(base + "/"))
        path = url[len(api) + 1:]
        self.asked.append(SimpleNamespace(api=api, path=path, params=dict(params), headers=dict(headers)))
        found = self.answers.get(path)
        if callable(found):
            found = found(params)
        if isinstance(found, BaseException):
            raise found
        if found is not None:
            return found if isinstance(found, Answer) else Answer(data=found)
        if path not in self.lists:
            return Answer(404, text="no such thing")
        key, rows = self.lists[path]
        at = int(params.get("pageToken") or 0)
        more = {"nextPageToken": str(at + self.page)} if at + self.page < len(rows) else {}
        return Answer(data={**({key: rows[at:at + self.page]} if rows else {}), **more})

    async def get(self, url: str, *, params: dict, headers: dict) -> Answer:
        return self._answer(url, params, headers)

    @asynccontextmanager
    async def stream(self, method: str, url: str, *, params: dict, headers: dict):
        assert method == "GET"
        yield self._answer(url, params, headers)


def school(page: int = 100) -> FakeGoogle:
    """Three courses: Oda Brix teaches the first two and Ulf Wren the last. Two students are called Ilka."""
    google = FakeGoogle(page)
    oda, ulf = person("t1", "Oda Brix", "oda@example.com"), person("t2", "Ulf Wren", "ulf@example.com")
    google.lists = {
        "courses": ("courses", [
            {"id": "c1", "name": "Glazing", "section": "Mornings", "creationTime": "2031-01-10T10:00:00Z"},
            {"id": "c2", "name": "Glazing", "section": "Nights", "creationTime": "2031-01-02T10:00:00Z",
             "updateTime": "2031-02-02T10:00:00.123456789Z"},
            {"id": "c3", "name": "Throwing", "creationTime": "2031-01-20T10:00:00Z"}]),
        "courses/c1/teachers": ("teachers", [oda]),
        "courses/c2/teachers": ("teachers", [oda]),
        "courses/c3/teachers": ("teachers", [ulf]),
        "courses/c1/students": ("students", [person("s1", "Ilka Mell"), person("s2", "Zelmo Pask"),
                                             person("s3", "Ilka Quorn")]),
        "courses/c3/students": ("students", [person("s9", "Vesna Orme")]),
        "courses/c1/courseWork": ("courseWork", [{"id": "w1", "title": "First bowl", "maxPoints": 10},
                                                 {"id": "w2", "title": "Second bowl"}]),
        "courses/c1/courseWork/w1/studentSubmissions": ("studentSubmissions", [
            {"userId": "s1", "assignedGrade": 8.5, "state": "RETURNED"},
            {"userId": "s2", "draftGrade": 4, "state": "TURNED_IN", "late": True},
            {"userId": "s3", "assignedGrade": 10, "state": "RETURNED"}]),
        "courses/c1/courseWork/w2/studentSubmissions": ("studentSubmissions", [
            {"userId": "s1", "assignedGrade": 7, "state": "RETURNED"}]),
        "courses/c1/announcements": ("announcements", [
            {"text": "Bring\n an  apron", "creationTime": "2031-03-05T02:00:00Z", "creatorUserId": "t1"},
            {"text": "Kiln is hot", "creationTime": "2031-03-01T12:00:00Z", "creatorUserId": "t7"}]),
        "users/me/calendarList": ("items", [
            {"id": "main@example.org", "summary": "The studio", "primary": True},
            {"id": "oda@example.org", "summary": "Oda's hours", "summaryOverride": "Oda"},
            {"id": "ulf@example.org", "summary": "Ulf's hours"}]),
        "calendars/oda%40example.org/events": ("items", [
            {"start": {"dateTime": "2031-03-04T10:00:00-03:30"}, "end": {"dateTime": "2031-03-04T11:30:00-03:30"},
             "summary": "Class", "location": "Room 2"}]),
        "calendars/main%40example.org/events": ("items", []),
    }
    google.answers = {
        "users/me/calendarList/primary": {"id": "main@example.org", "summary": "The studio"},
        "users/me/calendarList/oda%40example.org": {"id": "oda@example.org", "summary": "Oda's hours",
                                                 "summaryOverride": "Oda"},
        "userProfiles/me": {"emailAddress": "Studio@Example.com"},
    }
    return google


def access(google: FakeGoogle, *, limits: "dict | None" = None, **changed) -> WorkspaceAccess:
    """The chief of the pottery, unless ``changed`` says somebody else."""
    async def token(company_id: str) -> str:
        return TOKENS[company_id]
    given = {"company_id": POTTERY, "role": "CHIEF", "roles": ROLES, "granted": GRANTED, "scopes": SCOPES,
             "token": token, "http": google, "clock": lambda: NOW, "zone": ZONE,
             "limits": WorkspaceLimits(**{**LIMITS, **(limits or {})}), "texts": TEXTS, "other_tools": frozenset()}
    return WorkspaceAccess(**{**given, **changed})


def coach(google: FakeGoogle, **changed) -> WorkspaceAccess:
    """Oda Brix, linked by the administrator to her teacher and to her calendar."""
    return access(google, **{"role": "COACH", "teacher_key": "Oda Brix", "calendar_key": "oda@example.org", **changed})


async def call(turn: WorkspaceAccess, action: str, **args):
    """One call of the tool. A refusal is an error and anything else is not, whoever asks."""
    said = await GoogleWorkspaceTool(action=action, **args).run(ToolContext(metadata={META_GOOGLE_ACCESS: turn}))
    outcome = said.metadata["outcome"]
    assert outcome in OUTCOMES and said.status == ("error" if outcome in REFUSALS else "success"), outcome
    assert said.metadata["complete"] is (outcome == "ok")
    return said


async def read(turn: WorkspaceAccess, action: str, **args) -> "tuple[str, list[str]]":
    """The outcome of a call and the lines of what it says."""
    said = await call(turn, action, **args)
    return said.metadata["outcome"], said.payload.split("\n")


def by_words(query, entries, said=""):
    """A caller's rule for names: every word of the query in the name. What only shares the first letter is a
    look-alike, and ``said`` is read when the query fits nothing."""
    def fits(text):
        return list(dict.fromkeys(i for i, label in entries if set(text.lower().split()) <= set(label.lower().split())))
    hits = fits(query) or [i for i, label in entries if label.lower() in said.lower()]
    hits = list(dict.fromkeys(hits))
    if len(hits) == 1:
        return SimpleNamespace(outcome="sure", chosen=SimpleNamespace(id=hits[0], score=1.0), options=())
    if hits:
        return SimpleNamespace(outcome="ask", chosen=None, options=[SimpleNamespace(id=i, score=1.0) for i in hits])
    near = dict.fromkeys(i for i, label in entries if label[:1].lower() == query[:1].lower())
    return SimpleNamespace(outcome="none", chosen=None, options=[SimpleNamespace(id=i, score=0.8) for i in near])
