"""The rules of a company's documents: what a change writes, and what it refuses to write."""

from __future__ import annotations

from dataclasses import FrozenInstanceError
from types import SimpleNamespace

import pytest

from cogno_cortex.documents.company import (INVALID_PERSONAS, INVALID_ROOMS, INVALID_TARGETS, ONE_PERSONA,
                                            CompanyDocumentError, company_rooms)
from cogno_cortex.documents.readers import (ALL_PERSONAS_MARK, FORBIDDEN_READER, NO_PROFILE, InvalidProfiles,
                                            NotALabelProduct, company_owner_key)
from tests.unit.company_documents_support import (CATALOGUE, CAVE, CAVE_KEY, GYM, RIVAL, WALL, WALL_KEY,
                                                  company, labels_of, shelf)

RULES = company()
COURSE = "ROOM@GUIDE/lead-climbing"


def doc(*labels, title: str = "Manual"):
    return SimpleNamespace(id="d1", title=title, profiles=labels)


async def one(*labels, title: str = "Manual"):
    st, ids = await shelf((title, list(labels)))
    return st, await st.get_document(company_owner_key(GYM), ids[title])


# ── what a document says ─────────────────────────────────────────────────────────────────────────

def test_the_two_halves_of_a_label_set():
    labels = [COURSE, "STAFF@GUIDE", ALL_PERSONAS_MARK, " ", None]
    assert RULES.split_targets(labels) == ((ALL_PERSONAS_MARK, "STAFF@GUIDE"), (COURSE,))
    assert company(is_target=None).split_targets(labels)[1] == ()
    assert company(is_target=lambda side: "yes").split_targets(labels)[1] == ()
    assert RULES.split_targets(None) == ((), ())
    everything = company(is_target=lambda side: True)
    assert everything.split_targets([ALL_PERSONAS_MARK, "STAFF@GUIDE"]) == ((ALL_PERSONAS_MARK,), ("STAFF@GUIDE",))


async def test_what_is_written_and_shown_has_one_order():
    """A set has the order of the process that built it."""
    courses = [f"GUIDE/{n}" for n in range(9)]
    written = []

    class Spy:
        async def set_profiles(self, key, document_id, labels):
            written.append((key, document_id, labels))
            return True

    assert await RULES.set_targets(Spy(), GYM, doc("STAFF@GUIDE"), reversed(courses), known=courses)
    expected = sorted([f"ROOM@{course}" for course in courses] + ["STAFF@GUIDE"])
    assert written == [("gym/kb/*", "d1", expected)]
    marked = doc(*reversed(expected))
    assert RULES.targets_of(marked) == tuple(courses)
    assert RULES.split_targets(marked.profiles)[1] == tuple(sorted(f"ROOM@{course}" for course in courses))


def test_the_rules_are_fixed_and_hear_a_title_as_text():
    with pytest.raises(FrozenInstanceError):
        RULES.one_persona = None  # type: ignore[misc]
    heard = []
    curious = company(one_persona=lambda title: heard.append(title) or False,
                      never_read_by=lambda title: heard.append(title) or ())
    curious.new_labels(["STAFF"], title=None, personas=["GUIDE", "CASHIER"], registry=CATALOGUE)
    assert heard == ["", ""]


def test_a_document_as_a_page_shows_it():
    shown = doc("STAFF@GUIDE", f"{WALL}@GUIDE", f"{CAVE}@GUIDE", COURSE, ALL_PERSONAS_MARK)
    assert RULES.personas_of(shown) == (("GUIDE",), True)
    assert RULES.readers_of(shown) == ("ROOM", "STAFF")
    assert RULES.rooms_of(shown) == tuple(sorted((WALL_KEY, CAVE_KEY)))
    assert RULES.targets_of(shown) == ("GUIDE/lead-climbing",)
    plain = doc("STAFF@GUIDE", "ROOM@GUIDE")
    assert RULES.personas_of(plain) == (("GUIDE",), False)
    assert RULES.rooms_of(plain) is None and RULES.targets_of(plain) == ()
    assert RULES.rooms_of(doc("ROOM#broken@GUIDE")) == ()
    with pytest.raises(NotALabelProduct):
        RULES.personas_of(doc("STAFF@GUIDE", "OWNER@CASHIER"))


@pytest.mark.parametrize("labels,every,wall,cave", [
    (["ROOM@GUIDE"], True, True, True), (["OWNER@CASHIER", "ROOM@CASHIER"], True, True, True), ([f"{WALL}@GUIDE"], False, True, False),
    (["OWNER@GUIDE", "STAFF@GUIDE"], False, False, False), ([COURSE, "OWNER@GUIDE"], False, False, False), ([], False, False, False),
    (["ROOM", "ROOM@", ALL_PERSONAS_MARK], False, False, False), (["ROOM#broken@GUIDE"], False, False, False)], ids=str)
def test_which_documents_a_room_reads(labels, every, wall, cave):
    assert [RULES.read_in_room(doc(*labels), room) for room in ("ROOM", WALL, CAVE)] == [every, wall, cave]
    for nobody in ("OWNER", "ROOM#broken", "", None, 7, []):
        assert RULES.read_in_room(doc("OWNER@GUIDE", "ROOM@GUIDE", "ROOM#broken@GUIDE"), nobody) is False


# ── which personas ───────────────────────────────────────────────────────────────────────────────

async def test_the_personas_change_and_nothing_else_does():
    st, manual = await one("STAFF@GUIDE", f"{WALL}@GUIDE", COURSE)
    assert await RULES.set_personas(st, GYM, manual, personas=["CASHIER", " "], registry=CATALOGUE)
    assert await labels_of(st, manual.id) == tuple(sorted((f"{WALL}@CASHIER", COURSE, "STAFF@CASHIER")))
    assert await RULES.set_personas(st, GYM, manual, personas=["CASHIER", None], all_personas=None, registry=CATALOGUE)
    assert (await labels_of(st, manual.id))[-1] == "STAFF@CASHIER"
    assert await RULES.set_personas(st, GYM, manual, all_personas=True, registry=CATALOGUE)
    assert await labels_of(st, manual.id) == tuple(sorted((
        ALL_PERSONAS_MARK, f"{WALL}@CASHIER", f"{WALL}@GUIDE", COURSE, "STAFF@CASHIER", "STAFF@GUIDE")))


@pytest.mark.parametrize("choice,registry", [
    ({}, CATALOGUE), ({"personas": []}, CATALOGUE), ({"personas": [" "]}, CATALOGUE),
    ({"personas": ["STRANGER"]}, CATALOGUE), ({"personas": ["GUIDE", "STRANGER"]}, CATALOGUE),
    ({"personas": ["INTERNAL"]}, CATALOGUE), ({"personas": ["GUIDE"]}, None),
    ({"all_personas": True}, None), ({"all_personas": True, "personas": ["GUIDE"]}, CATALOGUE),
    ({"all_personas": "yes"}, CATALOGUE), ({"all_personas": 1, "personas": ["GUIDE"]}, CATALOGUE)])
async def test_a_choice_of_personas_that_says_nothing_or_too_much_is_refused(choice, registry):
    st, manual = await one("STAFF@GUIDE")
    with pytest.raises(CompanyDocumentError) as error:
        await RULES.set_personas(st, GYM, manual, registry=registry, **choice)
    assert error.value.reason == str(error.value) == INVALID_PERSONAS
    assert await labels_of(st, manual.id) == ("STAFF@GUIDE",)


async def test_a_document_of_one_persona_stays_with_one():
    st, waiver = await one("STAFF@GUIDE", title="Waiver of risk")
    for choice in ({"all_personas": True}, {"personas": ["GUIDE", "CASHIER"]}):
        with pytest.raises(CompanyDocumentError) as error:
            await RULES.set_personas(st, GYM, waiver, registry=CATALOGUE, **choice)
        assert error.value.reason == ONE_PERSONA
    assert await RULES.set_personas(st, GYM, waiver, personas=["CASHIER"], registry=CATALOGUE)
    assert await labels_of(st, waiver.id) == ("STAFF@CASHIER",)


async def test_only_false_says_a_document_may_have_two_personas():
    st, manual = await one("STAFF@GUIDE")
    with pytest.raises(CompanyDocumentError):
        await company(one_persona=lambda title: None).set_personas(
            st, GYM, manual, personas=["GUIDE", "CASHIER"], registry=CATALOGUE)
    assert await company(one_persona=None).set_personas(
        st, GYM, manual, personas=["GUIDE", "CASHIER"], registry=CATALOGUE)


# ── who reads it ─────────────────────────────────────────────────────────────────────────────────

async def test_the_readers_change_and_nothing_else_does():
    st, manual = await one("STAFF@GUIDE", "STAFF@CASHIER", ALL_PERSONAS_MARK, COURSE)
    assert await RULES.set_readers(st, GYM, manual, ["owner", "VISITOR"])
    assert await labels_of(st, manual.id) == tuple(sorted((
        ALL_PERSONAS_MARK, COURSE, "OWNER@CASHIER", "OWNER@GUIDE", "VISITOR@CASHIER", "VISITOR@GUIDE")))


@pytest.mark.parametrize("stored,change,expected", [
    ((f"{WALL}@GUIDE",), {"profiles": ["ROOM", "STAFF"]}, (f"{WALL}@GUIDE", "STAFF@GUIDE")),
    ((f"{WALL}@GUIDE",), {"profiles": ["STAFF"]}, ("STAFF@GUIDE",)),
    ((f"{WALL}@GUIDE",), {"all_rooms": True}, ("ROOM@GUIDE",)),
    ((f"{WALL}@GUIDE",), {}, (f"{WALL}@GUIDE",)),
    (("ROOM@GUIDE", "STAFF@GUIDE"), {"rooms": [WALL_KEY]}, (f"{WALL}@GUIDE", "STAFF@GUIDE")),
    ((f"{WALL}@GUIDE",), {"rooms": [CAVE_KEY, f" {WALL_KEY} "]}, tuple(sorted((f"{WALL}@GUIDE", f"{CAVE}@GUIDE")))),
    (("STAFF@GUIDE",), {"profiles": ["ROOM"], "rooms": [WALL_KEY]}, (f"{WALL}@GUIDE",))])
async def test_which_rooms_read_a_document(stored, change, expected):
    st, manual = await one(*stored)
    assert await RULES.set_readers(st, GYM, manual, known_rooms=[WALL_KEY, CAVE_KEY], **change)
    assert await labels_of(st, manual.id) == expected


@pytest.mark.parametrize("change", [
    {"rooms": []}, {"rooms": [" "]}, {"rooms": ["f" * 16]}, {"rooms": [WALL_KEY], "all_rooms": True},
    {"rooms": [WALL_KEY], "profiles": ["STAFF"]}, {"rooms": [WALL_KEY], "known_rooms": None},
    {"rooms": [None], "known_rooms": ["None"]}, {"rooms": [WALL_KEY, None], "known_rooms": [WALL_KEY]},
    {"all_rooms": "yes"}, {"all_rooms": 1}])
async def test_a_choice_of_rooms_that_nobody_can_check_is_refused(change):
    st, manual = await one("ROOM@GUIDE")
    with pytest.raises(CompanyDocumentError) as error:
        await RULES.set_readers(st, GYM, manual, **{"known_rooms": [WALL_KEY], **change})
    assert error.value.reason == INVALID_ROOMS
    assert await labels_of(st, manual.id) == ("ROOM@GUIDE",)


async def test_a_reader_the_title_forbids_is_never_written():
    st, waiver = await one("STAFF@GUIDE", title="Waiver of risk")
    for change in ({"profiles": ["ROOM"]}, {"profiles": ["STAFF", "ROOM"], "rooms": [WALL_KEY],
                                            "known_rooms": [WALL_KEY]}):
        with pytest.raises(InvalidProfiles) as error:
            await RULES.set_readers(st, GYM, waiver, **change)
        assert error.value.reason == FORBIDDEN_READER
    with pytest.raises(InvalidProfiles) as error:
        await RULES.set_readers(st, GYM, waiver, [])
    assert error.value.reason == NO_PROFILE
    assert await labels_of(st, waiver.id) == ("STAFF@GUIDE",)
    assert RULES.refuse_readers("Waiver", ["STAFF"]) == ["STAFF"]
    assert company(never_read_by=None).refuse_readers("Waiver", ["ROOM"]) == ["ROOM"]
    with pytest.raises(InvalidProfiles):
        company(never_read_by=lambda title: "ROOM").refuse_readers("x", [WALL])


# ── targets ──────────────────────────────────────────────────────────────────────────────────────

async def test_the_targets_change_and_nothing_else_does():
    st, manual = await one("STAFF@GUIDE", ALL_PERSONAS_MARK, COURSE)
    known = ["GUIDE/knots", "GUIDE/lead-climbing", "CASHIER"]
    assert await RULES.set_targets(st, GYM, manual, [" GUIDE/knots "], known=known)
    assert await labels_of(st, manual.id) == (ALL_PERSONAS_MARK, "ROOM@GUIDE/knots", "STAFF@GUIDE")
    assert await RULES.set_targets(st, GYM, manual, ["GUIDE/knots"], known=["GUIDE/knots"])
    for targets, listed in ((["GUIDE/new"], known), (["CASHIER"], known), (["GUIDE/knots"], None), (["GUIDE/knots", " "], known),
                            (["GUIDE/knots", "CASHIER"], known)):
        with pytest.raises(CompanyDocumentError) as error:
            await RULES.set_targets(st, GYM, manual, targets, known=listed)
        assert error.value.reason == INVALID_TARGETS
    with pytest.raises(CompanyDocumentError):
        await company(is_target=lambda side: True).set_targets(st, GYM, manual, [None], known=["None"])
    with pytest.raises(CompanyDocumentError):
        await company(is_target=None).set_targets(st, GYM, manual, ["GUIDE/knots"], known=known)
    assert await RULES.set_targets(st, GYM, manual, None, known=None)
    assert await labels_of(st, manual.id) == (ALL_PERSONAS_MARK, "STAFF@GUIDE")


async def test_a_document_of_one_persona_has_no_target():
    st, waiver = await one("STAFF@GUIDE", title="Waiver of risk")
    with pytest.raises(CompanyDocumentError) as error:
        await RULES.set_targets(st, GYM, waiver, [], known=[])
    assert error.value.reason == ONE_PERSONA


async def test_a_document_that_no_room_may_read_opens_to_no_target():
    """A target is read by its rooms, so it gives a reader like any other."""
    forbidding = company(one_persona=None)
    st, waiver = await one("OWNER@GUIDE", title="Waiver of risk")
    with pytest.raises(InvalidProfiles) as error:
        await forbidding.set_targets(st, GYM, waiver, ["GUIDE/knots"], known=["GUIDE/knots"])
    assert error.value.reason == FORBIDDEN_READER and await labels_of(st, waiver.id) == ("OWNER@GUIDE",)
    with pytest.raises(CompanyDocumentError):
        await forbidding.set_targets(st, GYM, waiver, ["GUIDE/new"], known=["GUIDE/knots"])
    allowed = company(one_persona=None, never_read_by=lambda title: ("VISITOR",))
    assert await allowed.set_targets(st, GYM, waiver, ["GUIDE/knots"], known=["GUIDE/knots"])
    marked = await st.get_document(company_owner_key(GYM), waiver.id)
    assert await forbidding.set_targets(st, GYM, marked, [], known=None)
    assert await labels_of(st, waiver.id) == ("OWNER@GUIDE",)


# ── a new document, the list, the deletion ───────────────────────────────────────────────────────

def test_the_labels_a_new_document_is_created_with():
    made = RULES.new_labels(["staff", "ROOM"], title="Manual", personas=["GUIDE"], registry=CATALOGUE,
                            rooms=[WALL_KEY], known_rooms=[WALL_KEY])
    assert made == (f"{WALL}@GUIDE", "STAFF@GUIDE")
    assert RULES.new_labels(["OWNER"], title="Manual", all_personas=True, registry=CATALOGUE) == (
        ALL_PERSONAS_MARK, "OWNER@CASHIER", "OWNER@GUIDE")
    with pytest.raises(InvalidProfiles):
        RULES.new_labels(["ROOM"], title="Waiver", personas=["GUIDE"], registry=CATALOGUE)
    with pytest.raises(InvalidProfiles):
        RULES.new_labels([], title="Manual", personas=["GUIDE"], registry=CATALOGUE)
    with pytest.raises(CompanyDocumentError):
        RULES.new_labels(["OWNER"], title="Waiver", all_personas=True, registry=CATALOGUE)


async def test_the_list_of_a_company_and_of_one_persona():
    st, ids = await shelf(("A", ["STAFF@GUIDE"]), ("B", ["STAFF@CASHIER"]), ("C", ["OWNER@CASHIER", ALL_PERSONAS_MARK]))
    await shelf(("Theirs", ["STAFF@GUIDE"]), owner=company_owner_key(RIVAL), st=st)

    async def titles(**kw):
        return [d.title for d in await RULES.documents(st, GYM, **kw)]

    assert await titles() == await titles(persona="") == ["A", "B", "C"]
    assert await titles(persona=" GUIDE ") == ["A", "C"]
    assert await titles(persona="CASHIER") == ["B", "C"]
    assert await RULES.delete(st, GYM, SimpleNamespace(id=ids["B"]), actor="x")
    assert await titles() == ["A", "C"]
    assert not await RULES.delete(st, RIVAL, SimpleNamespace(id=ids["A"]))
    assert await titles() == ["A", "C"]


# ── personas that came later, and the company's rooms ────────────────────────────────────────────

async def test_only_the_documents_of_all_personas_gain_the_new_ones(caplog):
    st, ids = await shelf(("All", ["STAFF@GUIDE", ALL_PERSONAS_MARK, COURSE]), ("One", ["STAFF@GUIDE"]))
    caplog.set_level("INFO", logger="cogno_cortex.documents.company")
    assert await RULES.expand_all_personas(st, [GYM, RIVAL], CATALOGUE) == (1, 1)
    assert await labels_of(st, ids["All"]) == tuple(sorted((ALL_PERSONAS_MARK, COURSE, "STAFF@CASHIER", "STAFF@GUIDE")))
    assert await labels_of(st, ids["One"]) == ("STAFF@GUIDE",)
    assert await RULES.expand_all_personas(st, [GYM], CATALOGUE) == (0, 0)
    assert caplog.messages == ["event=documents_personas_expanded documents=1 labels=1",
                               "event=documents_personas_expanded documents=0 labels=0"]


async def test_a_write_that_did_not_happen_is_not_counted():
    class Gone:
        async def list_documents(self, key): return [doc("STAFF@GUIDE", ALL_PERSONAS_MARK)]
        async def set_profiles(self, *a): return False

    assert await RULES.expand_all_personas(Gone(), [GYM], CATALOGUE) == (0, 0)


async def test_the_rooms_of_a_company(caplog):
    class Groups:
        async def list_groups(self, company_id):
            assert company_id == GYM
            return [SimpleNamespace(group_id=g, name=n, persona_id=p, enabled=e) for g, n, p, e in (
                ("wall-chat", "wall", "GUIDE", 1), ("cave-chat", None, None, 0), (" ", "x", "", 1), (None, "y", "", 1))]

    class Down:
        async def list_groups(self, company_id): raise ConnectionError("secret text")

    assert await company_rooms(Groups(), GYM) == [
        {"key": CAVE_KEY, "name": "", "persona_id": "", "enabled": False},
        {"key": WALL_KEY, "name": "wall", "persona_id": "GUIDE", "enabled": True}]
    class Quiet:
        async def list_groups(self, company_id): return None

    assert await company_rooms(Quiet(), GYM) == []
    assert await company_rooms(None, GYM) is None
    assert await company_rooms(Down(), GYM) is None
    assert caplog.messages == ["event=documents_rooms_unreadable error=ConnectionError"]
