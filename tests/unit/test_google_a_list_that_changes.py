"""A list of Google may change while it is read: somebody hands in work, or an assignment is deleted."""

from __future__ import annotations

import pytest

from tests.unit.google_support import Answer, FakeGoogle, access, coach, read, school

GRADES = "classroom_grades"
W1 = "courses/c1/courseWork/w1/studentSubmissions"


def moved(google: FakeGoogle) -> FakeGoogle:
    """The second page of the first assignment begins with the last submission of the first page."""
    rows = [{"id": f"r{n}", "userId": f"s{n}", "assignedGrade": n, "state": "RETURNED"} for n in (1, 2, 3)]
    google.answers[W1] = lambda params: ({"studentSubmissions": rows[1:]} if params.get("pageToken") else
                                         {"studentSubmissions": rows[:2], "nextPageToken": "more"})
    return google


@pytest.mark.parametrize("option", [False, True])
async def test_a_submission_that_comes_again_is_counted_once(option):
    outcome, lines = await read(access(moved(school()), every_assignment_read=option), GRADES, course="c1")
    assert (outcome, lines[0]) == ("ok", "grades_head|Glazing/Mornings|2|4")
    assert [line.split("|")[1:3] for line in lines if line.startswith("grade_row|")] == [
        ["Ilka Mell", "1"], ["Zelmo Pask", "2"], ["Ilka Quorn", "3"], ["Ilka Mell", "7"]]


@pytest.mark.parametrize("option", [False, True])
async def test_two_submissions_without_an_id_are_two(option):
    google = school()
    google.lists[W1] = ("studentSubmissions", [{"userId": "s1"}, {"userId": "s1"}, {"userId": "s2", "id": "r2"}])
    lines = (await read(access(google, every_assignment_read=option), GRADES, course="c1"))[1]
    assert lines[0] == "grades_head|Glazing/Mornings|2|4"


@pytest.mark.parametrize("option", [False, True])
@pytest.mark.parametrize("status, text, code", [(404, "", "google_unavailable"), (403, "", "google_forbidden"),
                                                (401, "", "needs_reconsent"), (429, "", "google_unavailable")])
async def test_an_assignment_that_went_away_is_no_course_that_is_not_there(option, status, text, code):
    google = school()
    google.answers[W1] = Answer(status, text=text)
    assert (await read(access(google, every_assignment_read=option), GRADES, course="c1"))[0] == code


async def test_a_course_that_is_not_there_is_still_that():
    google = school()
    google.answers["courses/c1/courseWork"] = Answer(404, text="")
    assert (await read(access(google), GRADES, course="c1"))[0] == "course_not_found"
    assert (await read(coach(school()), GRADES, course="c3"))[0] == "course_not_found"
