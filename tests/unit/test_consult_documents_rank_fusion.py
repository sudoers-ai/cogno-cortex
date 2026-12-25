"""``consult_documents`` — which passages an answer SHOWS, chosen by their position in the
searches (``DocumentsAccess.candidates`` / ``shown``), over the REAL in-memory store.

Two questions, kept apart: *is there an answer?* is decided over the first ``limit`` passages of
each search, with or without the option; *which passages carry it?* is what the option changes.

Every document here is invented.
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import asdict

import pytest

from cogno_cortex import ToolContext
from cogno_cortex.skills.consult_documents import (
    CUT_FLOOR,
    CUT_LEXICAL_EVIDENCE,
    MAX_LIMIT,
    META_DOCUMENTS_ACCESS,
    MODE_DOCUMENT,
    MODE_PASSAGES,
    OUTCOME_HITS,
    OUTCOME_NOTHING_RELEVANT,
    ConsultDocumentsTool,
    offer_consult_documents,
)
from tests.unit.documents_support import (
    DIM,
    KeyedEmbedder,
    SpyStore,
    access,
    axis,
    publish,
    store,
)

ASKED = "quando abre"          # the contact's words, searched along axis 0
QUERY = "opening hours"        # the model's query, searched along axis 1
WIDE = dict(candidates=10, shown=5)


def at(user: float, model: float = 0.0) -> list[float]:
    """A passage whose cosine is ``user`` to the contact's words and ``model`` to the query."""
    v = [0.0] * DIM
    v[0], v[1] = user, model
    v[2] = math.sqrt(max(0.0, 1.0 - user * user - model * model))
    return v


def emb(**kw) -> KeyedEmbedder:
    return KeyedEmbedder({ASKED: axis(0), QUERY: axis(1)}, **kw)


def acc(st, embedder=None, **kw):
    base = dict(user_text=ASKED, hybrid_floor=0.3)
    base.update(kw)
    return access(st, embedder or emb(), **base)


async def run(a, query: str = QUERY, **args):
    result = await ConsultDocumentsTool(query=query, **args).run(
        ToolContext(metadata={META_DOCUMENTS_ACCESS: a}))
    return result, a.records[-1]


def ordinals(record) -> "list[int]":
    return [int(i.rsplit(".", 1)[-1]) for i in record.hit_ids]


#: Three passages only the contact's words bring near, three only the query does, and ordinal 6,
#: FOURTH in both searches. The rest fills the ten places of each search behind them.
SPLIT = [("Blue lamp.", ("Lamp",), None, at(0.98)),
         ("Red chair.", ("Chair",), None, at(0.96)),
         ("Green table.", ("Table",), None, at(0.94)),
         ("Grey shelf.", ("Shelf",), None, at(0.0, 0.97)),
         ("White door.", ("Door",), None, at(0.0, 0.95)),
         ("Black stool.", ("Stool",), None, at(0.0, 0.93)),
         ("Both searches bring this one.", ("Common",), None, at(0.7, 0.7)),
         *((f"Spare {i}.", (f"Spare {i}",), None, at(0.6 - i / 100)) for i in range(6)),
         *((f"Extra {i}.", (f"Extra {i}",), None, at(0.0, 0.6 - i / 100)) for i in range(6))]


async def split():
    st = store()
    doc = await publish(st, title="Catalogue", chunks=SPLIT)
    return st, doc


# ── what the option is for ───────────────────────────────────────────────────────────

async def test_a_passage_fourth_in_both_searches_is_shown():
    st, _ = await split()
    without, before = await run(acc(st))
    assert "Both searches bring this one." not in without.payload and 6 not in ordinals(before)

    result, record = await run(acc(st, **WIDE))
    assert "Both searches bring this one." in result.payload
    # both searches brought it, so it goes ahead of either one's first place; the two first
    # places tie in position and keep the score's order
    assert ordinals(record) == [6, 0, 3, 1, 4]
    assert record.shown == 5 and record.outcome == OUTCOME_HITS


async def test_shown_defaults_to_limit():
    st, _ = await split()
    _, record = await run(acc(st, candidates=10))
    assert ordinals(record) == [6, 0, 3]


async def test_each_search_asks_the_store_for_the_candidates():
    st, _ = await split()
    for options, asked in ((dict(), 3), (WIDE, 10)):
        spy = SpyStore(st)
        await run(acc(spy, **options))
        assert [s["limit"] for s in spy.searches] == [asked, asked]


async def test_one_search_keeps_the_order_of_the_score():
    st, _ = await split()
    _, record = await run(acc(st, user_text="", **WIDE))
    assert ordinals(record) == [3, 4, 5, 6, 13]
    assert list(record.scores) == sorted(record.scores, reverse=True)


async def test_without_an_embedder_the_words_searches_are_joined_by_position_too():
    st = store()
    await publish(st, title="Notes", chunks=[
        ("quando abre", ("A",), None, axis(3)), ("opening hours", ("B",), None, axis(3)),
        ("quando opening", ("C",), None, axis(3))])
    _, record = await run(acc(st, emb(fail=True), limit=1, candidates=10, shown=3))
    assert record.lexical and ordinals(record)[0] == 2 and len(record.hit_ids) == 3


async def test_only_passages_above_the_floor_are_chosen():
    st, _ = await split()
    _, record = await run(acc(st, hybrid_floor=0.5, **WIDE))
    assert record.outcome == OUTCOME_HITS and 6 not in ordinals(record)
    assert all(score >= 0.5 for score in record.scores)


async def test_inside_one_document_the_position_is_that_documents_own():
    st, doc = await split()
    # another document's passages crowd the first places of both searches
    await publish(st, title="Noise", chunks=[
        (f"Noise {i}.", (f"Noise {i}",), None, at(0.7, 0.71)) for i in range(12)])
    whole = dict(max_whole_chars=24000)
    _, before = await run(acc(st, **whole), within_document=doc)
    assert before.subject_in_document and 6 not in ordinals(before)
    _, record = await run(acc(st, **whole, **WIDE), within_document=doc)
    assert record.subject_in_document and ordinals(record) == [6, 0, 3, 1, 4]
    assert all(doc in i for i in record.hit_ids)


# ── what the option must NOT change: is there an answer at all ───────────────────────

#: Three passages near the contact's words, then a FOURTH that would turn the decision if the
#: decision read it: it shares the question's words AND its heading is the question.
def fourth(near: float, last: float) -> "list[tuple]":
    return [(f"Item {i}.", (f"Item {i}",), None, at(near - i / 100)) for i in range(3)] + \
           [("quando abre", ("Quando abre",), None, at(last))]


@pytest.mark.parametrize("chunks,options,cut", [
    (fourth(0.30, 0.0)[:3], dict(hybrid_floor=0.5), CUT_FLOOR),
    # under the floor, a heading that names the question — outside the first `limit`
    (fourth(0.90, 0.0), dict(hybrid_floor=0.9), CUT_FLOOR),
    # above the floor, the only passage with the question's words — outside the first `limit`
    (fourth(0.99, 0.2), dict(hybrid_floor=0.3, lexical_evidence_floor=0.2),
     CUT_LEXICAL_EVIDENCE),
], ids=["floor", "heading", "words"])
async def test_nothing_relevant_is_the_same_with_and_without_the_option(chunks, options, cut):
    st = store()
    await publish(st, title="Catalogue", chunks=chunks)
    seen = []
    for extra in ({}, WIDE):
        a = acc(st, suggest_sections=True, **options, **extra)
        result, record = await run(a, "")
        seen.append((result.payload, result.evidence, asdict(record)))
    assert seen[0] == seen[1]
    assert seen[0][2]["outcome"] == OUTCOME_NOTHING_RELEVANT and seen[0][2]["cut_by"] == cut
    if len(chunks) > 3:                               # the control: read, the fourth turns it
        _, wider = await run(acc(st, limit=4, **options), "")
        assert wider.outcome == OUTCOME_HITS


async def test_a_passage_rescued_by_its_heading_comes_after_those_above_the_floor():
    st = store()
    await publish(st, title="Catalogue", chunks=[
        ("Item.", ("Item",), None, at(0.99)), ("Late.", ("Quando abre",), None, at(0.2))])
    for options in ({}, WIDE):
        _, record = await run(acc(st, hybrid_floor=0.55, **options), "")
        assert ordinals(record) == [0, 1] and record.heading_match == 1


# ── wiring slips fail where they are made ────────────────────────────────────────────

@pytest.mark.parametrize("options,error", [
    (dict(candidates=2), ValueError), (dict(candidates=-1), ValueError),
    (dict(candidates=MAX_LIMIT + 1), ValueError), (dict(candidates=True), TypeError),
    (dict(shown=5), ValueError), (dict(candidates=10, shown=-1), ValueError),
    (dict(candidates=10, shown=MAX_LIMIT + 1), ValueError),
    (dict(candidates=10, shown="5"), TypeError)])
def test_a_wrong_number_is_refused_at_construction(options, error):
    with pytest.raises(error):
        acc(store(), **options)


# ── the host's hint on how to write the search text ─────────────────────────────────

HINT = "Write it in the language of the documents."


@pytest.mark.parametrize("options", [{}, dict(max_whole_chars=24000, suggest_sections=True)])
async def test_the_hint_is_appended_to_the_description_of_query_and_to_nothing_else(options):
    st, _ = await split()
    plain = await offer_consult_documents(acc(st, **options))
    hinted = await offer_consult_documents(acc(st, query_hint=f"  {HINT}\n", **options))
    before = plain.parameters["properties"]["query"]["description"]
    assert hinted.parameters["properties"]["query"]["description"] == f"{before} {HINT}"
    hinted.parameters["properties"]["query"]["description"] = before
    assert hinted.parameters == plain.parameters and hinted.description == plain.description
    # a manifest is a fresh copy: the hint of one reader never reaches the next one's schema
    again = await offer_consult_documents(acc(st, query_hint="   ", **options))
    assert again.parameters == plain.parameters


def test_a_hint_that_is_not_text_is_refused_at_construction():
    with pytest.raises(TypeError):
        acc(store(), query_hint=None)


# ── the twin: every option at its default is the reading of before ───────────────────

#: Taken on the tree BEFORE the options existed, over the readings below (document ids replaced
#: by their titles: the store makes them up per run). It moves only when a default reading, its
#: record or the schema moves — regenerate it then, and only then.
DIGEST_BEFORE = "ec34be410100031945fd88b61b4873ad87a48518d3dbec710edcab7180a86aca"


async def test_the_defaults_are_byte_for_byte_the_reading_and_the_schema_of_before():
    st, doc = await split()
    other = await publish(st, title="Hours", chunks=fourth(0.6, 0.2))
    whole = dict(max_whole_chars=24000, whole_doc_chars=12000)
    seen = []
    for options, query, args in (
            ({}, QUERY, {}), ({}, "", {}), (dict(limit=1), QUERY, {}),
            (dict(hybrid_floor=0.99), QUERY, {}),
            (dict(hybrid_floor=0.99, suggest_sections=True), "", {}),
            (dict(hybrid_floor=0.55, limit=8), "", {}),
            (dict(lexical_evidence_floor=0.9), QUERY, {}),
            (whole, QUERY, {}), (dict(max_whole_chars=24000), QUERY, dict(within_document=doc)),
            (dict(max_whole_chars=24000), QUERY, dict(within_document="nobody"))):
        for embedder in (emb(), emb(fail=True)):
            result, record = await run(acc(st, embedder, **options), query, **args)
            fields = asdict(record)
            cut = fields.pop("best_cut")            # added after the digest was taken
            assert (cut is None) is (record.cut_by is None)
            seen.append([result.status, result.payload, result.evidence, result.usage, fields])
    assert {(row[-1]["outcome"], row[-1]["cut_by"], row[-1]["mode"], row[-1]["lexical"])
            for row in seen} >= {
        (OUTCOME_HITS, None, MODE_PASSAGES, False), (OUTCOME_HITS, None, MODE_PASSAGES, True),
        (OUTCOME_HITS, None, MODE_DOCUMENT, False),
        (OUTCOME_NOTHING_RELEVANT, CUT_FLOOR, MODE_PASSAGES, False),
        (OUTCOME_NOTHING_RELEVANT, CUT_LEXICAL_EVIDENCE, MODE_PASSAGES, False)}
    assert any(row[-1]["heading_match"] for row in seen)
    for options in ({}, whole, dict(suggest_sections=True), dict(whole, suggest_sections=True)):
        manifest = await offer_consult_documents(acc(st, **options))
        seen.append([manifest.name, manifest.description, manifest.parameters])
    text = json.dumps(seen, ensure_ascii=False).replace(doc, "<catalogue>").replace(
        other, "<hours>")
    assert hashlib.sha256(text.encode()).hexdigest() == DIGEST_BEFORE
