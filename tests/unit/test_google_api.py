"""The requests: what a grant allows, what an answer is, where a list stops and what never leaves."""

from __future__ import annotations

import asyncio
import json
import logging
import math

import httpx
import pytest

from cogno_cortex.google.api import (CALENDAR_API, CLASSROOM_API, DRIVE_API, GOOGLE_FORBIDDEN, GOOGLE_UNAVAILABLE, NEEDS_RECONSENT, GoogleClient,
                                     GoogleError, ScopeRules, error_code, google_http, positive)
from tests.unit.google_support import SCOPES, Answer, FakeGoogle

SECRET = "tok-secret"


def client(google, **changed) -> GoogleClient:
    return GoogleClient(SECRET, **{"base": CLASSROOM_API, "http": google, "timeout_s": 5.0, "page_size": 2, "max_pages": 3,
                                   "max_requests": 10, "explain": lambda s, b: error_code(s, b, "missing"), **changed})


async def refused(google, read=None, **changed) -> "tuple[GoogleError, GoogleClient]":
    asked = client(google, **changed)
    with pytest.raises(GoogleError) as caught:
        async with asked:
            await (read or (lambda c: c.read_one("x")))(asked)
    return caught.value, asked


# ── scopes ───────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("feature, granted, allowed", [
    ("classroom", {"read.courses", "read.people"}, True), ("classroom", {"read.courses"}, False),
    ("classroom", {"read.people", "read.files"}, False), ("calendar", {"read.agenda"}, True),
    ("calendar", {"every.agenda"}, True), ("calendar", {"every"}, False), ("calendar", set(), False),
    ("calendar", None, False), ("calendar", "read.agenda", False), ("calendar", ["read.agenda"], False),
    ("calendar", {"read.agenda": 1}, False), ("mail", {"read.agenda"}, False), ("", {"read.agenda"}, False)],
    ids=["all", "one", "another", "exact", "wider", "part", "none", "no grant", "text", "list", "dict", "unknown", "blank"])
def test_a_grant_covers_a_feature_only_with_all_its_scopes(feature, granted, allowed):
    assert SCOPES.allow(feature, granted) is allowed
    if isinstance(granted, set):
        assert SCOPES.allow(feature, frozenset(granted)) is allowed


def test_a_feature_that_needs_nothing_is_an_unfinished_table():
    assert ScopeRules(needs={"drive": ()}).allow("drive", frozenset({"read.files"})) is False


@pytest.mark.parametrize("table", [{"drive": "read.files"}, {"drive": ("",)}, {"drive": (None,)}], ids=str)
def test_a_table_of_scopes_that_is_not_one_does_not_build(table):
    with pytest.raises(TypeError):
        ScopeRules(needs=table)
    with pytest.raises(TypeError):
        ScopeRules(needs={}, wider=table)


def test_the_table_of_scopes_is_a_copy():
    given = {"drive": ["read.files"]}
    rules = ScopeRules(needs=given)
    given["drive"].clear()
    assert rules.needs == ScopeRules(needs={"drive": iter(["read.files"])}).needs == {"drive": ("read.files",)}
    with pytest.raises(TypeError):
        rules.needs["drive"] = ()


# ── numbers ──────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("value", [0, -1, -0.5, True, False, None, "3", math.nan, math.inf, 0.0], ids=repr)
def test_a_limit_is_a_number_above_zero(value):
    for whole in (True, False):
        with pytest.raises(ValueError, match="^rows is a"):
            positive("rows", value, whole=whole)


def test_a_whole_limit_has_no_decimals():
    positive("rows", 1)
    positive("rows", 10 ** 400)
    positive("rows", 0.5, whole=False)
    with pytest.raises(ValueError, match="^rows is a whole number above zero$"):
        positive("rows", 1.0)


# ── answers ──────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("status, body, code", [
    (401, "", NEEDS_RECONSENT), (403, "Request had INSUFFICIENT authentication scopes.", NEEDS_RECONSENT),
    (403, "ACCESS_TOKEN_SCOPE_INSUFFICIENT", NEEDS_RECONSENT), (403, "insufficient permissions", GOOGLE_FORBIDDEN),
    (403, "scope", GOOGLE_FORBIDDEN), (403, "", GOOGLE_FORBIDDEN), (404, "", "missing"), (400, "", GOOGLE_UNAVAILABLE),
    (429, "", GOOGLE_UNAVAILABLE), (500, "", GOOGLE_UNAVAILABLE), (302, "", GOOGLE_UNAVAILABLE), (0, "", GOOGLE_UNAVAILABLE)])
async def test_what_an_answer_that_is_no_200_means(status, body, code):
    assert error_code(status, body, "missing") == code
    if status:
        google = FakeGoogle()
        google.answers["x"] = Answer(status, text=body)
        error, asked = await refused(google)
        assert (error.code, asked.requests) == (code, 1)


@pytest.mark.parametrize("answer", [Answer(text="<html>"), Answer(data=["a"]), Answer(text="null"), Answer(text='"a"')],
                         ids=["html", "list", "null", "text"])
async def test_an_answer_that_cannot_be_read_is_a_failure(answer):
    google = FakeGoogle()
    google.answers["x"] = answer
    assert (await refused(google))[0].code == GOOGLE_UNAVAILABLE


@pytest.mark.parametrize("rows", ["text", {"id": "1"}, [["id"]], [{"id": "1"}, None], 7], ids=str)
async def test_a_list_that_is_none_is_a_failure_and_not_an_empty_list(rows):
    google = FakeGoogle()
    google.answers["x"] = {"rows": rows}
    assert (await refused(google, lambda c: c.read_all("x", "rows")))[0].code == GOOGLE_UNAVAILABLE


async def test_a_refusal_says_one_word_and_is_chained_to_nothing():
    google = FakeGoogle()
    google.answers["x"] = httpx.ConnectError("no route for oda@example.com with tok-secret")
    for error in ((await refused(google))[0], (await refused(google, lambda c: c.download(
            "x", {}, max_bytes=9, too_large="big")))[0]):
        assert (str(error), error.args, error.__cause__, error.__context__) == \
            (GOOGLE_UNAVAILABLE, (GOOGLE_UNAVAILABLE,), None, None)


async def test_a_connection_that_does_not_open_is_unavailable_and_sent_nothing():
    def closed(timeout_s):
        raise OSError("tok-secret")
    error, asked = await refused(closed)
    assert (error.code, asked.requests, error.__cause__, error.__context__) == (GOOGLE_UNAVAILABLE, 0, None, None)


async def test_a_connection_that_does_not_close_keeps_what_was_read():
    class Stuck:
        async def __aenter__(self):
            return google

        async def __aexit__(self, *exc):
            raise OSError("tok-secret")
    google = FakeGoogle()
    google.answers["x"] = {"a": 1}
    async with client(lambda timeout_s: Stuck()) as asked:
        assert await asked.read_one("x") == {"a": 1}


async def test_the_whole_request_has_an_end():
    class Slow(FakeGoogle):
        async def get(self, url, **kw):
            await asyncio.Event().wait()
    error, asked = await refused(Slow(), timeout_s=0.01)
    assert (error.code, asked.requests) == (GOOGLE_UNAVAILABLE, 1)


async def test_the_body_that_never_ends_has_an_end_too():
    class Drip(Answer):
        async def aiter_bytes(self):
            yield b"a"
            await asyncio.Event().wait()
    google = FakeGoogle()
    google.answers["x"] = Drip()
    error, _ = await refused(google, lambda c: c.download("x", {}, max_bytes=9, too_large="big"), timeout_s=0.01)
    assert error.code == GOOGLE_UNAVAILABLE


# ── what is sent ─────────────────────────────────────────────────────────────────────────────────

async def test_the_token_is_in_one_header_and_the_request_says_no_more():
    google = FakeGoogle()
    google.lists["x"] = ("rows", [{"n": 1}])
    async with client(google) as asked:
        await asked.read_all("x", "rows", {"state": "ON"})
        assert SECRET not in repr(asked)
    [sent] = google.asked
    assert (sent.api, sent.path, sent.params, sent.headers) == \
        (CLASSROOM_API, "x", {"pageSize": 2, "state": "ON"}, {"Authorization": f"Bearer {SECRET}"})
    assert (google.timeouts, google.open) == ([5.0], 0)


# ── where a list stops ───────────────────────────────────────────────────────────────────────────

async def _rows(count, **changed):
    google = FakeGoogle(page=2)
    google.lists["x"] = ("rows", [{"n": n} for n in range(count)])
    async with client(google, **changed) as asked:
        rows = await asked.read_all("x", "rows")
    return [row["n"] for row in rows], asked.truncated, [sent.params.get("pageToken") for sent in google.asked]


@pytest.mark.parametrize("count, read, cut, pages", [
    (0, 0, False, 1), (2, 2, False, 1), (3, 3, False, 2), (6, 6, False, 3), (7, 6, True, 3)])
async def test_a_list_is_read_page_by_page_up_to_its_limit(count, read, cut, pages):
    rows, truncated, asked = await _rows(count)
    assert (rows, truncated, asked) == (list(range(read)), cut, [None, "2", "4"][:pages])


async def test_a_client_built_without_limits_sends_one_request():
    google = FakeGoogle(page=1)
    google.lists["rows"] = ("rows", [{"n": n} for n in range(5)])
    once = {"base": CLASSROOM_API, "http": google, "timeout_s": 5.0, "explain": lambda s, b: error_code(s, b, "missing")}
    async with GoogleClient(SECRET, **once) as asked:
        assert await asked.read_all("rows", "rows") == [{"n": 0}] and asked.truncated
        assert await asked.read_all("rows", "rows") == []
    assert [r.params for r in google.asked] == [{"pageSize": 1}]
    async with GoogleClient(SECRET, **once, max_requests=9) as asked:
        assert await asked.read_all("rows", "rows") == [{"n": 0}] and asked.requests == 1


async def test_the_requests_of_one_client_are_counted_together():
    google = FakeGoogle(page=2)
    google.lists["x"] = ("rows", [{"n": n} for n in range(6)])
    async with client(google, max_requests=4) as asked:
        assert len(await asked.read_all("x", "rows")) == 6 and not asked.truncated
        assert [row["n"] for row in await asked.read_all("x", "rows")] == [0, 1] and asked.truncated
        assert await asked.read_all("x", "rows") == []
        assert (asked.requests, asked.truncated) == (4, True)


async def test_a_list_that_was_cut_stays_said():
    google = FakeGoogle(page=2)
    google.lists = {"x": ("rows", [{"n": n} for n in range(9)]), "y": ("rows", [{"n": 1}])}
    async with client(google) as asked:
        await asked.read_all("x", "rows")
        await asked.read_all("y", "rows")
        assert asked.truncated


# ── a body ───────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("size, code", [(0, ""), (11, ""), (12, ""), (13, "big"), (400, "big")])
async def test_a_body_is_whole_or_too_large(size, code):
    google = FakeGoogle()
    google.answers["x"] = body = Answer(content=b"a" * size)

    async def get(asked):
        return await asked.download("x", {"alt": "media"}, max_bytes=12, too_large="big")
    if code:
        error, asked = await refused(google, get)
        assert (error.code, body.taken) == (code, 16)              # the first piece past the limit is the last read
    else:
        async with client(google) as asked:
            assert await get(asked) == b"a" * size
    assert (asked.requests, google.asked[0].params) == (1, {"alt": "media"})


@pytest.mark.parametrize("status, conversion, code", [(400, "no", "no"), (400, "", GOOGLE_UNAVAILABLE), (404, "no", "missing"),
                                                      (403, "no", GOOGLE_FORBIDDEN), (401, "", NEEDS_RECONSENT)])
async def test_a_body_that_is_refused(status, conversion, code):
    google = FakeGoogle()
    google.answers["x"] = body = Answer(status, text="b" * 50_000)
    error, _ = await refused(google, lambda c: c.download("x", {}, max_bytes=9, too_large="big",
                                                          refused_conversion=conversion))
    assert error.code == code and body.taken <= 20_004


# ── the ready connection ─────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("answer, code", [(Answer(400, text="no"), GOOGLE_UNAVAILABLE), (Answer(403, content=b"\xff\xfe"), GOOGLE_FORBIDDEN)],
                         ids=["bad request", "not utf-8"])
async def test_a_body_that_is_refused_says_a_code_of_the_set(answer, code):
    google = FakeGoogle()
    google.answers["x"] = answer
    error, _ = await refused(google, lambda c: c.download("x", {}, max_bytes=9, too_large="big"))
    assert error.code == code


def test_where_the_requests_go():
    assert (CLASSROOM_API, CALENDAR_API, DRIVE_API) == (
        "https://classroom.googleapis.com/v1", "https://www.googleapis.com/calendar/v3", "https://www.googleapis.com/drive/v3")


async def test_the_ready_connection_follows_nothing_and_says_nothing(caplog):
    seen = []

    def handle(request):
        seen.append((str(request.url), request.headers["authorization"]))
        return httpx.Response(302, headers={"location": "https://elsewhere.test/"}) if len(seen) == 1 else \
            httpx.Response(200, json={"a": 1})
    http = google_http(transport=httpx.MockTransport(handle))
    with caplog.at_level(logging.DEBUG, logger="cogno_cortex"):
        assert (await refused(http))[0].code == GOOGLE_UNAVAILABLE
        async with client(http) as asked:
            assert await asked.read_one("x") == {"a": 1}
    assert seen == [(f"{CLASSROOM_API}/x", f"Bearer {SECRET}")] * 2 and not caplog.records


@pytest.mark.parametrize("armed, reads", [(True, True), (False, False), (1, False), ("yes", False), (None, False)], ids=repr)
def test_only_true_lets_the_environment_in(monkeypatch, armed, reads):
    made = {}
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: made.update(kw))
    google_http()(7.5)
    assert made.pop("trust_env") is False
    google_http(settings_from_environment=armed)(7.5)
    assert made == {"timeout": 7.5, "transport": None, "follow_redirects": False, "trust_env": reads}


async def test_a_body_comes_through_the_ready_connection():
    http = google_http(transport=httpx.MockTransport(lambda request: httpx.Response(200, content=json.dumps([1]).encode())))
    async with client(http) as asked:
        assert await asked.download("x", {}, max_bytes=3, too_large="big") == b"[1]"
