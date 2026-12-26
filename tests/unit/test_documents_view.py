"""What a persona sees of the company's documents, over the real in-memory store."""

from __future__ import annotations

import inspect
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from cogno_engram.documents import (CLAIM_MISSING, CLAIM_OK, COMMIT_DELETED, COMMIT_READY, DISCARD_MISSING, DISCARD_OK,
                                    KbChunk, KbSearchResult)
from cogno_engram.ports import DocumentStore

from cogno_cortex.documents.readers import ALL_PERSONAS_MARK, company_owner_key, owner_key
from cogno_cortex.documents.view import PersonaDocumentView, SharedDocument
from tests.unit.company_documents_support import (CAVE, GYM, RIVAL, RULES, WALL, labels_of, sha, shelf)
from tests.unit.documents_support import DIM, MODEL_A, MODEL_B, NEUTRAL, axis, publish, store

GUIDE, CASHIER, COMPANY = owner_key(GYM, "GUIDE"), owner_key(GYM, "CASHIER"), company_owner_key(GYM)
MD = "text/markdown"
NOW = datetime(2031, 5, 4, tzinfo=timezone.utc)


def view(st, **kw) -> PersonaDocumentView:
    return PersonaDocumentView(st, RULES, **{"max_documents": 50, **kw})


def chunk(text: str = "ropes", vector=NEUTRAL) -> KbChunk:
    return KbChunk(ordinal=0, content=text, heading_path=("T",), page=None, embedding=vector)


async def titles(v, key: str, profile: str) -> "list[str]":
    return [doc.title for doc in await v.readable_documents(key, profile=profile)]


# ── who reads what ───────────────────────────────────────────────────────────────────────────────

SHELF = [("Open days", ["VISITOR@GUIDE", "VISITOR@CASHIER"]), ("Belay manual", ["STAFF@GUIDE"]),
         ("Rota", ["LEAD@GUIDE"]), ("Accounts", ["OWNER@CASHIER"]), ("Chat rules", ["ROOM@GUIDE"]),
         ("Wall plan", [f"{WALL}@GUIDE"]), ("Nobody's", []), ("Bare", ["STAFF", "VISITOR", ALL_PERSONAS_MARK])]


@pytest.mark.parametrize("key,profile,seen", [
    (GUIDE, "VISITOR", ["Open days"]), (CASHIER, "VISITOR", ["Open days"]),
    (GUIDE, "STAFF", ["Belay manual"]), (CASHIER, "STAFF", []),
    (GUIDE, "LEAD", ["Belay manual", "Rota"]), (GUIDE, "OWNER", []), (CASHIER, "OWNER", ["Accounts"]),
    (GUIDE, "ROOM", ["Chat rules"]), (GUIDE, WALL, ["Chat rules", "Wall plan"]), (GUIDE, CAVE, ["Chat rules"]),
    (GUIDE, "ROOM#broken", []), (owner_key(RIVAL, "GUIDE"), "STAFF", [])])
async def test_a_reader_sees_the_documents_of_their_profile_on_that_persona(key, profile, seen):
    st, ids = await shelf(*SHELF)
    v = view(st)
    assert await titles(v, key, profile) == seen
    for title, document_id in ids.items():
        assert (await v.read_served(key, document_id, profile=profile) is not None) == (title in seen)
    hits = (await v.search(key, profile=profile, text="ropes", limit=50)).hits
    assert {hit.document_id for hit in hits} == {ids[title] for title in seen}


async def test_two_answers_are_put_back_in_the_stores_order():
    st, _ = await shelf(("First", ["LEAD@GUIDE"]), ("Second", ["STAFF@GUIDE"]), ("Both", ["LEAD@GUIDE", "STAFF@GUIDE"]))
    v = view(st)
    assert await titles(v, GUIDE, "LEAD") == ["First", "Second", "Both"]


async def test_a_document_is_shown_under_the_personas_key_with_its_plain_profiles():
    st, ids = await shelf(("Wall plan", [f"{WALL}@GUIDE", "STAFF@GUIDE", "OWNER@CASHIER"]))
    v = view(st)
    [read] = await v.readable_documents(GUIDE, profile="STAFF")
    got = await v.get_document(GUIDE, ids["Wall plan"])
    [listed] = await v.list_documents(GUIDE)
    assert {(d.owner_key, d.profiles) for d in (read, got, listed)} == {(GUIDE, ("ROOM", "STAFF"))}


# ── the search of a reader with two labels ───────────────────────────────────────────────────────

async def two_models():
    st = store()
    shared = await publish(st, COMPANY, title="Shared", profiles=["STAFF@GUIDE"], chunks=[("knots and ropes", (), None, axis(0))])
    own = await publish(st, COMPANY, title="Own", profiles=["LEAD@GUIDE"], model=MODEL_B,
                        chunks=[("ropes", (), None, axis(0))])
    return st, shared, own


async def test_the_best_of_two_answers_is_cut_once():
    st, _ = await shelf(("One", ["STAFF@GUIDE"]), ("Two", ["LEAD@GUIDE"]), ("Three", ["LEAD@GUIDE"]))
    v = view(st)
    everything = await v.search(GUIDE, profile="LEAD", text="ropes", limit=9)
    assert len(everything.hits) == 3
    assert (await v.search(GUIDE, profile="LEAD", text="ropes", limit=2)).hits == everything.hits[:2]
    assert (await v.search(GUIDE, profile="LEAD", text="ropes", limit=0)).hits == ()


async def test_two_scales_are_never_mixed():
    st, shared, own = await two_models()
    found = await view(st).search(GUIDE, profile="LEAD", text="ropes", vector=axis(0), embed_model=MODEL_A)
    assert {hit.document_id for hit in found.hits} == {shared, own}
    assert all(hit.vector_score is None for hit in found.hits)
    assert found.models_unavailable == (MODEL_B,) and found.degradations


async def test_the_vector_is_kept_when_both_answers_used_it():
    st = store()
    for title, label in (("Shared", "STAFF@GUIDE"), ("Own", "LEAD@GUIDE")):
        await publish(st, COMPANY, title=title, profiles=[label], chunks=[("ropes", (), None, axis(0))])
    found = await view(st).search(GUIDE, profile="LEAD", text="ropes", vector=axis(0), embed_model=MODEL_A)
    assert [hit.vector_score is not None for hit in found.hits] == [True, True]
    assert found.models_unavailable == () == found.degradations


@pytest.mark.parametrize("shared_model,own_model,own_text", [
    (MODEL_B, MODEL_A, "ropes"), (MODEL_A, MODEL_B, "ropes"), (MODEL_A, MODEL_B, "chalk")])
async def test_one_label_without_its_vector_puts_both_in_words(shared_model, own_model, own_text):
    st = store()
    for label, model, text in (("STAFF@GUIDE", shared_model, "ropes"), ("LEAD@GUIDE", own_model, own_text)):
        await publish(st, COMPANY, title=label[:4], profiles=[label], model=model, chunks=[(text, (), None, axis(0))])
    found = await view(st).search(GUIDE, profile="LEAD", text="ropes", vector=axis(0), embed_model=MODEL_A)
    assert found.models_unavailable == (MODEL_B,)
    assert found.hits and all(hit.vector_score is None for hit in found.hits)


async def test_what_two_answers_could_not_use_is_told_in_one_order():
    names = tuple(f"m{n}" for n in range(9))

    class Half:
        async def search(self, key, *, profile, **kw):
            part = names[::2] if profile.startswith("LEAD") else names[1::2]
            return KbSearchResult(models_unavailable=part, degradations=part)

    found = await view(Half()).search(GUIDE, profile="LEAD", text="ropes")
    assert found.models_unavailable == found.degradations == names


async def test_one_scale_keeps_its_vector_and_an_empty_second_answer_changes_nothing():
    st, shared, _ = await two_models()
    v = view(st)
    staff = await v.search(GUIDE, profile="STAFF", text="ropes", vector=axis(0), embed_model=MODEL_A)
    assert [hit.vector_score is not None for hit in staff.hits] == [True]
    empty = view((await shelf(("One", ["STAFF@GUIDE"])))[0])
    lead = await empty.search(GUIDE, profile="LEAD", text="ropes", vector=NEUTRAL, embed_model=MODEL_A)
    assert lead == await empty.search(GUIDE, profile="STAFF", text="ropes", vector=NEUTRAL, embed_model=MODEL_A)
    assert lead.hits[0].vector_score is not None


async def test_a_reader_of_nothing_asks_the_store_nothing():
    class Closed:
        async def search(self, *a, **kw):  # pragma: no cover - the test fails if it runs
            raise AssertionError("asked")
    assert (await view(Closed()).search(GUIDE, profile="ROOM#x", text="ropes")).hits == ()


# ── a document that is not this persona's does not exist to it ───────────────────────────────────

async def every_call(v, key: str, did: str) -> "dict[str, object]":
    draft = dict(chunks=[chunk(vector=None)], pages=1, estimated_tokens=3, expires_at=NOW + timedelta(hours=1))
    return {
        "get_document": await v.get_document(key, did), "get_original": await v.get_original(key, did),
        "version_text": await v.version_text(key, did), "get_version": await v.get_version(key, did, 1),
        "begin_version": await v.begin_version(key, did, sha256=sha("b"), embed_model=MODEL_A, size_bytes=1),
        "add_chunks": await v.add_chunks(key, did, 1, [chunk()]),
        "commit_version": await v.commit_version(key, did, 1, pages=0),
        "fail_version": await v.fail_version(key, did, 1, reason="timeout"),
        "save_draft": await v.save_draft(key, did, 1, **draft), "claim_draft": await v.claim_draft(key, did, 1, now=NOW),
        "discard_draft": await v.discard_draft(key, did, 1, actor="x"),
        "set_profiles": await v.set_profiles(key, did, ["STAFF"]),
        "delete_document": await v.delete_document(key, did, actor="x")}


NOTHING = {"get_document": None, "get_original": None, "version_text": None, "get_version": None,
           "begin_version": None, "add_chunks": False, "commit_version": COMMIT_DELETED, "fail_version": False,
           "save_draft": False, "claim_draft": (CLAIM_MISSING, None), "discard_draft": DISCARD_MISSING,
           "set_profiles": False, "delete_document": False}


@pytest.mark.parametrize("key", [CASHIER, owner_key(RIVAL, "GUIDE")])
async def test_every_call_on_another_personas_document_is_a_missing_one(key, caplog):
    st, ids = await shelf(("Belay manual", ["STAFF@GUIDE"]))
    did = ids["Belay manual"]
    before = await labels_of(st, did)
    caplog.set_level("INFO", logger="cogno_cortex.documents.view")
    assert await every_call(view(st), key, did) == NOTHING
    assert await view(st).list_documents(key) == []
    assert await labels_of(st, did) == before
    assert {line.split("op=")[1].split()[0] for line in caplog.messages} == set(NOTHING) - {"get_document"}
    assert did not in caplog.text and "CASHIER" not in caplog.text and GYM not in caplog.text


async def test_a_file_is_ingested_through_the_persona_and_stays_the_companys():
    st = store()
    v = view(st)
    doc = await v.create_document(GUIDE, title="Knots", profiles=["STAFF"], media_type=MD, max_documents=1)
    assert (doc.owner_key, doc.profiles) == (GUIDE, ("STAFF",))
    assert await labels_of(st, doc.id) == ("STAFF@GUIDE",)
    version = await v.begin_version(GUIDE, doc.id, sha256=sha("a"), embed_model=MODEL_A, size_bytes=4, original=b"data")
    assert await v.add_chunks(GUIDE, doc.id, version.version, [chunk()])
    assert await v.commit_version(GUIDE, doc.id, version.version, pages=0) == COMMIT_READY
    assert (await v.get_version(GUIDE, doc.id, version.version)).version == version.version
    assert (await v.get_original(GUIDE, doc.id)) is not None
    assert (await v.version_text(GUIDE, doc.id)) is not None
    again = await v.begin_version(GUIDE, doc.id, sha256=sha("c"), embed_model=MODEL_A, size_bytes=4, now=NOW)
    assert await v.fail_version(GUIDE, doc.id, again.version, reason="timeout")
    assert await v.stored_original_bytes(GYM) == 4


async def test_a_draft_belongs_to_the_personas_that_use_its_document():
    st, ids = await shelf(("Belay manual", ["STAFF@GUIDE"]))
    did, v = ids["Belay manual"], view(st)

    async def draft(text: str) -> int:
        version = await v.begin_version(GUIDE, did, sha256=sha(text), embed_model=MODEL_A, size_bytes=4)
        assert await v.save_draft(GUIDE, did, version.version, chunks=[chunk(vector=None)], pages=1,
                                  estimated_tokens=3, expires_at=NOW + timedelta(hours=1))
        return version.version

    first = await draft("a")
    assert [d.document_id for d in await v.pending_drafts(GUIDE)] == [did]
    assert await v.pending_drafts(CASHIER) == []
    assert (await v.claim_draft(GUIDE, did, first, now=NOW))[0] == CLAIM_OK
    second = await draft("b")
    assert await v.discard_draft(GUIDE, did, second, actor="x") == DISCARD_OK

    class Gone:
        async def pending_drafts(self, key): return [SimpleNamespace(document_id="d")]
        async def get_document(self, key, document_id): return None

    assert await view(Gone()).pending_drafts(GUIDE) == []


async def test_the_ceiling_is_the_companys_and_not_the_callers():
    v = view(store(), max_documents=1)
    await v.create_document(GUIDE, title="A", profiles=["STAFF"], media_type=MD, max_documents=99)
    with pytest.raises(Exception) as error:
        await v.create_document(CASHIER, title="B", profiles=["STAFF"], media_type=MD, max_documents=99)
    assert "limit" in type(error.value).__name__.lower() or "many" in type(error.value).__name__.lower()


# ── a write on a document others use too ─────────────────────────────────────────────────────────

async def test_deleting_a_shared_document_takes_it_from_this_persona_only():
    st, ids = await shelf(("Shared", ["STAFF@GUIDE", "STAFF@CASHIER", ALL_PERSONAS_MARK]), ("Mine", ["STAFF@GUIDE"]),
                          ("Odd", ["STAFF@GUIDE@X", "STAFF@GUIDE"]))
    v = view(st)
    assert await v.delete_document(GUIDE, ids["Shared"], actor="x")
    assert await labels_of(st, ids["Shared"]) == ("STAFF@CASHIER",)
    assert await v.get_document(GUIDE, ids["Shared"]) is None
    assert await v.delete_document("gym/kb/GUIDE@X", ids["Odd"], actor="x")
    assert await labels_of(st, ids["Odd"]) == ("STAFF@GUIDE",)
    assert await v.delete_document(GUIDE, ids["Mine"], actor="x")
    assert await st.get_document(COMPANY, ids["Mine"]) is None


@pytest.mark.parametrize("labels", [["STAFF@GUIDE", "STAFF@CASHIER"], ["STAFF@GUIDE", ALL_PERSONAS_MARK]])
async def test_the_readers_of_a_shared_document_are_not_changed_from_one_persona(labels, caplog):
    st, ids = await shelf(("Shared", labels))
    caplog.set_level("INFO", logger="cogno_cortex.documents.view")
    with pytest.raises(SharedDocument) as error:
        await view(st).set_profiles(GUIDE, ids["Shared"], ["OWNER"])
    assert error.value.document_id == ids["Shared"] and ids["Shared"] not in str(error.value)
    assert caplog.messages == ["event=documents_view_refused op=set_profiles reason=shared_document"]
    assert await labels_of(st, ids["Shared"]) == tuple(sorted(labels))


async def test_sending_back_the_plain_room_does_not_open_a_document_kept_to_one():
    # «ROOM» with no persona is no label of a reader: it does not say that every room reads the document.
    st, ids = await shelf(("Wall plan", [f"{WALL}@GUIDE", "ROOM"]))
    assert await view(st).set_profiles(GUIDE, ids["Wall plan"], ["ROOM", "STAFF"])
    assert await labels_of(st, ids["Wall plan"]) == (f"{WALL}@GUIDE", "STAFF@GUIDE")


# ── the company's own calls, and keys of another shape ───────────────────────────────────────────

async def test_a_companys_key_goes_through_as_it_is():
    st, ids = await shelf(("Shared", ["STAFF@GUIDE", "OWNER@CASHIER"]))
    v, did = view(st), ids["Shared"]
    assert [d.title for d in await v.list_documents(COMPANY)] == ["Shared"]
    assert (await v.get_document(COMPANY, did)).profiles == ("OWNER@CASHIER", "STAFF@GUIDE")
    assert await titles(v, COMPANY, "STAFF") == [] and await titles(v, COMPANY, "STAFF@GUIDE") == ["Shared"]
    assert await v.read_served(COMPANY, did, profile="STAFF@GUIDE") is not None
    assert (await v.search(COMPANY, profile="STAFF@GUIDE", text="ropes")).hits
    assert await v.version_text(COMPANY, did) is not None and await v.pending_drafts(COMPANY) == []
    new = await v.create_document(COMPANY, title="N", profiles=["STAFF@GUIDE"], media_type=MD, max_documents=2)
    assert await v.set_profiles(COMPANY, new.id, ["OWNER@GUIDE"]) and await v.delete_document(COMPANY, new.id)
    assert len(await v.tombstones(GYM)) == 1
    assert await v.purge_owner_subtree(GYM, actor="x") == 1


@pytest.mark.parametrize("key", ["", "gym", "gym/files/GUIDE", None])
async def test_a_key_this_view_does_not_know_is_refused(key):
    st, _ = await shelf(("Loose", ["STAFF"]), owner="gym/files/GUIDE")
    with pytest.raises(ValueError):
        await view(st).readable_documents(key, profile="STAFF")
    for switch in (1, "yes", None):
        with pytest.raises(ValueError):
            await view(st, pass_other_keys=switch).readable_documents("gym/files/GUIDE", profile="STAFF")
    assert await titles(view(st, pass_other_keys=True), "gym/files/GUIDE", "STAFF") == ["Loose"]


# ── the store behind it ──────────────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Marked:
    """A document of the guide's alone, as a store gives it."""

    id: str = "d1"
    owner_key: str = COMPANY
    profiles: tuple = ("STAFF@GUIDE",)


class Listening:
    """A store that keeps every call it gets."""

    def __init__(self): self.heard = []

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)

        async def called(*args, **kwargs):
            self.heard.append((name, args, kwargs))
            return Marked() if name in ("get_document", "create_document") else KbSearchResult() if name == "search" else []
        return called


#: One call of each method of the port that takes an owner, with no value that is its default.
ASKED = [
    ("readable_documents", (), {"profile": "STAFF"}), ("list_documents", (), {}), ("get_document", ("d1",), {}),
    ("read_served", ("d1",), {"profile": "STAFF", "after": 11, "limit": 13}),
    ("search", (), {"profile": "STAFF", "text": "ropes", "vector": [0.5], "embed_model": "m@1", "limit": 9, "weights": ("w",)}),
    ("get_original", ("d1",), {"version": 7}), ("get_version", ("d1", 7), {}), ("pending_drafts", (), {}),
    ("version_text", ("d1",), {"version": 7, "page": 3, "after": 11, "limit": 13}),
    ("create_document", (), {"title": "N", "profiles": ("STAFF",), "media_type": MD, "max_documents": 3}),
    ("set_profiles", ("d1", ("STAFF",)), {}), ("delete_document", ("d1",), {"actor": "u7"}),
    ("begin_version", ("d1",), {"sha256": "s", "embed_model": "m@1", "size_bytes": 5, "original": b"o", "now": NOW}),
    ("add_chunks", ("d1", 7, ("c",)), {}), ("commit_version", ("d1", 7), {"pages": 4}),
    ("fail_version", ("d1", 7), {"reason": "timeout"}),
    ("save_draft", ("d1", 7), {"chunks": ("c",), "pages": 2, "estimated_tokens": 3, "expires_at": NOW}),
    ("claim_draft", ("d1", 7), {"now": NOW}), ("discard_draft", ("d1", 7), {"actor": "u7"}),
    ("purge_owner_subtree", (), {"actor": "u7"}), ("tombstones", (), {"limit": 7}), ("stored_original_bytes", (), {})]
#: What the view answers for by itself when a persona asks: the label of the reader, and the company's ceiling.
OF_THE_VIEW = {"readable_documents": {"profile": "STAFF@GUIDE"}, "read_served": {"profile": "STAFF@GUIDE"},
               "search": {"profile": "STAFF@GUIDE"}, "create_document": {"profiles": ("STAFF@GUIDE",), "max_documents": 50}}


@pytest.mark.parametrize("name,args,given", ASKED, ids=[name for name, _, _ in ASKED])
async def test_the_store_hears_everything_the_caller_said(name, args, given):
    """The version, the page, the actor, the limit: one that is dropped on the way is an answer to another
    question, or a deletion nobody signed."""
    if name in ("purge_owner_subtree", "tombstones", "stored_original_bytes"):
        asks = [(GYM, GYM, {}, args)]
    else:
        labelled = ("d1", ("STAFF@GUIDE",)) if name == "set_profiles" else args
        asks = [(COMPANY, COMPANY, {}, args), (GUIDE, COMPANY, OF_THE_VIEW.get(name, {}), labelled)]
    for key, passed_key, changed, passed in asks:
        inner = Listening()
        await getattr(view(inner), name)(key, *args, **given)
        assert inner.heard[-1] == (name, (passed_key, *passed), {**given, **changed}), key


def test_no_argument_of_the_port_is_missing_from_the_calls_above():
    calls = {name: (args, given) for name, args, given in ASKED}
    for name, method in inspect.getmembers(DocumentStore, inspect.isfunction):
        parameters = list(inspect.signature(method).parameters.values())[1:]
        if parameters and parameters[0].name in ("owner_key", "owner_prefix"):
            args, given = calls.pop(name)
            named = {p.name for p in parameters[1 + len(args):]}
            assert named == set(given), name
            assert all(given[p.name] != p.default for p in parameters if p.name in given), name
    assert not calls


def test_every_owner_method_of_the_port_is_translated():
    """A method the port gains and this view does not define is refused when it is asked for, so it cannot be
    read under the wrong key; this says so before that."""
    owned = {name for name, method in inspect.getmembers(DocumentStore, inspect.isfunction)
             if {"owner_key", "owner_prefix"} & set(inspect.signature(method).parameters)}
    assert owned and owned <= set(vars(PersonaDocumentView))


def test_what_a_caller_leaves_out_means_what_the_port_says():
    for name, method in inspect.getmembers(PersonaDocumentView, inspect.isfunction):
        port = getattr(DocumentStore, name, None)
        if port is not None and not name.startswith("_"):
            ours, theirs = (inspect.signature(m).parameters for m in (method, port))
            assert {n: p.default for n, p in ours.items()} == {n: p.default for n, p in theirs.items()}, name


async def test_documents_of_no_known_date_come_last_in_the_order_of_their_ids():
    @dataclass(frozen=True)
    class Doc:
        id: str
        created_at: object = None
        owner_key: str = COMPANY
        profiles: tuple = ()

    class Loose:
        async def readable_documents(self, key, *, profile):
            return [Doc("c"), Doc("a")] if profile.startswith("LEAD") else [Doc("b"), Doc("z", NOW)]

    assert [d.id for d in await view(Loose()).readable_documents(GUIDE, profile="LEAD")] == ["z", "a", "b", "c"]


def test_a_method_with_an_owner_that_is_not_translated_is_refused():
    class Later:
        width = DIM
        _docs = "private"

        def sweep(self, older_than): return older_than
        def export(self, owner_key): return owner_key          # pragma: no cover
        def erase(self, owner_prefix): return owner_prefix     # pragma: no cover
        def bare(self): return "bare"

    v = view(Later())
    assert v.width == DIM and v.sweep(3) == 3 and v.bare() == "bare"
    for name in ("export", "erase"):
        with pytest.raises(AttributeError, match="does not translate"):
            getattr(v, name)
    for name in ("_docs", "absent", "__len__"):
        with pytest.raises(AttributeError):
            getattr(v, name)


def test_a_signature_nobody_can_read_counts_as_an_owner():
    def opaque(anything): return anything                      # pragma: no cover

    opaque.__signature__ = "not one"  # type: ignore[attr-defined]
    Later = type("Later", (), {"opaque": staticmethod(opaque)})
    with pytest.raises(AttributeError, match="does not translate"):
        view(Later()).opaque  # noqa: B018


@pytest.mark.parametrize("ceiling", [0, -1, True, "9", None, 2.0], ids=repr)
def test_a_view_needs_a_ceiling_and_rules(ceiling):
    with pytest.raises(ValueError):
        view(store(), max_documents=ceiling)
    with pytest.raises(TypeError):
        PersonaDocumentView(store(), {"roles": ()}, max_documents=1)  # type: ignore[arg-type]
