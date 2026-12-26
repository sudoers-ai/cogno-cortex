"""The second path of ``knowledge_search``: what it reads, what it decides, what it leaves."""

from __future__ import annotations

import asyncio
import contextvars
import re
from dataclasses import FrozenInstanceError, replace
from types import SimpleNamespace

import pytest
from cogno_engram.lexical import (DECISION_ERROR, DECISION_PARTIAL, SOURCE_GRAPH, SOURCE_MATERIAL, SOURCE_MEMORY,
                                  Candidate)

from cogno_cortex.documents import shadow as mod
from cogno_cortex.documents.shadow import (PHASE_ANCHORS, PHASE_EMBED, PHASE_NONE, PHASE_POOL, KnowledgeShadow,
                                           PhasedPool, ShadowClock, ShadowLimits, anchor_walk, answer_for,
                                           capped_material, describe_lookup, gather, is_question_echo,
                                           material_candidates, shadow_phase)

LIMITS = ShadowLimits(ceiling_s=2.0, nodes=3, walk_depth=1, baseline_nodes=1, memories=4, anchors=2, anchor_depth=1,
                      material_bytes=4000, candidates=20)
PARTIAL = "Nothing answers {query}; about it:"


# ── the numbers ──────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("change", [{"ceiling_s": -1}, {"ceiling_s": float("nan")}, {"ceiling_s": True}, {"ceiling_s": "2"},
                                    {"nodes": -1}, {"candidates": True}, {"anchors": 1.5}], ids=repr)
def test_a_limit_nobody_can_apply_is_refused(change):
    with pytest.raises(ValueError):
        replace(LIMITS, **change)
    assert replace(LIMITS, ceiling_s=0, anchors=0).anchors == 0
    with pytest.raises(FrozenInstanceError):
        LIMITS.nodes = 99  # type: ignore[misc]


# ── the clock ────────────────────────────────────────────────────────────────────────────────────

def on_a_clock(work):
    """Run ``work(clock)`` as the shadow's own task would, and leave this task without a clock."""
    clock = ShadowClock()

    def run():
        mod.SHADOW_CLOCK.set(clock)
        work(clock)
    contextvars.copy_context().run(run)
    return clock


def test_a_phase_is_marked_only_where_a_call_runs():
    shadow_phase(PHASE_EMBED)
    assert mod.SHADOW_CLOCK.get() is None
    assert on_a_clock(lambda clock: shadow_phase(PHASE_EMBED)).cut_in() == PHASE_EMBED
    assert on_a_clock(lambda clock: shadow_phase("invented")).cut_in() == PHASE_NONE


def test_a_walk_that_ends_goes_back_and_one_that_is_cut_stays():
    spent = {}

    def work(clock):
        clock.enter(PHASE_EMBED)
        with anchor_walk(spent):
            assert clock.phase == PHASE_ANCHORS and clock.anchor_total_ms(clock.anchor_t0 + 0.5) == 500.0
        assert clock.phase == PHASE_EMBED and clock.anchor_t0 is None
        with pytest.raises(asyncio.CancelledError), anchor_walk(spent):
            raise asyncio.CancelledError
        assert clock.cut_in() == PHASE_ANCHORS and clock.anchor_t0 is None

    clock = on_a_clock(work)
    assert spent["anchor_ms"] >= 0 and clock.anchor_total_ms() == round(clock.anchor_ms, 1)


def ticking(monkeypatch, *moments: float) -> None:
    """The module's clock, one of ``moments`` each time it is read."""
    left = iter(moments)
    monkeypatch.setattr(mod, "time", SimpleNamespace(monotonic=lambda: next(left)))


def test_the_time_of_the_walks_is_added_up(monkeypatch):
    ticking(monkeypatch, 10.0, 10.25, 20.0, 20.50044, 30.0, 30.125)
    outside = {"anchor_ms": 7.0}
    with anchor_walk(outside):
        pass
    assert outside == {"anchor_ms": 257.0}

    def work(clock):
        spent = {}
        with anchor_walk(spent):
            pass
        assert spent == {"anchor_ms": 500.4} and 500.4 < clock.anchor_ms < 500.5
        clock.anchor_t0 = 30.0 - 1.0
        assert clock.anchor_total_ms() == 1500.4
        assert clock.anchor_total_ms(29.123) == 623.4
    on_a_clock(work)


async def test_the_wait_for_a_connection_is_its_own_phase():
    seen = []

    class Lease:
        def __init__(self, fail): self.fail = fail

        async def __aenter__(self):
            seen.append(mod.SHADOW_CLOCK.get() and mod.SHADOW_CLOCK.get().phase)
            if self.fail:
                raise TimeoutError
            return "conn"

        async def __aexit__(self, *a): return False

    class Pool:
        size = 4
        def connection(self, fail=False): return Lease(fail)

    pool = PhasedPool(Pool())
    assert pool.size == 4
    with pytest.raises(AttributeError):
        PhasedPool.__new__(PhasedPool)._pool  # noqa: B018
    async with pool.connection() as conn:
        assert conn == "conn"
    clock = ShadowClock()
    clock.enter("query")
    token = mod.SHADOW_CLOCK.set(clock)
    async with pool.connection():
        assert clock.phase == "query"
    with pytest.raises(TimeoutError):
        async with pool.connection(fail=True):
            pass  # pragma: no cover
    mod.SHADOW_CLOCK.reset(token)
    assert clock.cut_in() == PHASE_POOL and seen == [None, PHASE_POOL, PHASE_POOL]


# ── a memory that only repeats a question ────────────────────────────────────────────────────────

@pytest.mark.parametrize("memory,echo", [
    ("The person wants to know the price of a rope", True), ("Rui quer saber se há corda", True),
    ("She asked about ropes and whether they last", True), ("Rui perguntou o preço, quanto custa e qual a cor.", True),
    ("She asked about ropes. She climbs on Fridays", False), ("Rui não quer saber de cordas", False),
    ("She did not ask about ropes", False), ("Ropes cost forty", False), ("whether ropes last", False), ("", False),
    (None, False), ("She asked about ropes. Yes", True),
    ("She asked about ropes. Rui pays", False), ("How much rope. She asked about chalk", False)])
def test_a_repeated_question_knows_nothing(memory, echo):
    assert is_question_echo(memory) is echo


CLAUSE = re.compile(r"[.!?;,]+\s+|\n+|\s+(?:e|and|mas|but|por[ée]m|porque|because|pois)\s+", re.IGNORECASE)


@pytest.mark.parametrize("text", [
    "", "a", "a. b", "a.b", "a .", "a and b", "a  AND\tb", "and b", "a and", "a\nb", "a \n\n b", "a \n and b", "a\nand b", "a\t\nand b",
    "a, and b", "porém b", "x porém b", "a é b", "a e e b", "a ,, ; b", "...", "a.\n\nb", "\n", " \n \n ", "a\x1ce\x1cb"])
def test_a_text_is_cut_where_the_pattern_would_cut_it(text):
    assert mod._clauses(text) == CLAUSE.split(text)


def test_a_long_blank_is_looked_at_once(monkeypatch):
    looks = []

    class Counting:
        def __init__(self, pattern): self.pattern = pattern

        def match(self, *a):
            looks.append(a[1])
            return self.pattern.match(*a)

    monkeypatch.setattr(mod, "_JOINER", Counting(mod._JOINER))
    assert mod._clauses("a" + " " * 5000 + "b") == ["a" + " " * 5000 + "b"]
    assert looks == [5001]


# ── a material ───────────────────────────────────────────────────────────────────────────────────

TOPIC = SimpleNamespace(title="Prices", content="# Prices\n\nintro\n## Ropes\nforty\n## Shoes\n \n### Used\nten")


def test_one_candidate_per_section_with_its_title_in_front():
    made = material_candidates([TOPIC, SimpleNamespace(title=None, content=None), SimpleNamespace(title="B", content="x")])
    blank = SimpleNamespace(title=None, content="  \n## Late\nten")
    assert [(c.id, c.text) for c in material_candidates([blank, SimpleNamespace(title="C", content="# C\nfirst\n#C")])] == [
        ("mat:0.0", "\n## Late\nten"), ("mat:1.0", "C\nfirst\n#C")]
    assert [(c.id, c.source, c.text, c.prior) for c in made] == [
        ("mat:0.0", SOURCE_MATERIAL, "Prices\nintro", 0), ("mat:0.1", SOURCE_MATERIAL, "Prices\n## Ropes\nforty", 1),
        ("mat:0.2", SOURCE_MATERIAL, "Prices\n## Shoes", 2), ("mat:0.3", SOURCE_MATERIAL, "Prices\n### Used\nten", 3),
        ("mat:2.0", SOURCE_MATERIAL, "B\nx", 4)]
    assert material_candidates([TOPIC], 2) == made[:2] and material_candidates([TOPIC], 0) == []


@pytest.mark.parametrize("text,limit,read,capped", [
    ("one\ntwo\nthree", 100, "one\ntwo\nthree", False), ("one\ntwo\nthree", 9, "one\ntwo", True), ("éé\néé", 7, "éé", True),
    ("éééé", 5, "éé", True), ("", 0, "", False), (None, 5, "", False), ("abc", 3, "abc", False), ("\nabcd", 3, "\nab", True),
    ("a\nbcdef", 4, "a", True)])
def test_a_material_is_cut_before_it_is_parsed(text, limit, read, capped):
    assert capped_material(text, limit, parse=lambda body: [body]) == ([read], capped)


# ── what the two paths say ───────────────────────────────────────────────────────────────────────

def test_the_lookups_answer_is_described_and_not_quoted():
    assert describe_lookup(None, ["rope"]) == {"chars": 0, "edges": 0, "has_query_word": False}
    found = "About rope:\n- shoes cost ten\n- Rui climbs"
    assert describe_lookup(found, ["rope price"]) == {"chars": len(found), "edges": 2, "has_query_word": False}
    assert describe_lookup(found, ["x", "shoes"])["has_query_word"] is True
    assert describe_lookup(found, [])["has_query_word"] is False


def picked(text="rope costs forty"):
    return [(1.0, Candidate(id="edge:1", source=SOURCE_GRAPH, text=text, prior=0))]


def test_what_the_tool_hands_over():
    assert answer_for("rope", DECISION_ERROR, [], partial_sentence=PARTIAL) is None
    assert answer_for("rope", "relevant", picked(), partial_sentence=None) == {"text": "- rope costs forty", "whole": False}
    assert answer_for("rope", "relevant", picked("[a] b] c"), partial_sentence=None)["text"] == "- [a] b] c"
    assert answer_for("rope", "nothing_relevant", [], partial_sentence=None) == {"text": "", "whole": False}
    assert answer_for("rope", DECISION_PARTIAL, picked(), partial_sentence=PARTIAL) == {
        "text": "Nothing answers 'rope'; about it:\n- rope costs forty", "whole": True}
    for unsaid in (None, ""):
        assert answer_for("rope", DECISION_PARTIAL, picked(), partial_sentence=unsaid) is None


# ── gathering ────────────────────────────────────────────────────────────────────────────────────

def edge(n: int, source: str, relation: str, target: str):
    return SimpleNamespace(id=n, source=source, relation=relation, target=target, confidence=None, metadata={})


ROPE, SHOES, RUI = edge(1, "rope", "costs", "forty"), edge(2, "shoes", "cost", "ten"), edge(3, "Rui", "climbs", "Fridays")


class Reader:
    """Answers with what it was given, and remembers how it was asked."""

    def __init__(self, **answer):
        self.answer = {"graph": [(0, 0, 11, [ROPE]), (0, 1, 12, [SHOES])], "memory": [], "read": [SOURCE_GRAPH], **answer}
        self.asked = []

    async def knowledge_reads(self, scope, questions, **kw):
        self.asked.append((scope, list(questions), kw))
        return self.answer


def memory(n: int, content: str):
    return SimpleNamespace(id=n, content=content, summary=None, created_at=None)


async def test_it_fetches_what_it_is_told_to():
    reader = Reader(memory=[memory(1, "He wants to know about ropes"), memory(2, "Rui pays on Mondays")],
                    read=[SOURCE_MEMORY, "else", SOURCE_GRAPH], anchored=[(-1, 0, "a0", [RUI])], anchor_walks=1, anchor_ms=2.34)
    got = await gather(reader, GYM_SCOPE, "rope", "corda", audience="team", memory_scope="gym/rui", limits=LIMITS)
    assert reader.asked == [(GYM_SCOPE, got.variants, {"audience": "team", "memory_scope": "gym/rui"})]
    assert [c.id.split(":")[0] for c in got.candidates] == ["edge", "edge", "edge", "mem"]
    assert "Mondays" in got.candidates[-1].text
    assert [c.old for c in got.candidates] == [True, False, False, False]
    assert (got.read, got.failed, got.capped) == ([SOURCE_GRAPH, SOURCE_MEMORY], [], False)
    assert (got.anchor_walks, got.anchor_walks_failed, got.anchor_ms) == (1, 0, 2.3)
    await gather(reader, GYM_SCOPE, "rope", "", audience="team", memory_scope=None, limits=LIMITS, anchors=("Rui",))
    assert reader.asked[1][2] == {"audience": "team", "memory_scope": None, "anchors": ["Rui"]}


async def test_a_reader_that_says_nothing_or_that_failed_is_taken_at_its_word():
    common = dict(audience="team", memory_scope=None, limits=LIMITS)
    silent = await gather(Reader(graph=None, memory=None, read=None, failed=None), "gym", "rope", "", **common)
    assert (silent.candidates, silent.read, silent.failed, silent.capped) == ([], [], [], False)
    assert (silent.anchor_walks, silent.anchor_walks_failed, silent.anchor_ms) == (0, 0, 0.0)
    broken = await gather(Reader(failed=[SOURCE_MEMORY], anchor_walks=2, anchor_walks_failed=1), "gym", "rope", "", **common)
    assert (broken.failed, broken.anchor_walks, broken.anchor_walks_failed) == ([SOURCE_MEMORY], 2, 1)


async def test_no_more_is_built_than_there_is_room_for(monkeypatch):
    asked = []

    def spy(name):
        real = getattr(mod, name)

        def build(items, limit=None, **kw):
            asked.append((name, limit))
            return real(items, limit=limit, **kw)
        monkeypatch.setattr(mod, name, build)

    for name in ("graph_candidates", "memory_candidates", "material_candidates"):
        spy(name)
    await gather(Reader(), "gym", "rope", "", audience="", memory_scope=None, limits=replace(LIMITS, candidates=5), material="x",
                 parse_material=one_topic)
    assert asked == [("graph_candidates", 6), ("memory_candidates", 4), ("material_candidates", 4)]


GYM_SCOPE = "gym"


def one_topic(body):
    return [SimpleNamespace(title="T", content=body)]


@pytest.mark.parametrize("room,material,kept,capped,read", [
    (2, None, 2, False, [SOURCE_GRAPH]), (1, None, 1, True, [SOURCE_GRAPH]), (1, "x", 1, True, [SOURCE_GRAPH]),
    (3, "x", 3, False, [SOURCE_GRAPH, SOURCE_MATERIAL]), (2, "x", 2, True, [SOURCE_GRAPH, SOURCE_MATERIAL]),
    (9, "long line\nmore", 3, True, [SOURCE_GRAPH, SOURCE_MATERIAL])])
async def test_a_full_table_is_said(room, material, kept, capped, read):
    limits = replace(LIMITS, candidates=room, material_bytes=11)
    got = await gather(Reader(), "gym", "rope", "", audience="", memory_scope=None, limits=limits, material=material,
                       parse_material=one_topic)
    assert (len(got.candidates), got.capped, got.read, got.failed) == (kept, capped, read, [])


async def test_a_material_that_cannot_be_read_is_recorded():
    for parse in (None, lambda body: 1 / 0):
        got = await gather(Reader(failed=None), "gym", "rope", "", audience="", memory_scope=None, limits=LIMITS, material="x",
                           parse_material=parse)
        assert got.failed == [SOURCE_MATERIAL] and got.read == [SOURCE_GRAPH] and not got.capped


# ── the shadow ───────────────────────────────────────────────────────────────────────────────────

def shadow(reader=None, **kw) -> KnowledgeShadow:
    return KnowledgeShadow(reader=reader or Reader(), limits=LIMITS, **kw)


@pytest.mark.parametrize("offered,scope,read", [
    (None, "gym/rui", None), (frozenset(), "gym/rui", None), (frozenset({"knowledge_search"}), "gym/rui", None),
    (frozenset({"search_history"}), "gym/rui", "gym/rui"), (frozenset({"search_history"}), None, None),
    (frozenset({"search_history"}), "", None)])
async def test_memories_are_read_only_beside_their_own_tool(offered, scope, read):
    reader = Reader()
    await shadow(reader, offered=offered, memory_scope=scope).observe("gym", "rope", audience="mine")
    assert reader.asked[0][2] == {"audience": "mine", "memory_scope": read}


def test_what_a_turn_may_read():
    armed = shadow(offered=frozenset({"past", SOURCE_MATERIAL}), memory_tool="past")
    assert [armed.may_read(s) for s in (SOURCE_GRAPH, SOURCE_MEMORY, SOURCE_MATERIAL)] == [True, True, False]
    assert armed.ceiling_s == 2.0


def test_what_a_message_names():
    s = shadow()
    s.name(SimpleNamespace(entities_people=["Rui", " "], entities_objects=None, location=" Lisbon ", concepts=["price"]))
    assert s.named == ("Rui", "Lisbon")
    s.name(SimpleNamespace(entities_people=None, entities_objects=["rope"], location=None))
    assert s.named == ("rope",)
    s.name(SimpleNamespace(entities_people=3))
    assert s.named == ()
    s.name(None)
    assert s.named == ()


@pytest.mark.parametrize("contact,original,query,named,anchors,asker", [
    ("Rui Lima", "quando eu pago?", "payment day", (), ["Rui Lima"], True),
    ("Rui Lima", "", "when do I pay", ("rope",), ["Rui Lima", "rope"], True),
    ("Rui Lima", "", "rope price", ("rope", "Rope", "the", "shoes", "chalk"), ["rope", "shoes"], False),
    (" ", "when do I pay", "", ("rope",), ["rope"], False), ("the", "when do I pay", "", ("rope",), ["rope"], False),
    (" Rui Lima ", "when do I pay", "", ("rui lima",), ["Rui Lima"], True),
    ("Rui Lima", "", "rope price", ("Rui Lima",), ["Rui Lima"], False)])
def test_who_a_question_is_about(contact, original, query, named, anchors, asker):
    s = shadow(contact=contact, original=original, named=named)
    assert s.anchors(query) == anchors and s._anchor_set(query)[1] is asker


async def test_a_record_holds_numbers_and_the_text_leaves_only_when_it_may():
    s = shadow(answers=True, partial_sentence=PARTIAL)
    new = await s.observe("gym", "rope", audience="team")
    assert new["_answer"] == {"text": new["_answer"]["text"], "whole": False} and "forty" in new["_answer"]["text"]
    assert (new["decision"], new["kept"], new["candidates"][SOURCE_GRAPH], new["old_candidates"], new["old_relevant"],
            new["old_relevant_kept"], new["old_partial_kept"]) == ("relevant", 1, 2, 1, 1, 1, 0)
    assert [t["kept"] for t in new["top"]] == [True, False] and new["top"][0]["id"] == "edge:1"
    assert new["anchored"] == 0 and new["partial_ids"] == []
    record = s.settle(new, query="rope", outcome="done", old_found="- rope costs forty", old_status="success", shadow_ms=1.26,
                      waited_ms=2.34)
    assert s.records == [record] and record["served"] == "hybrid" and record["n"] == 1 and record["shadow_ms"] == 1.3 and record["waited_ms"] == 2.3
    assert record["decision"] == "relevant" and record["top"] == new["top"]
    assert record["old"] == {"status": "success", "chars": 18, "edges": 1, "has_query_word": True}
    assert "_answer" not in record and "forty" not in str(record) and "error" not in record
    for switch in (False, 1, "yes", None):
        quiet = shadow(answers=switch, partial_sentence=PARTIAL)
        assert "_answer" not in await quiet.observe("gym", "rope", audience="team")
        assert "served" not in quiet.settle(None, query="rope", outcome="done", old_found=None, old_status="x", shadow_ms=0, waited_ms=0)


PAYS = edge(5, "Rui", "pays", "monthly")
MADE_OF = edge(4, "rope", "made of", "nylon")


async def test_every_number_of_a_record(monkeypatch):
    ticking(monkeypatch, 5.0, 5.12344)
    reader = Reader(graph=[(0, 0, 11, [ROPE, RUI]), (0, 1, 12, [MADE_OF, SHOES])], memory=[memory(7, "Rui pays on Mondays")],
                    read=[SOURCE_GRAPH, SOURCE_MEMORY], anchor_walks=2, anchor_walks_failed=1, anchor_ms=4.5)
    s = shadow(reader, contact="Rui", original="where did I sleep", named=("shoes",), floor=0.5)
    new = await s.observe("gym", "rope", audience="team")
    assert "_answer" not in new and s.answers is False
    top = new.pop("top")
    assert new == {"decision": "relevant", "floor": 0.5, "variants": 2, "read": [SOURCE_GRAPH, SOURCE_MEMORY], "failed": [],
                   "capped": False, "candidates": {SOURCE_GRAPH: 4, SOURCE_MEMORY: 1, SOURCE_MATERIAL: 0}, "kept": 2,
                   "chars": new["chars"], "anchors": {"asker": 1, "named": 1}, "anchor_walks": 2, "anchor_walks_failed": 1,
                   "anchor_ms": 4.5, "anchored": 2, "partial_ids": [], "old_candidates": 2, "old_relevant": 1,
                   "old_relevant_kept": 1, "old_partial_kept": 0, "elapsed_ms": 123.4}
    assert new["chars"] > 0 and [t["kept"] for t in top] == [True, True, False]


@pytest.mark.parametrize("floor,kept", [(0.0, [True, False]), (0.5, [True, False]), (0.51, [False, False])])
async def test_what_passes_the_floor(floor, kept):
    s = shadow(Reader(graph=[(0, 0, 11, [ROPE, SHOES])]), floor=floor)
    new = await s.observe("gym", "rope chalk", audience="team")
    assert [t["kept"] for t in new["top"]] == kept and [t["score"] for t in new["top"]] == [0.5, 0.0]
    assert new["decision"] == ("relevant" if any(kept) else "nothing_relevant")
    assert new["old_relevant"] == new["old_relevant_kept"] == sum(kept)


async def test_a_source_that_failed_is_never_an_answer_of_nothing():
    """«Nothing is recorded» is a claim about every source, and one of them could not be asked."""
    for broken, decision, answer in (([], "nothing_relevant", {"text": "", "whole": False}), ([SOURCE_GRAPH], DECISION_ERROR, None)):
        reader = Reader(graph=[], failed=broken)
        new = await shadow(reader, named=("Rui",), answers=True, partial_sentence=PARTIAL).observe("gym", "rope", audience="team")
        assert (new["decision"], new["failed"], new.get("_answer")) == (decision, broken, answer)
        assert reader.asked[0][2] == {"audience": "team", "memory_scope": None, "anchors": ["Rui"]}


async def test_a_partial_answer_is_about_somebody_and_says_so():
    reader = Reader(graph=[(0, 0, 9, [RUI, ROPE])], anchored=[(-1, 0, "a0", [RUI, PAYS])], anchor_walks=1, anchor_walks_failed=0)
    s = shadow(reader, named=("Rui",), answers=True, partial_sentence=PARTIAL)
    new = await s.observe("gym", "membership discount", audience="team")
    assert (new["decision"], new["partial_ids"], new["old_partial_kept"], new["anchored"]) == (
        DECISION_PARTIAL, ["edge:3", "edge:5"], 1, 2)
    assert new["anchors"] == {"asker": 0, "named": 1} and new["_answer"]["whole"] is True and new["old_relevant_kept"] == 0
    silent = shadow(reader, named=("Rui",), answers=True)
    walked = await silent.observe("gym", "membership discount", audience="team")
    assert "_answer" not in walked
    assert silent.settle(walked, query="q", outcome="done", old_found=None, old_status="x", shadow_ms=0, waited_ms=0)["served"] == "walk"


async def test_a_walk_that_was_cut_has_its_time_in_the_record(monkeypatch):
    class Slow:
        async def knowledge_reads(self, *a, **kw):
            with anchor_walk({}):
                raise asyncio.CancelledError

    ticking(monkeypatch, 1.0, 2.0, 2.25)
    s = shadow(Slow(), answers=True)
    with pytest.raises(asyncio.CancelledError):
        await s.observe("gym", "rope", audience="team")
    record = s.settle(None, query="rope", outcome="timeout", old_found=None, old_status="success", shadow_ms=1, waited_ms=1)
    assert (record["timed_out_in"], record["anchor_ms"], record["served"]) == (PHASE_ANCHORS, 250.0, "walk")


async def test_a_call_that_was_cut_says_where():
    class Slow:
        async def knowledge_reads(self, *a, **kw):
            shadow_phase(PHASE_EMBED)
            raise asyncio.CancelledError

    s = shadow(Slow())
    with pytest.raises(asyncio.CancelledError):
        await s.observe("gym", "rope", audience="team")
    assert mod.SHADOW_CLOCK.get() is None
    common = dict(query="rope", old_found=None, old_status="error", shadow_ms=1, waited_ms=1)
    first = s.settle(None, outcome="timeout", error="TimeoutError", **common)
    assert (first["timed_out_in"], first["error"], first["anchor_ms"]) == (PHASE_EMBED, "TimeoutError", 0.0)
    assert s.settle(None, outcome="timeout", **common)["timed_out_in"] == PHASE_NONE
    with pytest.raises(asyncio.CancelledError):
        await s.observe("gym", "rope", audience="team")
    assert s.settle(None, outcome="error", **common)["timed_out_in"] == PHASE_NONE


def test_a_shadow_is_one_the_search_accepts():
    from cogno_cortex.skills.knowledge_search import KnowledgeShadowPort
    assert isinstance(shadow(), KnowledgeShadowPort)
