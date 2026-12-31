"""The reader of a public profile, over ``httpx.MockTransport``: what it asks of the site, what it refuses to
believe, and the limits of an hour. No test reaches the network: a fixture refuses every connection. The people,
the accounts and the repositories are invented.

``httpx.Response(content=…)`` is already read, and the reader counts the raw bytes of the wire: the answers here
carry a ``stream``, which also tells how much of it was taken."""

from __future__ import annotations

import ast
import asyncio
import gzip
import itertools
import json
import logging
import re
import socket
import subprocess
import sys
from pathlib import Path

import httpx
import pytest

from cogno_cortex import public_profile as p
from cogno_cortex.public_profile import ProfileRead, PublicProfileReader

ROOT = Path(__file__).resolve().parents[2]
ACCOUNT, REPOSITORY = "example-org", "example-org/Sundial.app"
LOGIN = "ana-example"
#: An instant, for the header that says until when the site answers nothing.
WALL = 1_930_000_000.0


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    tried = []

    def refuse(*_a, **_k):
        tried.append("a connection")
        raise OSError("no network in a unit test")
    for name in ("connect", "connect_ex"):
        monkeypatch.setattr(socket.socket, name, refuse)
    for name in ("create_connection", "getaddrinfo", "gethostbyname"):
        monkeypatch.setattr(socket, name, refuse)
    yield
    assert not tried                  # the reader swallows the refusal: alone, it would prove nothing


class Body(httpx.AsyncByteStream):
    """The body of an answer. ``read`` is how many of its bytes were taken. With ``endless`` it never finishes: that is
    called when there is no more to give."""

    def __init__(self, data=b"", *, endless=None):
        self.data, self.endless, self.read = data, endless, 0

    async def __aiter__(self):
        for at in range(0, len(self.data), 16_384):
            piece = self.data[at:at + 16_384]
            self.read += len(piece)
            yield piece
        if self.endless:
            self.endless()
            await asyncio.Event().wait()


def answer(status=200, body=None, *, data=None, endless=None, **headers):
    raw = data if data is not None else b"" if body is None else json.dumps(body).encode()
    return httpx.Response(status, stream=Body(raw, endless=endless), headers={
        "x-ratelimit-remaining": "57", **{key.replace("_", "-"): value for key, value in headers.items()}})


class Site:
    """The three questions, answered from what a test says of each person. It is the ``transport`` of a reader."""

    def __init__(self):
        self.people, self.requests, self.bodies, self.opened = {}, [], [], 0
        self.instead = lambda path: None       # asked first: an answer, an exception to raise, or None
        self.takes = None                      # called with each answer, for the time it takes

    def person(self, login=LOGIN, number=7, bio="", *, follows=True, starred=True, before=0, after=0, kind="User"):
        """``before`` and ``after``: how many other stars they gave before and after the one that is looked for."""
        stars = [f"someone/old-{n}" for n in range(before)] + [REPOSITORY] * starred
        self.people[login] = dict(number=number, bio=bio, follows=follows, kind=kind,
                                  stars=stars + [f"someone/new-{n}" for n in range(after)])
        return self.people[login]

    def __call__(self):
        self.opened += 1
        return httpx.MockTransport(self.handle)

    @property
    def paths(self):
        return [request.url.raw_path.decode() for request in self.requests]

    async def handle(self, request):
        self.requests.append(request)
        await asyncio.sleep(0)                 # whoever else is waiting runs here, as with a real answer
        path = request.url.raw_path.decode()
        given = self.instead(path)
        if isinstance(given, BaseException):
            raise given
        given = given or self.normal(request)
        self.bodies.append(given.stream)
        if self.takes:
            self.takes()
            for _ in range(20):                # a timer that is due reaches whoever waits
                await asyncio.sleep(0)
        return given

    def normal(self, request):
        _, login, *rest = request.url.path.strip("/").split("/")
        who = self.people.get(login)
        if who is None:
            return answer(404, {"message": "Not Found"})
        if not rest:
            return answer(200, {"login": login, "id": who["number"], "type": who["kind"], "bio": who["bio"]})
        if rest[0] == "following":
            return answer(204 if who["follows"] and rest[1] == ACCOUNT else 404)
        asked = request.url.params
        assert (rest, asked["sort"], asked["direction"]) == (["starred"], "created", "desc")
        size, page = int(asked["per_page"]), int(asked["page"])
        return answer(200, [{"full_name": name} for name in who["stars"][::-1][size * (page - 1):size * page]])


class Clock:
    """The clock of the running loop, put forward by a test: seconds go by, and nobody waits for them."""

    def __init__(self, monkeypatch):
        loop = asyncio.get_running_loop()
        self.real, self.ahead = loop.time, 0.0
        self.start = self.real()
        monkeypatch.setattr(loop, "time", lambda: self.real() + self.ahead)

    def by(self, seconds):
        self.ahead += seconds

    def passed(self):
        return self.real() + self.ahead - self.start


class Rig:
    """A site, and a reader whose clock is :attr:`now`."""

    def __init__(self, **settings):
        self.site, self.now = Site(), 500.0
        self.reader = reader(self.site, now=lambda: self.now, wall=lambda: WALL + self.now, **settings)

    async def read(self, login=LOGIN, *, who="", **kwargs):
        return await self.reader.read(login, who=who, **kwargs)


def reader(transport, account=ACCOUNT, repository=REPOSITORY, **settings):
    return PublicProfileReader(account, repository, transport=transport, **{
        "user_agent": "example-app/1.0", "all_per_hour": 41, "person_per_hour": 4, "max_bio": 600, **settings})


@pytest.fixture
def rig():
    return Rig()


# ── what it asks, and what it reads ──────────────────────────────────────────────────────────────

async def test_a_profile_is_read_with_three_questions_and_no_key(rig):
    rig.site.person(bio="dev", before=3, after=2)
    assert await rig.read() == ProfileRead(True, 7, "dev", True, True, "-", 3, False)
    assert rig.site.paths == [f"/users/{LOGIN}", f"/users/{LOGIN}/following/{ACCOUNT}",
                              f"/users/{LOGIN}/starred?per_page=50&page=1&sort=created&direction=desc"]
    for request in rig.site.requests:
        assert (request.method, request.url.scheme, request.url.host, request.url.port) == (
            "GET", "https", "api.github.com", None)
        assert (request.headers["accept-encoding"], request.headers["user-agent"]) == ("identity", "example-app/1.0")
        assert not {"authorization", "cookie"} & set(request.headers)


async def test_a_cookie_that_the_site_gives_is_not_kept(rig):
    rig.site.person()
    rig.site.instead = lambda path: answer(200, WHOLE, set_cookie="s=1; Path=/") if path.count("/") == 2 else None
    assert (await rig.read()).reason == "-"
    assert [request.headers.get("cookie") for request in rig.site.requests] == [None, None, None]


async def test_nothing_of_the_environment_is_used_and_no_redirect_is_followed(rig, monkeypatch):
    """Asked of the client itself: with a transport of the host's, some versions of ``httpx`` would behave the same
    with the environment on, and others not."""
    built = []

    class Client(httpx.AsyncClient):
        def __init__(self, **kwargs):
            super().__init__(**kwargs)
            built.append((self.trust_env, self.follow_redirects))
    monkeypatch.setattr(p.httpx, "AsyncClient", Client)
    assert (await rig.read()).reason == "-" and built == [(False, False)]


async def test_another_application_reads_for_its_own_account_and_repository():
    site = Site()
    site.person()["stars"] = ["other-org/lamp"]
    other = reader(site, "other-org", "Other-Org/Lamp")
    assert await other.read(LOGIN, who="") == ProfileRead(True, 7, "", False, True, "-", 3)
    assert site.paths[1] == f"/users/{LOGIN}/following/other-org"
    assert (await reader(site).read(LOGIN, who="")).starred is False


@pytest.mark.parametrize("before, after, starred, expected", [
    (0, 0, True, (3, True, False)), (300, 49, True, (3, True, False)), (300, 50, True, (4, True, False)),
    (0, 199, True, (6, True, False)), (0, 200, True, (6, False, True)), (49, 0, False, (3, False, False)),
    (50, 0, False, (4, False, False)), (199, 0, False, (6, False, False)), (200, 0, False, (6, False, True)),
    (0, 0, False, (3, False, False))],
    ids=["page 1", "the last of page 1", "the first of page 2", "the last of page 4", "beyond page 4", "49 others",
         "50 others", "199 others", "200 others", "none"])
async def test_the_star_is_looked_for_among_the_most_recent_ones(rig, before, after, starred, expected):
    rig.site.person(before=before, after=after, starred=starred)
    got = await rig.read()
    assert (got.requests, got.starred, got.star_beyond) == expected and got.reason == "-"


async def test_only_that_repository_is_the_star(rig):
    who = rig.site.person()
    who["stars"] = [REPOSITORY + "2", "x/Sundial.app", REPOSITORY[:-1], ACCOUNT, "x" + REPOSITORY]
    assert (await rig.read()).starred is False
    who["stars"].append(REPOSITORY.upper())
    assert (await rig.read()).starred is True


async def test_an_account_that_does_not_exist_has_no_number(rig):
    assert await rig.read() == ProfileRead(person=False, requests=1)


@pytest.mark.parametrize("kind", ["Organization", "Bot"])
async def test_an_organization_is_nobody(rig, kind):
    rig.site.person(kind=kind)
    assert await rig.read() == ProfileRead(person=False, profile=7, requests=1)


async def test_whose_page_it_is_takes_one_question(rig):
    rig.site.person(bio=None)
    assert await rig.read(profile_only=True) == ProfileRead(person=True, profile=7, bio="", requests=1)


async def test_the_answer_may_write_the_login_in_other_letters(rig):
    rig.site.person()
    rig.site.instead = lambda path: answer(200, {"id": 7, "login": "Ana-EXAMPLE", "type": "User", "bio": None}) \
        if path.count("/") == 2 else None
    assert await rig.read() == ProfileRead(True, 7, "", True, True, requests=3)


async def test_a_profile_that_shows_its_stars_to_nobody_has_none(rig):
    rig.site.person(after=60)
    rig.site.instead = lambda path: answer(404) if "page=1" in path else None
    assert await rig.read() == ProfileRead(True, 7, "", True, False, requests=3)
    # …but a list that breaks in the middle was not read
    rig.site.instead = lambda path: answer(404) if "page=2" in path else None
    assert await rig.read() == ProfileRead(True, 7, "", True, None, "malformed", 4)


# ── what could not be read is not a no ───────────────────────────────────────────────────────────

BAD = {
    "401": (lambda: answer(401), "refused"), "403": (lambda: answer(403), "limit"),
    "429": (lambda: answer(429), "limit"), "500": (lambda: answer(500), "refused"),
    "206": (lambda: answer(206, data=b"[]"), "refused"),
    "301": (lambda: answer(301, location="https://api.github.com/user/7"), "redirect"),
    "302": (lambda: answer(302, location="http://127.0.0.1/"), "redirect"), "304": (lambda: answer(304), "redirect"),
    "a page": (lambda: answer(200, data=b"<html>"), "malformed"), "nothing": (lambda: answer(200), "malformed"),
    "cut short": (lambda: answer(200, data=b'[{"full_name": '), "malformed"),
    "another shape": (lambda: answer(200, 7), "malformed"), "null": (lambda: answer(200, data=b"null"), "malformed"),
    "a list of names": (lambda: answer(200, ["x/y"]), "malformed"),
    "an empty object": (lambda: answer(200, {}), "malformed"),
    "no text": (lambda: answer(200, data=b"\xff\xfe\x00"), "malformed"),
    "too deep": (lambda: answer(200, data=b"[" * 200_000), "malformed"),
    "compressed": (lambda: answer(200, data=gzip.compress(b"[]"), content_encoding="gzip"), "encoded"),
    "compressed twice": (lambda: answer(200, data=b"[]", content_encoding="identity, br"), "encoded"),
    "compressed, not said": (lambda: answer(200, data=gzip.compress(b"[]")), "malformed"),
    "one byte over": (lambda: answer(200, data=b"[]" + b" " * (p.BODY_MAX - 1)), "too_big"),
    "a slow line": (lambda: httpx.ReadTimeout("late"), "timeout"),
    "no line": (lambda: httpx.ConnectError(f"no route to {LOGIN}"), "ConnectError"),
    "a fault": (lambda: RuntimeError(LOGIN), "RuntimeError")}
ASKED = {"the profile": ("$", dict(), 1),
         "whom they follow": ("/following/", dict(person=True, profile=7, bio="dev"), 2),
         "their stars": ("/starred", dict(person=True, profile=7, bio="dev", follows=True), 3)}


@pytest.mark.parametrize("which", ASKED)
@pytest.mark.parametrize("what", BAD)
async def test_a_bad_answer_leaves_the_fact_unknown(rig, which, what):
    """Every bad answer to each question: the fact is ``None``, those already read stay, nobody is asked again, and
    what the site or the exception said goes nowhere."""
    where, facts, requests = ASKED[which]
    make, reason = BAD[what]
    rig.site.person(bio="dev")
    rig.site.instead = lambda path: make() if where in path or (where == "$" and path.count("/") == 2) else None
    got = await rig.read()
    assert got == ProfileRead(**facts, reason=reason, requests=requests)
    assert {request.url.host for request in rig.site.requests} == {"api.github.com"}
    assert len(rig.site.requests) == requests


WHOLE = {"id": 7, "login": LOGIN, "type": "User", "bio": None}


@pytest.mark.parametrize("change", [
    {"id": True}, {"id": 0}, {"id": -7}, {"id": "7"}, {"id": 7.0}, {"id": None}, {"login": "another"},
    {"login": None}, {"type": None}, {"type": 7}, {"bio": 7}, {"bio": ["x"]}, {"bio": "x" * 601},
    "id", "login", "type", "bio"], ids=lambda change: repr(change)[:24])
async def test_a_profile_with_a_field_out_of_place_was_not_read(rig, change):
    rig.site.instead = lambda path: answer(200, {**WHOLE, **change} if isinstance(change, dict) else {
        key: value for key, value in WHOLE.items() if key != change})
    assert await rig.read() == ProfileRead(reason="malformed", requests=1)


async def test_how_long_a_bio_may_be_is_the_hosts():
    short = Rig(max_bio=3)
    short.site.person(bio="devs")
    assert (await short.read()).reason == "malformed"
    short.site.person(bio="dev")
    assert (await short.read()).bio == "dev"


async def test_a_body_is_counted_on_the_wire_and_left_at_the_ceiling(rig):
    exact = b"[]" + b" " * (p.BODY_MAX - 2)
    rig.site.person()
    rig.site.instead = lambda path: answer(200, data=exact) if "/starred" in path else None
    assert (await rig.read()).starred is False
    rig.site.instead = lambda path: answer(200, data=exact * 5) if "/starred" in path else None
    assert (await rig.read()).reason == "too_big"
    assert p.BODY_MAX < rig.site.bodies[-1].read <= p.BODY_MAX + 16_384


async def test_a_compressed_answer_is_refused_before_a_byte_of_it(rig):
    bomb = gzip.compress(b" " * 20_000_000)
    rig.site.instead = lambda path: answer(200, data=bomb, content_encoding="GZIP")
    assert (await rig.read()).reason == "encoded"
    assert len(bomb) < p.BODY_MAX and rig.site.bodies[-1].read == 0


async def test_an_answer_that_says_it_has_no_encoding_is_read(rig):
    rig.site.person()
    rig.site.instead = lambda path: answer(200, WHOLE, content_encoding=" Identity ") if path.count("/") == 2 else None
    assert (await rig.read()).reason == "-"


async def test_an_answer_that_does_not_end_is_left(rig, monkeypatch):
    clock = Clock(monkeypatch)
    rig.site.person(bio="dev")
    rig.site.instead = lambda path: answer(200, data=b"[", endless=lambda: clock.by(p.REQUEST_S)) \
        if "/starred" in path else None
    assert await rig.read() == ProfileRead(True, 7, "dev", True, None, "timeout", 3)      # unknown, and never a no
    assert clock.passed() < p.READ_S, "one question may take REQUEST_S, and not what is left of the read"


async def test_answers_that_all_come_late_are_left_together(rig, monkeypatch):
    """No question takes longer than one may, and six of them would take longer than a read may."""
    clock = Clock(monkeypatch)
    rig.site.takes = lambda: clock.by(p.REQUEST_S - 0.5)
    rig.site.person(bio="dev")
    assert (await rig.read()).reason == "-"                                               # three fit
    rig.site.person(bio="dev", after=300)
    got = await rig.read()
    assert (got.reason, got.follows, got.starred, got.star_beyond) == ("timeout", True, None, False)
    assert got.requests < 6


async def test_a_read_that_is_cancelled_stops(rig):
    rig.site.instead = lambda path: answer(200, data=b"[", endless=lambda: None)
    task = asyncio.ensure_future(rig.read())
    while not rig.site.bodies:
        await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert not rig.reader._under_way


# ── what is let in ───────────────────────────────────────────────────────────────────────────────

BAD_LOGINS = ["", "../users", "a/b", "a?x=1", "a#x", "a%2fb", "a b", "a_b", "a.b", "a\r\nX: 1", "a\n", "\u212a", "á",
              "a" * 40, "-a", "a-", "a--b", None, 7, b"ana"]


@pytest.mark.parametrize("login", BAD_LOGINS, ids=repr)
async def test_only_a_login_is_ever_put_in_an_address(rig, login):
    for _ in range(2):
        assert await rig.read(login, who="w") == ProfileRead(reason="login")
    assert rig.site.opened == 0 and rig.reader._reads == {}                      # nothing is opened, nothing counted


@pytest.mark.parametrize("login", ["a", "7", "a" * 39, "A-b-9"])
async def test_a_login_of_every_form_is_read(rig, login):
    rig.site.person(login)
    assert (await rig.read(login)).person is True


@pytest.mark.parametrize("setting, bad", [
    *(("account", bad) for bad in BAD_LOGINS),
    *(("repository", bad) for bad in ("", "app", "/app", "org/", "org/a/b", "org/..", "org/.", "o_g/app", "org/a b",
                                      "org/a?x", "https://github.com/org/app", None, 7)),
    *(("user_agent", bad) for bad in ("", " ", "a\r\nX: 1", "é", None)),
    *(("all_per_hour", bad) for bad in (0, 2, -1, True, 41.0, "41", None)),
    *((name, bad) for name in ("person_per_hour", "max_bio") for bad in (0, -1, True, 4.0, None))], ids=repr)
def test_a_setting_without_its_form_is_refused_when_it_is_written(setting, bad):
    with pytest.raises(ValueError, match=setting) as raised:
        reader(Site(), **{setting: bad})
    assert not isinstance(bad, str) or len(bad) < 5 or bad not in str(raised.value)


@pytest.mark.parametrize("left_out", ["user_agent", "transport", "all_per_hour", "person_per_hour", "max_bio"])
def test_nothing_the_host_decides_has_a_default(left_out):
    given = dict(user_agent="x", transport=Site(), all_per_hour=41, person_per_hour=4, max_bio=600)
    del given[left_out]
    with pytest.raises(TypeError, match=left_out):
        PublicProfileReader(ACCOUNT, REPOSITORY, **given)


async def test_a_connection_that_checks_nothing_is_never_opened_in_its_place():
    """``httpx`` reads ``transport=None`` as «open your own», which goes to any address."""
    with pytest.raises(TypeError, match="transport"):
        reader(None)
    assert await reader(lambda: None).read(LOGIN, who="") == ProfileRead(reason="RuntimeError")


async def test_a_connection_that_cannot_be_made_is_a_doubt():
    def broken():
        raise httpx.UnsupportedProtocol(LOGIN)
    assert await reader(broken).read(LOGIN, who="") == ProfileRead(reason="UnsupportedProtocol")


# ── the limits of an hour ────────────────────────────────────────────────────────────────────────

async def test_the_questions_of_an_hour_have_a_ceiling(rig):
    rig.site.person()
    for n in range(13):
        assert (await rig.read(who=f"w{n}")).reason == "-"
    for _ in range(10):                        # two are left and a read takes three: it does not start, nor counts
        assert await rig.read(who="late") == ProfileRead(reason="limit")
    assert len(rig.site.requests) == 39
    rig.now += 3599
    assert (await rig.read(who="late")).reason == "limit"
    rig.now += 1
    assert (await rig.read(who="late")).reason == "-" and len(rig.site.requests) == 42


async def test_the_ceilings_are_the_hosts():
    small = Rig(all_per_hour=6, person_per_hour=1)
    small.site.person()
    assert [(await small.read(who=who)).reason for who in ("ana", "ana", "bia", "caio")] == [
        "-", "person_limit", "-", "limit"]


async def test_a_read_under_way_stops_at_the_last_question(rig):
    rig.site.person()
    rig.site.person("many-stars", 8, after=300)
    for n in range(12):
        await rig.read(who=f"w{n}")
    assert await rig.read("many-stars", who="x") == ProfileRead(True, 8, "", True, None, "limit", 5)
    assert len(rig.site.requests) == 41


async def test_a_person_has_a_ceiling_of_reads_an_hour(rig):
    rig.site.person()
    for _ in range(4):
        assert (await rig.read(who="ana")).reason == "-"
        rig.now += 60
    assert await rig.read(who="ana") == ProfileRead(reason="person_limit")
    assert (await rig.read(who="bia")).reason == "-"
    assert (await rig.read()).reason == "-"                                      # the staff's is nobody's
    rig.now += 3600 - 4 * 60
    assert [(await rig.read(who="ana")).reason for _ in range(2)] == ["-", "person_limit"]      # the first is an hour old
    rig.now += 7200
    await rig.read(who="bia")
    assert set(rig.reader._reads) == {"bia"}, "somebody who stopped asking is not kept"


async def test_whose_read_it_is_has_no_default(rig):
    """Left out in silence, one person would have no ceiling. A digest that came out as ``None`` is somebody."""
    rig.site.person()
    with pytest.raises(TypeError, match="who"):
        await rig.reader.read(LOGIN)
    assert [(await rig.read(who=None)).reason for _ in range(5)] == ["-"] * 4 + ["person_limit"]
    assert [(await rig.read(who="")).reason for _ in range(6)] == ["-"] * 6, "what the staff asks is nobody's"


async def test_two_reads_under_way_keep_their_questions_for_each_other():
    """Five are left and each read takes three: only one starts, although neither has asked anything yet."""
    pair = Rig(all_per_hour=5)
    pair.site.person()
    got = await asyncio.gather(pair.read(who="a"), pair.read(who="b"))
    assert sorted(one.reason for one in got) == ["-", "limit"] and len(pair.site.requests) == 3
    whole = Rig(all_per_hour=6)
    whole.site.person()
    assert [one.reason for one in await asyncio.gather(whole.read(who="a"), whole.read(who="b"))] == ["-", "-"]


async def test_a_read_under_way_keeps_only_the_questions_it_still_has_to_ask():
    """Six in the hour: the first read has asked its three, and waits. The other three are for somebody else."""
    pair = Rig(all_per_hour=6)
    pair.site.person()
    pair.site.person("bia-example", 8)
    pair.site.instead = lambda path: answer(200, data=b"[", endless=lambda: None) \
        if path.startswith(f"/users/{LOGIN}/starred") else None
    first = asyncio.ensure_future(pair.read(who="a"))
    while len(pair.site.bodies) < 3:
        await asyncio.sleep(0)
    assert (await pair.read("bia-example", who="b")).reason == "-"
    first.cancel()
    with pytest.raises(asyncio.CancelledError):
        await first


@pytest.mark.parametrize("status, headers, shut", [
    (403, {"x_ratelimit_reset": str(int(WALL + 500 + 120))}, 120), (429, {"retry_after": "90"}, 90),
    (403, {"x_ratelimit_reset": str(int(WALL + 500 + 2)), "retry_after": "600"}, 600),
    (403, {"x_ratelimit_reset": "12"}, 60), (403, {"x_ratelimit_reset": str(int(WALL + 90_000))}, 3600),
    (429, {"retry_after": "999999"}, 3600), (403, {}, 300), (403, {"x_ratelimit_reset": "soon"}, 300),
    (403, {"retry_after": "-7"}, 60), (429, {"retry_after": "9" * 400}, 300),
    (403, {"x_ratelimit_reset": "9" * 400, "retry_after": "90"}, 90)],
    ids=["the hour", "the wait", "the later of the two", "a past hour", "too far", "too long", "none", "no number",
         "a wait below zero", "a wait that no clock holds", "an hour that no clock holds"])
async def test_the_sites_own_limit_closes_the_reader(rig, status, headers, shut):
    rig.site.person()
    rig.site.instead = lambda path: answer(status, **headers)
    assert (await rig.read()).reason == "limit"
    rig.site.instead = lambda path: None
    rig.now += shut - 1
    assert await rig.read() == ProfileRead(reason="limit")
    rig.now += 1
    assert (await rig.read()).reason == "-"


async def test_the_sites_last_answer_counts_and_is_the_last(rig):
    rig.site.person(bio="dev")
    rig.site.instead = lambda path: answer(204, x_ratelimit_remaining="0", retry_after="600") \
        if "/following/" in path else None
    assert await rig.read() == ProfileRead(True, 7, "dev", True, None, "limit", 2)


async def test_a_short_wait_never_shortens_a_long_one(rig):
    waits = iter(["3600", "60"])
    rig.site.instead = lambda path: answer(429, retry_after=next(waits))
    await asyncio.gather(rig.read(who="a"), rig.read(who="b"))
    rig.now += 3599
    assert (await rig.read()).reason == "limit" and len(rig.site.requests) == 2


# ── what it tells ────────────────────────────────────────────────────────────────────────────────

async def test_a_person_is_in_no_repr_and_in_no_line_of_this_library(rig, caplog):
    caplog.set_level(logging.DEBUG)
    rig.site.person(bio="I am Ana", number=70_707)
    seen = [await rig.read(who="digest-w"), await rig.read("a/b")]
    for make, _ in BAD.values():
        rig.site.instead = lambda path, make=make: make()
        rig.now += 3600
        seen.append(await rig.read())
    told = repr(seen) + repr(rig.reader) + repr(p._NotRead("login"))
    assert not [word for word in (LOGIN, "I am Ana", "70707", "digest-w") if word in told]
    assert [record for record in caplog.records if record.name.startswith("cogno")] == []
    # the client has a line of its own, with the address: what LOGGING.md tells a host to turn down
    assert {record.name for record in caplog.records if LOGIN in record.getMessage()} == {"httpx"}


REASONS = {"login", "person_limit", "limit", "redirect", "refused", "encoded", "too_big", "malformed", "timeout"}


def test_the_words_of_a_reason_are_closed_and_documented():
    source = Path(p.__file__).read_text(encoding="utf-8")
    raised = [node for node in ast.walk(ast.parse(source)) if isinstance(node, ast.Call)
              and isinstance(node.func, ast.Name) and node.func.id == "_NotRead"]
    words = set(itertools.chain.from_iterable(re.findall(r"'(\w+)'", ast.unparse(node.args[0])) for node in raised))
    assert words | {"timeout"} == REASONS
    for text in (ProfileRead.__doc__, (ROOT / "docs" / "WEB_TOOLS.md").read_text(encoding="utf-8")):
        assert {word for word in REASONS if f"`{word}`" in text} == REASONS


def test_the_library_does_not_need_it_and_the_import_names_the_extra():
    code = ("import sys, cogno_cortex; assert 'cogno_cortex.public_profile' not in sys.modules\n"
            "sys.modules['httpx'] = None\n"
            "try: import cogno_cortex.public_profile\n"
            "except ImportError as exc: assert 'cogno-cortex[web]' in str(exc)\n"
            "else: raise AssertionError")
    subprocess.run([sys.executable, "-c", code], check=True, cwd=ROOT, env={"PYTHONPATH": str(ROOT)})
