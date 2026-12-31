"""The company's courses, over the Classroom API, read-only: students, grades and announcements.

* A person who reads only their own gets the courses that have, as a teacher, the one an administrator linked
  to them (:mod:`~cogno_cortex.google.people`). A name that fits two teachers of the account is no one's, and
  so is a name looked for in a list that was cut: the second one may be in the rest.
* A course is asked for by its id or by name. Two that fit are asked about, never picked.
* So are two students. Everybody who reads a course may read all its grades; which of two people was meant is
  still not ours to say.
* The API has no comments: neither those under a post nor the private ones on a student's work. The host's
  texts should say so, because a model asked for them will want to find some.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Optional
from urllib.parse import quote

from cogno_cortex.google.access import OK, Answer, Page, WorkspaceAccess, plain, table, with_ids
from cogno_cortex.google.api import (CLASSROOM_API, GOOGLE_UNAVAILABLE, GoogleClient, GoogleError,
                                     HttpFactory, error_code)
from cogno_cortex.google.calendar import google_time
from cogno_cortex.google.names import Found, SearchName, find_name
from cogno_cortex.google.people import (TeacherKeyRefused, email_domain, how_teacher_matches, is_email_key,
                                        teacher_key_entries, whole_name)

__all__ = ["ASSIGNMENT_NOT_FOUND", "COURSE_AMBIGUOUS", "COURSE_NOT_FOUND", "STUDENT_AMBIGUOUS",
           "STUDENT_NOT_FOUND", "TEACHER_AMBIGUOUS", "TEACHER_NOT_LINKED", "Course", "connected_domain",
           "find_course", "list_courses", "read_announcements", "read_grades", "read_students",
           "teacher_entries", "visible_courses"]

TEACHER_NOT_LINKED = "teacher_not_linked"      # nobody wrote down which teacher this person is
TEACHER_AMBIGUOUS = "teacher_ambiguous"        # what was written fits two, or may
COURSE_NOT_FOUND = "course_not_found"
COURSE_AMBIGUOUS = "course_ambiguous"
STUDENT_NOT_FOUND = "student_not_found"
STUDENT_AMBIGUOUS = "student_ambiguous"
ASSIGNMENT_NOT_FOUND = "assignment_not_found"

#: A grade past this is no grade, and would be printed digit by digit.
_MAX_GRADE = 1e9


# ── the courses this person reads ────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Course:
    """One course as it is shown: ``name`` is the subject alone, ``label`` has the section too."""

    id: str
    name: str = field(repr=False)
    label: str = field(repr=False)
    changed: Optional[datetime] = None

    @classmethod
    def of(cls, page: Page, id_: str, row: "Mapping[str, Any]") -> "Course":
        name, section = page.show(row.get("name")), page.show(row.get("section"))
        label = page.say("course_with_section", name=name, section=section) if section else name
        stamps = [at for at in map(google_time, (row.get("creationTime"), row.get("updateTime"))) if at]
        return cls(id_, name, label, max(stamps, default=None))


def teacher_entries(access: WorkspaceAccess) -> "tuple[str, ...]":
    """What the administrator wrote for this person, or :data:`TEACHER_NOT_LINKED`: nothing, or a list that no
    door would store today."""
    entries: "tuple[str, ...]" = ()
    try:
        entries = teacher_key_entries(access.teacher_key)
    except TeacherKeyRefused:
        entries = ()
    if not entries:
        raise GoogleError(TEACHER_NOT_LINKED)
    return entries


def _teacher(row: "Mapping[str, Any]") -> "tuple[str, str, str]":
    profile = table(row.get("profile"))
    return (plain(row.get("userId")), plain(table(profile.get("name")).get("fullName")),
            plain(profile.get("emailAddress")))


async def visible_courses(google: GoogleClient, access: WorkspaceAccess, page: Page, *,
                          own_only: bool) -> "list[Course]":
    """The active courses this person reads, in Google's order.

    Several addresses are one person with several accounts, and read the courses of all. A name or a user id
    is one person: when it fits two, neither is opened (:data:`TEACHER_AMBIGUOUS`)."""
    entries = teacher_entries(access) if own_only else ()
    rows = with_ids(page, await google.read_all("courses", "courses", {"courseStates": "ACTIVE"}))
    if not own_only:
        return [Course.of(page, id_, row) for id_, row in rows.items()]
    mine: "list[Course]" = []
    people: "set[str]" = set()
    by_name = False
    for id_, row in rows.items():
        here = False
        for teacher in await google.read_all(f"courses/{quote(id_, safe='')}/teachers", "teachers"):
            user_id, name, email = _teacher(teacher)
            how = {how_teacher_matches(entry, user_id, name, email, fold=access.fold) for entry in entries}
            if how != {""}:
                here = True
                by_name = by_name or "name" in how
                people.add(user_id or f"nobody can tell who, in {id_}")
        if here:
            mine.append(Course.of(page, id_, row))
    if not is_email_key(entries[0]) and (len(people) > 1 or (by_name and google.truncated)):
        raise GoogleError(TEACHER_AMBIGUOUS)
    return mine


@dataclass(frozen=True)
class CoursePick:
    """Which course was asked for: ``one``; or ``several`` that fit alike, ``by_said`` when it was the
    person's own words that fit; or those that are only ``near``."""

    one: Optional[Course] = None
    several: "tuple[Course, ...]" = ()
    near: "tuple[Course, ...]" = ()
    by_said: bool = False


def find_course(courses: "list[Course]", wanted: str, *, said: str = "",
                search_name: Optional[SearchName] = None) -> CoursePick:
    """The course ``wanted`` is, by its id or by name (:func:`~cogno_cortex.google.names.find_name`). When
    that names none, the rule is asked again with ``said``, what the person wrote: a model may have translated
    it."""
    known = {course.id: course for course in courses}
    wanted = wanted.strip()
    if wanted in known:
        return CoursePick(one=known[wanted])
    names = [(course.id, name) for course in courses
             for name in dict.fromkeys((course.label, course.name)) if name]
    found, by_said = find_name(wanted, names, search_name), False
    if said and wanted and not found.one and not found.several and search_name is not None:
        again = find_name(wanted, names, search_name, said=said)
        found, by_said = Found(again.one, again.several, again.near or found.near), bool(again.several)
    return CoursePick(known.get(found.one), tuple(known[i] for i in found.several),
                      tuple(known[i] for i in found.near), by_said)


def course_refusal(page: Page, courses: "list[Course]", wanted: str, pick: CoursePick) -> Answer:
    """What to say when :func:`find_course` picked none."""
    if pick.several:
        fits = page.names(course.label for course in pick.several)
        return Answer(COURSE_AMBIGUOUS, 0, page.say("course_ambiguous_said", courses=fits) if pick.by_said
                      else page.say("course_ambiguous", wanted=page.show(wanted), courses=fits), read=False)
    every = page.names(course.label for course in courses)
    if not wanted.strip():
        text = page.say("course_unnamed", courses=every)
    elif pick.near:
        text = page.say("course_not_found_close", wanted=page.show(wanted), courses=every,
                        close=page.close(course.label for course in pick.near))
    else:
        text = page.say("course_not_found", wanted=page.show(wanted), courses=every)
    return Answer(COURSE_NOT_FOUND, 0, text, read=False)


# ── the four readings ────────────────────────────────────────────────────────────────────────────

def list_courses(page: Page, courses: "list[Course]") -> Answer:
    """Every course, the one created or changed last first. One whose stamps cannot be read stays at the
    end."""
    if not courses:
        return Answer(OK, 0, page.say("courses_none"))
    floor = datetime.min.replace(tzinfo=timezone.utc)
    ordered = sorted(courses, key=lambda c: (c.changed is not None, c.changed or floor), reverse=True)
    rows = [page.say("course_row", name=course.label, id=page.show(course.id)) for course in ordered]
    return Answer(OK, len(courses), page.lines(page.say("courses_head", count=len(courses)), rows, len(rows),
                                               "courses_more"))


async def _roster(google: GoogleClient, page: Page, course: Course) -> "dict[str, str]":
    """The students of a course: user id → full name, ``""`` when Google gives none."""
    rows = with_ids(page, await google.read_all(f"courses/{quote(course.id, safe='')}/students", "students"),
                    "userId")
    return {id_: page.show(_teacher(row)[1]) for id_, row in rows.items()}


async def read_students(google: GoogleClient, access: WorkspaceAccess, page: Page, course: Course) -> Answer:
    roster = await _roster(google, page, course)
    unnamed = page.say("student_unnamed")
    order: "Callable[[str], Any]" = access.name_order or (lambda name: whole_name(name, access.fold))
    names = sorted((name or unnamed for name in roster.values()), key=order)
    head, rows = page.say("students_head", count=len(names), course=course.label), [
        page.say("student_row", name=name) for name in names]
    return Answer(OK, len(names), page.lines(head, rows, len(names), "students_more"))


def _grade(page: Page, value: Any) -> str:
    """A number as a grade is written, without decimals that say nothing. Anything else is no grade, and
    neither is one that is not a number or has no end."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not abs(value) < _MAX_GRADE:
        return page.say("no_value")
    return str(int(value)) if value == int(value) else f"{value:g}"


def _assignments(page: Page, access: WorkspaceAccess, rows: "Mapping[str, Any]",
                 wanted: str) -> "tuple[list[str], Found]":
    """The assignments asked for, as ids: all of them, the one with that id, or every one the name fits. They
    are all of the one course this person reads, so several that fit are several to show."""
    if not wanted:
        return list(rows), Found()
    if wanted in rows:
        return [wanted], Found()
    titles = [(id_, title) for id_, row in rows.items() if (title := page.show(row.get("title")))]
    found = find_name(wanted, titles, access.names.assignment)
    return ([found.one] if found.one else list(found.several)), found


async def read_grades(google: GoogleClient, access: WorkspaceAccess, page: Page, course: Course, *,
                      assignment: str, student: str) -> Answer:
    """The grades of a course by assignment and by student, or of one of either.

    An assignment is a row as each grade is. Google is asked for the grades of one more only while there is room
    for a row, so the count of what was left out has each assignment that was not asked for as one.

    With ``every_assignment_read`` it is asked for those of each. An assignment is then the title of its
    grades and no row: all are named, and every submission is counted."""
    path, assignment, student = f"courses/{quote(course.id, safe='')}", assignment.strip(), student.strip()
    work = with_ids(page, await google.read_all(f"{path}/courseWork", "courseWork"))
    chosen, assignments = _assignments(page, access, work, assignment)
    roster = await _roster(google, page, course)
    only: "Optional[set[str]]" = None
    if student:
        named = [(id_, name) for id_, name in roster.items() if name]
        found = find_name(student, named, access.names.student)
        if not found.one and not (found.several and access.every_matching_student is True):
            return _no_student(page, course, student, roster, found)
        only = {found.one} if found.one else set(found.several)
    if not chosen:
        return _no_assignment(page, course, assignment, work, assignments)
    every = access.every_assignment_read is True
    listing = page.listing(titles=[_title_row(page, work[id_]) for id_ in chosen] if every else ())
    count = 0
    for id_ in chosen:
        if listing.full and not every:
            break
        rows = await _submissions(google, f"{path}/courseWork/{quote(id_, safe='')}/studentSubmissions")
        if every:
            listing.next_title()
        else:
            listing.add(_title_row(page, work[id_]))
        for row in rows:
            user_id = plain(row.get("userId"))
            if only is not None and user_id not in only:
                continue
            count += 1
            if not listing.full:
                listing.add(_grade_row(page, roster, user_id, row))
    head = page.say("grades_head", course=course.label, assignments=len(chosen), count=count)
    return Answer(OK, count, page.listed(head, listing, len(chosen) + count, "grades_more"))


async def _submissions(google: GoogleClient, path: str) -> "list[Mapping[str, Any]]":
    """The submissions of one assignment, each of them once: a list that changes while it is read gives a row
    again on its next page. Google says 404 for an assignment deleted after they were listed. The course is
    there, so that is no «course not found»: whoever asks again gets the answer."""
    try:
        rows = await google.read_all(path, "studentSubmissions")
    except GoogleError as failed:
        raise GoogleError(GOOGLE_UNAVAILABLE if failed.code == COURSE_NOT_FOUND else failed.code) from None
    return list({plain(row.get("id")) or place: row for place, row in enumerate(rows)}.values())


def _title_row(page: Page, row: "Mapping[str, Any]") -> str:
    return page.say("assignment_row", title=page.show(row.get("title")),
                    max=_grade(page, row.get("maxPoints")))


def _grade_row(page: Page, roster: "Mapping[str, str]", user_id: str, row: "Mapping[str, Any]") -> str:
    who = roster[user_id] or page.say("student_unnamed") if user_id in roster else page.say("not_on_roster")
    draft = row.get("draftGrade")
    return page.say("grade_row", student=who, grade=_grade(page, row.get("assignedGrade")),
                    draft="" if draft is None else page.say("grade_draft", grade=_grade(page, draft)),
                    state=page.show(row.get("state")).lower() or page.say("no_value"),
                    late=page.say("grade_late") if row.get("late") is True else "")


def _no_student(page: Page, course: Course, wanted: str, roster: "Mapping[str, str]", found: Found) -> Answer:
    said = {"wanted": page.show(wanted), "course": course.label}
    if found.several:
        return Answer(STUDENT_AMBIGUOUS, 0, page.say("student_ambiguous", **said, students=page.names(
            roster[id_] for id_ in found.several)))
    if found.near:
        return Answer(STUDENT_NOT_FOUND, 0, page.say("student_not_found_close", **said, count=len(roster),
                                                     close=page.close(roster[id_] for id_ in found.near)))
    return Answer(STUDENT_NOT_FOUND, 0, page.say("student_not_found", **said, count=len(roster)))


def _no_assignment(page: Page, course: Course, wanted: str, work: "Mapping[str, Any]",
                   found: Found) -> Answer:
    if not wanted:
        return Answer(OK, 0, page.say("no_assignment", course=course.label))
    said = {"wanted": page.show(wanted), "course": course.label}
    if found.near:
        close = page.close(page.show(work[id_].get("title")) for id_ in found.near)
        return Answer(ASSIGNMENT_NOT_FOUND, 0, page.say("assignment_not_found_close", **said, close=close))
    return Answer(ASSIGNMENT_NOT_FOUND, 0, page.say("assignment_not_found", **said))


async def read_announcements(google: GoogleClient, access: WorkspaceAccess, page: Page,
                             course: Course) -> Answer:
    """What the teachers of a course published in it, the last one changed first."""
    path = f"courses/{quote(course.id, safe='')}"
    items = await google.read_all(f"{path}/announcements", "announcements",
                                  {"announcementStates": "PUBLISHED", "orderBy": "updateTime desc"})
    who = {user_id: name for user_id, name, _ in map(_teacher, await google.read_all(f"{path}/teachers",
                                                                                      "teachers"))}
    zone = timezone.utc if access.announcement_days_in_utc is True else access.zone
    rows = []
    for item in items[:page.limits.max_rows]:
        author = page.show(who.get(plain(item.get("creatorUserId")))) or page.say("author_unnamed")
        rows.append(page.say("announcement_row", day=_day_in(zone, item.get("creationTime")), author=author,
                             text=page.show(item.get("text"), page.limits.max_text_chars)))
    head = page.say("announcements_head", count=len(items), course=course.label)
    return Answer(OK, len(items), page.lines(head, rows, len(items), "announcements_more",
                                             page.say("announcements_end")))


def _day_in(zone: Any, stamp: Any) -> str:
    """The day of an instant in ``zone``, or ``""`` when Google gave none that can be read."""
    at = google_time(stamp)
    try:
        return at.astimezone(zone).date().isoformat() if at is not None else ""
    except OverflowError:
        return ""


# ── the account ──────────────────────────────────────────────────────────────────────────────────

async def connected_domain(token: str, *, http: HttpFactory, timeout_s: float) -> str:
    """The domain of the e-mail of the account that is connected, read from Google now. ``""`` when it cannot
    be read, and the door that asked stores no address then."""
    if not plain(token):
        return ""
    try:
        async with GoogleClient(
                token, base=CLASSROOM_API, http=http, timeout_s=timeout_s,
                explain=lambda status, body: error_code(status, body, GOOGLE_UNAVAILABLE)) as google:
            me = await google.read_one("userProfiles/me")
    except GoogleError:
        return ""
    return email_domain(me.get("emailAddress"))
