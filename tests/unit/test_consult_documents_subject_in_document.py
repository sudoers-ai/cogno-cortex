"""``consult_documents`` — a SUBJECT inside ONE document (``within_document``), over the REAL
in-memory store.

The whole-reading's continuation (``document`` + ``after``) is an in-ORDER read: to reach a
subject deep in a long document the executor pages everything before it, one slice at a time.
``within_document`` searches that document's passages for the ``query`` and returns the point
directly, instead of the next page.

Every document here is invented.
"""

from __future__ import annotations

import pytest

from cogno_cortex import ToolContext
from cogno_cortex.skills.consult_documents import (
    META_DOCUMENTS_ACCESS,
    MODE_PASSAGES,
    OUTCOME_HITS,
    OUTCOME_NOTHING_RELEVANT,
    ConsultDocumentsTool,
    DocumentsAccess,
)
from tests.unit.documents_support import NEUTRAL, OWNER, KeyedEmbedder, access, axis, publish, store

SAT = axis(1)
WHOLE = dict(whole_doc_chars=12000, max_whole_chars=24000)
N_PARTS = 30
SUBJECT_ORDINAL = N_PARTS - 1          # the subject sits in the LAST part — deep past the budget


def _part(p: int) -> str:
    return f"PART-{p:02d} " + "operational detail " * 45


#: A long operations manual: many neutral parts, the Saturday hours ONLY in the last one.
MANUAL_CHUNKS = [
    (_part(p) + (" Saturday opening is 8 to 12. MANUAL-SAT." if p == N_PARTS - 1 else ""),
     (f"Part {p:02d}",), None, SAT if p == N_PARTS - 1 else NEUTRAL)
    for p in range(N_PARTS)
]


async def _manual(st) -> str:
    return await publish(st, title="Operations manual", chunks=MANUAL_CHUNKS)


async def _weekend(st) -> str:
    """A SECOND document that also answers «saturday opening» — so a cross-document search
    surfaces it, and restricting to the manual is what keeps it out."""
    return await publish(st, title="Weekend specials", chunks=[
        ("Saturday opening hours for the specials: WEEKEND-SAT, open 9 to 13.",
         ("Hours",), None, SAT)])


def _emb() -> KeyedEmbedder:
    return KeyedEmbedder({"saturday opening": SAT})


async def _run(acc: DocumentsAccess, **args):
    return await ConsultDocumentsTool(**args).run(ToolContext(metadata={META_DOCUMENTS_ACCESS: acc}))


# ── the repro + measurement: a subject deep in a long document, reached without paging ──────────

async def test_within_document_jumps_to_the_subject_instead_of_paging_the_whole_document():
    st = store()
    manual = await _manual(st)
    await _weekend(st)
    acc = access(st, _emb(), **WHOLE)

    # the IN-ORDER read (`whole: true`) cuts the manual at the budget — the subject, in the last
    # part, is NOT in the first slice, and the cut mark offers both ways to go on
    first = await _run(acc, query="operations manual", whole=True, within_document="")
    assert acc.records[-1].has_more and "MANUAL-SAT" not in first.payload
    assert "within_document" in first.payload                      # the first answer says HOW

    # `within_document`: the subject, directly — ONE passage, far smaller than the in-order slice
    subject = await _run(acc, query="saturday opening", within_document=manual)
    rec = acc.records[-1]
    assert (subject.status, rec.outcome, rec.mode, rec.subject_in_document) == \
        ("success", OUTCOME_HITS, MODE_PASSAGES, True)
    assert "MANUAL-SAT" in subject.payload                         # it reached the subject
    assert "WEEKEND-SAT" not in subject.payload                    # and ONLY the named document
    assert subject.payload.count("<excerpt id=") == 1
    # MEASUREMENT — the subject answer is a fraction of the in-order slice that did not even
    # reach it (the point of jumping instead of paging)
    assert len(subject.payload) < len(first.payload) // 3

    # CONTROL — the SAME query with NO within_document is a cross-document search: the other
    # document's passage surfaces too. This is what the restriction removes (and what a base
    # without `within_document` returns, since the argument is then ignored).
    cross = await _run(acc, query="saturday opening")
    assert "MANUAL-SAT" in cross.payload and "WEEKEND-SAT" in cross.payload


# ── a forged within_document reads nothing — the reader's profile is on the search ──────────────

async def test_within_document_of_another_profiles_document_reads_nothing_not_even_a_hit():
    st = store()
    staff = await publish(st, title="Staff weekend notes", profiles=("ADMIN",), chunks=[
        ("Saturday opening for staff only: ZETA-ADMIN-SAT.", ("Hours",), None, SAT)])
    acc = access(st, _emb(), **WHOLE)                              # an EMPLOYEE reader
    # Forged: the staff document is not this reader's. The within-search finds nothing in it, and
    # the fallback to the normal cross-document search is held to the SAME profile — the forbidden
    # document never surfaces and the answer never says which document it was.
    res = await _run(acc, query="saturday opening", within_document=staff)
    rec = acc.records[-1]
    assert res.status == "success" and rec.hit_ids == ()
    assert "ZETA-ADMIN-SAT" not in res.payload                    # the forbidden content stays out
    assert "Nothing in the documents" in res.payload              # a truthful general negative
    assert rec.outcome == OUTCOME_NOTHING_RELEVANT
    assert not rec.subject_in_document                            # the normal search's record
    # CONTROL — the reader it IS published to reads it, by the same call
    admin = access(st, _emb(), profile="ADMIN", **WHOLE)
    ok = await _run(admin, query="saturday opening", within_document=staff)
    assert ok.status == "success" and "ZETA-ADMIN-SAT" in ok.payload


# ── the subject is in ANOTHER document, or a title was passed for the id — fall back to search ───

PARK = axis(2)


async def _facilities(st) -> str:
    """A second, short document whose subject (visitor parking) is NOT in the manual."""
    return await publish(st, title="Facilities guide", chunks=[
        ("Parking hours for visitors: GARAGE-PARK, open 7 to 22.", ("Parking",), None, PARK)])


async def _ops_only(st) -> str:
    """The named document — general operations, with NOTHING about parking."""
    return await publish(st, title="Operations manual", chunks=[
        ("General operations: OPS-GENERAL, routines and shifts.", ("Intro",), None, NEUTRAL)])


async def test_within_document_falls_back_when_the_subject_is_in_another_document():
    st = store()
    ops = await _ops_only(st)
    await _facilities(st)
    acc = access(st, KeyedEmbedder({"parking hours": PARK}), **WHOLE)
    # the model named the operations manual, but the subject lives in the facilities guide
    res = await _run(acc, query="parking hours", within_document=ops)
    rec = acc.records[-1]
    assert res.status == "success"
    assert "GARAGE-PARK" in res.payload                           # the subject came through
    assert "Nothing in the documents" not in res.payload          # never the general negative
    assert rec.outcome == OUTCOME_HITS and not rec.subject_in_document


async def test_within_document_falls_back_when_it_is_a_title_not_an_id():
    st = store()
    await _facilities(st)
    acc = access(st, KeyedEmbedder({"parking hours": PARK}), **WHOLE)
    # the model put the document's TITLE where its id goes: no passage's id equals it
    res = await _run(acc, query="parking hours", within_document="Facilities guide")
    rec = acc.records[-1]
    assert res.status == "success"
    assert "GARAGE-PARK" in res.payload
    assert "Nothing in the documents" not in res.payload
    assert rec.outcome == OUTCOME_HITS and not rec.subject_in_document


async def test_within_document_subject_in_no_document_stays_the_general_negative():
    st = store()
    ops = await _ops_only(st)                                     # no document mentions parking
    acc = access(st, KeyedEmbedder({"parking hours": PARK}), **WHOLE)
    res = await _run(acc, query="parking hours", within_document=ops)
    rec = acc.records[-1]
    assert res.status == "success"
    assert "Nothing in the documents" in res.payload             # the negative, now a true one
    assert rec.outcome == OUTCOME_NOTHING_RELEVANT and rec.hit_ids == ()


# ── within_document needs a subject, and is ignored without a whole budget ──────────────────────

async def test_within_document_without_a_query_is_refused():
    st = store()
    manual = await _manual(st)
    acc = access(st, _emb(), **WHOLE)
    res = await _run(acc, query="", within_document=manual)
    assert res.status == "error" and "empty_query" in (res.evidence or [])


async def test_without_a_whole_budget_within_document_is_ignored():
    st = store()
    manual = await _manual(st)
    await _weekend(st)
    acc = access(st, _emb())                                       # no whole budget
    res = await _run(acc, query="saturday opening", within_document=manual)
    rec = acc.records[-1]
    assert not rec.subject_in_document                             # the plain search, as always
    assert res.payload == (await _run(access(st, _emb()), query="saturday opening")).payload
