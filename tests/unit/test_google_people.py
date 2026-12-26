"""Which teacher and which calendar a person is: what may be stored, and an exact comparison."""

from __future__ import annotations

import pytest

from cogno_cortex.google.people import (KEY_HAS_BLANKS, KEY_IS_ALIAS, KEY_NOT_ONE_LINE, KEY_TOO_LONG, MIXED_ENTRIES,
                                        TeacherKeyRefused, address_of_domain, calendar_key_refusal, email_domain, how_teacher_matches,
                                        is_email_key, name_set, teacher_key_entries, teacher_key_refusal, teacher_matches)


@pytest.mark.parametrize("raw, entries", [
    ("Oda Brix", ("Oda Brix",)), ("  Oda  Brix ", ("Oda  Brix",)), ("10234", ("10234",)), ("", ()), (None, ()),
    (" ; , ", ()), ("Oda, Ulf", ("Oda, Ulf",)),
    ("Oda@Example.com", ("oda@example.com",)), ("b@x.test; a@x.test,B@X.test  c@x.test", ("b@x.test", "a@x.test", "c@x.test")),
], ids=repr)
def test_a_key_is_one_name_or_a_list_of_addresses(raw, entries):
    assert teacher_key_entries(raw) == entries


@pytest.mark.parametrize("raw, entry", [("oda@example.com; Brix", "Brix"), ("Oda <oda@example.com>", "Oda"), ("oda@clay", "oda@clay"),
                                        ("@example.com", "@example.com"), ("a@b@c.test", "a@b@c.test")], ids=repr)
def test_an_entry_that_is_no_address_refuses_the_whole_list(raw, entry):
    with pytest.raises(TeacherKeyRefused) as refused:
        teacher_key_entries(raw)
    assert (refused.value.reason, refused.value.entry, str(refused.value)) == (MIXED_ENTRIES, entry, MIXED_ENTRIES)


def test_the_reasons_are_words_a_door_can_look_up():
    assert (MIXED_ENTRIES, KEY_NOT_ONE_LINE, KEY_TOO_LONG, KEY_HAS_BLANKS, KEY_IS_ALIAS) == (
        "mixed_entries", "key_not_one_line", "key_too_long", "key_has_blanks", "key_is_alias")


@pytest.mark.parametrize("value, teacher, calendar", [
    ("Oda Brix", None, KEY_HAS_BLANKS), ("oda@example.org", None, None), ("x" * 15, None, None),
    ("primary", None, KEY_IS_ALIAS), ("PRIMARY", None, KEY_IS_ALIAS), ("primary2", None, None), ("a@primary", None, None),
    ("x" * 16, KEY_TOO_LONG, KEY_TOO_LONG), ("a\nb", KEY_NOT_ONE_LINE, KEY_NOT_ONE_LINE),
    ("a\tb", KEY_NOT_ONE_LINE, KEY_NOT_ONE_LINE), ("a\u2028b", KEY_NOT_ONE_LINE, KEY_NOT_ONE_LINE),
    ("a\u2029b", KEY_NOT_ONE_LINE, KEY_NOT_ONE_LINE), ("a\x00b", KEY_NOT_ONE_LINE, KEY_NOT_ONE_LINE)], ids=repr)
def test_what_a_door_does_not_store(value, teacher, calendar):
    assert teacher_key_refusal(value, max_chars=15) == teacher
    assert calendar_key_refusal(value, max_chars=15) == calendar


@pytest.mark.parametrize("text, domain", [("Oda@Example.COM ", "example.com"), ("oda@clay", ""), ("Oda Brix", ""), ("", ""),
                                          (None, ""), ("o da@example.com", ""), ("a@b.test@example.com", "")], ids=repr)
def test_the_domain_of_an_address(text, domain):
    assert (email_domain(text), is_email_key(text)) == (domain, bool(domain))


@pytest.mark.parametrize("addresses, domain, one", [
    (["o@example.net", "Oda@Example.com", "b@example.com"], " Example.com ", "Oda@Example.com"), (["o@example.net"], "example.com", ""),
    (["o@example.net", "no address"], "", ""), (["no address"], None, ""), ([], "example.com", ""),
    (["o@example.com"], None, "")], ids=str)
def test_the_address_to_suggest_is_the_persons_own_and_of_that_domain(addresses, domain, one):
    assert address_of_domain(addresses, domain) == one


@pytest.mark.parametrize("key, teacher, how", [
    ("Oda Brix", ("t1", "Oda Brix", "oda@example.com"), "name"),
    ("Oda  Brix", ("t1", "Oda Brix"), "name"),
    ("oda brix", ("t1", "Oda Brix"), ""),
    ("Oda", ("t1", "Oda Brix"), ""), ("Oda Brix", ("t1", "Oda Brix Mell"), ""), ("Oda Brix Mell", ("t1", "Oda Brix"), ""),
    ("t1", ("t1", "Oda Brix"), "id"), ("T1", ("t1", "Oda Brix"), ""), ("t", ("t1", "Oda Brix"), ""),
    ("t1", ("t2", "t1"), "name"),
    ("ODA@example.com", ("t1", "Oda Brix", " Oda@Example.com"), "email"), ("oda@example.com", ("t1", "Oda Brix", ""), ""),
    ("oda@example.com", ("t1", "oda@example.com", "ulf@example.com"), ""), ("oda@example.com", ("oda@example.com", "", ""), ""),
    ("oda@example.com", ("t1", "", None), ""),
    ("", ("", "", ""), ""), (" ", ("", " ", ""), ""), (None, (None, None, None), ""),
    ("None", (None, None, None), ""), ("X", ("", "", ""), ""), (None, ("None", "None", ""), ""), ("", ("X", "X", ""), ""),
], ids=str)
def test_the_comparison_is_exact(key, teacher, how):
    assert how_teacher_matches(key, *teacher) == how
    assert teacher_matches(key, *teacher) is bool(how)


def test_fold_puts_two_spellings_together_and_never_two_people():
    assert how_teacher_matches("ODA BRIX", "t1", "Oda  Brix", fold=str.lower) == "name"
    assert how_teacher_matches("ODA", "t1", "Oda Brix", fold=str.lower) == ""
    assert how_teacher_matches("T1", "t1", "Oda", fold=str.lower) == ""


@pytest.mark.parametrize("roles", ["CHIEF", {""}, {" "}, {None}, [7]], ids=["text", "blank", "blanks", "none", "number"])
def test_a_set_of_names_that_is_none(roles):
    with pytest.raises(TypeError, match="^readers is a set of names$"):
        name_set("readers", roles)
    assert name_set("readers", iter(["CHIEF", "COACH"])) == {"CHIEF", "COACH"} and name_set("readers", ()) == frozenset()


def test_a_key_that_folds_to_nothing_is_nobody():
    def letters(text):
        return "".join(ch for ch in text if ch.isalpha())
    assert how_teacher_matches("--", "t1", "...", fold=letters) == ""
    assert how_teacher_matches("--", "t1", "", fold=letters) == ""
