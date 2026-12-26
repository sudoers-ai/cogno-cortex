"""The calendars: whose they are, the days of the company's zone, and what an event may show."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from cogno_cortex.google.calendar import agenda_window, google_time
from tests.unit.google_support import Answer, access, by_words, call, coach, read, school

LIST, EVENTS = "calendar_calendars", "calendar_events"
EVERY = "<The studio> <Oda> <Ulf's hours>"


# ── time ─────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("text, at", [
    ("2031-03-04T10:00:00Z", (10, 0, 0, 0, 0)), ("2031-03-04t10:00:00z", (10, 0, 0, 0, 0)),
    ("2031-03-04T10:00:00-03:30", (10, 0, 0, 0, -210)), (" 2031-03-04T10:00:59.5Z ", (10, 0, 59, 500000, 0)),
    ("2031-03-04T10:00:00.123456789Z", (10, 0, 0, 123456, 0)), ("2031-03-04T10:00:00.12+02:00", (10, 0, 0, 120000, 120))])
def test_an_instant_as_google_writes_it(text, at):
    hour, minute, second, micro, offset = at
    assert google_time(text) == datetime(2031, 3, 4, hour, minute, second, micro, timezone(timedelta(minutes=offset)))
    assert google_time(text).utcoffset() == timedelta(minutes=offset)


@pytest.mark.parametrize("text", [None, "", 7, "2031-03-04", "2031-03-04T10:00:00", "2031-13-04T10:00:00Z", "2031-03-04T25:00:00Z",
                                  "2031-03-04T10:00:00.Z", "2031-03-04T10:00Z", "2031-03-04 10:00:00Z", "2031-03-04T10:00:00Z x",
                                  "2031-03-04T10:00:00." + "1" * 13 + "Z", "２０31-03-04T10:00:00Z", "2031-03-04T10:00:00+99:00"],
                         ids=repr)
def test_anything_else_is_no_instant(text):
    assert google_time(text) is None


TODAY = date(2031, 3, 4)


@pytest.mark.parametrize("start, end, window", [
    ("", "", ("2031-03-04", "2031-03-10")), ("  ", " ", ("2031-03-04", "2031-03-10")),
    (" 2031-04-01 ", "", ("2031-04-01", "2031-04-07")), ("2031-04-01", " 2031-04-01", ("2031-04-01", "2031-04-01")),
    ("", "2031-03-04", ("2031-03-04", "2031-03-04")), ("", "2031-03-03", None), ("2031-04-02", "2031-04-01", None),
    ("2031-04-01", "2031-05-01", ("2031-04-01", "2031-05-01")), ("2031-04-01", "2031-05-02", None),
    ("tomorrow", "", None), ("", "tomorrow", None), ("2031-02-30", "", None), ("9999-12-31", "", None),
    ("9999-12-31", "9999-12-31", None), ("9999-12-30", "9999-12-30", ("9999-12-30", "9999-12-30"))], ids=repr)
def test_the_days_to_read(start, end, window):
    got = agenda_window(start, end, TODAY, default_days=7, max_days=31)
    assert (got and tuple(day.isoformat() for day in got)) == window


async def test_the_days_begin_and_end_in_the_companys_zone():
    google = school()
    await read(access(google), EVENTS, date_to="2031-03-04")
    [asked] = [sent for sent in google.asked if sent.path.endswith("/events")]
    assert asked.params == {"maxResults": 50, "timeMin": "2031-03-04T00:00:00-03:30", "timeMax": "2031-03-05T00:00:00-03:30",
                            "singleEvents": "true", "orderBy": "startTime"}


async def test_a_day_that_is_not_24_hours_long():
    google = school()
    await read(access(google, zone=ZoneInfo("Europe/Lisbon")), EVENTS, date_from="2031-03-30", date_to="2031-03-30")
    params = google.asked[-1].params
    assert (params["timeMin"], params["timeMax"]) == ("2031-03-30T00:00:00+00:00", "2031-03-31T00:00:00+01:00")


@pytest.mark.parametrize("clock", [lambda: datetime(2031, 3, 5, 1, 0), lambda: None, lambda: 1 / 0],
                         ids=["naive", "nothing", "broken"])
async def test_without_an_instant_there_is_no_today_and_nothing_is_read(clock, caplog):
    google = school()
    assert await read(access(google, clock=clock), EVENTS) == ("google_unavailable", ["unavailable"])
    assert google.asked == [] and "event=google_workspace_failed action=calendar_events error=" in caplog.text
    assert (await read(access(google, clock=clock), LIST))[0] == "ok"


# ── whose calendar ───────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("wanted", ["", "  ", "oda@example.org", "Oda", "Oda's hours", " Oda  "])
async def test_a_person_reads_the_one_calendar_linked_to_them(wanted):
    google = school()
    assert await read(coach(google), EVENTS, calendar=wanted) == ("ok", [
        "events_head|1|Oda|2031-03-04|2031-03-10", "event_row_place|when_hours|2031-03-04 10:00|11:30|Class|Room 2"])
    assert await read(coach(google), LIST, calendar=wanted) == ("ok", ["own_calendar|Oda|oda@example.org"])
    assert set(google.paths) == {"users/me/calendarList/oda%40example.org", "calendars/oda%40example.org/events"}


@pytest.mark.parametrize("action", [LIST, EVENTS])
@pytest.mark.parametrize("wanted", ["ulf@example.org", "Ulf's hours", "primary", "The studio", "oda", "Od", "ODA@example.org"])
async def test_naming_another_calendar_is_refused_and_never_answered_with_their_own(action, wanted):
    google = school()
    turn = coach(google, search_name=by_words, said="Oda")
    assert await read(turn, action, calendar=wanted) == ("calendar_not_yours", ["calendar_not_yours"])
    assert google.paths == ["users/me/calendarList/oda%40example.org"]


async def test_a_name_that_folds_to_nothing_is_not_the_name_of_a_calendar_without_a_title():
    google = school()
    google.answers["users/me/calendarList/oda%40example.org"].pop("summaryOverride")
    turn = coach(google, fold=lambda name: "".join(c for c in name if c.isalnum()))
    assert (await read(turn, EVENTS, calendar="?!"))[0] == "calendar_not_yours"


@pytest.mark.parametrize("key", ["", "  ", None])
@pytest.mark.parametrize("action", [LIST, EVENTS])
async def test_a_person_without_a_calendar_is_refused_before_a_request(key, action):
    google = school()
    assert await read(coach(google, calendar_key=key), action, calendar="oda@example.org") == (
        "calendar_not_linked", ["calendar_not_linked"])
    assert google.asked == []


@pytest.mark.parametrize("answer", [{"id": "ulf@example.org", "summary": "Ulf"}, {"summary": "Oda"}, {"id": ""}, Answer(404)],
                         ids=["another", "no id", "blank id", "missing"])
@pytest.mark.parametrize("action", [LIST, EVENTS])
async def test_google_has_to_answer_with_that_same_calendar(answer, action):
    google = school()
    google.answers["users/me/calendarList/oda%40example.org"] = answer
    assert await read(coach(google), action) == ("calendar_not_found", ["calendar_missing"])
    assert len(google.asked) == 1


async def test_an_alias_is_no_ones_calendar():
    google = school()
    assert (await read(coach(google, calendar_key="primary"), EVENTS))[0] == "calendar_not_found"
    google.answers["users/me/calendarList/ODA%40Example.org"] = {"id": "oda@example.org", "summary": "Oda's hours"}
    assert (await read(coach(google, calendar_key="ODA@Example.org"), EVENTS))[0] == "ok"


async def test_an_id_cannot_leave_its_place_in_the_address():
    google = school()
    google.answers["users/me/calendarList/..%2F..%2Fusers%3Fx%23"] = {"id": "../../users?x#", "summary": "Odd"}
    google.lists["calendars/..%2F..%2Fusers%3Fx%23/events"] = ("items", [])
    assert (await read(coach(google, calendar_key="../../users?x#"), EVENTS))[0] == "ok"


# ── any calendar of the account ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("wanted, rule, outcome, line", [
    ("", None, "ok", "events_none|The studio|2031-03-04|2031-03-10"),
    (" Primary ", None, "ok", "events_none|The studio|2031-03-04|2031-03-10"),
    ("main@example.org", None, "ok", "events_none|The studio|2031-03-04|2031-03-10"),
    ("Oda", None, "ok", "events_head|1|Oda|2031-03-04|2031-03-10"),
    ("Oda's hours", None, "ok", "events_head|1|Oda|2031-03-04|2031-03-10"),
    ("oda", None, "calendar_not_found", f"calendar_not_found|oda|{EVERY}"),
    ("oda", by_words, "ok", "events_head|1|Oda|2031-03-04|2031-03-10"),
    ("hours", by_words, "calendar_ambiguous", "calendar_ambiguous|hours|<Oda> <Ulf's hours>"),
    ("Ut", by_words, "calendar_not_found", f"calendar_not_found_close|Ut|{EVERY}|<Ulf's hours>"),
    ("x", by_words, "calendar_not_found", f"calendar_not_found|x|{EVERY}")])
async def test_which_calendar_was_meant(wanted, rule, outcome, line):
    said = await read(access(school(), search_name=rule), EVENTS, calendar=wanted)
    assert (said[0], said[1][0]) == (outcome, line)


async def test_two_calendars_with_one_name_are_asked_about():
    google = school()
    google.lists["users/me/calendarList"][1][2]["summary"] = "Oda"
    said = await call(access(google), EVENTS, calendar="Oda")
    assert (said.metadata["outcome"], said.payload, said.status) == ("calendar_ambiguous", "calendar_ambiguous|Oda|<Oda> <Oda>", "error")


async def test_the_calendars_of_the_account():
    assert await read(access(school()), LIST, calendar="ignored") == ("ok", [
        "calendars_head|3", "calendar_row_main|The studio|main@example.org", "calendar_row|Oda|oda@example.org",
        "calendar_row|Ulf's hours|ulf@example.org"])
    assert await read(access(school(), limits={"max_rows": 2}), LIST) == ("partial", [
        "calendars_head|3", "calendar_row_main|The studio|main@example.org", "calendar_row|Oda|oda@example.org", "calendars_more|1"])
    google = school()
    google.lists["users/me/calendarList"] = ("items", [])
    assert await read(access(google), LIST) == ("ok", ["calendars_none"])
    assert (await read(access(google), EVENTS, calendar="x"))[1] == ["calendar_not_found|x|none"]


async def test_a_calendar_without_an_id_or_a_title():
    google = school()
    google.lists["users/me/calendarList"] = ("items", [{"summary": "Oda", "primary": True}, {"id": "bare@example.org", "primary": 1}])
    assert await read(access(google), LIST) == ("partial", ["calendars_head|1", "calendar_row|bare@example.org|bare@example.org"])
    assert (await read(access(google), EVENTS, calendar="Oda"))[0] == "calendar_not_found"
    google.answers["users/me/calendarList/primary"] = {"summary": "The studio"}
    google.lists["calendars/primary/events"] = ("items", [])
    assert (await read(access(google), EVENTS))[0] == "ok"


# ── events ───────────────────────────────────────────────────────────────────────────────────────

HOURS = {"start": {"dateTime": "2031-03-04T13:30:00Z"}, "end": {"dateTime": "2031-03-04T14:00:00Z"}}


async def shown(event: dict, **limits) -> "tuple[str, str]":
    google = school()
    google.lists["calendars/main%40example.org/events"] = ("items", [event])
    outcome, lines = await read(access(google, limits=limits), EVENTS)
    return outcome, lines[1]


@pytest.mark.parametrize("visibility, private", [
    (None, False), ("default", False), ("public", False), ("PUBLIC", False), ("private", True), ("confidential", True),
    ("Private", True), ("", True), ("team", True), (7, True), (True, True), ({}, True)], ids=repr)
async def test_only_a_plainly_public_event_shows_what_it_is(visibility, private):
    event = {**HOURS, "summary": "Doctor", "location": "Clinic", "description": "Notes", "visibility": visibility,
             "attendees": [{"email": "vesna@example.net"}]}
    hours = "when_hours|2031-03-04 10:00|10:30"
    assert (await shown(event))[1] == (f"event_private|{hours}" if private else f"event_row_place|{hours}|Doctor|Clinic")


@pytest.mark.parametrize("start, end, when", [
    ({"dateTime": "2031-03-04T13:30:00Z"}, {"dateTime": "2031-03-05T03:29:00Z"}, "when_hours|2031-03-04 10:00|23:59"),
    ({"dateTime": "2031-03-04T13:30:00Z"}, {"dateTime": "2031-03-05T03:30:00Z"}, "when_span|2031-03-04 10:00|2031-03-05 00:00"),
    ({"dateTime": "2031-03-04T13:30:00"}, {"dateTime": "2031-03-04T14:00:00Z"}, "when_unknown"),
    ({"dateTime": "2031-03-04T13:30:00Z"}, {"dateTime": "2031-03-04T14:00:00"}, "when_unknown"),
    ({"dateTime": "2031-03-04T13:30:00Z"}, {}, "when_unknown"), ({}, {}, "when_unknown"), (None, "soon", "when_unknown"),
    ({"dateTime": "0001-01-01T00:00:00Z"}, {"dateTime": "2031-03-04T14:00:00Z"}, "when_unknown"),
    ({"dateTime": "2031-03-04T14:00:00Z"}, {"dateTime": "0001-01-01T00:00:00Z"}, "when_unknown"),
    ({"date": "2031-03-04"}, {"date": "2031-03-05"}, "when_day|2031-03-04"),
    ({"date": "2031-03-04"}, {"date": "2031-03-06"}, "when_days|2031-03-04|2031-03-05"),
    ({"date": "2031-03-04"}, {"date": "2031-03-04"}, "when_day|2031-03-04"),
    ({"date": "2031-03-04"}, {}, "when_day|2031-03-04"), ({"date": "2031-03-04"}, {"date": "0001-01-01"}, "when_day|2031-03-04"),
    ({"date": "soon"}, {"date": "2031-03-06"}, "when_unknown")], ids=str)
async def test_when_an_event_is(start, end, when):
    assert await shown({"start": start, "end": end, "summary": "Kiln"}) == ("ok", f"event_row|{when}|Kiln")


async def test_an_event_without_a_title_and_a_place_that_is_long():
    when = "when_hours|2031-03-04 10:00|10:30"
    assert await shown(HOURS) == ("ok", f"event_row|{when}|event_untitled")
    assert await shown({**HOURS, "summary": " A\n kiln ", "location": "r" * 30}) == ("ok", f"event_row_place|{when}|A kiln|{'r' * 30}")
    assert await shown({**HOURS, "summary": "x", "location": "r" * 31}) == ("partial", f"event_row_place|{when}|x|{'r' * 30}~")
    assert await shown({**HOURS, "summary": "y" * 6}, max_name_chars=5) == ("partial", f"event_row|{when}|yyyyy~")


async def test_what_was_cancelled_is_not_there_and_what_does_not_fit_is_counted():
    google = school()
    rows = [{**HOURS, "summary": f"n{n}", "status": "cancelled" if n == 1 else "tentative"} for n in range(5)]
    google.lists["calendars/main%40example.org/events"] = ("items", rows)
    outcome, lines = await read(access(google, limits={"max_rows": 2}), EVENTS)
    assert (outcome, lines[0], [line[-2:] for line in lines[1:3]], lines[3:]) == (
        "partial", "events_head|4|The studio|2031-03-04|2031-03-10", ["n0", "n2"], ["events_more|2"])
    google.lists["calendars/main%40example.org/events"] = ("items", rows[1:2])
    assert (await read(access(google), EVENTS))[1][0].startswith("events_none|")
