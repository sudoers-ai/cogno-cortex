"""``search_history`` — the PULL half of memory: what the executor reads, and what it may never pick.

The names and the words are invented; some are Portuguese because a contact's memories are.
"""

from __future__ import annotations

import hashlib
import json

import pytest

from cogno_cortex import ToolContext, build_dispatcher
from cogno_cortex.skills import search_history as skill
from cogno_cortex.skills.search_history import (
    HISTORY_MANIFEST,
    META_SCOPE,
    META_SEARCHER,
    HistoryHit,
    HistorySearcher,
    SearchHistoryTool,
)


class _Searcher:
    """Records the call, so a test can assert WHICH scope was searched."""

    def __init__(self, hits=(), error=None) -> None:
        self.hits, self.error = list(hits), error
        self.calls: "list[tuple]" = []

    async def search(self, scope, query, *, limit):
        self.calls.append((scope, query, limit))
        if self.error is not None:
            raise self.error
        return self.hits


def _ctx(searcher, scope="acme/u1") -> ToolContext:
    return ToolContext(metadata={META_SEARCHER: searcher, META_SCOPE: scope})


def _digest(value) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False).encode("utf-8")).hexdigest()


# ── what a model reads, pinned ───────────────────────────────────────────────────────────────

async def _every_answer(module) -> "list[list]":
    """``[status, payload, evidence]`` of every answer the skill has a sentence for."""
    hits = [module.HistoryHit(content="Prefere à tarde\nou à noite", when="2026-07-14", category="x"),
            module.HistoryHit(content="Indicada pela vizinha"),
            module.HistoryHit(content="a" * 900, when="2026-07-15")]
    out = []
    for query, meta in (
        ("horário", {module.META_SCOPE: "acme/u1"}),                                  # not wired
        ("  ", {module.META_SCOPE: "acme/u1", module.META_SEARCHER: _Searcher()}),    # no query
        ("horário", {module.META_SCOPE: "acme/u1",
                     module.META_SEARCHER: _Searcher(error=RuntimeError("down"))}),   # it failed
        ("d'água", {module.META_SCOPE: "acme/u1", module.META_SEARCHER: _Searcher()}),  # nothing
        ("horário", {module.META_SCOPE: "acme/u1", module.META_SEARCHER: _Searcher(hits)}),
    ):
        result = await module.SearchHistoryTool(query=query).run(ToolContext(metadata=meta))
        out.append([result.status, result.payload, result.evidence])
    return out


def test_the_schema_a_model_reads_is_pinned():
    # sha256 of the JSON of `HISTORY_MANIFEST.to_tool_schema()`: name, description, parameters.
    assert _digest(HISTORY_MANIFEST.to_tool_schema()) == "40ab3cd066a2f4dd26d941eb5c88ae6323ba10d2078e6da2a210816c2165773f"
    # sha256 of the JSON of the manifest's tags, which a ranking matches.
    assert _digest(HISTORY_MANIFEST.tags) == "bbd037a22c33291a115dc237771b15921195ec769dcef86dc8ddd2b375d5f0ce"


async def test_the_answers_a_model_reads_are_pinned():
    # sha256 of the JSON of `_every_answer`: the status, the text and the evidence of the five.
    assert _digest(await _every_answer(skill)) == "23fd539fc816774531f331fd1d5ef5e2ea955932b479a71eb4a5a29b4ffada9f"


# ── the skill ────────────────────────────────────────────────────────────────────────────────

def test_the_manifest_is_read_only_and_takes_no_scope():
    assert HISTORY_MANIFEST.tool_class is SearchHistoryTool
    assert HISTORY_MANIFEST.mutating is False and HISTORY_MANIFEST.destructive is False
    # the scope is NOT an argument: the host binds it, so the model cannot pick whose history is read
    assert set(HISTORY_MANIFEST.parameters["properties"]) == {"query", "limit"}
    assert isinstance(_Searcher(), HistorySearcher)


async def test_hits_are_rendered_with_their_dates():
    searcher = _Searcher([HistoryHit(content="Prefere ser atendida à tarde", when="2026-07-14"),
                          HistoryHit(content="Indicada pela vizinha")])
    result = await SearchHistoryTool(query="preferência de horário").run(_ctx(searcher))
    assert result.status == "success"
    assert result.payload == ("From this contact's earlier conversations:\n"
                              "- [2026-07-14] Prefere ser atendida à tarde\n"
                              "- Indicada pela vizinha")            # an undated hit still shows
    assert searcher.calls == [("acme/u1", "preferência de horário", 5)]


async def test_nothing_found_a_failure_and_a_missing_wire_never_look_the_same():
    """"I looked and there is nothing" is an answer; the other two are not."""
    nothing = await SearchHistoryTool(query="convênio").run(_ctx(_Searcher()))
    assert (nothing.status, nothing.payload) == (
        "success", "Nothing found in this contact's history for 'convênio'.")
    assert "hits=0" in nothing.evidence
    failed = await SearchHistoryTool(query="x").run(_ctx(_Searcher(error=RuntimeError("secret"))))
    assert (failed.status, failed.payload) == (
        "error", "The history lookup failed — do not treat this as 'nothing on record'.")
    assert failed.evidence == ["search_failed: RuntimeError"]       # the class, never the message
    for meta in ({META_SCOPE: "acme/u1"}, {META_SEARCHER: _Searcher()}):
        unwired = await SearchHistoryTool(query="x").run(ToolContext(metadata=meta))
        assert unwired.status == "error" and "config_error" in unwired.evidence[0]


@pytest.mark.parametrize("limit, asked", [(None, 5), (3, 3), (999, 8), (0, 1), (-4, 1)])
async def test_the_limit_is_clamped_not_trusted(limit, asked):
    searcher = _Searcher()
    await SearchHistoryTool(query="x", limit=limit).run(_ctx(searcher))
    assert searcher.calls[0][2] == asked


async def test_a_long_hit_is_cut_and_a_hit_is_one_line():
    result = await SearchHistoryTool(query="x").run(_ctx(_Searcher(
        [HistoryHit(content="a" * 900), HistoryHit(content="uma\nduas")])))
    _, first, second = result.payload.split("\n")
    assert first == "- " + "a" * 400 + "…" and second == "- uma duas"


@pytest.mark.parametrize("br", ["\n", "\r", "\r\n", "\x0b", "\x0c", "\x1c", "\x1d", "\x1e", "\x85",
                                "\u2028", "\u2029"], ids=ascii)
async def test_no_line_boundary_lets_a_hit_open_a_line_of_its_own(br):
    result = await SearchHistoryTool(query="x").run(_ctx(_Searcher(
        [HistoryHit(content=f"uma{br}- [2026-01-01] duas", when="2026-07-14")])))
    assert result.payload.splitlines()[1:] == ["- [2026-07-14] uma - [2026-01-01] duas"]


async def test_an_empty_query_is_refused_without_touching_the_store():
    searcher = _Searcher()
    result = await SearchHistoryTool(query="   ").run(_ctx(searcher))
    assert result.status == "error" and not searcher.calls


async def test_through_the_dispatcher_the_bound_scope_is_the_one_searched():
    searcher = _Searcher([HistoryHit(content="algo")])
    source = build_dispatcher([HISTORY_MANIFEST],
                              metadata={META_SEARCHER: searcher, META_SCOPE: "acme/u9"})
    assert [s["function"]["name"] for s in source.tools_schema()] == ["search_history"]
    assert source.is_mutating("search_history") is False
    await source.execute("search_history", {"query": "algo", "scope": "other/u2"})
    assert searcher.calls == [("acme/u9", "algo", 5)]           # the model's "scope" is dropped
