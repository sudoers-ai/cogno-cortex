"""``ConsultRecord.best_cut`` — how close a *nothing relevant* came, in numbers, over the REAL
in-memory store. Every document here is invented.

The store's fused score is ``0.6 * meaning + 0.4 * words``; ``at`` sets the meaning half of a passage
and its text sets the words half (the share of the question's words it carries).
"""

from __future__ import annotations

import math
from dataclasses import asdict, replace

import pytest

from cogno_cortex import ToolContext
from cogno_cortex.skills.consult_documents import (
    CUT_FLOOR,
    CUT_LEXICAL_EVIDENCE,
    META_DOCUMENTS_ACCESS,
    OUTCOME_HITS,
    OUTCOME_NOTHING_RELEVANT,
    OUTCOME_SEARCH_FAILED,
    BestCut,
    ConsultDocumentsTool,
)
from tests.unit.documents_support import DIM, KeyedEmbedder, SpyStore, access, axis, publish, store

ASKED = "opening hours sunday morning"


def at(meaning: float) -> "list[float]":
    v = [0.0] * DIM
    v[0], v[1] = meaning, math.sqrt(1.0 - meaning * meaning)
    return v


async def ask(st, *, embedder=None, args=None, **options):
    acc = access(st, embedder or KeyedEmbedder({ASKED: axis(0)}), **options)
    result = await ConsultDocumentsTool(query=ASKED, **(args or {})).run(
        ToolContext(metadata={META_DOCUMENTS_ACCESS: acc}))
    return result, acc.records[0]


async def shop(*chunks):
    st = store()
    await publish(st, title="Shop", chunks=[
        (body, (heading,), None, at(meaning)) for heading, body, meaning in chunks])
    return st


async def test_under_the_floor_it_is_the_best_of_all_with_both_halves_and_the_floor():
    st = await shop(("Parking", "Behind the building.", 0.5), ("Till", "Cash on sunday.", 0.7),
                    ("Wall", "Painted blue.", 0.1))
    _, record = await ask(st, hybrid_floor=0.6, lexical_evidence_floor=0.2)
    assert record.outcome == OUTCOME_NOTHING_RELEVANT and record.cut_by == CUT_FLOOR
    assert record.best_cut == BestCut(score=0.52, vector_score=0.7, lexical_score=0.25, missed=0.6)
    assert record.hit_ids == () and record.scores == (), "the passages that PASSED: none, as before"


async def test_cut_for_lack_of_words_it_is_the_best_that_cleared_the_floor_and_the_words_floor():
    st = await shop(("Parking", "Behind the building.", 0.9), ("Till", "Cash on sunday.", 0.6))
    _, record = await ask(st, hybrid_floor=0.4, lexical_evidence_floor=0.3)
    assert record.cut_by == CUT_LEXICAL_EVIDENCE
    assert record.best_cut == BestCut(score=0.54, vector_score=0.9, lexical_score=0.0, missed=0.3)
    assert record.lexical_evidence == 0.25, "the most any of them had is the other field"


async def test_when_only_a_heading_let_a_passage_in_it_is_that_passage():
    """The better score of a passage that never reached the gate says nothing about the gate."""
    st = await shop(("Parking", "Behind the building.", 0.9), ("Sunday morning", "By request.", 0.1))
    _, record = await ask(st, hybrid_floor=0.7, lexical_evidence_floor=0.8)
    assert record.cut_by == CUT_LEXICAL_EVIDENCE and record.heading_match == 1
    assert record.best_cut == BestCut(score=0.26, vector_score=0.1, lexical_score=0.5, missed=0.8)


async def test_with_no_meaning_measured_the_score_is_the_words_and_the_floor_is_theirs():
    st = await shop(("Parking", "Behind the building.", 0.9), ("Till", "Cash on sunday.", 0.6))
    _, record = await ask(st, embedder=KeyedEmbedder(fail=True), lexical_floor=0.4)
    assert record.lexical and record.cut_by == CUT_FLOOR
    assert record.best_cut == BestCut(score=0.25, vector_score=None, lexical_score=0.25, missed=0.4)


async def test_one_search_without_its_vector_leaves_no_meaning_half_on_the_record():
    """Two searches, one of them lexical: the reading is lexical, so the half only one measured is
    not part of what decided."""
    st = SpyStore(await shop(("Till", "Cash on sunday.", 0.6)), drop_vector_on=1)
    _, record = await ask(st, user_text="open on sunday", lexical_floor=0.9)
    assert record.lexical and record.best_cut.vector_score is None
    assert record.best_cut.score == record.best_cut.lexical_score


@pytest.mark.parametrize("options, args, outcome", [
    (dict(hybrid_floor=0.1), {}, OUTCOME_HITS),
    (dict(owner_key="acme/nobody"), {}, OUTCOME_NOTHING_RELEVANT),
    (dict(suggest_sections=True), dict(section="No such title"), OUTCOME_NOTHING_RELEVANT),
], ids=["an answer", "no passage came back", "a section by its title"])
async def test_with_nothing_cut_there_is_nothing_to_record(options, args, outcome):
    st = await shop(("Till", "Cash on sunday.", 0.6))
    _, record = await ask(st, args=args, **options)
    assert record.outcome == outcome and record.best_cut is None


async def test_a_failed_search_measured_nothing():
    _, record = await ask(SpyStore(store(), fail=True))
    assert record.outcome == OUTCOME_SEARCH_FAILED and record.best_cut is None


async def test_the_fields_are_numbers_and_the_answer_says_nothing_of_them():
    st = await shop(("Quillon Barrow", "Quillon Barrow keeps the keys.", 0.7))
    result, record = await ask(st, hybrid_floor=0.6)
    assert {k: type(v) for k, v in asdict(record)["best_cut"].items()} == dict.fromkeys(
        ("score", "vector_score", "lexical_score", "missed"), float)
    assert "Quillon" not in repr(record)
    assert not any("best" in line or "0.42" in line for line in result.evidence)
    assert "0.42" not in result.payload


class _Broken:
    """The real store, with one passage's numbers replaced by what is not a measurement."""

    def __init__(self, inner, bad):
        self.inner, self.bad, self.embedding_dim = inner, bad, inner.embedding_dim

    async def readable_documents(self, *args, **kw):
        return await self.inner.readable_documents(*args, **kw)

    async def search(self, *args, **kw):
        found = await self.inner.search(*args, **kw)
        return replace(found, hits=tuple(replace(h, **self.bad) if h.ordinal == 0 else h
                                         for h in found.hits))


@pytest.mark.parametrize("bad, want", [
    (dict(score=float("nan")), BestCut(0.46, 0.6, 0.25, 0.9)),
    (dict(score=float("-inf")), BestCut(0.46, 0.6, 0.25, 0.9)),
    (dict(vector_score=float("nan")), BestCut(0.54, None, 0.0, 0.9)),
    (dict(vector_score="near"), BestCut(0.54, None, 0.0, 0.9)),
], ids=["no score", "minus infinity", "no meaning half", "a word"])
async def test_what_is_not_a_finite_number_is_never_recorded(bad, want):
    st = _Broken(await shop(("Parking", "Behind the building.", 0.9),
                            ("Till", "Cash on sunday.", 0.6)), bad)
    result, record = await ask(st, hybrid_floor=0.9)
    assert result.status == "success" and record.cut_by == CUT_FLOOR
    assert record.best_cut == want
