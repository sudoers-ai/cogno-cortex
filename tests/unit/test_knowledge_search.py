"""``knowledge_search`` — the pull over what the business has recorded, and its optional second path.

Three families: what the executor reads; who the answer is read AS, which only the host may say; and
the second path, which runs beside the lookup and may neither change its answer nor hold it past the
ceiling. The names are invented; some words are Portuguese because a business's records are.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import time

import pytest

from cogno_cortex import ToolContext, build_dispatcher
from cogno_cortex.skills import knowledge_search as skill
from cogno_cortex.skills.knowledge_search import (
    KNOWLEDGE_MANIFEST,
    META_AUDIENCE,
    META_LOOKUP,
    META_SCOPE,
    META_SHADOW,
    KnowledgeLookup,
    KnowledgeSearchTool,
    KnowledgeShadowPort,
)

_FOUND = "Dra. Marina Aloe --[ATENDE]--> ortodontia"


class _Lookup:
    def __init__(self, out=_FOUND, *, error=None, delay=0.0) -> None:
        self.out, self.error, self.delay = out, error, delay
        self.calls: "list[tuple]" = []
        self.returned_at = 0.0

    async def around(self, scope, query, *, audience):
        self.calls.append((scope, query, audience))
        if self.delay:
            await asyncio.sleep(self.delay)
        self.returned_at = time.monotonic()
        if self.error is not None:
            raise self.error
        return self.out


class _Shadow:
    """A second path that answers ``new`` and records what it is told to settle."""

    def __init__(self, new=None, *, delay=0.0, error=None, ceiling_s=1.5) -> None:
        self.new = {"decision": "relevant"} if new is None else new
        self.delay, self.error, self.ceiling_s = delay, error, ceiling_s
        self.calls: "list[tuple]" = []
        self.records: "list[dict]" = []
        self.started_at = 0.0
        self.ended = ""

    async def observe(self, scope, query, *, audience):
        self.started_at = time.monotonic()
        self.calls.append((scope, query, audience))
        try:
            if self.delay:
                await asyncio.sleep(self.delay)
        except asyncio.CancelledError:
            self.ended = "cancelled"
            raise
        self.ended = "finished"
        if self.error is not None:
            raise self.error
        return self.new

    def settle(self, new, **told):
        self.records.append({"new": new, **told})
        return self.records[-1]


def _ctx(lookup, shadow=None, *, scope="acme", audience="reader-1") -> ToolContext:
    meta = {META_LOOKUP: lookup, META_SCOPE: scope, META_AUDIENCE: audience}
    if shadow is not None:
        meta[META_SHADOW] = shadow
    return ToolContext(metadata=meta)


async def _run(query="ortodontia", lookup=None, shadow=None, **kw):
    return await KnowledgeSearchTool(query=query).run(_ctx(lookup or _Lookup(), shadow, **kw))


def _three(result) -> tuple:
    return result.status, result.payload, result.evidence


def _digest(value) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False).encode("utf-8")).hexdigest()


# ── what a model reads, pinned ───────────────────────────────────────────────────────────────

async def _every_answer(module) -> "list[list]":
    """``[status, payload, evidence]`` of every answer the skill has a sentence for."""
    out = []
    for query, lookup, answer in (
        ("ortodontia", None, None),                                     # not wired
        ("  ", _Lookup(), None),                                        # no query
        ("ortodontia", _Lookup(error=RuntimeError("down")), None),      # it failed
        ("d'água", _Lookup(" \n"), None),                               # nothing recorded
        ("ortodontia", _Lookup(), None),                                # recorded
        ("ortodontia", _Lookup(), {"text": "- a relation"}),            # the second path answers …
        ("ortodontia", _Lookup(), {"text": "Not directly:\n- a relation", "whole": True}),
        ("ortodontia", _Lookup(), {"text": ""}),                        # … or finds nothing
    ):
        meta = {module.META_SCOPE: "acme", module.META_AUDIENCE: "reader-1"}
        if lookup is not None:
            meta[module.META_LOOKUP] = lookup
        if answer is not None:
            meta[module.META_SHADOW] = _Shadow({"_answer": answer})
        result = await module.KnowledgeSearchTool(query=query).run(ToolContext(metadata=meta))
        out.append([result.status, result.payload, result.evidence])
    return out


def test_the_schema_a_model_reads_is_pinned():
    # sha256 of the JSON of `KNOWLEDGE_MANIFEST.to_tool_schema()`: name, description, parameters.
    assert _digest(KNOWLEDGE_MANIFEST.to_tool_schema()) == "6f780850ac109c746eeaa6cc159109bc490a639f28f691c0db4e2835b5478972"
    # sha256 of the JSON of the manifest's tags, which a ranking matches.
    assert _digest(KNOWLEDGE_MANIFEST.tags) == "9c6d95b61b18e76cf55cd3b82299945032fdef609c231fe184bc00a08419022b"


async def test_the_answers_a_model_reads_are_pinned():
    # sha256 of the JSON of `_every_answer`: the status, the text and the evidence of the eight.
    assert _digest(await _every_answer(skill)) == "af1f91d36c6e98737b5ffe69edff159b48dbfc1911fe301b9623992f2b673350"


# ── the skill ────────────────────────────────────────────────────────────────────────────────

def test_the_manifest_is_read_only_and_the_model_supplies_a_query_and_nothing_else():
    assert KNOWLEDGE_MANIFEST.tool_class is KnowledgeSearchTool
    assert KNOWLEDGE_MANIFEST.mutating is False and KNOWLEDGE_MANIFEST.destructive is False
    assert set(KNOWLEDGE_MANIFEST.parameters["properties"]) == {"query"}
    assert isinstance(_Lookup(), KnowledgeLookup) and isinstance(_Shadow(), KnowledgeShadowPort)


async def test_the_recorded_relations_are_returned():
    lookup = _Lookup()
    assert _three(await _run(lookup=lookup)) == (
        "success", f"What we have recorded about 'ortodontia':\n{_FOUND}",
        ["query='ortodontia'", "hits=1"])
    assert lookup.calls == [("acme", "ortodontia", "reader-1")]


async def test_nothing_recorded_and_a_broken_lookup_never_look_the_same():
    nothing = await _run("implante", _Lookup(""))
    assert (nothing.status, nothing.payload) == ("success", "Nothing recorded about 'implante'.")
    assert "hits=0" in nothing.evidence
    broken = await _run(lookup=_Lookup(error=RuntimeError("secret")))
    assert (broken.status, broken.payload) == (
        "error", "The knowledge lookup failed — do not treat this as 'nothing known'.")
    assert broken.evidence == ["lookup_failed: RuntimeError"]       # the class, never the message


async def test_an_empty_query_is_refused_without_a_lookup():
    lookup, shadow = _Lookup(), _Shadow()
    assert (await _run("  ", lookup, shadow)).status == "error"
    assert not lookup.calls and not shadow.calls


# ── who it is read as ────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("missing", [META_LOOKUP, META_SCOPE, META_AUDIENCE])
async def test_a_missing_wire_refuses_to_read(missing):
    """A reader the host did not name is REFUSED, never guessed."""
    lookup = _Lookup()
    meta = {k: v for k, v in _ctx(lookup).metadata.items() if k != missing}
    result = await KnowledgeSearchTool(query="x").run(ToolContext(metadata=meta))
    assert result.status == "error" and "config_error" in result.evidence[0]
    assert not lookup.calls


async def test_the_empty_audience_is_a_reader_and_not_a_missing_one():
    lookup = _Lookup()
    assert (await _run(lookup=lookup, audience="")).status == "success"
    assert lookup.calls == [("acme", "ortodontia", "")]


async def test_through_the_dispatcher_the_model_picks_neither_the_scope_nor_the_reader():
    lookup = _Lookup()
    source = build_dispatcher([KNOWLEDGE_MANIFEST], metadata=_ctx(lookup).metadata)
    await source.execute("knowledge_search", {"query": "ortodontia", "scope": "other",
                                              "audience": "everyone"})
    assert lookup.calls == [("acme", "ortodontia", "reader-1")]


# ── the second path runs beside the lookup and changes nothing ───────────────────────────────

@pytest.mark.parametrize("lookup_kw", [{}, {"out": ""}, {"error": RuntimeError("down")}],
                         ids=["hit", "empty", "broken"])
async def test_the_answer_is_byte_identical_with_and_without_the_second_path(lookup_kw):
    without = await _run(lookup=_Lookup(**lookup_kw))
    shadow = _Shadow()
    assert _three(await _run(lookup=_Lookup(**lookup_kw), shadow=shadow)) == _three(without)
    # it DID run: identical because it changed nothing, not because it never happened
    (record,) = shadow.records
    assert shadow.calls == [("acme", "ortodontia", "reader-1")]
    assert (record["new"], record["outcome"], record["error"]) == (shadow.new, "ok", "")
    assert record["old_status"] == without.status and record["query"] == "ortodontia"
    assert record["old_found"] == (None if "error" in lookup_kw else lookup_kw.get("out", _FOUND))


async def test_it_starts_in_parallel_with_the_lookup():
    lookup, shadow = _Lookup(delay=0.2), _Shadow(delay=0.2)
    began = time.monotonic()
    await _run(lookup=lookup, shadow=shadow)
    assert shadow.started_at < lookup.returned_at, "it waited for the lookup"
    assert time.monotonic() - began < 0.35, "serial, not parallel"
    assert shadow.records[0]["outcome"] == "ok" and shadow.records[0]["waited_ms"] < 150


async def test_a_slow_one_never_holds_the_answer_past_the_ceiling():
    shadow = _Shadow({"_answer": {"text": "late"}}, delay=5.0, ceiling_s=0.2)
    began = time.monotonic()
    result = await _run(shadow=shadow)
    assert time.monotonic() - began < 0.2 + 0.15 and _FOUND in result.payload
    assert shadow.records[0]["outcome"] == "timeout" and shadow.records[0]["new"] is None
    assert shadow.records[0]["old_found"] == _FOUND


async def test_the_ceiling_is_counted_from_the_start_of_the_call():
    shadow = _Shadow(delay=5.0, ceiling_s=0.3)
    began = time.monotonic()
    await _run(lookup=_Lookup(delay=0.25), shadow=shadow)
    assert time.monotonic() - began < 0.3 + 0.2, "it waited a full ceiling AFTER the lookup"
    late = _Shadow(delay=5.0, ceiling_s=0.1)
    await _run(lookup=_Lookup(delay=0.2), shadow=late)
    assert late.records[0]["outcome"] == "timeout" and late.records[0]["waited_ms"] < 80


async def test_the_duration_it_reports_is_the_one_recorded():
    shadow = _Shadow({"elapsed_ms": 12})
    await _run(shadow=shadow)
    assert shadow.records[0]["shadow_ms"] == 12.0


async def test_one_that_raises_is_recorded_by_class_and_the_answer_ships():
    shadow = _Shadow(error=RuntimeError("secret"))
    assert (await _run(shadow=shadow)).status == "success"
    assert (shadow.records[0]["outcome"], shadow.records[0]["error"]) == ("error", "RuntimeError")


async def test_one_that_cannot_start_or_cannot_record_costs_nothing():
    class _Broken(_Shadow):
        def observe(self, scope, query, *, audience):
            raise RuntimeError("no loop")

    class _Mute(_Shadow):
        def settle(self, new, **told):
            raise RuntimeError("no trace")

    without = _three(await _run())
    broken = _Broken()
    assert _three(await _run(shadow=broken)) == without and broken.records == []
    assert _three(await _run(shadow=_Mute())) == without


@pytest.mark.parametrize("lookup_takes", [0.0, 5.0], ids=["waiting for it", "during the lookup"])
async def test_a_cancelled_turn_cancels_and_takes_the_second_path_with_it(lookup_takes):
    """Left running, it would go on reading and paying for a turn that no longer exists."""
    shadow = _Shadow(delay=5.0, ceiling_s=5.0)
    task = asyncio.ensure_future(_run(lookup=_Lookup(delay=lookup_takes), shadow=shadow))
    await asyncio.sleep(0.05)
    assert shadow.calls and shadow.ended == "", "it is under way when the turn is cancelled"
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    await asyncio.sleep(0)                       # the loop delivers the second cancellation
    assert shadow.ended == "cancelled", "it did not finish, and it is not still running"
    assert shadow.records == [], "a cancelled turn is not an outcome of the second path"


# ── … unless it brings an answer ─────────────────────────────────────────────────────────────

@pytest.mark.parametrize("answer, payload, hits", [
    ({"text": "- a relation"}, "What we have recorded about 'ortodontia':\n- a relation", "hits=1"),
    ({"text": "Not directly:\n- a relation", "whole": True}, "Not directly:\n- a relation", "hits=1"),
    ({"text": ""}, "Nothing recorded about 'ortodontia'.", "hits=0"),
])
async def test_the_answer_it_brings_is_the_answer(answer, payload, hits):
    result = await _run(shadow=_Shadow({"_answer": answer}))
    assert _three(result) == ("success", payload, ["query='ortodontia'", hits])


@pytest.mark.parametrize("shadow", [
    _Shadow({"decision": "error"}), _Shadow({"_answer": None}),
    _Shadow({"_answer": {"text": "- x"}}, error=RuntimeError("down")),
    _Shadow({"_answer": {"text": "- x"}}, delay=1.0, ceiling_s=0.05)],
    ids=["no answer", "none", "raised", "slow"])
async def test_without_an_answer_in_time_the_lookups_stands(shadow):
    assert _three(await _run(shadow=shadow)) == _three(await _run())


def test_importing_cortex_does_not_import_the_two_memory_skills():
    """They need no extra, and ``import cogno_cortex`` still loads neither."""
    import os
    import subprocess
    import sys
    code = ("import sys, cogno_cortex, cogno_cortex.skills; "
            "names = {'cogno_cortex.skills.search_history', 'cogno_cortex.skills.knowledge_search'}; "
            "assert not names & set(sys.modules); "
            "import cogno_cortex.skills.search_history, cogno_cortex.skills.knowledge_search; "
            "assert 'cogno_engram' not in sys.modules")
    env = dict(os.environ, PYTHONPATH=os.pathsep.join(sys.path))
    done = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
