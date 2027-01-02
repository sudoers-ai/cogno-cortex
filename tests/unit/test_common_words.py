"""The words this package shares with its siblings come from ``cogno_homeo.vocabulary``, and no answer moved.

A reader takes the shared groups it wants whole and adds the words that are only its own. Two things are held
here: what each reader knows, by the digest of the table it had when the words were its own copy, and that
it does not write a shared group out again.
"""

from __future__ import annotations

import ast
import hashlib
import importlib
import json
import re
from pathlib import Path
from typing import Any

import pytest
from cogno_homeo.vocabulary import courtesy, dates, names
from cogno_homeo.vocabulary.counting import NUMBER_WORDS
from cogno_homeo.vocabulary.text import fold

#: Each reader: its module, its name, how many entries it has, and the digest of them. A tuple is read in its
#: order, which is part of what it says; a table that is looked up and a set have none.
READERS = [
    ("cogno_cortex.documents.did_you_mean", "_OF_WORDS", 7, "12e8a5087a43466e"),
    ("cogno_cortex.documents.turn", "_FUNCTION_WORDS", 43, "c71753169f9df885"),
]

#: The shared groups of two words or more. A group of one is a word, and a reader may have it of its own.
_GROUPS = {f"{module.__name__.rsplit('.', 1)[1]}.{name}": group for module in (courtesy, names)
           for name in module.__all__ if isinstance(group := getattr(module, name), frozenset) and len(group) > 1}
_GROUPS |= {"names.TITLES": frozenset(names.TITLES), "dates.WEEKDAY_CODES": frozenset(dates.WEEKDAY_CODES)}
_GROUPS |= {f"dates.MONTH_NAMES[{lang}]": frozenset(map(fold, written))
            for lang, written in dates.MONTH_NAMES.items()}
_GROUPS |= {f"dates.WEEKDAY_NAMES[{lang}]": frozenset(fold(name).removesuffix("-feira") for name in written)
            for lang, written in dates.WEEKDAY_NAMES.items()}
_GROUPS |= {f"counting.NUMBER_WORDS[{lang}] from 2 to 5": frozenset(w for w, n in words.items() if 2 <= n <= 5)
            for lang, words in NUMBER_WORDS.items()}


def _table(module: str, name: str) -> Any:
    found: Any = importlib.import_module(module)
    for part in name.split("."):
        found = getattr(found, part)
    return found


def _plain(value: Any) -> Any:
    if hasattr(value, "items"):
        return sorted([str(key), _plain(one)] for key, one in value.items())
    if isinstance(value, (set, frozenset)):
        return sorted(map(str, value))
    return [_plain(one) for one in value] if isinstance(value, (tuple, list)) else value


def _written_out(source: str, name: str) -> "set[str]":
    """The shared groups whose every word is a literal of what ``name`` is assigned in ``source``."""
    words: "set[str]" = set()
    for node in ast.walk(ast.parse(source)):
        targets = node.targets if isinstance(node, ast.Assign) else [getattr(node, "target", None)]
        if isinstance(node, (ast.Assign, ast.AnnAssign)) and name in [getattr(t, "id", None) for t in targets]:
            words |= {word for one in ast.walk(node) if isinstance(one, ast.Constant) and isinstance(one.value, str)
                      for word in [fold(one.value), *fold(one.value).split()]}
    return {group for group, members in _GROUPS.items() if members <= words}


@pytest.mark.parametrize("module, name, count, digest", READERS, ids=[f"{m}.{n}" for m, n, _, _ in READERS])
def test_a_reader_knows_the_words_it_knew(module, name, count, digest):
    table = _table(module, name)
    said = json.dumps(_plain(table), ensure_ascii=False).encode()
    assert (len(table), hashlib.sha256(said).hexdigest()[:16]) == (count, digest)


@pytest.mark.parametrize("module, name", [(m, n) for m, n, _, _ in READERS], ids=[f"{m}.{n}" for m, n, _, _ in READERS])
def test_a_reader_writes_no_shared_group_out(module, name):
    source = Path(str(importlib.import_module(module).__file__)).read_text(encoding="utf-8")
    assert _written_out(source, name.split(".")[-1]) == set()


def test_control_a_group_written_out_is_found():
    source = 'WORDS = frozenset({"bom", "boa", "prezado"}) | frozenset("Maria de da do das dos".split())'
    assert _written_out(source, "WORDS") == {"courtesy.GOOD_PT", "names.OF_PT"}
    assert _written_out(source, "OTHER") == set()


def test_the_package_asks_for_the_version_that_brought_the_words():
    text = (Path(__file__).resolve().parents[2] / "pyproject.toml").read_text(encoding="utf-8")
    required = re.search(r"^dependencies = \[(.*?)^\]", text, re.M | re.S)
    assert required and '"cogno-homeo>=0.1.3,<0.2"' in required[1]
