"""The readers' vocabulary: which words a store compares, and who they are."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from cogno_cortex.documents.readers import (ALL_PERSONAS_MARK, NO_PROFILE, UNKNOWN_PROFILE, InvalidProfiles,
                                            NotALabelProduct, ReaderRules, company_label_plan, company_owner_key,
                                            document_labels, document_personas, owner_key, persona_label,
                                            personas_in, room_key, split_labels, split_owner_key)
from tests.unit.company_documents_support import CATALOGUE, GYM, RIVAL, RULES, WALL, WALL_KEY, rules


# ── keys ─────────────────────────────────────────────────────────────────────────────────────────

def test_the_company_comes_first_in_every_key():
    assert owner_key(" gym ", "GUIDE") == "gym/kb/GUIDE"
    assert company_owner_key("gym") == "gym/kb/*"
    assert split_owner_key("gym/kb/GUIDE") == ("gym", "GUIDE")
    assert split_owner_key("gym/kb/*") == ("gym", "*")


@pytest.mark.parametrize("company,persona", [("", "GUIDE"), (None, "GUIDE"), ("  ", "GUIDE"), ("gym/x", "GUIDE"),
                                             ("gym", ""), ("gym", None), ("gym", "A/B"), ("gym", "*"),
                                             ("gym", " * ")])
def test_a_key_that_would_be_somebody_elses_is_refused(company, persona):
    with pytest.raises(ValueError):
        owner_key(company, persona)


@pytest.mark.parametrize("company", ["", None, " ", "gym/other"])
def test_a_company_key_needs_one_company(company):
    with pytest.raises(ValueError):
        company_owner_key(company)


@pytest.mark.parametrize("key", ["", None, "gym", "gym/kb", "gym/kb/GUIDE/x", "gym/files/GUIDE"])
def test_another_shape_is_no_document_key(key):
    assert split_owner_key(key) is None


# ── labels ───────────────────────────────────────────────────────────────────────────────────────

def test_labels_are_the_product_and_split_back():
    labels = document_labels(["STAFF", "ROOM"], ["GUIDE", "CASHIER", "GUIDE"])
    assert labels == ("ROOM@CASHIER", "ROOM@GUIDE", "STAFF@CASHIER", "STAFF@GUIDE")
    assert split_labels((*labels, ALL_PERSONAS_MARK, " ", None)) == (("ROOM", "STAFF"), ("CASHIER", "GUIDE"))
    assert document_labels(["STAFF"], []) == () == document_labels([], ["GUIDE"])
    assert split_labels(None) == ((), ()) and split_labels(["STAFF@GUIDE"]) == (("STAFF",), ("GUIDE",))


@pytest.mark.parametrize("labels", [["STAFF"], ["@GUIDE"], ["STAFF@"], ["STAFF@A@B"],
                                    ["STAFF@GUIDE", "OWNER@GUIDE", "OWNER@CASHIER"]])
def test_labels_that_are_no_product_have_no_answer(labels):
    with pytest.raises(NotALabelProduct):
        split_labels(labels)


@pytest.mark.parametrize("profile,persona", [("", "GUIDE"), ("STAFF", " "), ("ST@FF", "GUIDE"), ("STAFF", "A@B"),
                                             (None, "GUIDE"), ("STAFF", None)])
def test_neither_side_of_a_label_may_hold_the_separator_or_be_blank(profile, persona):
    with pytest.raises(ValueError):
        persona_label(profile, persona)


def test_the_personas_of_a_label_set():
    assert personas_in(["STAFF@GUIDE", "OWNER@CASHIER", ALL_PERSONAS_MARK, "bare", "A@B@C"]) == {
        "GUIDE", "CASHIER", "B@C"}
    assert personas_in(None) == set()
    assert document_personas(CATALOGUE) == ("CASHIER", "GUIDE")
    assert document_personas(None) == ()


def test_a_persona_document_becomes_a_company_one_for_the_same_readers():
    assert company_label_plan("gym/kb/GUIDE", ["STAFF", "ROOM"]) == ("gym/kb/*", ("ROOM@GUIDE", "STAFF@GUIDE"))
    for key in ("gym/kb/*", "gym/files/GUIDE", ""):
        with pytest.raises(ValueError):
            company_label_plan(key, ["STAFF"])


def test_every_answer_is_in_one_order():
    """A set has the order of the process that built it; what is stored and compared has one."""
    names = [f"R{n}" for n in range(9)]
    many = rules(roles=("VISITOR", *names), also_reads={})
    assert split_labels(document_labels(names, names)) == (tuple(names), tuple(names))
    assert many.published_to(reversed(names)) == many.keep_restriction(reversed(names), []) == tuple(names)
    assert many.profiles_on([f"{name}@GUIDE" for name in reversed(names)], "GUIDE") == tuple(names)
    assert InvalidProfiles(UNKNOWN_PROFILE, reversed(names)).unknown == tuple(names)


# ── the host's readers ───────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("changes,error", [
    ({"roles": "VISITOR"}, TypeError),
    ({"roles": ("VISITOR", "STAFF", "LEAD", "owner")}, ValueError),
    ({"roles": ("VISITOR", "STAFF", "LEAD", "STAFF")}, ValueError),
    ({"roles": ("VISITOR", "STAFF", "LEAD", ALL_PERSONAS_MARK)}, ValueError),
    ({"roles": ("VISITOR", "STAFF", "LEAD", 5)}, ValueError),
    ({"room": "STAFF"}, ValueError),
    ({"room": "RO#OM"}, ValueError),
    ({"least": "NOBODY"}, ValueError),
    ({"also_reads": {"LEAD": "NOBODY"}}, ValueError),
    ({"also_reads": {"NOBODY": "STAFF"}}, ValueError),
    ({"also_reads": {"LEAD": "LEAD"}}, ValueError),
    ({"also_reads": {"VISITOR": "STAFF"}}, ValueError),
])
def test_rules_that_would_open_something_are_not_built(changes, error):
    with pytest.raises(error):
        rules(**changes)


def test_the_rules_cannot_be_changed_afterwards():
    given = {"LEAD": "STAFF"}
    built = rules(also_reads=given)
    given["STAFF"] = "OWNER"
    assert dict(built.also_reads) == {"LEAD": "STAFF"}
    with pytest.raises(TypeError):
        built.also_reads["STAFF"] = "OWNER"  # type: ignore[index]
    assert hash(built) == hash(rules())


@pytest.mark.parametrize("role,profile", [
    ("OWNER", "OWNER"), (" owner ", "OWNER"), ("Lead", "LEAD"), ("", "VISITOR"), (None, "VISITOR"),
    ("  ", "VISITOR"), ("CHIEF", "VISITOR"), ("ROOM", "VISITOR"), ("OWNER@GUIDE", "VISITOR"),
    ("\u017ftaff", "VISITOR")])
def test_a_person_is_a_declared_role_or_the_least_one(role, profile):
    assert RULES.profile_of(role) == profile


def test_a_role_nobody_declared_stays_itself_to_be_compared():
    assert [RULES.normalize(role) for role in (" chief ", "", None, "\u017ftaff")] == ["CHIEF", "VISITOR", "VISITOR", "VISITOR"]


def test_what_a_host_does_not_say_is_the_stricter_answer():
    bare = ReaderRules(roles=["VISITOR", "STAFF"], least="VISITOR", room="ROOM")  # type: ignore[arg-type]
    assert bare.roles == ("VISITOR", "STAFF") and dict(bare.also_reads) == {}
    assert bare.room_profile(GYM, group()) == "ROOM" and bare.profile_of("\u017ftaff") == "VISITOR"


def test_a_role_that_is_not_text_is_nobody_to_guess():
    with pytest.raises(TypeError):
        RULES.profile_of(["OWNER"])  # type: ignore[arg-type]


def test_a_letter_that_only_looks_like_a_role_is_accepted_on_request():
    loose = rules(fold_unicode_case=True)
    assert loose.profile_of("\u017ftaff") == "STAFF"
    assert loose.published_to(["\u017ftaff"]) == ("STAFF",)
    with pytest.raises(InvalidProfiles):
        RULES.published_to(["\u017ftaff"])


def test_a_document_is_published_to_declared_readers():
    assert RULES.profiles == ("LEAD", "OWNER", "ROOM", "STAFF", "VISITOR")
    assert RULES.published_to([" staff ", "ROOM", "", None]) == ("ROOM", "STAFF")
    assert RULES.published_to("owner") == ("OWNER",)


@pytest.mark.parametrize("raw,reason", [(None, NO_PROFILE), ([], NO_PROFILE), ([" "], NO_PROFILE), (7, NO_PROFILE),
                                        (["STAFF", "CHIEF"], UNKNOWN_PROFILE), ([WALL], UNKNOWN_PROFILE)])
def test_one_reader_nobody_declared_refuses_them_all(raw, reason):
    with pytest.raises(InvalidProfiles) as error:
        RULES.published_to(raw)
    assert error.value.reason == str(error.value) == reason


def test_the_refused_names_are_apart_and_cut():
    with pytest.raises(InvalidProfiles) as error:
        RULES.published_to(["z" * 90, *(f"n{i}" for i in range(50))])
    assert len(error.value.unknown) == 20 and max(map(len, error.value.unknown)) == 32
    assert "z" not in str(error.value)


# ── rooms ────────────────────────────────────────────────────────────────────────────────────────

def group(company: str = GYM, chat: str = "wall-chat") -> SimpleNamespace:
    return SimpleNamespace(tenant_id=company, group_id=chat)


def test_a_room_key_names_one_group_of_one_company():
    assert room_key(GYM, "wall-chat") == room_key(" gym ", " wall-chat ") == WALL_KEY
    assert len({room_key(GYM, "a"), room_key(RIVAL, "a"), room_key(GYM, "b")}) == 3
    for pair in ((GYM, ""), ("", "a"), (GYM, None), (None, "a")):
        with pytest.raises(ValueError):
            room_key(*pair)


def test_a_known_group_of_this_company_reads_with_its_key():
    assert RULES.room_profile(GYM, group()) == RULES.room_profile(" gym ", group(" gym")) == WALL
    assert RULES.room_profile_of_key(WALL_KEY) == WALL
    assert RULES.room_key_in(WALL) == WALL_KEY


@pytest.mark.parametrize("company,chat", [
    (GYM, None), (None, group("None")), ("None", group(None)), (GYM, group(RIVAL)), (GYM, group(chat=" ")), ("", group("")), (GYM, SimpleNamespace())])
def test_any_other_group_reads_as_the_plain_room(company, chat):
    assert RULES.room_profile(company, chat) == "ROOM"


@pytest.mark.parametrize("switch", [False, 1, "yes", None], ids=repr)
def test_keys_are_for_a_host_that_says_true(switch):
    built = rules(keyed_rooms=switch)
    assert built.room_profile(GYM, group()) == built.room_profile_of_key(WALL_KEY) == "ROOM"


@pytest.mark.parametrize("key", ["", None, "xyz", WALL_KEY.upper(), WALL_KEY + "0", 7], ids=repr)
def test_a_key_of_another_shape_is_no_room(key):
    with pytest.raises(ValueError):
        RULES.profile_of_room_key(key)
    assert RULES.room_profile_of_key(key) == "ROOM"
    assert RULES.room_key_in(f"ROOM#G{key}") is None
    assert not RULES.is_room(f"ROOM#G{key}")


def test_what_is_a_room_and_what_it_is_shown_as():
    assert RULES.is_room("ROOM") and RULES.is_room(WALL)
    assert not RULES.is_room("STAFF") and not RULES.is_room(None) and not RULES.is_room("STAFF#G" + WALL_KEY)
    assert RULES.room_key_in("LEAD#G" + WALL_KEY) is None and not RULES.is_room("LEAD#G" + WALL_KEY)
    assert RULES.room_key_in("ROOM") is None and RULES.room_key_in(None) is None
    assert [RULES.base(p) for p in (WALL, "ROOM#broken", "ROOM", "ROOMY", "STAFF")] == [
        "ROOM", "ROOM", "ROOM", "ROOMY", "STAFF"]


def test_a_document_kept_to_some_rooms_stays_kept_to_them():
    assert RULES.restricted_rooms([WALL, "STAFF"]) == (WALL,)
    assert RULES.restricted_rooms([WALL, "ROOM"]) == () == RULES.restricted_rooms(["STAFF"])
    assert RULES.restricted_rooms(None) == ()
    assert RULES.keep_restriction(["ROOM", "STAFF"], [WALL]) == (WALL, "STAFF")
    assert RULES.keep_restriction(["STAFF"], [WALL]) == ("STAFF",)
    assert RULES.keep_restriction(["ROOM"], ["ROOM", WALL]) == ("ROOM",)
    assert RULES.keep_restriction(["ROOM"], ["STAFF"]) == ("ROOM",)
    assert RULES.keep_restriction(None, [WALL]) == ()


# ── one reader, one persona ──────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("profile,labels", [
    ("VISITOR", ("VISITOR@GUIDE",)), ("STAFF", ("STAFF@GUIDE",)), ("OWNER", ("OWNER@GUIDE",)),
    ("ROOM", ("ROOM@GUIDE",)), ("LEAD", ("STAFF@GUIDE", "LEAD@GUIDE")), (WALL, ("ROOM@GUIDE", f"{WALL}@GUIDE")),
    ("ROOM#broken", ()), ("ROOM#", ()), ("STAFF#G" + WALL_KEY, ())])
def test_the_labels_a_reader_may_read(profile, labels):
    assert RULES.reader_labels(profile, "GUIDE") == labels


def test_the_profiles_a_document_has_on_a_persona():
    labels = ["STAFF@GUIDE", f"{WALL}@GUIDE", "OWNER@CASHIER", ALL_PERSONAS_MARK, "@GUIDE", "GUIDE"]
    assert RULES.profiles_on(labels, "GUIDE") == ("ROOM", "STAFF")
    assert RULES.profiles_on(labels, "CASHIER") == ("OWNER",)
    assert RULES.profiles_on(labels, "") == () == RULES.profiles_on(None, "GUIDE")
