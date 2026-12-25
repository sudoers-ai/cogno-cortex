"""The Brave provider over ``httpx.MockTransport`` (no network), the daily allowance over an injected
store, the key probe, and the log lines. Queries, keys and pages are invented."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import time
from datetime import date

import httpx
import pytest

from cogno_cortex import ToolContext
from cogno_cortex.skills import web_search_provider as module_under_test
from cogno_cortex.skills.web_search import (
    META_WEB_SEARCH_ACCESS,
    FakeSearchProvider,
    SearchProvider,
    SearchQuotaExceeded,
    WebSearchAccess,
    WebSearchTool,
)
from cogno_cortex.skills.web_search_provider import (
    BRAVE_ENDPOINT,
    BRAVE_INVALID_TOKEN_CODE,
    PROBE_QUERY,
    BraveSearchProvider,
    DailySearchQuota,
    PersistedSearchQuota,
    QuotaSearchProvider,
    build_provider,
    probe_brave_key,
)

LOGGER = "cogno_cortex.skills.web_search_provider"
KEY = "test-key-QX7"
SENTINEL = "zylophrastic ferry query"
STORE_SAID = "the store quoted the row: ninth-vellum"
DAY = 1_790_000_000.0                            # an instant; its UTC day is what matters
UTC_DAY = date(2026, 9, 21)

RESULTS = [
    {"title": "Lumen <strong>Harbor</strong> ferry", "url": "https://ferry.example/t",
     "description": "Departs at <strong>07:40</strong>.\n Every  day."},
    {"title": "Fares", "url": "https://ferry.example/f", "description": "12 tokens"},
    "not-a-dict",
    {"title": "", "url": "javascript:alert(1)", "description": "dropped by the skill"},
    {"url": "https://ferry.example/n"}]


def _transport(status=200, body=None, seen=None):
    def handler(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        return httpx.Response(status, json=body if body is not None else {"web": {"results": RESULTS}})
    return httpx.MockTransport(handler)


class Clock:
    def __init__(self, t: float = DAY) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t


class _Store:
    """An allowance's store: one atomic take per (tenant, day)."""

    def __init__(self) -> None:
        self.rows: "dict[tuple, int]" = {}

    async def take(self, tenant_id, utc_day, max_per_day):
        used = self.rows.get((tenant_id, utc_day), 0)
        if used >= max_per_day:
            return False
        self.rows[(tenant_id, utc_day)] = used + 1
        return True


class _Boom(RuntimeError):
    pass


class _DeadStore:
    def __init__(self) -> None:
        self.calls = 0

    async def take(self, *a):
        self.calls += 1
        raise _Boom(STORE_SAID)


# ── what a model reads, pinned ───────────────────────────────────────────────────────────────

async def _every_answer(module) -> "list[list]":
    """``[status, payload, evidence]`` the skill gives over this module's provider."""
    spent = module.DailySearchQuota(0)
    out = []
    for provider in (
        module.BraveSearchProvider(KEY, transport=_transport()),
        module.BraveSearchProvider(KEY, transport=_transport(body={})),
        module.BraveSearchProvider(KEY, transport=_transport(status=500)),
        module.QuotaSearchProvider(FakeSearchProvider(), spent, "acme"),
    ):
        context = ToolContext(metadata={META_WEB_SEARCH_ACCESS: WebSearchAccess(provider=provider)})
        result = await WebSearchTool(query="lumen harbor ferry").run(context)
        out.append([result.status, result.payload, result.evidence])
    return out


async def test_the_answers_a_model_reads_are_pinned():
    # sha256 of the JSON of `_every_answer`: results, no result, a failed request, a spent day.
    answers = await _every_answer(module_under_test)
    assert "1. Lumen Harbor ferry\n   URL: https://ferry.example/t\n   Departs at 07:40. Every day." \
        in answers[0][1]
    digest = hashlib.sha256(json.dumps(answers, ensure_ascii=False).encode("utf-8")).hexdigest()
    assert digest == "94ebe8a4aeb98b258101be04c945a1d8791c34bcd1fc085eed147df2ca5c9b34"


# ── the provider ─────────────────────────────────────────────────────────────────────────────

async def test_the_request_carries_the_key_in_the_header_and_the_query_as_q():
    seen: list = []
    provider = BraveSearchProvider(KEY, transport=_transport(seen=seen))
    assert isinstance(provider, SearchProvider)
    hits = await provider.search("lumen harbor ferry", 2)
    (request,) = seen
    assert str(request.url).startswith(BRAVE_ENDPOINT)
    assert request.url.params["q"] == "lumen harbor ferry" and request.url.params["count"] == "2"
    assert request.headers["X-Subscription-Token"] == KEY and KEY not in str(request.url)
    assert [h.title for h in hits] == ["Lumen Harbor ferry", "Fares"]           # tags stripped
    assert hits[0].snippet == "Departs at 07:40. Every day." and hits[0].url == "https://ferry.example/t"


@pytest.mark.parametrize("status", [401, 429, 500])
async def test_a_failed_request_raises_once_and_logs_no_query(status, caplog):
    seen: list = []
    provider = BraveSearchProvider(KEY, transport=_transport(status=status, seen=seen))
    with caplog.at_level(logging.DEBUG, logger=LOGGER):
        with pytest.raises(httpx.HTTPStatusError):
            await provider.search(SENTINEL, 5)
    assert len(seen) == 1                                                        # ONE attempt
    (record,) = [r for r in caplog.records if r.name == LOGGER]
    assert record.getMessage() == (f"event=web_search_provider_failed provider=brave status={status} "
                                   "error=HTTPStatusError")


async def test_a_transport_error_raises_and_logs_its_class(caplog):
    def boom(request):
        raise httpx.ConnectTimeout("connect timed out to secret-detail")
    provider = BraveSearchProvider(KEY, transport=httpx.MockTransport(boom))
    with caplog.at_level(logging.DEBUG, logger=LOGGER):
        with pytest.raises(httpx.ConnectTimeout):
            await provider.search(SENTINEL, 5)
    text = " ".join(r.getMessage() for r in caplog.records)
    assert "status=- error=ConnectTimeout" in text and "secret-detail" not in text


class _Trickle(httpx.AsyncByteStream):
    """A body that keeps arriving, a little at a time: no phase of the request is ever slow."""

    def __init__(self) -> None:
        self.closed = False

    async def __aiter__(self):
        for _ in range(200):
            await asyncio.sleep(0.01)
            yield b" "
        yield b"{}"

    async def aclose(self) -> None:
        self.closed = True


async def test_the_timeout_is_of_the_WHOLE_request_and_not_of_each_phase(caplog):
    body = _Trickle()
    transport = httpx.MockTransport(lambda request: httpx.Response(200, stream=body))
    began = time.monotonic()
    with caplog.at_level(logging.DEBUG, logger=LOGGER):
        with pytest.raises(httpx.TimeoutException):
            await BraveSearchProvider(KEY, timeout_s=0.1, transport=transport).search(SENTINEL, 5)
        assert await probe_brave_key(KEY, timeout_s=0.1, transport=transport) is True
    assert time.monotonic() - began < 1.5 and body.closed
    assert [r.getMessage() for r in caplog.records if r.name == LOGGER] == [
        "event=web_search_provider_failed provider=brave status=- error=TimeoutException",
        "event=byok_probe_error provider=brave error=TimeoutException"]


@pytest.mark.parametrize("ask", [
    lambda transport: BraveSearchProvider(KEY, transport=transport).search("lumen", 1),
    lambda transport: probe_brave_key(KEY, transport=transport)], ids=["search", "probe"])
async def test_a_cancellation_that_arrives_WITH_the_answer_is_not_swallowed(ask):
    """The answer and the cancellation land in the same pass of the loop. The answer must not win: a
    caller that was told to stop would go on, and nobody cancels it twice. Mutation:
    ``asyncio.wait_for`` around the call, which before Python 3.12 returns the finished answer and
    drops the cancellation."""
    asked, answer = asyncio.Event(), asyncio.get_running_loop().create_future()

    async def handler(request: httpx.Request) -> httpx.Response:
        asked.set()
        return await answer

    turn = asyncio.create_task(ask(httpx.MockTransport(handler)))
    await asyncio.wait_for(asked.wait(), 5)
    answer.set_result(httpx.Response(200, json={"web": {"results": RESULTS}}))
    turn.cancel()
    with pytest.raises(asyncio.CancelledError):
        await turn
    assert turn.cancelled()


async def test_the_key_goes_to_the_endpoint_and_never_through_a_proxy_of_the_environment(monkeypatch):
    """Mutation: without ``trust_env=False`` the client sends the request, and the key in it, to
    whatever proxy the process's environment names."""
    for name in ("NO_PROXY", "no_proxy"):
        monkeypatch.delenv(name, raising=False)
    for name in ("HTTPS_PROXY", "https_proxy", "ALL_PROXY", "all_proxy"):
        monkeypatch.setenv(name, "http://proxy.example:3128")
    proxies: "dict[int, object]" = {}
    used: "list[object]" = []
    real = httpx.AsyncHTTPTransport.__init__

    def built(self, *args, **kw):
        proxies[id(self)] = kw.get("proxy")
        real(self, *args, **kw)

    async def answered(self, request):
        used.append(proxies[id(self)])
        return httpx.Response(200, json={}, request=request)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "__init__", built)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", answered)
    async with httpx.AsyncClient() as control:
        await control.get(BRAVE_ENDPOINT)
    assert used.pop() is not None, "else the environment above names no proxy at all"
    await BraveSearchProvider(KEY).search("lumen", 1)
    assert await probe_brave_key(KEY) is True
    assert used == [None, None]


async def test_with_the_root_at_INFO_only_the_http_client_writes_the_query(caplog):
    """What ``LOGGING.md`` tells a host: this library's lines never carry it, ``httpx``'s own does
    until its logger is raised, and the key is in neither."""
    caplog.set_level(logging.INFO)
    caplog.set_level(logging.INFO, logger="httpx")
    provider = BraveSearchProvider(KEY, transport=_transport(status=500))
    query = SENTINEL.split()[0]
    with pytest.raises(httpx.HTTPStatusError):
        await provider.search(query, 5)
    assert {r.name for r in caplog.records if query in r.getMessage()} == {"httpx"}
    assert LOGGER in {r.name for r in caplog.records} and KEY not in caplog.text
    caplog.clear()
    caplog.set_level(logging.WARNING, logger="httpx")
    with pytest.raises(httpx.HTTPStatusError):
        await provider.search(query, 5)
    assert caplog.records and query not in caplog.text and KEY not in caplog.text


@pytest.mark.parametrize("body", [{}, [], {"web": None}, {"web": {"results": "x"}}])
async def test_an_odd_payload_is_no_results_not_a_crash(body):
    assert await BraveSearchProvider(KEY, transport=_transport(body=body)).search("x", 3) == []


def test_the_key_never_appears_in_the_repr_and_a_blank_one_is_refused():
    assert KEY not in repr(BraveSearchProvider(KEY))
    with pytest.raises(ValueError):
        BraveSearchProvider("  ")


def test_build_provider_needs_a_known_name_and_a_key(caplog):
    assert isinstance(build_provider("brave", KEY), BraveSearchProvider)
    assert isinstance(build_provider(" BRAVE ", KEY), BraveSearchProvider)
    assert build_provider("brave", "") is None and build_provider("", KEY) is None
    assert not caplog.records
    assert build_provider("some-other-engine", KEY) is None
    assert "event=web_search_provider_unknown known=brave" in caplog.text
    assert "some-other-engine" not in caplog.text and KEY not in caplog.text


# ── the allowance ────────────────────────────────────────────────────────────────────────────

def test_the_count_is_per_tenant_and_per_utc_day():
    clock = Clock()
    quota = DailySearchQuota(2, clock=clock)
    assert quota.take("acme") and quota.take("acme") and not quota.take("acme")
    assert quota.used("acme") == 2 and quota.take("globex")
    clock.t += 86_400
    assert quota.used("acme") == 0 and quota.take("acme")                        # a new day
    assert DailySearchQuota(0).take("acme") is False
    for wrong in (-1, True, "3"):
        with pytest.raises(ValueError):
            DailySearchQuota(wrong)


async def test_over_a_store_a_second_instance_continues_the_day():
    """The restart: a new process builds a new allowance over the same store."""
    store, clock = _Store(), Clock()
    first = PersistedSearchQuota(store, 3, clock=clock)
    assert [await first.take("acme") for _ in range(2)] == [True, True]
    restarted = PersistedSearchQuota(store, 3, clock=clock)
    assert [await restarted.take("acme") for _ in range(3)] == [True, False, False]
    assert store.rows == {("acme", UTC_DAY): 3}, "a refused take counts nothing"
    clock.t += 86_400
    assert await restarted.take("acme") is True


async def test_a_zero_ceiling_takes_nothing_and_asks_nothing():
    dead = _DeadStore()
    assert await PersistedSearchQuota(dead, 0).take("acme") is False and dead.calls == 0
    for store, ceiling in ((dead, -1), (None, 3)):
        with pytest.raises(ValueError):
            PersistedSearchQuota(store, ceiling)


async def test_a_store_that_fails_does_not_refuse_and_one_line_says_so(caplog):
    store = _DeadStore()
    quota = PersistedSearchQuota(store, 2, clock=Clock())
    with caplog.at_level(logging.DEBUG, logger=LOGGER):
        answers = [await quota.take("acme") for _ in range(3)]
    # never refused by the outage, but BOUNDED: the units come from memory, under the same ceiling
    assert answers == [True, True, False] and store.calls == quota.unavailable == 3
    assert [r.getMessage() for r in caplog.records] == [
        "event=web_quota_store_unavailable tenant=acme error=_Boom"] * 3
    assert STORE_SAID not in caplog.text and all(r.exc_info is None for r in caplog.records)


async def test_the_hosts_own_notice_replaces_the_line(caplog):
    told: list = []
    quota = PersistedSearchQuota(_DeadStore(), 2, clock=Clock(),
                                 on_store_unavailable=lambda *a: told.append(a))
    with caplog.at_level(logging.DEBUG, logger=LOGGER):
        assert await quota.take("acme") is True
    ((tenant_id, exc),) = told
    assert tenant_id == "acme" and isinstance(exc, _Boom) and not caplog.records

    healthy = PersistedSearchQuota(_Store(), 2, on_store_unavailable=lambda *a: told.append(a))
    assert await healthy.take("acme") is True and healthy.unavailable == 0 and len(told) == 1


async def test_a_notice_that_raises_does_not_refuse_the_search():
    def notice(tenant_id, exc):
        raise RuntimeError("no trace")
    quota = PersistedSearchQuota(_DeadStore(), 1, clock=Clock(), on_store_unavailable=notice)
    assert [await quota.take("acme") for _ in range(2)] == [True, False]


@pytest.mark.parametrize("quota", [DailySearchQuota(1), PersistedSearchQuota(_Store(), 1)],
                         ids=["in memory", "over a store"])
async def test_the_wrapper_refuses_before_the_provider_and_logs_no_query(quota, caplog):
    inner = FakeSearchProvider()
    wrapped = QuotaSearchProvider(inner, quota, "acme")
    assert isinstance(wrapped, SearchProvider)
    await wrapped.search("a", 1)
    with caplog.at_level(logging.DEBUG, logger=LOGGER):
        with pytest.raises(SearchQuotaExceeded):
            await wrapped.search(SENTINEL, 1)
    assert inner.calls == [("a", 1)]
    assert "event=web_search_quota_exceeded tenant=acme max=1" in caplog.text
    assert SENTINEL not in caplog.text
    with pytest.raises(ValueError):
        QuotaSearchProvider(inner, quota, "")


# ── the key probe ────────────────────────────────────────────────────────────────────────────

async def test_the_probe_is_one_minimal_search_with_the_key_in_the_header_only():
    seen: list = []
    assert await probe_brave_key(KEY, transport=_transport(seen=seen)) is True
    (request,) = seen
    assert str(request.url).startswith(BRAVE_ENDPOINT)
    assert request.url.params["q"] == PROBE_QUERY and request.url.params["count"] == "1"
    assert request.headers["X-Subscription-Token"] == KEY and KEY not in str(request.url)


@pytest.mark.parametrize("status, body, valid", [
    (200, None, True), (401, None, False), (403, None, False),
    (422, {"error": {"code": BRAVE_INVALID_TOKEN_CODE}}, False),
    (422, {"error": {"code": "VALIDATION"}}, True), (422, ["not", "a", "dict"], True),
    (404, None, True), (429, None, True), (500, None, True)])
async def test_only_a_statement_about_the_key_makes_it_invalid(status, body, valid, caplog):
    with caplog.at_level(logging.DEBUG, logger=LOGGER):
        assert await probe_brave_key(KEY, transport=_transport(status, body)) is valid
    inconclusive = f"event=byok_probe_inconclusive provider=brave status={status}" in caplog.text
    assert inconclusive is (valid and status != 200) and KEY not in caplog.text


async def test_no_network_is_trusted_and_a_blank_key_is_not_asked_about(caplog):
    def boom(request):
        raise httpx.ConnectError(f"no route; header was {KEY}")
    with caplog.at_level(logging.DEBUG, logger=LOGGER):
        assert await probe_brave_key(KEY, transport=httpx.MockTransport(boom)) is True
    assert "event=byok_probe_error provider=brave error=ConnectError" in caplog.text
    assert KEY not in caplog.text
    seen: list = []
    assert await probe_brave_key("   ", transport=_transport(seen=seen)) is False and seen == []
