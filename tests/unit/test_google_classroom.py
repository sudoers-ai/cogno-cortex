"""The courses: whose they are, which one was meant, and what each reading says."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from cogno_cortex.google.classroom import Course, connected_domain, find_course
from cogno_cortex.google.names import NameSearches
from cogno_cortex.google.texts import WorkspaceTexts
from tests.unit.google_support import (TEXTS, Answer, FakeGoogle, access, by_words, call, coach, person, read, school)

COURSES, STUDENTS, GRADES, NEWS = (f"classroom_{what}" for what in ("courses", "students", "grades", "announcements"))
ALL = "<Glazing/Mornings> <Glazing/Nights> <Throwing>"


# ── whose courses ────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("key, own", [
    ("Oda Brix", ["c2", "c1"]), ("t1", ["c2", "c1"]), ("Ulf Wren", ["c3"]), ("ulf@example.com", ["c3"]),
    ("ulf@example.com; ODA@example.com", ["c2", "c3", "c1"])])
async def test_a_person_reads_the_courses_of_the_teacher_they_are(key, own):
    outcome, lines = await read(coach(school(), teacher_key=key), COURSES)
    assert (outcome, [line.rsplit("|", 1)[1] for line in lines]) == ("ok", [str(len(own)), *own])


@pytest.mark.parametrize("key", ["Oda", "oda brix", "Oda Brix Mell", "t", "oda@example.net", "Nobody"])
@pytest.mark.parametrize("action", [COURSES, STUDENTS, GRADES, NEWS])
async def test_a_teacher_that_is_nobodys_reads_no_course(key, action):
    google = school()
    assert await read(coach(google, teacher_key=key), action, course="c1") == ("ok", ["no_own_courses"])
    assert set(google.paths) == {"courses", *(f"courses/c{n}/teachers" for n in (1, 2, 3))}


@pytest.mark.parametrize("action", [STUDENTS, GRADES, NEWS])
@pytest.mark.parametrize("course", ["c3", "Throwing", "throwing"])
async def test_the_course_of_somebody_else_does_not_exist(action, course):
    google = school()
    outcome, lines = await read(coach(google, search_name=by_words, said="Throwing"), action, course=course)
    assert (outcome, lines) == ("course_not_found", [f"course_not_found|{course}|<Glazing/Mornings> <Glazing/Nights>"])
    assert not [path for path in google.paths if path.startswith("courses/c3/") and not path.endswith("/teachers")]


@pytest.mark.parametrize("key", ["", "  ", None, "; ,", "oda@example.com; Brix"])
async def test_a_person_nobody_linked_is_refused_before_a_request(key):
    google = school()
    assert await read(coach(google, teacher_key=key), COURSES) == ("teacher_not_linked", ["teacher_not_linked"])
    assert google.asked == []


async def test_who_reads_everything_needs_no_key_and_no_teachers_are_asked_for():
    google = school()
    assert (await read(access(google, teacher_key=""), COURSES))[0] == "ok"
    assert google.paths == ["courses"] and google.asked[0].params == {"pageSize": 50, "courseStates": "ACTIVE"}


async def test_a_name_that_two_teachers_have_opens_neither_and_an_address_does():
    google = school()
    google.lists["courses/c3/teachers"] = ("teachers", [person("t2", "Oda Brix", "other@example.com")])
    assert await read(coach(google), COURSES) == ("teacher_ambiguous", ["teacher_ambiguous"])
    assert await read(coach(google), GRADES, course="c1") == ("teacher_ambiguous", ["teacher_ambiguous"])
    assert (await read(coach(google, teacher_key="t1"), COURSES))[1][0] == "courses_head|2"
    assert (await read(coach(google, teacher_key="oda@example.com;other@example.com"), COURSES))[1][0] == "courses_head|3"


async def test_two_teachers_without_an_id_are_two_people():
    google = school()
    for course in ("c1", "c2"):
        google.lists[f"courses/{course}/teachers"] = ("teachers", [{"profile": person("", "Oda Brix")["profile"]}])
    assert (await read(coach(google), COURSES))[0] == "teacher_ambiguous"
    google.lists["courses/c2/teachers"] = ("teachers", [])
    assert (await read(coach(google), COURSES))[1] == ["courses_head|1", "course_row|Glazing/Mornings|c1"]


async def test_a_name_looked_for_in_a_list_that_was_cut_may_be_two():
    short = {"max_pages": 2}
    assert (await read(coach(school(page=1), limits=short), COURSES))[0] == "teacher_ambiguous"
    outcome, lines = await read(coach(school(page=1), limits=short, teacher_key="t1"), COURSES)
    assert (outcome, lines[0], lines[-1]) == ("partial", "courses_head|2", "incomplete")
    assert (await read(coach(school(page=1), limits=short, teacher_key="Nobody"), COURSES)) == \
        ("partial", ["no_own_courses", "incomplete"])


@pytest.mark.parametrize("name, shown", [(True, ""), (7, "7"), (7.5, ""), (None, ""), ({"a": 1}, ""), (["a"], "")], ids=str)
async def test_a_name_is_a_text_or_a_whole_number(name, shown):
    google = school()
    google.lists["courses"] = ("courses", [{"id": "c1", "name": name}])
    assert (await read(access(google), COURSES))[1][1] == f"course_row|{shown}|c1"


async def test_a_course_without_an_id_is_left_out_and_the_answer_says_partial():
    google = school()
    google.lists["courses"][1].append({"name": "Nameless"})
    for turn, count in ((access(google), 3), (coach(google), 2)):
        outcome, lines = await read(turn, COURSES)
        assert (outcome, lines[0], len(lines)) == ("partial", f"courses_head|{count}", count + 1)


# ── the list ─────────────────────────────────────────────────────────────────────────────────────

async def test_the_last_changed_course_comes_first_and_an_unreadable_stamp_last():
    google = FakeGoogle()
    google.lists["courses"] = ("courses", [
        {"id": "a", "name": "A"}, {"id": "b", "name": "B", "creationTime": "2030-01-01T00:00:00Z"},
        {"id": "c", "name": "C", "creationTime": "yesterday"},
        {"id": "d", "name": "D", "creationTime": "2029-01-01T00:00:00Z", "updateTime": "2030-01-01T00:00:00.5Z"},
        {"id": "e", "name": "E", "creationTime": "2030-01-01T01:00:00+02:00"}, {"id": 7, "name": "G", "section": " "}])
    outcome, lines = await read(access(google), COURSES)
    assert (outcome, lines) == ("ok", ["courses_head|6", *(f"course_row|{n}|{i}" for n, i in
                                                          ("Dd", "Bb", "Ee", "Aa", "Cc", "G7"))])


async def test_more_courses_than_an_answer_holds():
    outcome, lines = await read(access(school(), limits={"max_rows": 2}), COURSES)
    assert (outcome, lines[0], lines[2:]) == ("partial", "courses_head|3", ["course_row|Throwing|c3", "courses_more|1"])
    assert (await read(access(school(), limits={"max_rows": 3}), COURSES))[0] == "ok"


async def test_an_account_without_courses():
    google = FakeGoogle()
    google.lists["courses"] = ("courses", [])
    assert await read(access(google), COURSES) == ("ok", ["courses_none"])
    assert await read(access(google), STUDENTS, course="x") == ("course_not_found", ["course_not_found|x|none"])
    assert await read(coach(google), STUDENTS, course="x") == ("ok", ["no_own_courses"])


# ── which course ─────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("wanted, rule, said, outcome, line", [
    ("c1", None, "", "ok", "students_head|3|Glazing/Mornings"),
    (" c1 ", None, "", "ok", "students_head|3|Glazing/Mornings"),
    ("Throwing", None, "", "ok", "students_head|1|Throwing"),
    ("Glazing/Mornings", None, "", "ok", "students_head|3|Glazing/Mornings"),
    ("Glazing", None, "", "course_ambiguous", "course_ambiguous|Glazing|<Glazing/Mornings> <Glazing/Nights>"),
    ("throwing", None, "Throwing", "course_not_found", f"course_not_found|throwing|{ALL}"),
    ("", None, "Throwing", "course_not_found", f"course_unnamed|{ALL}"),
    ("", by_words, "Throwing", "course_not_found", f"course_unnamed|{ALL}"),
    ("throwing", by_words, "", "ok", "students_head|1|Throwing"),
    ("glazing", by_words, "throwing", "course_ambiguous", "course_ambiguous|glazing|<Glazing/Mornings> <Glazing/Nights>"),
    ("wheel", by_words, "the Throwing course", "ok", "students_head|1|Throwing"),
    ("wheel", by_words, "about glazing", "course_ambiguous", "course_ambiguous_said|<Glazing/Mornings> <Glazing/Nights>"),
    ("Tile", by_words, "", "course_not_found", f"course_not_found_close|Tile|{ALL}|<Throwing>"),
    ("Tile", by_words, "nothing", "course_not_found", f"course_not_found_close|Tile|{ALL}|<Throwing>"),
    ("wheel", by_words, "nothing", "course_not_found", f"course_not_found|wheel|{ALL}")])
async def test_which_course_was_meant(wanted, rule, said, outcome, line):
    assert (await read(access(school(), search_name=rule, said=said), STUDENTS, course=wanted))[0] == outcome
    assert (await read(access(school(), search_name=rule, said=said), STUDENTS, course=wanted))[1][0] == line


def test_the_rule_is_asked_again_with_the_persons_words_only_when_the_name_fits_nothing():
    asked = []

    def rule(query, entries, said=""):
        asked.append((query, list(entries), said))
        return by_words(query, entries, said)
    courses = [Course("a", "Glazing", "Glazing/Nights"), Course("b", "Throwing", "Throwing"), Course("d", "", "")]
    entries = [("a", "Glazing/Nights"), ("a", "Glazing"), ("b", "Throwing")]
    assert find_course(courses, "glazing", said="throwing", search_name=rule).one is courses[0]
    assert asked == [("glazing", entries, "")]
    asked.clear()
    assert find_course(courses, "wheel", said="throwing", search_name=rule).one is courses[1]
    assert asked == [("wheel", entries, ""), ("wheel", entries, "throwing")]
    asked.clear()
    assert find_course(courses, "wheel", search_name=rule).one is None
    assert asked == [("wheel", entries, "")]


@pytest.mark.parametrize("first, second, offered", [("a", "b", "b"), ("a", "", "a"), ("", "b", "b"), ("", "", "")])
def test_what_is_near_to_the_persons_words_is_offered_before_what_is_near_to_the_name(first, second, offered):
    def rule(query, entries, said=""):
        near = second if said else first
        return SimpleNamespace(outcome="none", chosen=None, options=[SimpleNamespace(id=near, label="", score=0.4)] if near else [])
    courses = [Course("a", "Glazing", "Glazing"), Course("b", "Throwing", "Throwing")]
    pick = find_course(courses, "wheel", said="round", search_name=rule)
    assert ([course.id for course in pick.near], pick.one, pick.several, pick.by_said) == ([offered] if offered else [], None, (), False)


def test_a_repr_of_a_course_has_no_name():
    assert "Glazing" not in repr(Course("a", "Glazing", "Glazing/Nights"))


async def test_a_long_list_of_names_is_cut_and_says_how_many_more():
    line = (await read(access(school(), limits={"max_names": 2}), STUDENTS, course="x"))[1][0]
    assert line == "course_not_found|x|<Glazing/Mornings> <Glazing/Nights>+1"
    many = FakeGoogle()
    many.lists["courses"] = ("courses", [{"id": f"i{n}", "name": f"Tile {n}"} for n in range(5)])
    line = (await read(access(many, search_name=by_words, limits={"max_close": 2}), STUDENTS, course="Tall"))[1][0]
    assert line.endswith("|<Tile 0> <Tile 1>")


# ── students ─────────────────────────────────────────────────────────────────────────────────────

async def test_the_students_of_a_course_in_order():
    google = school()
    google.lists["courses/c1/students"][1].extend([person("s4", ""), {"profile": {}}, person("s5", "ada Orme")])
    outcome, lines = await read(access(google), STUDENTS, course="c1")
    names = ["Ilka Mell", "Ilka Quorn", "Zelmo Pask", "ada Orme", "student_unnamed"]
    assert (outcome, lines) == ("partial", ["students_head|5|Glazing/Mornings", *(f"student_row|{n}" for n in names)])
    assert (await read(access(google, fold=str.lower), STUDENTS, course="c1"))[1][1] == "student_row|ada Orme"
    last = access(google, name_order=lambda name: name.split()[-1])
    assert (await read(last, STUDENTS, course="c1"))[1][1] == "student_row|Ilka Mell"
    assert (await read(last, STUDENTS, course="c1"))[1][2] == "student_row|ada Orme"


async def test_more_students_than_an_answer_holds():
    outcome, lines = await read(access(school(), limits={"max_rows": 1}), STUDENTS, course="c1")
    assert (outcome, lines) == ("partial", ["students_head|3|Glazing/Mornings", "student_row|Ilka Mell", "students_more|2"])


# ── grades ───────────────────────────────────────────────────────────────────────────────────────

FIRST = ["assignment_row|First bowl|10", "grade_row|Ilka Mell|8.5||returned|",
         "grade_row|Zelmo Pask|no_value|grade_draft|4|turned_in|grade_late", "grade_row|Ilka Quorn|10||returned|"]
SECOND = ["assignment_row|Second bowl|no_value", "grade_row|Ilka Mell|7||returned|"]


@pytest.mark.parametrize("args, lines", [
    ({}, ["grades_head|Glazing/Mornings|2|4", *FIRST, *SECOND]),
    ({"assignment": "w1"}, ["grades_head|Glazing/Mornings|1|3", *FIRST]),
    ({"assignment": " Second bowl "}, ["grades_head|Glazing/Mornings|1|1", *SECOND]),
    ({"student": "Zelmo Pask"}, ["grades_head|Glazing/Mornings|2|1", FIRST[0], FIRST[2], SECOND[0]]),
    ({"student": "Ilka Mell", "assignment": "w2"}, ["grades_head|Glazing/Mornings|1|1", *SECOND])], ids=str)
async def test_grades_by_assignment_and_by_student(args, lines):
    assert await read(access(school()), GRADES, course="c1", **args) == ("ok", lines)


async def test_every_assignment_a_name_fits_is_read():
    turn = access(school(), search_name=by_words)
    assert (await read(turn, GRADES, course="c1", assignment="bowl"))[1][0] == "grades_head|Glazing/Mornings|2|4"
    outcome, lines = await read(turn, GRADES, course="c1", assignment="Finish")
    assert (outcome, lines) == ("assignment_not_found",
                                ["assignment_not_found_close|Finish|Glazing/Mornings|<First bowl>"])


async def test_an_id_wins_over_a_title_that_says_the_same():
    google = school()
    google.lists["courses/c1/courseWork"][1][1]["title"] = "w1"
    assert (await read(access(google), GRADES, course="c1", assignment="w1"))[1][0] == "grades_head|Glazing/Mornings|1|3"


async def test_a_name_two_students_have_reads_nobodys_grades():
    google = school()
    said = await call(access(google, search_name=by_words), GRADES, course="c1", student="ilka")
    assert (said.metadata["outcome"], said.status) == ("student_ambiguous", "success")
    assert said.payload == "student_ambiguous|ilka|Glazing/Mornings|<Ilka Mell> <Ilka Quorn>"
    assert not [path for path in google.paths if path.endswith("studentSubmissions")]


@pytest.mark.parametrize("armed, outcome", [(True, "ok"), (False, "student_ambiguous"), (1, "student_ambiguous"),
                                            ("yes", "student_ambiguous")], ids=repr)
async def test_only_true_reads_the_grades_of_each_student_that_fits(armed, outcome):
    said, lines = await read(access(school(), search_name=by_words, every_matching_student=armed), GRADES, course="c1",
                             student="ilka", assignment="w1")
    assert said == outcome
    assert lines == (["grades_head|Glazing/Mornings|1|2", FIRST[0], FIRST[1], FIRST[3]] if outcome == "ok" else
                     ["student_ambiguous|ilka|Glazing/Mornings|<Ilka Mell> <Ilka Quorn>"])


@pytest.mark.parametrize("armed", [True, False])
async def test_a_student_that_only_looks_like_it_is_a_name_to_ask_about(armed):
    google = school()
    turn = access(google, search_name=by_words, every_matching_student=armed)
    assert await read(turn, GRADES, course="c1", student="Ivy") == (
        "student_not_found", ["student_not_found_close|Ivy|Glazing/Mornings|3|<Ilka Mell> <Ilka Quorn>"])
    assert await read(turn, GRADES, course="c1", student="Nobody", assignment="Nothing") == (
        "student_not_found", ["student_not_found|Nobody|Glazing/Mornings|3"])
    assert not [path for path in google.paths if path.endswith("studentSubmissions")]


async def test_a_student_google_gives_no_name_is_not_found_by_what_is_said_instead():
    google = school()
    google.lists["courses/c1/students"][1][0] = person("s1", "")
    assert (await read(access(google), GRADES, course="c1", student="student_unnamed"))[0] == "student_not_found"
    assert (await read(access(google), GRADES, course="c1", assignment="w2"))[1][2] == \
        "grade_row|student_unnamed|7||returned|"


async def test_a_grade_of_nobody_on_the_roster_and_the_rows_left_out():
    google = school()
    google.lists["courses/c1/courseWork/w2/studentSubmissions"][1].append({"userId": "gone"})
    outcome, lines = await read(access(google), GRADES, course="c1", assignment="w2")
    assert (outcome, lines[-1]) == ("ok", "grade_row|not_on_roster|no_value||no_value|")
    outcome, lines = await read(access(google, limits={"max_rows": 3}), GRADES, course="c1")
    assert (outcome, lines) == ("partial", ["grades_head|Glazing/Mornings|2|3", *FIRST[:3], "grades_more|2"])
    outcome, lines = await read(access(google, limits={"max_rows": 5}), GRADES, course="c1")
    assert (outcome, lines) == ("partial", ["grades_head|Glazing/Mornings|2|5", *FIRST, SECOND[0], "grades_more|2"])
    assert (await read(access(google, limits={"max_rows": 7}), GRADES, course="c1"))[0] == "ok"


@pytest.mark.parametrize("each, asked, count, left", [(0, 6, 0, 24), (1, 3, 3, 27), (2, 2, 4, 28), (3, 2, 6, 30)],
                         ids=["no grade", "one grade", "two grades", "three grades"])
@pytest.mark.parametrize("limit", ["max_rows", "max_answer_chars"])
async def test_an_assignment_is_a_row_too_and_the_requests_stop_with_the_rows(limit, each, asked, count, left):
    """Thirty assignments, and room for six rows."""
    google = school()
    google.lists["courses/c1/courseWork"] = ("courseWork", [{"id": f"w{n}", "title": f"Bowl {n}"} for n in range(30)])
    marks = [{"userId": f"s{n + 1}", "state": "new"} for n in range(each)]
    google.lists.update({f"courses/c1/courseWork/w{n}/studentSubmissions": ("studentSubmissions", marks) for n in range(30)})
    outcome, whole = await read(access(google, limits={"max_rows": 200, "max_answer_chars": 10 ** 5}), GRADES, course="c1")
    assert (outcome, len(whole)) == ("ok", 1 + 30 * (1 + each))
    google.asked.clear()
    room = {"max_rows": 6, "max_answer_chars": sum(map(len, whole[1:7]))}[limit]
    turn = access(google, limits={"max_rows": 200, limit: room})
    assert await read(turn, GRADES, course="c1") == (
        "partial", [f"grades_head|Glazing/Mornings|30|{count}", *whole[1:7], f"grades_more|{left}"])
    assert sum(path.endswith("studentSubmissions") for path in google.paths) == asked == turn.records[0].api_requests - 3


async def test_as_many_rows_as_there_is_room_for_are_the_whole_of_it():
    google = school()
    google.lists["courses/c1/courseWork"] = ("courseWork", [{"id": f"w{n}", "title": "Bowl"} for n in range(6)])
    google.lists.update({f"courses/c1/courseWork/w{n}/studentSubmissions": ("studentSubmissions", []) for n in range(6)})
    outcome, lines = await read(access(google, limits={"max_rows": 6}), GRADES, course="c1")
    assert (outcome, len(lines), lines[0], lines[-1]) == ("ok", 7, "grades_head|Glazing/Mornings|6|0", "assignment_row|Bowl|no_value")


async def test_a_table_that_does_not_say_how_many_more_still_says_partial():
    quiet = WorkspaceTexts({**TEXTS._texts, "grades_more": "", "courses_more": ""})
    turn = access(school(), texts=quiet, limits={"max_rows": 1})
    assert await read(turn, GRADES, course="c1", assignment="w1") == (
        "partial", ["grades_head|Glazing/Mornings|1|3", FIRST[0]])
    assert await read(turn, COURSES) == ("partial", ["courses_head|3", "course_row|Glazing/Nights|c2"])


async def test_a_course_without_assignments():
    google = school()
    google.lists["courses/c1/courseWork"] = ("courseWork", [])
    assert await read(access(google), GRADES, course="c1") == ("ok", ["no_assignment|Glazing/Mornings"])
    assert await read(access(google), GRADES, course="c1", assignment="First") == (
        "assignment_not_found", ["assignment_not_found|First|Glazing/Mornings"])


@pytest.mark.parametrize("value, shown", [(0, "0"), (10, "10"), (10.0, "10"), (7.25, "7.25"), (-1.5, "-1.5"), (9.3333333, "9.33333"),
                                          (999_999_999, "999999999"), (10 ** 9, "no_value"), (-10 ** 9, "no_value"),
                                          (10 ** 5000, "no_value"), (float("nan"), "no_value"), (float("inf"), "no_value"),
                                          (True, "no_value"), ("8", "no_value"), (None, "no_value"), ({}, "no_value")],
                         ids=["zero", "whole", "whole float", "decimals", "negative", "long", "limit", "past", "past below", "huge",
                              "nan", "inf", "true", "text", "none", "object"])
async def test_how_a_grade_is_written(value, shown):
    google = school()
    path = "courses/c1/courseWork/w2/studentSubmissions"

    class Given(Answer):
        def json(self):
            return {"studentSubmissions": [{"userId": "s1", "assignedGrade": value, "state": "NEW", "late": 1}]}
    google.answers[path] = Given()
    assert (await read(access(google), GRADES, course="c1", assignment="w2"))[1][-1] == f"grade_row|Ilka Mell|{shown}||new|"


# ── announcements ────────────────────────────────────────────────────────────────────────────────

async def test_what_a_course_published():
    google = school()
    turn = access(google)
    assert await read(turn, NEWS, course="c1") == ("ok", [
        "announcements_head|2|Glazing/Mornings", "announcement_row|2031-03-04|Oda Brix|Bring an apron",
        "announcement_row|2031-03-01|author_unnamed|Kiln is hot", "announcements_end"])
    [asked] = [sent for sent in google.asked if sent.path.endswith("/announcements")]
    assert asked.params == {"pageSize": 50, "announcementStates": "PUBLISHED", "orderBy": "updateTime desc"}


@pytest.mark.parametrize("armed, day", [(True, "2031-03-05"), (False, "2031-03-04"), (1, "2031-03-04")], ids=repr)
async def test_only_true_dates_an_announcement_in_utc(armed, day):
    assert (await read(access(school(), announcement_days_in_utc=armed), NEWS, course="c1"))[1][1].split("|")[1] == day


async def test_a_long_announcement_is_cut_and_said_to_be():
    google = school()
    google.lists["courses/c1/announcements"][1][0]["text"] = "clay " * 30
    outcome, lines = await read(access(google, limits={"max_text_chars": 9}), NEWS, course="c1")
    assert (outcome, lines[1]) == ("partial", "announcement_row|2031-03-04|Oda Brix|clay clay~")
    outcome, lines = await read(access(google, limits={"max_rows": 1, "max_text_chars": 900}), NEWS, course="c1")
    assert (outcome, lines[0], lines[2:]) == ("partial", "announcements_head|2|Glazing/Mornings",
                                              ["announcements_more|1", "announcements_end"])


@pytest.mark.parametrize("stamp", [None, "", "yesterday", "2031-03-05T02:00:00", "0001-01-01T00:00:00Z"], ids=repr)
async def test_a_day_nobody_can_read_is_left_blank(stamp):
    google = school()
    google.lists["courses/c1/announcements"][1][0]["creationTime"] = stamp
    assert (await read(access(google), NEWS, course="c1"))[1][1] == "announcement_row||Oda Brix|Bring an apron"


async def test_one_rule_for_each_kind_of_name():
    turn = access(school(), search_name=NameSearches(student=by_words))
    assert (await read(turn, GRADES, course="glazing", student="zelmo"))[0] == "course_not_found"
    assert (await read(turn, GRADES, course="c1", student="zelmo"))[0] == "ok"
    assert (await read(turn, GRADES, course="c1", assignment="first"))[0] == "assignment_not_found"


# ── the account ──────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("answer, domain", [
    ({"emailAddress": "Studio@Example.com"}, "example.com"), ({}, ""), ({"emailAddress": "studio"}, ""), (Answer(403), ""),
    (Answer(404), ""), (OSError("x"), "")], ids=["read", "absent", "no address", "refused", "missing", "down"])
async def test_the_domain_of_the_connected_account(answer, domain):
    google = school()
    google.answers["userProfiles/me"] = answer
    assert await connected_domain("tok", http=google, timeout_s=3) == domain
    assert (google.paths, google.timeouts) == (["userProfiles/me"], [3])


@pytest.mark.parametrize("token", ["", "  ", None], ids=repr)
async def test_without_a_token_nobody_is_asked(token):
    google = school()
    assert await connected_domain(token, http=google, timeout_s=3) == "" and google.asked == []
