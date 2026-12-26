"""``google_workspace``: one tool that reads a company's Google Classroom and Google Calendar. READ-ONLY.

The host puts a :class:`~cogno_cortex.google.access.WorkspaceAccess` in the tool's metadata on every turn
(:func:`workspace_dispatcher` does it). Before anything is sent, in this order: the action is one of
:data:`ACTIONS`, the person's role reads something, the company has a grant, the grant holds the scopes of
that feature, an administrator linked this person where only their own is read, the window is a window, and
the company has a token. Each no is a word of :data:`REFUSALS` and a sentence of the host's.

**What was read, and how much of it, are told apart.** ``metadata["outcome"]`` is ``ok`` only when the answer
holds everything that was asked for. A page not read, a row left out or a text cut makes it ``partial``, and
``metadata["complete"]`` is then ``False``.

**What a call leaves behind** has no course, name, grade or text in it: one log line, one evidence line and a
:class:`GoogleRecord`, all of closed words and counts. :func:`report_google_usage` hands the records to
whoever counts the use.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from datetime import date
from typing import Any, Literal, Optional, get_args

from cogno_cortex.base import BaseTool, ToolContext
from cogno_cortex.dispatcher import CortexDispatcher, build_dispatcher
from cogno_cortex.google.access import (CALENDAR, CLASSROOM, GOOGLE_WORKSPACE, OK, PARTIAL, Answer, Page,
                                        WorkspaceAccess, WorkspaceLimits, company_token, plain)
from cogno_cortex.google.api import (CALENDAR_API, CLASSROOM_API, GOOGLE_FORBIDDEN, GOOGLE_NOT_CONNECTED,
                                     GOOGLE_UNAVAILABLE, NEEDS_RECONSENT, NOT_ALLOWED, GoogleClient,
                                     GoogleError, GoogleUsage, error_code)
from cogno_cortex.google.calendar import (CALENDAR_AMBIGUOUS, CALENDAR_NOT_FOUND, CALENDAR_NOT_LINKED,
                                          CALENDAR_NOT_YOURS, agenda_window, list_calendars, read_agenda)
from cogno_cortex.google.classroom import (ASSIGNMENT_NOT_FOUND, COURSE_AMBIGUOUS, COURSE_NOT_FOUND,
                                           STUDENT_AMBIGUOUS, STUDENT_NOT_FOUND, TEACHER_AMBIGUOUS,
                                           TEACHER_NOT_LINKED, course_refusal, find_course, list_courses,
                                           read_announcements, read_grades, read_students, teacher_entries,
                                           visible_courses)
from cogno_cortex.google.texts import WorkspaceTexts
from cogno_cortex.types import SkillManifest, SkillResult

log = logging.getLogger(__name__)

__all__ = ["ACTIONS", "BAD_ACTION", "BAD_WINDOW", "META_GOOGLE_ACCESS", "OUTCOMES", "REFUSALS",
           "GoogleRecord", "GoogleWorkspaceTool", "report_google_usage", "workspace_dispatcher",
           "workspace_manifest"]

#: Where the host puts the turn's access in the tool's metadata. The model never fills it.
META_GOOGLE_ACCESS = "google_workspace_access"

#: What the tool reads. The alias IS the definition: the argument is validated against it and the schema
#: publishes it.
Action = Literal["classroom_courses", "classroom_students", "classroom_grades", "classroom_announcements",
                 "calendar_calendars", "calendar_events"]
ACTIONS: "tuple[str, ...]" = get_args(Action)
_EVENTS = "calendar_events"
#: The feature of an action, which is what its scopes are looked up by.
_FEATURE = {action: action.partition("_")[0] for action in ACTIONS}

BAD_ACTION = "bad_action"
BAD_WINDOW = "bad_window"

#: Every refusal, and the text that says it when the reading has none of its own. The two that a feature says
#: in its own way end in its name.
_TEXT_OF = {
    BAD_ACTION: "bad_action", BAD_WINDOW: "bad_window",
    GOOGLE_NOT_CONNECTED: "not_connected", GOOGLE_UNAVAILABLE: "unavailable",
    NEEDS_RECONSENT: "reconsent_{feature}", GOOGLE_FORBIDDEN: "forbidden_{feature}",
    NOT_ALLOWED: "not_allowed_{feature}",
    TEACHER_NOT_LINKED: "teacher_not_linked", TEACHER_AMBIGUOUS: "teacher_ambiguous",
    COURSE_NOT_FOUND: "course_missing",
    CALENDAR_NOT_LINKED: "calendar_not_linked", CALENDAR_NOT_FOUND: "calendar_missing",
}
REFUSALS: "frozenset[str]" = frozenset({*_TEXT_OF, COURSE_AMBIGUOUS, CALENDAR_AMBIGUOUS, CALENDAR_NOT_YOURS})
#: Every ``outcome`` there is. The three that are neither a refusal nor ``ok`` read the course and found
#: nobody to answer about.
OUTCOMES: "frozenset[str]" = REFUSALS | {OK, PARTIAL, STUDENT_NOT_FOUND, STUDENT_AMBIGUOUS,
                                         ASSIGNMENT_NOT_FOUND}


@dataclass(frozen=True)
class GoogleRecord:
    """One call that sent something to Google: which reading, how it ended, in how many requests."""

    action: str
    outcome: str
    api_requests: int

    @property
    def complete(self) -> bool:
        return self.outcome == OK


class GoogleWorkspaceTool(BaseTool):
    """Read the company's courses (and one's students, grades and announcements), its calendars, or the agenda
    of one."""

    action: Action = ""  # type: ignore[assignment]  # not validated as a default, and refused when it is run
    course: str = ""
    assignment: str = ""
    student: str = ""
    calendar: str = ""
    date_from: str = ""
    date_to: str = ""

    @property
    def name(self) -> str:
        return GOOGLE_WORKSPACE

    async def run(self, context: ToolContext) -> SkillResult:
        access = context.metadata.get(META_GOOGLE_ACCESS)
        if not isinstance(access, WorkspaceAccess):
            return SkillResult(skill_name=self.name, payload="Google is not available.", status="error",
                               evidence=["config_error: no google access"],
                               metadata={"action": "-", "outcome": GOOGLE_NOT_CONNECTED, "complete": False})
        action = self.action if self.action in ACTIONS else "-"
        page = Page(access)
        sent: "list[GoogleClient]" = []
        try:
            answer = await self._answer(access, page, sent)
        except GoogleError as refused:
            answer = self._refusal(access, page, refused.code)
        except Exception as exc:  # noqa: BLE001 (a callable of the host's: its text may quote anybody)
            log.warning("event=google_workspace_failed action=%s error=%s", action, type(exc).__name__)
            answer = self._refusal(access, page, GOOGLE_UNAVAILABLE)
        requests = sum(client.requests for client in sent)
        if requests:
            access.records.append(GoogleRecord(action, answer.outcome, requests))
        log.info("event=google_workspace_call action=%s outcome=%s count=%d", action, answer.outcome,
                 answer.count)
        return SkillResult(skill_name=self.name, payload=answer.text,
                           status="success" if answer.read else "error",
                           evidence=[f"google_workspace {action} outcome={answer.outcome}"],
                           metadata={"action": action, "outcome": answer.outcome,
                                     "complete": answer.outcome == OK})

    def _refusal(self, access: WorkspaceAccess, page: Page, code: str) -> Answer:
        row = _TEXT_OF.get(code, _TEXT_OF[GOOGLE_UNAVAILABLE]).format(feature=_FEATURE.get(self.action, ""))
        values: "dict[str, dict[str, Any]]" = {BAD_ACTION: {"actions": ", ".join(ACTIONS)},
                                               BAD_WINDOW: {"days": access.limits.max_days}}
        return Answer(code if code in _TEXT_OF else GOOGLE_UNAVAILABLE, 0,
                      page.say(row, **values.get(code, {})), read=False)

    async def _answer(self, access: WorkspaceAccess, page: Page, sent: "list[GoogleClient]") -> Answer:
        """Everything that is asked before a request, and then the reading. ``sent`` gets the client."""
        if self.action not in ACTIONS:
            raise GoogleError(BAD_ACTION)
        feature = _FEATURE[self.action]
        everything = access.roles.reads(access.role)
        if everything is None:
            raise GoogleError(NOT_ALLOWED)
        own_only = everything is not True
        if access.granted is None:
            raise GoogleError(GOOGLE_NOT_CONNECTED)
        if not access.scopes.allow(feature, access.granted):
            raise GoogleError(NEEDS_RECONSENT)
        if own_only and feature == CLASSROOM:
            teacher_entries(access)
        if own_only and feature == CALENDAR and not plain(access.calendar_key):
            raise GoogleError(CALENDAR_NOT_LINKED)
        window = self._window(access) if self.action == _EVENTS else None
        token = await company_token(access.token, access.company_id)
        limits = access.limits
        missing = CALENDAR_NOT_FOUND if feature == CALENDAR else COURSE_NOT_FOUND
        google = GoogleClient(token, base=CALENDAR_API if feature == CALENDAR else CLASSROOM_API,
                              http=access.http, timeout_s=limits.timeout_s, page_size=limits.page_size,
                              max_pages=limits.max_pages, max_requests=limits.max_requests,
                              page_param="maxResults" if feature == CALENDAR else "pageSize",
                              explain=lambda status, body: error_code(status, body, missing))
        sent.append(google)
        async with google:
            if window is not None:
                answer = await read_agenda(google, access, page, own_only=own_only, wanted=self.calendar,
                                           window=window)
            elif feature == CALENDAR:
                answer = await list_calendars(google, access, page, own_only=own_only, wanted=self.calendar)
            else:
                answer = await self._classroom(google, access, page, own_only)
        if answer.outcome == OK and (google.truncated or not page.whole):
            answer = replace(answer, outcome=PARTIAL)
        if google.truncated:
            # Said after a refusal as well: «no such course» over a list that was cut is no fact of the
            # account.
            answer = replace(answer, text=f"{answer.text}\n{page.say('incomplete')}")
        return replace(answer, text=page.guard(answer.text))

    def _window(self, access: WorkspaceAccess) -> "tuple[date, date]":
        window = agenda_window(self.date_from, self.date_to, access.now().date(),
                               default_days=access.limits.default_days, max_days=access.limits.max_days)
        if window is None:
            raise GoogleError(BAD_WINDOW)
        return window

    async def _classroom(self, google: GoogleClient, access: WorkspaceAccess, page: Page,
                         own_only: bool) -> Answer:
        courses = await visible_courses(google, access, page, own_only=own_only)
        if own_only and not courses:
            return Answer(OK, 0, page.say("no_own_courses"))
        if self.action == "classroom_courses":
            return list_courses(page, courses)
        pick = find_course(courses, self.course, said=access.said, search_name=access.names.course)
        if pick.one is None:
            return course_refusal(page, courses, self.course, pick)
        if self.action == "classroom_students":
            return await read_students(google, access, page, pick.one)
        if self.action == "classroom_grades":
            return await read_grades(google, access, page, pick.one, assignment=self.assignment,
                                     student=self.student)
        return await read_announcements(google, access, page, pick.one)


def workspace_manifest(texts: WorkspaceTexts, limits: WorkspaceLimits, *,
                       tags: "Iterable[str]" = ()) -> SkillManifest:
    """The tool as the model sees it, in the host's words. ``tags`` are matched against the words of a
    turn."""
    def text(row: str) -> "dict[str, Any]":
        return {"type": "string", "description": texts.say(row)}
    properties = {"action": {"type": "string", "enum": list(ACTIONS), "description": texts.say("arg_action")},
                  **{name: text(f"arg_{name}") for name in ("course", "assignment", "student", "calendar",
                                                            "date_from", "date_to")}}
    return SkillManifest(name=GOOGLE_WORKSPACE, description=texts.say("tool", days=limits.max_days),
                         tags=list(tags), tool_class=GoogleWorkspaceTool, mutating=False, destructive=False,
                         parameters={"type": "object", "properties": properties, "required": ["action"]})


def workspace_dispatcher(access: WorkspaceAccess, *, tags: "Iterable[str]" = ()) -> CortexDispatcher:
    """A turn's dispatcher with this one tool, bound to ``access``."""
    return build_dispatcher([workspace_manifest(access.texts, access.limits, tags=tags)],
                            metadata={META_GOOGLE_ACCESS: access})


def report_google_usage(records: "Optional[Iterable[Any]]", on_usage: "Callable[[GoogleUsage], Any]") -> int:
    """Hand ``on_usage`` one :class:`~cogno_cortex.google.api.GoogleUsage` for each record of a turn, and say
    how many there were.

    Whatever the call ended in: Google received it. ``on_usage`` is required and what it raises goes through,
    so use is never lost in silence."""
    if not callable(on_usage):
        raise TypeError("on_usage must be callable: a call nobody counts is one nobody sees")
    sent = 0
    for record in records or ():
        if isinstance(record, GoogleRecord) and record.api_requests > 0:
            on_usage(GoogleUsage(record.action, record.api_requests))
            sent += 1
    return sent
