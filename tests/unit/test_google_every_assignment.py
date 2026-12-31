"""The option ``every_assignment_read``: a course larger than an answer is counted whole and each of its assignments
is named, inside the same limits and for nobody who could not read it before."""

from __future__ import annotations

import logging
import random
import re
from pathlib import Path

import pytest

from cogno_cortex.google.access import Listing
from cogno_cortex.google.texts import WorkspaceTexts
from cogno_cortex.google.workspace import GoogleRecord
from tests.unit.google_support import (TEXTS, Answer, FakeGoogle, access, by_words, call, coach, person, read, school)

ROOT = Path(__file__).resolve().parents[2]
GRADES = "classroom_grades"
#: Room for any course of these tests.
WIDE = dict(page_size=100, max_pages=20, max_requests=2000, max_rows=10 ** 6, max_answer_chars=10 ** 7)

HEAD = "grades_head|Glazing/Mornings|2|4"
BOWL, ILKA, ZELMO, QUORN = ("assignment_row|First bowl|10", "grade_row|Ilka Mell|8.5||returned|",
                            "grade_row|Zelmo Pask|no_value|grade_draft|4|turned_in|grade_late",
                            "grade_row|Ilka Quorn|10||returned|")
SECOND, AGAIN = "assignment_row|Second bowl|no_value", "grade_row|Ilka Mell|7||returned|"
TITLES = len(BOWL + SECOND)


def kiln(students: int, assignments: int, page: int = 100) -> FakeGoogle:
    """One course, where every student has a submission in every assignment and one in three has no grade."""
    google, path = FakeGoogle(page), "courses/k1"
    google.lists = {
        "courses": ("courses", [{"id": "k1", "name": "Kiln"}]),
        f"{path}/students": ("students", [person(f"s{n}", f"Pupil {n}") for n in range(students)]),
        f"{path}/courseWork": ("courseWork", [{"id": f"w{n}", "title": f"Bowl {n}"} for n in range(assignments)])}
    marks = [{"userId": f"s{n}", "state": "NEW", **({"assignedGrade": n % 11} if n % 3 else {})} for n in range(students)]
    google.lists.update({f"{path}/courseWork/w{n}/studentSubmissions": ("studentSubmissions", marks)
                         for n in range(assignments)})
    return google


def every(google: FakeGoogle, **changed):
    return access(google, every_assignment_read=True, **changed)


def asked(google: FakeGoogle) -> "list[tuple]":
    """What Google was asked since the last time, in order."""
    sent = [(ask.path, ask.params) for ask in google.asked]
    google.asked.clear()
    return sent


# ── what it counts, and what it asks for ─────────────────────────────────────────────────────────

async def test_a_large_course_is_counted_whole_and_each_assignment_is_named(caplog):
    google, limits = kiln(60, 40), {**WIDE, "max_rows": 300}
    outcome, lines = await read(access(google, limits=limits), GRADES, course="k1")
    assert (outcome, lines[0], lines[-1]) == ("partial", "grades_head|Kiln|40|300", "grades_more|40")
    assert len([line for line in lines if line.startswith("assignment_row|")]) == 5
    without = asked(google)
    turn = every(google, limits=limits)
    with caplog.at_level(logging.INFO, logger="cogno_cortex.google"):
        outcome, lines = await read(turn, GRADES, course="k1")
    assert (outcome, lines[0], lines[-1]) == ("partial", "grades_head|Kiln|40|2400", "grades_more|2100")
    assert [line for line in lines if line.startswith("assignment_row|")] == [
        f"assignment_row|Bowl {n}|no_value" for n in range(40)]
    assert len(lines) == 1 + 40 + 300 + 1
    assert caplog.messages == ["event=google_workspace_call action=classroom_grades outcome=partial count=2400"]
    sent = asked(google)
    assert [path for path, _ in sent] == ["courses", "courses/k1/courseWork", "courses/k1/students",
                                          *(f"courses/k1/courseWork/w{n}/studentSubmissions" for n in range(40))]
    assert (len(without), without) == (8, sent[:8])
    assert turn.records == [GoogleRecord(GRADES, "partial", 43)]


async def test_the_document_says_what_it_costs():
    text = (ROOT / "docs" / "GOOGLE_ACCOUNT.md").read_text(encoding="utf-8")
    table = [[int(cell.replace(",", "")) for cell in row]
             for row in re.findall(r"^\| (\d+) × (\d+) \| ([\d,]+) \| (\d+) \| (\d+) \|$", text, re.M)]
    assert len(table) == 3
    for students, assignments, submissions, *requests in table:
        google, sent = kiln(students, assignments), []
        for armed in (False, True):
            lines = (await read(access(google, limits={**WIDE, "max_rows": 300}, every_assignment_read=armed), GRADES, course="k1"))[1]
            sent.append(len(asked(google)))
        assert sent == requests
        assert lines[0] == f"grades_head|Kiln|{assignments}|{submissions}"


async def test_a_submission_without_a_grade_is_counted_and_so_is_one_of_nobody_on_the_roster():
    google = kiln(3, 2)
    google.lists["courses/k1/courseWork/w1/studentSubmissions"] = ("studentSubmissions", [{"userId": "gone"}, {}])
    assert await read(every(google), GRADES, course="k1") == ("ok", [
        "grades_head|Kiln|2|5", "assignment_row|Bowl 0|no_value", "grade_row|Pupil 0|no_value||new|",
        "grade_row|Pupil 1|1||new|", "grade_row|Pupil 2|2||new|", "assignment_row|Bowl 1|no_value",
        *["grade_row|not_on_roster|no_value||no_value|"] * 2])


@pytest.mark.parametrize("args, head, titles", [
    ({"student": "Pupil 7"}, "grades_head|Kiln|40|40", 40), ({"assignment": "w3"}, "grades_head|Kiln|1|30", 1),
    ({"student": "Pupil 7", "assignment": "Bowl 3"}, "grades_head|Kiln|1|1", 1)], ids=["student", "assignment", "both"])
async def test_what_was_asked_for_is_all_that_is_read_and_counted(args, head, titles):
    google = kiln(30, 40)
    lines = (await read(every(google, limits={**WIDE, "max_rows": 12}), GRADES, course="k1", **args))[1]
    count = int(head.rsplit("|", 1)[1])
    grades = [line for line in lines if line.startswith("grade_row|")]
    assert lines[0] == head and len(grades) == min(count, 12)
    assert "student" not in args or {line.split("|")[1] for line in grades} == {"Pupil 7"}
    assert lines[-1] == (f"grades_more|{count - 12}" if count > 12 else grades[-1])
    assert len([line for line in lines if line.startswith("assignment_row|")]) == titles == len(asked(google)) - 3


# ── what it lists ────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("limits, outcome, lines", [
    ({"max_rows": 1}, "partial", [BOWL, ILKA, SECOND, "grades_more|3"]),
    ({"max_rows": 3}, "partial", [BOWL, ILKA, ZELMO, QUORN, SECOND, "grades_more|1"]),
    ({"max_rows": 4}, "ok", [BOWL, ILKA, ZELMO, QUORN, SECOND, AGAIN]),
    ({"max_answer_chars": len(BOWL) - 1}, "partial", ["grades_more|6"]),
    ({"max_answer_chars": TITLES - 1}, "partial", [BOWL, "grades_more|5"]),
    ({"max_answer_chars": TITLES}, "partial", [BOWL, SECOND, "grades_more|4"]),
    ({"max_answer_chars": TITLES + len(ILKA) - 1}, "partial", [BOWL, SECOND, "grades_more|4"]),
    ({"max_answer_chars": TITLES + len(ILKA)}, "partial", [BOWL, ILKA, SECOND, "grades_more|3"]),
    ({"max_answer_chars": TITLES + len(ILKA + ZELMO) - 1}, "partial", [BOWL, ILKA, SECOND, "grades_more|3"]),
    ({"max_answer_chars": TITLES + len(ILKA + ZELMO + QUORN + AGAIN) - 1}, "partial",
     [BOWL, ILKA, ZELMO, QUORN, SECOND, "grades_more|1"]),
    ({"max_answer_chars": TITLES + len(ILKA + ZELMO + QUORN + AGAIN)}, "ok", [BOWL, ILKA, ZELMO, QUORN, SECOND, AGAIN])],
                         ids=["one row", "three", "as many as there are", "no title", "one title and no grade under it", "the titles",
                              "less than a grade", "one grade", "never past one with no room", "all but one", "all"])
async def test_the_titles_have_their_room_first_and_the_grades_what_is_left(limits, outcome, lines):
    google = school()
    assert await read(every(google, limits=limits), GRADES, course="c1") == (outcome, [HEAD, *lines])
    assert len(asked(google)) == 5


@pytest.mark.parametrize("args", [{}, {"assignment": "w1"}, {"assignment": "Second bowl"}, {"student": "Zelmo Pask"},
                                  {"student": "Ilka Mell", "assignment": "w2"}, {"student": "Nobody"}, {"assignment": "Nothing"}], ids=str)
async def test_an_answer_that_was_whole_is_the_same_and_so_is_what_was_asked(args):
    google, told = school(page=2), []
    for armed in (False, True):
        said = await call(access(google, every_assignment_read=armed), GRADES, course="c1", **args)
        told.append((said.payload, said.status, said.metadata, said.evidence, asked(google)))
    assert told[0] == told[1] and told[0][2]["outcome"] in ("ok", "student_not_found", "assignment_not_found")


@pytest.mark.parametrize("armed", [False, 1, "yes", None], ids=repr)
async def test_nothing_but_true_reads_every_assignment(armed):
    google, limits = kiln(5, 9), {"max_rows": 7}
    plain = await read(access(google, limits=limits), GRADES, course="k1"), asked(google)
    assert (await read(access(google, limits=limits, every_assignment_read=armed), GRADES, course="k1"), asked(google)) == plain
    assert (await read(every(google, limits=limits), GRADES, course="k1"), asked(google)) != plain


async def test_a_table_that_does_not_say_how_many_more_still_says_partial():
    quiet = WorkspaceTexts({**TEXTS._texts, "grades_more": ""})
    assert await read(every(school(), texts=quiet, limits={"max_rows": 1}), GRADES, course="c1") == (
        "partial", [HEAD, BOWL, ILKA, SECOND])


def test_a_listing_sets_the_room_of_its_titles_aside():
    listing = Listing(2, 10, ["aa", "bbb", "c"])
    for step in (listing.next_title, lambda: listing.add("12"), listing.next_title, lambda: listing.add("345"),
                 lambda: listing.add("6"), listing.next_title):
        step()
    assert (listing.kept, listing.left, listing.full) == (["aa", "12", "bbb", "c"], 2, True)
    with pytest.raises(StopIteration):
        listing.next_title()                                # only the ones that were set aside
    small = Listing(9, 5, ["aa", "bbbb", "c"])
    assert small.full
    for step in (small.next_title, small.next_title, small.next_title, lambda: small.add("")):
        step()
    assert (small.kept, small.left) == (["aa"], 3)


def cut(whole: "list[str]", most: int, chars: int) -> "list[str]":
    """The answer that has room for ``most`` grades and ``chars`` characters, out of the lines of the whole course."""
    titles, grades = ([n for n, line in enumerate(whole) if line.startswith(kind)] for kind in ("assignment_row|", "grade_row|"))
    taken = [chars - sum(len(whole[n]) for n in titles[:k]) for k in range(len(titles) + 1)]
    named = max(k for k, left in enumerate(taken) if left >= 0)
    room = taken[-1] if named == len(titles) else -1
    listed = max(k for k in range(len(grades) + 1) if not k or k <= most and sum(len(whole[n]) for n in grades[:k]) <= room)
    kept = {0, *titles[:named], *grades[:listed]}
    left = len(titles) + len(grades) - len(kept) + 1
    return [line for n, line in enumerate(whole) if n in kept] + ([f"grades_more|{left}"] if left else [])


async def test_whatever_the_course_and_the_limits_the_answer_is_the_whole_one_cut():
    """Against the reading without the option when it has room for everything."""
    rng, seen = random.Random(20310305), []
    for _ in range(250):
        google = kiln(rng.randint(0, 9), rng.randint(1, 9), page=rng.choice((1, 2, 3, 100)))
        for n, row in enumerate(google.lists["courses/k1/courseWork"][1]):
            row["title"] = "Tall jar " * rng.randint(0, 6) + str(n)
            key, marks = google.lists[f"courses/k1/courseWork/{row['id']}/studentSubmissions"]
            google.lists[f"courses/k1/courseWork/{row['id']}/studentSubmissions"] = (key, rng.sample(marks, rng.randint(0, len(marks))))
        whole = (await read(access(google, limits=WIDE), GRADES, course="k1"))[1]
        sent = asked(google)
        size = sum(map(len, whole[1:]))
        limits = {**WIDE, "max_rows": rng.choice((1, 2, 5, 20, 10 ** 6)), "max_answer_chars": rng.choice((rng.randint(1, size), size, 10 ** 7))}
        outcome, lines = await read(every(google, limits=limits), GRADES, course="k1")
        assert lines == cut(whole, limits["max_rows"], limits["max_answer_chars"])
        assert sum(map(len, lines[1:len(lines) - (outcome == "partial")])) <= limits["max_answer_chars"]
        assert asked(google) == sent and outcome == ("ok" if lines == whole else "partial")
        seen.append(outcome)
    assert min(seen.count("ok"), seen.count("partial")) > 40


# ── what stops it ────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("most, more", [(3, ["grades_more|9"]), (12, []), (100, [])])
async def test_a_list_that_google_has_more_of_is_said_and_what_was_read_is_what_is_counted(most, more):
    """Two pages of two rows, where there are five students and five submissions in each assignment."""
    google = kiln(5, 3, page=2)
    outcome, lines = await read(every(google, limits={"max_pages": 2, "max_rows": most}), GRADES, course="k1")
    assert (outcome, lines[0], lines[-1]) == ("partial", "grades_head|Kiln|3|12", "incomplete")
    assert len(lines) == 1 + 3 + min(most, 12) + len(more) + 1 and lines[-1 - len(more):-1] == more
    assert len(asked(google)) == 1 + 2 + 2 + 3 * 2


async def test_the_requests_of_a_call_end_and_the_assignments_after_them_are_named_with_nothing_under_them():
    google = kiln(2, 6)
    turn = every(google, limits={"max_requests": 5, "max_rows": 3})
    assert await read(turn, GRADES, course="k1") == ("partial", [
        "grades_head|Kiln|6|4", "assignment_row|Bowl 0|no_value", "grade_row|Pupil 0|no_value||new|", "grade_row|Pupil 1|1||new|",
        "assignment_row|Bowl 1|no_value", "grade_row|Pupil 0|no_value||new|",
        *(f"assignment_row|Bowl {n}|no_value" for n in range(2, 6)), "grades_more|1", "incomplete"])
    assert turn.records == [GoogleRecord(GRADES, "partial", 5)] and len(asked(google)) == 5


@pytest.mark.parametrize("answer", [Answer(500), Answer(403), OSError("down"), TimeoutError("late")], ids=["500", "403", "down", "late"])
async def test_an_assignment_that_cannot_be_read_ends_the_call_though_the_answer_was_full(answer):
    google, limits = kiln(5, 9), {"max_rows": 7}
    google.answers["courses/k1/courseWork/w8/studentSubmissions"] = answer
    assert (await read(access(google, limits=limits), GRADES, course="k1"))[0] == "partial"
    turn = every(google, limits=limits)
    said = await call(turn, GRADES, course="k1")
    code, text = (("google_forbidden", "forbidden_classroom") if getattr(answer, "status_code", 0) == 403
                  else ("google_unavailable", "unavailable"))
    assert (said.status, said.metadata["outcome"], said.payload) == ("error", code, text)
    assert turn.records == [GoogleRecord(GRADES, code, 12)]


# ── who reads ────────────────────────────────────────────────────────────────────────────────────

def two_named_oda(google: FakeGoogle, **changed):
    google.lists["courses/c3/teachers"] = ("teachers", [person("t9", "Oda Brix")])
    return coach(google, **changed)


async def no_token(company_id: str) -> str:
    return ""


@pytest.mark.parametrize("who, args, outcome", [
    (lambda g, **o: access(g, role="GUEST", **o), {}, "not_allowed"),
    (lambda g, **o: access(g, role="chief", **o), {}, "not_allowed"),
    (lambda g, **o: access(g, role=None, **o), {}, "not_allowed"),
    (lambda g, **o: access(g, granted=None, **o), {}, "google_not_connected"),
    (lambda g, **o: access(g, granted=frozenset({"read.courses"}), **o), {}, "needs_reconsent"),
    (lambda g, **o: access(g, token=no_token, **o), {}, "google_not_connected"),
    (lambda g, **o: coach(g, teacher_key="", **o), {}, "teacher_not_linked"),
    (lambda g, **o: coach(g, teacher_key="Vesna Orme", **o), {}, "ok"),
    (lambda g, **o: coach(g, teacher_key="Ulf Wren", **o), {}, "course_not_found"),
    (two_named_oda, {}, "teacher_ambiguous"),
    (lambda g, **o: access(g, search_name=by_words, **o), {"student": "ilka"}, "student_ambiguous")],
                         ids=["a guest", "a role in other letters", "no role", "no grant", "a scope missing", "no token", "no link",
                              "a teacher of no course", "the course of somebody else", "a name of two teachers", "a name of two students"])
async def test_who_read_no_grade_without_it_reads_none_with_it(who, args, outcome):
    google, told = school(), []
    for option in ({}, {"every_assignment_read": True}):
        said = await call(who(google, **option), GRADES, course="c1", **args)
        assert said.metadata["outcome"] == outcome and "grade_row" not in said.payload
        told.append((said.payload, asked(google)))
        assert not [path for path, _ in told[-1][1] if path.endswith("studentSubmissions")]
    assert told[0] == told[1]


async def test_a_teacher_reads_with_it_the_grades_of_the_course_they_teach():
    limits = {"max_rows": 1}
    chief, own = school(), school()
    expected = await read(every(chief, limits=limits), GRADES, course="c1")
    assert expected == ("partial", [HEAD, BOWL, ILKA, SECOND, "grades_more|3"])
    assert await read(coach(own, limits=limits, every_assignment_read=True), GRADES, course="c1") == expected
    teachers = [f"courses/c{n}/teachers" for n in (1, 2, 3)]
    assert [path for path, _ in asked(own)] == ["courses", *teachers, *[path for path, _ in asked(chief)][1:]]
