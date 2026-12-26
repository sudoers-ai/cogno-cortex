"""Finding a thing by name: an equal name without a rule, and how a rule's answer is read."""

from __future__ import annotations

import logging
from types import SimpleNamespace as Said

import pytest

from cogno_cortex.google.names import Found, NameSearches, find_name

ENTRIES = [("a", "Glazing Mornings"), ("a", "Glazing"), ("b", "Glazing Nights"), ("b", "Glazing"), ("c", "Throwing")]


def option(id_, score=1.0):
    return Said(id=id_, score=score)


def answering(**answer):
    return lambda query, entries, said="": Said(**{"outcome": "none", "chosen": None, "options": (), **answer})


@pytest.mark.parametrize("query, found", [
    ("Throwing", Found(one="c")), ("  Throwing ", Found(one="c")), ("Glazing", Found(several=("a", "b"))),
    ("Glazing Nights", Found(one="b")), ("glazing nights", Found()), ("Throw", Found()), ("c", Found()),
    ("", Found()), ("  ", Found())], ids=repr)
def test_without_a_rule_only_an_equal_name_counts(query, found, caplog):
    assert find_name(query, ENTRIES, None) == found
    assert caplog.records == []


@pytest.mark.parametrize("answer, found", [
    (dict(outcome="sure", chosen=option("c")), Found(one="c")),
    (dict(outcome="sure", chosen=option("c", 0.2)), Found(one="c")),
    (dict(outcome="sure", chosen=option("zz")), Found()),
    (dict(outcome="sure", chosen=option(7)), Found()),
    (dict(outcome="sure", chosen=None, options=[option("a")]), Found()),
    (dict(outcome="ask", chosen=option("c"), options=[option("a"), option("b")]), Found(several=("a", "b"))),
    (dict(outcome="ask", options=[option("a"), option("b"), option("a")]), Found(several=("a", "b"))),
    (dict(outcome="ask", options=[option("a"), option("b", 0.99)]), Found(near=("a", "b"))),
    (dict(outcome="ask", options=[option("a"), option("b"), option("c", 0.4)]), Found(several=("a", "b"))),
    (dict(outcome="ask", options=[option("a"), option("b", True)]), Found(near=("a", "b"))),
    (dict(outcome="ask", options=[option("a"), option("b", None)]), Found(near=("a", "b"))),
    (dict(outcome="ask", options=[option("a"), option("b", float("nan"))]), Found(near=("a", "b"))),
    (dict(outcome="none", options=[option("a"), option("b")]), Found(near=("a", "b"))),
    (dict(outcome="none", options=[option("zz"), option(None), option("c", 0.8)]), Found(near=("c",))),
    (dict(outcome="none", options=None), Found()),
    (dict(outcome="none", chosen=option("c")), Found()),
    (dict(outcome=None, chosen=option("c")), Found()),
])
def test_how_the_answer_of_a_rule_is_read(answer, found):
    assert find_name("x", ENTRIES, answering(**answer)) == found


def test_an_answer_of_another_shape_finds_nothing():
    for answer in (None, "sure", {"outcome": "sure"}, 7):
        assert find_name("Throwing", ENTRIES, lambda *a, **k: answer) == Found()


def test_an_id_that_is_no_text_is_no_answer_even_when_the_name_is_equal():
    for bad in (["c"], {"c": 1}):
        assert find_name("Throwing", ENTRIES, answering(outcome="sure", chosen=option(bad))) == Found()
        assert find_name("Throwing", ENTRIES, answering(options=[option(bad), option("a")])) == Found(near=("a",))


def test_the_rule_gets_the_names_with_their_ids_and_what_was_said():
    got = []
    find_name(" Throw ", ENTRIES, lambda query, entries, said="": got.append((query, entries, said)), said="the wheel")
    assert got == [("Throw", ENTRIES, "the wheel")]
    assert find_name(" ", ENTRIES, answering(outcome="sure", chosen=option("c"))) == Found()


def test_a_rule_that_raises_is_no_rule_and_its_words_are_not_logged(caplog):
    def broken(*args, **kwargs):
        raise RuntimeError("Vesna Orme's name")
    with caplog.at_level(logging.DEBUG):
        assert find_name("Throwing", ENTRIES, broken) == Found(one="c")
        assert find_name("Throw", ENTRIES, broken) == Found()
    assert [(r.levelname, r.getMessage()) for r in caplog.records] == \
        [("WARNING", "event=google_name_search_failed error=RuntimeError")] * 2


def test_one_rule_for_all_or_one_for_each():
    def rule(*args, **kwargs):
        return None
    assert NameSearches.of(None) == NameSearches()
    assert NameSearches.of(rule) == NameSearches(course=rule, assignment=rule, student=rule, calendar=rule)
    each = NameSearches(student=rule)
    assert NameSearches.of(each) is each
    with pytest.raises(TypeError):
        NameSearches.of("fuzzy")
