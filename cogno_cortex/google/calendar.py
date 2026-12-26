"""The company's calendars and the agenda of one of them, over the Calendar API, read-only.

* A person who reads only their own gets the ONE calendar an administrator linked to them. Naming another is
  refused, and never answered with their own instead. Google has to answer with that same calendar: a key that
  is an alias (``primary`` is whatever account is connected today) opens nothing, and the door refuses it.
* An event that is not plainly public is shown as busy, with its hours and nothing else. No event shows its
  description or who was invited.
* The days are those of the company's zone, which is a parameter. An hour that Google wrote without a zone is
  said to be unknown, because the machine would read it in its own.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import date, datetime, timedelta, tzinfo
from typing import Any, Optional
from urllib.parse import quote

from cogno_cortex.google.access import OK, Answer, Page, WorkspaceAccess, plain, table, with_ids
from cogno_cortex.google.api import GoogleClient, GoogleError
from cogno_cortex.google.names import find_name
from cogno_cortex.google.people import MAIN_CALENDAR, whole_name

__all__ = ["CALENDAR_AMBIGUOUS", "CALENDAR_NOT_FOUND", "CALENDAR_NOT_LINKED", "CALENDAR_NOT_YOURS",
           "agenda_window", "google_time", "list_calendars", "read_agenda"]

CALENDAR_NOT_LINKED = "calendar_not_linked"    # nobody wrote down which calendar this person reads
CALENDAR_NOT_YOURS = "calendar_not_yours"      # they named another one
CALENDAR_NOT_FOUND = "calendar_not_found"
CALENDAR_AMBIGUOUS = "calendar_ambiguous"

#: The visibilities whose event may be shown. Google leaves the field out for the calendar's own default.
_SHOWN = frozenset({"default", "public"})
_STAMP = re.compile(r"(\d{4}-\d\d-\d\d)[Tt](\d\d:\d\d:\d\d)(?:\.(\d{1,12}))?([Zz]|[+-]\d\d:\d\d)", re.ASCII)


# ── time ─────────────────────────────────────────────────────────────────────────────────────────

def google_time(value: Any) -> Optional[datetime]:
    """An instant as Google writes one (RFC 3339, any number of decimals up to twelve), with its zone.
    ``None`` when it is absent, malformed or has no zone."""
    stamp = _STAMP.fullmatch(plain(value))
    if stamp is None:
        return None
    day, hour, decimals, zone = stamp.groups()
    try:
        return datetime.fromisoformat(f"{day}T{hour}.{(decimals or '')[:6]:0<6}"
                                      f"{'+00:00' if zone in 'Zz' else zone}")
    except ValueError:
        return None


def _day(value: Any) -> Optional[date]:
    try:
        return date.fromisoformat(plain(value))
    except ValueError:
        return None


def agenda_window(date_from: str, date_to: str, today: date, *, default_days: int,
                  max_days: int) -> "Optional[tuple[date, date]]":
    """The days to read, both included, or ``None`` when they are no window: something that is not a date, an
    end before the start, or more than ``max_days``. No start is ``today``; no end is ``default_days`` in
    all."""
    try:
        start = date.fromisoformat(date_from.strip()) if date_from.strip() else today
        end = (date.fromisoformat(date_to.strip()) if date_to.strip()
               else start + timedelta(days=default_days - 1))
        end + timedelta(days=1)                 # the instant the reading ends has to exist
    except (ValueError, OverflowError):
        return None
    return (start, end) if 0 <= (end - start).days < max_days else None


# ── which calendar ───────────────────────────────────────────────────────────────────────────────

def _titles(row: "Mapping[str, Any]") -> "tuple[str, str]":
    """The title the account's owner gave the calendar, and the one it has by itself."""
    return plain(row.get("summaryOverride")), plain(row.get("summary"))


def _label(page: Page, row: "Mapping[str, Any]") -> str:
    return page.show(next((t for t in _titles(row) if t), "") or row.get("id"))


async def _own(google: GoogleClient, access: WorkspaceAccess, page: Page,
               wanted: str) -> "tuple[Mapping[str, Any], Optional[Answer]]":
    key = plain(access.calendar_key)
    row = await google.read_one(f"users/me/calendarList/{quote(key, safe='')}")
    if plain(row.get("id")).lower() != key.lower():
        raise GoogleError(CALENDAR_NOT_FOUND)
    mine = {whole_name(t, access.fold) for t in _titles(row)} - {""}
    if wanted and wanted != key and whole_name(wanted, access.fold) not in mine:
        return row, Answer(CALENDAR_NOT_YOURS, 0, page.say("calendar_not_yours"), read=False)
    return row, None


async def _any(google: GoogleClient, access: WorkspaceAccess, page: Page,
               wanted: str) -> "tuple[Mapping[str, Any], Optional[Answer]]":
    if not wanted or wanted.lower() == MAIN_CALENDAR:
        row = await google.read_one(f"users/me/calendarList/{MAIN_CALENDAR}")
        return {**row, "id": plain(row.get("id")) or MAIN_CALENDAR}, None
    rows = with_ids(page, await google.read_all("users/me/calendarList", "items"))
    if wanted in rows:
        return rows[wanted], None
    found = find_name(wanted, [(id_, title) for id_, row in rows.items()
                               for title in dict.fromkeys(_titles(row)) if title], access.names.calendar)
    if found.one:
        return rows[found.one], None
    said = {"wanted": page.show(wanted),
            "calendars": page.names(_label(page, rows[id_]) for id_ in found.several or rows)}
    if found.several:
        return {}, Answer(CALENDAR_AMBIGUOUS, 0, page.say("calendar_ambiguous", **said), read=False)
    if found.near:
        near = page.close(_label(page, rows[id_]) for id_ in found.near)
        text = page.say("calendar_not_found_close", **said, close=near)
    else:
        text = page.say("calendar_not_found", **said)
    return {}, Answer(CALENDAR_NOT_FOUND, 0, text, read=False)


# ── the two readings ─────────────────────────────────────────────────────────────────────────────

async def list_calendars(google: GoogleClient, access: WorkspaceAccess, page: Page, *, own_only: bool,
                         wanted: str) -> Answer:
    """The calendars this person may read: all of the account's, or the one linked to them."""
    if own_only:
        row, refused = await _own(google, access, page, wanted.strip())
        return refused or Answer(OK, 1, page.say("own_calendar", name=_label(page, row),
                                                 id=page.show(row.get("id"))))
    rows = with_ids(page, await google.read_all("users/me/calendarList", "items"))
    if not rows:
        return Answer(OK, 0, page.say("calendars_none"))
    lines = [page.say("calendar_row_main" if row.get("primary") is True else "calendar_row",
                      name=_label(page, row), id=page.show(id_)) for id_, row in rows.items()]
    return Answer(OK, len(rows), page.lines(page.say("calendars_head", count=len(rows)), lines, len(rows),
                                            "calendars_more"))


async def read_agenda(google: GoogleClient, access: WorkspaceAccess, page: Page, *, own_only: bool,
                      wanted: str, window: "tuple[date, date]") -> Answer:
    """The events of one calendar in ``window``, in the order they start."""
    row, refused = await (_own if own_only else _any)(google, access, page, wanted.strip())
    if refused is not None:
        return refused
    start, end = window
    midnight = datetime(start.year, start.month, start.day, tzinfo=access.zone)
    after = datetime(end.year, end.month, end.day, tzinfo=access.zone) + timedelta(days=1)
    events = [event for event in await google.read_all(
        f"calendars/{quote(plain(row.get('id')), safe='')}/events", "items",
        {"timeMin": midnight.isoformat(), "timeMax": after.isoformat(), "singleEvents": "true",
         "orderBy": "startTime"}) if plain(event.get("status")) != "cancelled"]
    said = {"calendar": _label(page, row), "start": start.isoformat(), "end": end.isoformat()}
    if not events:
        return Answer(OK, 0, page.say("events_none", **said))
    lines = [_event(page, event, access.zone) for event in events]
    return Answer(OK, len(events), page.lines(page.say("events_head", count=len(events), **said), lines,
                                              len(events), "events_more"))


def _event(page: Page, event: "Mapping[str, Any]", zone: tzinfo) -> str:
    when = _when(page, table(event.get("start")), table(event.get("end")), zone)
    if event.get("visibility") is not None and plain(event.get("visibility")).lower() not in _SHOWN:
        return page.say("event_private", when=when)
    title = page.show(event.get("summary")) or page.say("event_untitled")
    place = page.show(event.get("location"), page.limits.max_place_chars)
    return (page.say("event_row_place", when=when, title=title, place=place) if place
            else page.say("event_row", when=when, title=title))


def _when(page: Page, start: "Mapping[str, Any]", end: "Mapping[str, Any]", zone: tzinfo) -> str:
    if start.get("date"):
        first, past = _day(start.get("date")), _day(end.get("date"))
        if first is None:
            return page.say("when_unknown")
        last = past - timedelta(days=1) if past is not None and past > first else first   # `end` is excluded
        return (page.say("when_days", start=first.isoformat(), end=last.isoformat()) if last > first
                else page.say("when_day", day=first.isoformat()))
    opens, closes = google_time(start.get("dateTime")), google_time(end.get("dateTime"))
    if opens is None or closes is None:
        return page.say("when_unknown")
    try:
        opens, closes = opens.astimezone(zone), closes.astimezone(zone)
    except OverflowError:
        return page.say("when_unknown")
    begin = f"{opens:%Y-%m-%d %H:%M}"
    if opens.date() == closes.date():
        return page.say("when_hours", start=begin, end=f"{closes:%H:%M}")
    return page.say("when_span", start=begin, end=f"{closes:%Y-%m-%d %H:%M}")
