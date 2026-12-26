"""The words of the Google tools: tables the host fills, and none of them written here.

What a model reads decides what it does next, so a sentence belongs to whoever measured it. A table is
closed: the library says which texts there are and which values each may show, the host writes every one of
them, and a table with one missing does not build. There is no default to fall back on, so a text nobody
wrote is found when the program starts and not in the middle of a conversation.

A text is used byte for byte. A value goes in as ``{name}``, a plain name of the ones its row lists; a
format, an attribute or an index is refused, because the values are the texts of other people. To show a
brace, write it twice.
"""

from __future__ import annotations

from collections.abc import Mapping
from string import Formatter
from types import MappingProxyType
from typing import Any, ClassVar

__all__ = ["REPORT_TEXTS", "WORKSPACE_TEXTS", "ReportTexts", "TextTable", "WorkspaceTexts"]

#: Every text of :mod:`~cogno_cortex.google.workspace`, and the values it may show.
WORKSPACE_TEXTS: "Mapping[str, tuple[str, ...]]" = MappingProxyType({
    # the tool and its arguments; ``days`` is the longest window of the agenda
    "tool": ("days",),
    "arg_action": (), "arg_course": (), "arg_assignment": (), "arg_student": (),
    "arg_calendar": (), "arg_date_from": (), "arg_date_to": (),
    # nothing was read
    "bad_action": ("actions",),
    "not_connected": (), "unavailable": (),
    "reconsent_classroom": (), "reconsent_calendar": (),
    "forbidden_classroom": (), "forbidden_calendar": (),
    "not_allowed_classroom": (), "not_allowed_calendar": (),
    "teacher_not_linked": (), "teacher_ambiguous": (),
    "calendar_not_linked": (), "calendar_not_yours": (),
    "bad_window": ("days",),
    # Google has no such course or calendar
    "course_missing": (), "calendar_missing": (),
    # a name that is not one course or one calendar
    "course_unnamed": ("courses",),
    "course_ambiguous": ("wanted", "courses"),
    "course_ambiguous_said": ("courses",),
    "course_not_found": ("wanted", "courses"),
    "course_not_found_close": ("wanted", "courses", "close"),
    "calendar_ambiguous": ("wanted", "calendars"),
    "calendar_not_found": ("wanted", "calendars"),
    "calendar_not_found_close": ("wanted", "calendars", "close"),
    # names inside a sentence
    "name": ("name",), "name_separator": (), "no_names": (), "names_more": ("count",),
    "course_with_section": ("name", "section"),
    # the courses
    "no_own_courses": (),
    "courses_head": ("count",), "courses_none": (), "course_row": ("name", "id"),
    "courses_more": ("count",),
    # the students
    "students_head": ("count", "course"), "student_row": ("name",), "student_unnamed": (),
    "students_more": ("count",),
    # the grades
    "student_ambiguous": ("wanted", "course", "students"),
    "student_not_found": ("wanted", "course", "count"),
    "student_not_found_close": ("wanted", "course", "count", "close"),
    "no_assignment": ("course",), "assignment_not_found": ("wanted", "course"),
    "assignment_not_found_close": ("wanted", "course", "close"),
    "grades_head": ("course", "assignments", "count"),
    "assignment_row": ("title", "max"),
    "grade_row": ("student", "grade", "draft", "state", "late"),
    "grade_draft": ("grade",), "grade_late": (), "no_value": (), "not_on_roster": (),
    "grades_more": ("count",),
    # the announcements
    "announcements_head": ("count", "course"), "announcement_row": ("day", "author", "text"),
    "author_unnamed": (), "announcements_more": ("count",), "announcements_end": (),
    # the calendars and the agenda
    "calendars_head": ("count",), "calendars_none": (), "calendar_row": ("name", "id"),
    "calendar_row_main": ("name", "id"), "calendars_more": ("count",),
    "own_calendar": ("name", "id"),
    "events_head": ("count", "calendar", "start", "end"),
    "events_none": ("calendar", "start", "end"),
    "event_row": ("when", "title"), "event_row_place": ("when", "title", "place"),
    "event_private": ("when",), "event_untitled": (), "events_more": ("count",),
    "when_day": ("day",), "when_days": ("start", "end"), "when_hours": ("start", "end"),
    "when_span": ("start", "end"), "when_unknown": (),
    # after a text that was cut, and after an answer built from a list that was
    "cut_mark": (), "incomplete": (),
})

#: Every text of :mod:`~cogno_cortex.google.report`.
REPORT_TEXTS: "Mapping[str, tuple[str, ...]]" = MappingProxyType({
    "tool": (), "arg_kind": (), "arg_date_from": (), "arg_date_to": (),
    "not_allowed": (), "not_configured": (), "no_caller": (), "bad_range": (), "inverted_range": (),
    "range_too_long": ("days",),      # the longest period there is a report of
    "failed": (),
})


class TextTable:
    """One closed table, checked when it is built. ``ValueError`` names the rows that are wrong."""

    #: The rows there are, and the values each may show.
    ROWS: "ClassVar[Mapping[str, tuple[str, ...]]]" = MappingProxyType({})
    #: The rows that may be blank: what is not said then is still in the result's ``complete``.
    MAY_BE_BLANK: "ClassVar[frozenset[str]]" = frozenset()

    def __init__(self, texts: "Mapping[str, str]") -> None:
        given = dict(texts)
        missing = sorted(set(self.ROWS) - set(given))
        if missing:
            raise ValueError(f"texts are missing: {', '.join(missing)}")
        if len(given) != len(self.ROWS):
            raise ValueError(f"{len(given) - len(self.ROWS)} texts are of no row of the table")
        wrong = sorted(row for row, text in given.items() if not self._holds(row, text))
        if wrong:
            raise ValueError("texts are blank, malformed or show what they may not: " + ", ".join(wrong))
        self._texts = given

    def _holds(self, row: str, text: Any) -> bool:
        if not isinstance(text, str) or (not text.strip() and row not in self.MAY_BE_BLANK):
            return False
        try:
            parts = list(Formatter().parse(text))
        except ValueError:
            return False
        return all(name is None or (name in self.ROWS[row] and not spec and conversion is None)
                   for _, name, spec, conversion in parts)

    def say(self, row: str, **values: Any) -> str:
        """The text of ``row`` with its values in."""
        return self._texts[row].format(**values)


class WorkspaceTexts(TextTable):
    """The texts of the Workspace tool (:data:`WORKSPACE_TEXTS`). The rows that say how many more there are
    may be blank, and so may what stands between two names."""

    ROWS = WORKSPACE_TEXTS
    MAY_BE_BLANK = frozenset({"name_separator", *(row for row in WORKSPACE_TEXTS if row.endswith("_more"))})


class ReportTexts(TextTable):
    """The texts of the report tool (:data:`REPORT_TEXTS`)."""

    ROWS = REPORT_TEXTS
