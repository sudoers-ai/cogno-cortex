"""The tables of texts: closed, checked when they are built, and used byte for byte."""

from __future__ import annotations

import hashlib
import json

import pytest

from cogno_cortex.google.report import export_report_manifest
from cogno_cortex.google.texts import REPORT_TEXTS, WORKSPACE_TEXTS, ReportTexts, WorkspaceTexts
from cogno_cortex.google.workspace import ACTIONS, workspace_manifest
from tests.unit.google_support import REPORT, TEXTS, access, coach, invented, read, school

TABLES = [(WorkspaceTexts, WORKSPACE_TEXTS), (ReportTexts, REPORT_TEXTS)]


@pytest.mark.parametrize("table, rows", TABLES, ids=["workspace", "report"])
def test_a_table_with_a_text_missing_or_one_too_many_does_not_build(table, rows):
    whole = invented(rows)
    table(whole)
    for row in rows:
        with pytest.raises(ValueError, match=f"missing: {row}$"):
            table({r: t for r, t in whole.items() if r != row})
    with pytest.raises(ValueError, match="^1 texts are of no row of the table$") as said:
        table({**whole, "surprise": "x"})
    assert "surprise" not in str(said.value)


@pytest.mark.parametrize("text", ["", "  ", None, 7, "{", "}", "{}", "{0}", "{other}", "{count.real}", "{count[0]}",
                                  "{count:>9}", "{count!r}"], ids=repr)
def test_a_text_that_is_blank_or_shows_what_it_may_not_is_refused_by_its_row(text):
    with pytest.raises(ValueError, match="not: courses_head$"):
        WorkspaceTexts({**invented(WORKSPACE_TEXTS), "courses_head": text})


def test_only_what_says_how_many_more_and_what_stands_between_names_may_be_blank():
    whole, blank = invented(WORKSPACE_TEXTS), []
    for row in WORKSPACE_TEXTS:
        try:
            WorkspaceTexts({**whole, row: ""})
            blank.append(row)
        except ValueError:
            pass
    assert sorted(blank) == ["announcements_more", "calendars_more", "courses_more", "events_more", "grades_more",
                             "name_separator", "names_more", "students_more"]
    for row in REPORT_TEXTS:
        with pytest.raises(ValueError):
            ReportTexts({**invented(REPORT_TEXTS), row: ""})


def test_a_text_is_used_byte_for_byte_and_its_values_are_never_read_as_a_text():
    odd = " {{x}} «{name}»\u00a0— \U0001f3fa\t(id {id}) \n"
    table = WorkspaceTexts({**invented(WORKSPACE_TEXTS), "course_row": odd})
    assert table.say("course_row", name="{id}{{", id="%s") == " {x} «{id}{{»\u00a0— \U0001f3fa\t(id %s) \n"


def test_the_table_is_a_copy():
    given = invented(WORKSPACE_TEXTS)
    table = WorkspaceTexts(given)
    given["unavailable"] = "changed"
    assert table.say("unavailable") == "unavailable"


async def _everything(texts, **option) -> str:
    """Every kind of answer, over the invented account, with ``texts``."""
    out = [json.dumps([m.name, m.description, m.tags, m.parameters], ensure_ascii=False) for m in (
        workspace_manifest(texts, access(school()).limits, tags=("clay",)), export_report_manifest(REPORT, tags=("ink",)))]
    calls = [(action, args) for action in ACTIONS for args in ({}, {"course": "c1", "calendar": "oda@example.org"},
                                                              {"course": "Glaz", "calendar": "Nothing"})]
    calls += [("classroom_grades", {"course": "c1", "student": who, "assignment": what})
              for who in ("", "Ilka Mell", "Nobody") for what in ("", "w1", "First bowl", "Nothing")]
    calls += [("calendar_events", {"date_from": "soon"})]
    for turn in (access, coach):
        for action, args in calls:
            for changed in ({}, {"role": "GUEST"}, {"granted": None}, {"granted": frozenset()}):
                out += [f"{action}", *(await read(turn(school(page=2), texts=texts, **changed, **option), action, **args))[1]]
    return "\n".join(out)


async def test_what_is_read_is_the_table_and_nothing_else():
    """The digest of everything a reader gets, over an invented table and an invented account. A word of the
    library's own, or a text that arrives changed, moves it."""
    whole = await _everything(TEXTS)
    assert hashlib.sha256(whole.encode()).hexdigest() == \
        "741501a2fefcfefe25be01e0dc727e1d080995c186076b2d4c73ff201d5e3291"
    assert await _everything(TEXTS, every_assignment_read=True) == whole      # no course here is larger than an answer
    changed = WorkspaceTexts({**TEXTS._texts, "no_own_courses": "no_own_courses "})
    assert await _everything(changed) == whole                      # nobody here is without a course
    changed = WorkspaceTexts({**TEXTS._texts, "calendar_not_yours": "calendar_not_yours "})
    assert await _everything(changed) != whole
