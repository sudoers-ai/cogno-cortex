"""Loader: frontmatter parsing + on-disk skill discovery + register_all."""

import logging
from itertools import product
from pathlib import Path

import pytest

from cogno_cortex import (
    LocalProvider,
    SkillBus,
    SkillRegistry,
    build_dispatcher,
    discover,
    load_skill_dir,
    parse_frontmatter,
    register_all,
)

_SKILL_PY = '''
from cogno_cortex import BaseTool, SkillResult, ToolContext


class GreetTool(BaseTool):
    who: str = "world"

    @property
    def name(self) -> str:
        return "greet"

    @property
    def description(self) -> str:
        return "Greet someone."

    async def run(self, context: ToolContext) -> SkillResult:
        return SkillResult(skill_name=self.name, payload=f"hello {self.who}")
'''

_SKILL_MD = """---
name: greet
description: Greet someone by name.
tags:
  - social
  - greeting
priority: 7
mutating: true
---
Use this skill to greet the user. Always be warm.
"""


@pytest.fixture
def skill_root(tmp_path: Path) -> Path:
    d = tmp_path / "greet"
    d.mkdir()
    (d / "SKILL.md").write_text(_SKILL_MD, encoding="utf-8")
    (d / "greet_tool.py").write_text(_SKILL_PY, encoding="utf-8")
    return tmp_path


def test_parse_frontmatter_keys_and_list():
    meta, body = parse_frontmatter(_SKILL_MD)
    assert meta["name"] == "greet"
    assert meta["tags"] == ["social", "greeting"]
    assert meta["priority"] == "7"
    assert body.startswith("Use this skill")


def test_parse_frontmatter_no_frontmatter():
    meta, body = parse_frontmatter("just text")
    assert meta == {} and body == "just text"


def test_load_skill_dir(skill_root):
    man = load_skill_dir(skill_root / "greet")
    assert man is not None
    assert man.name == "greet"
    assert man.tags == ["social", "greeting"]
    assert man.priority == 7
    assert man.mutating is True
    assert man.tool_class is not None
    assert man.skill_instructions.startswith("Use this skill")


def test_load_skill_dir_without_skill_md(tmp_path):
    (tmp_path / "empty").mkdir()
    assert load_skill_dir(tmp_path / "empty") is None


def test_discover_and_register(skill_root):
    manifests = discover(skill_root)
    assert [m.name for m in manifests] == ["greet"]

    reg, bus = SkillRegistry(), SkillBus()
    bus.register_provider(LocalProvider())
    register_all(manifests, reg, bus)
    assert reg.get("greet") is not None
    assert bus.get_manifest("greet") is not None


def test_discover_missing_root(tmp_path):
    assert discover(tmp_path / "nope") == []


def test_broken_skill_file_is_skipped(tmp_path):
    """A .py that fails to import is logged + skipped; manifest has no tool_class."""
    d = tmp_path / "broken"
    d.mkdir()
    (d / "SKILL.md").write_text("---\nname: broken\n---\nbody", encoding="utf-8")
    (d / "bad.py").write_text("import does_not_exist_xyz\n", encoding="utf-8")
    man = load_skill_dir(d)
    assert man is not None and man.name == "broken"
    assert man.tool_class is None


def test_skill_dir_without_tool_py(tmp_path):
    d = tmp_path / "docs_only"
    d.mkdir()
    (d / "SKILL.md").write_text("---\nname: docs_only\ntags: a, b\n---\nx", encoding="utf-8")
    man = load_skill_dir(d)
    assert man.tool_class is None
    assert man.tags == ["a", "b"]      # comma-separated inline tags


async def test_discovered_skill_executes(skill_root):
    man = load_skill_dir(skill_root / "greet")
    from cogno_cortex import ToolContext
    tool = man.tool_class(who="Ana")
    res = await tool.run(ToolContext())
    assert res.payload == "hello Ana"


# ── a value the loader cannot read ────────────────────────────────────


def _write_skill(root: Path, folder: str, *lines: str) -> Path:
    d = root / folder
    d.mkdir()
    (d / "SKILL.md").write_text("\n".join(["---", f"name: {folder}", *lines, "---", "body"]),
                                encoding="utf-8")
    return d


@pytest.mark.parametrize("value", [
    "on", "sim", "true  # it writes", "false  # it only reads", "no", "0", "off", "falso", "None",
    "yes", "1", "TRUE", "", "falsefalse", "false,",
])
def test_a_mutating_value_that_is_not_false_counts_as_writing(tmp_path, value):
    """Read-only is the permissive answer: it keeps a tool on the table when writes are masked. So
    only one spelling gives it, and every other is a skill that writes."""
    assert load_skill_dir(_write_skill(tmp_path, "s", f"mutating: {value}")).mutating is True


@pytest.mark.parametrize("line", ["mutating: false", "mutating: False", "mutating: FALSE",
                                  "mutating: 'false'", "mutating:   false  "])
def test_only_false_declares_a_read_only_skill(tmp_path, line):
    assert load_skill_dir(_write_skill(tmp_path, "s", line)).mutating is False


def test_a_skill_that_declares_nothing_keeps_the_manifests_default(tmp_path):
    man = load_skill_dir(_write_skill(tmp_path, "s"))
    assert man.mutating is False and man.priority == 5


@pytest.mark.parametrize("value", ["high", "", "5.5", "7  # first", "1_000", "٧", "9" * 5000, "nan",
                                   "--3"],
                         ids=["word", "empty", "fraction", "comment", "underscore", "other digits",
                              "huge", "nan", "two signs"])
def test_an_unreadable_priority_costs_that_skill_its_priority_and_nothing_else(tmp_path, value):
    """One bad line used to raise out of ``discover`` and take every other skill with it."""
    _write_skill(tmp_path, "a_first", "priority: 8")
    _write_skill(tmp_path, "b_broken", f"priority: {value}", "mutating: true", "tags: x, y")
    _write_skill(tmp_path, "c_last", "priority: -2")
    found = {m.name: m for m in discover(tmp_path)}
    assert {n: m.priority for n, m in found.items()} == {"a_first": 8, "b_broken": 5, "c_last": -2}
    assert found["b_broken"].mutating is True and found["b_broken"].tags == ["x", "y"]


def test_the_log_names_the_field_and_the_folder_and_never_the_value(tmp_path, caplog):
    _write_skill(tmp_path, "agenda", "priority: call Rui Tavares", "mutating: ask Rui Tavares")
    odd = _write_skill(tmp_path, "s\nanother line", "priority: high")
    _write_skill(tmp_path, "fine", "priority: 3", "mutating: false")
    with caplog.at_level(logging.DEBUG, logger="cogno_cortex.loader"):
        discover(tmp_path)
    lines = sorted(r.getMessage() for r in caplog.records)
    assert lines == [
        "event=skill_field_invalid skill=- field=priority used=5",
        "event=skill_field_invalid skill=agenda field=mutating used=true",
        "event=skill_field_invalid skill=agenda field=priority used=5",
    ]
    assert odd.is_dir() and all(r.levelno == logging.WARNING for r in caplog.records)


def test_the_accepted_spellings_of_writing_are_not_reported(tmp_path, caplog):
    for i, value in enumerate(("true", "True", "yes", "1", "false")):
        _write_skill(tmp_path, f"s{i}", f"mutating: {value}")
    with caplog.at_level(logging.DEBUG, logger="cogno_cortex.loader"):
        assert [m.mutating for m in discover(tmp_path)] == [True, True, True, True, False]
    assert caplog.records == []


# ── `destructive`, read like `mutating` ───────────────────────────────


@pytest.mark.parametrize("value", [
    "on", "sim", "", "true  # it deletes", "false  # it only reads", "no", "0", "off", "falso", "null",
    "yes", "1", "TRUE", "false,", "- false",
])
def test_a_destructive_value_that_is_not_false_asks_first_and_counts_as_writing(tmp_path, value):
    man = load_skill_dir(_write_skill(tmp_path, "s", f"destructive: {value}"))
    assert man.destructive is True and man.mutating is True


@pytest.mark.parametrize("line", ["destructive: false", "destructive: FALSE", "destructive: 'false'",
                                  "destructive:   false  "])
def test_only_false_declares_a_skill_that_needs_no_confirmation(tmp_path, line):
    man = load_skill_dir(_write_skill(tmp_path, "s", line, "mutating: false"))
    assert man.destructive is False and man.mutating is False


#: How the line of a flag may be written, and whether it says ``false``. ``None`` is no line at all.
_LINES = {
    None: True, "{}: false": True, "{}: 'False'": True, "{} :  FALSE ": True, "  {}: false": True,
    "# {}: true": True, "{}: true": False, "{}: yes": False, "{}: on": False, "{}: sim": False,
    "{}:": False, "{}": False, "{}: null": False, "{}: 0": False, "{}: true  # note": False,
    "{}: false  # note": False, "  {}: true": False, "'{}': true": False, "{} = true": False,
    "{}: false\n{}: true": False, "{}: true\n{}: false": False,
}


def test_no_file_that_writes_or_deletes_is_read_as_harmless(tmp_path):
    """The whole table: every spelling of one flag against every spelling of the other, through the
    manifest and the two questions the executor asks. "Harmless" needs both lines to say so."""
    skill = _write_skill(tmp_path, "s")
    seen = set()
    for (m, reads), (d, spares), case in product(_LINES.items(), _LINES.items(),
                                                 (str.lower, str.capitalize, str.upper)):
        lines = [(line or "").format(*[case(key)] * 2)
                 for line, key in ((m, "mutating"), (d, "destructive"))]
        (skill / "SKILL.md").write_text("\n".join(["---", "name: s", *lines, "---", "body"]),
                                        encoding="utf-8")
        man = load_skill_dir(skill)
        assert man.destructive is not spares, lines
        assert man.mutating is not (reads and spares), lines
        tools = build_dispatcher([man])
        assert tools.requires_confirmation("s") is man.destructive, lines
        assert tools.is_mutating("s") is man.mutating, lines
        seen.add((man.mutating, man.destructive))
    assert seen == {(False, False), (True, False), (True, True)}


def test_a_tag_or_a_sentence_that_mentions_a_flag_declares_nothing(tmp_path):
    man = load_skill_dir(_write_skill(tmp_path, "s", "tags:", "  - destructive", "  - mutating",
                                      "description: >", "  Never destructive, not mutating either"))
    assert man.tags == ["destructive", "mutating"]
    assert man.destructive is False and man.mutating is False


def test_the_log_of_a_flag_names_the_field_and_the_folder_only(tmp_path, caplog):
    _write_skill(tmp_path, "agenda", "destructive: ask Rui Tavares")
    _write_skill(tmp_path, "both", "mutating: false", "destructive: true")
    _write_skill(tmp_path, "plain", "mutating: false", "destructive: yes")
    _write_skill(tmp_path, "quiet", "destructive: true")
    with caplog.at_level(logging.DEBUG, logger="cogno_cortex.loader"):
        found = {m.name: m for m in discover(tmp_path)}
    assert [r.getMessage() for r in caplog.records] == [
        "event=skill_field_invalid skill=agenda field=destructive used=true",
        "event=skill_field_invalid skill=both field=mutating used=true",
        "event=skill_field_invalid skill=plain field=mutating used=true",
    ]
    assert all(m.mutating and m.destructive for m in found.values()) and len(found) == 4


# ── a folder the loader cannot read ───────────────────────────────────

_WRITER = "---\nname: writer\nmutating: true\n---\nbody"


@pytest.mark.parametrize("head", ["\ufeff", "\n\n", "\ufeff\n \n", "\ufeff\ufeff"],
                         ids=["byte-order mark", "blank lines", "both", "two marks"])
def test_nothing_before_the_first_line_hides_the_fields(tmp_path, head):
    d = _write_skill(tmp_path, "s")
    (d / "SKILL.md").write_text(head + _WRITER, encoding="utf-8")
    man = load_skill_dir(d)
    assert (man.name, man.mutating, man.skill_instructions) == ("writer", True, "body")
    assert parse_frontmatter(head + _WRITER) == parse_frontmatter(_WRITER)


@pytest.mark.parametrize("head", ["", "\ufeff"], ids=["plain", "byte-order mark"])
def test_a_file_with_no_frontmatter_is_all_instructions(tmp_path, head):
    d = _write_skill(tmp_path, "s")
    (d / "SKILL.md").write_text(head + "Ask first.\n---\nThen act.", encoding="utf-8")
    man = load_skill_dir(d)
    assert (man.name, man.mutating) == ("s", False)
    assert man.skill_instructions == "Ask first.\n---\nThen act."


def test_an_empty_frontmatter_is_not_an_unclosed_one(tmp_path):
    d = _write_skill(tmp_path, "s")
    (d / "SKILL.md").write_text("---\n---\nbody", encoding="utf-8")
    man = load_skill_dir(d)
    assert (man.name, man.mutating, man.skill_instructions) == ("s", False, "body")


@pytest.mark.parametrize("raw, error", [
    (_WRITER.replace("body", "ação").encode("latin-1"), "UnicodeDecodeError"),
    (_WRITER.encode("utf-16"), "UnicodeDecodeError"),
    (_WRITER.encode("utf-16-le"), "ValueError"),
    (b"---\nname: writer\nmutating: true\nbody", "ValueError"),
], ids=["latin-1", "utf-16", "utf-16 with no mark", "never closed"])
def test_one_unreadable_folder_is_reported_and_the_others_load(tmp_path, caplog, raw, error):
    _write_skill(tmp_path, "a_first")
    (_write_skill(tmp_path, "b_broken") / "SKILL.md").write_bytes(raw)
    (tmp_path / "c_folder" / "SKILL.md").mkdir(parents=True)
    _write_skill(tmp_path, "d_last", "mutating: true")
    with caplog.at_level(logging.DEBUG, logger="cogno_cortex.loader"):
        found = discover(tmp_path)
    assert [(m.name, m.mutating) for m in found] == [("a_first", False), ("d_last", True)]
    assert [r.getMessage() for r in caplog.records] == [
        f"event=skill_load_failed skill=b_broken error={error}",
        "event=skill_load_failed skill=c_folder error=IsADirectoryError",
    ]
    assert all(r.exc_info is None and r.levelno == logging.WARNING for r in caplog.records)


@pytest.mark.parametrize("code, error", [
    ("raise RuntimeError('call Rui Tavares')", "RuntimeError"),
    ("import sys; sys.exit('call Rui Tavares')", "SystemExit"),
    ("Rui Tavares", "SyntaxError"),
], ids=["raises", "exits", "is not Python"])
def test_a_skill_file_that_fails_is_logged_by_its_kind_and_not_by_its_text(tmp_path, caplog, code,
                                                                          error):
    (_write_skill(tmp_path, "broken") / "bad.py").write_text(code, encoding="utf-8")
    (_write_skill(tmp_path, "odd") / "call Rui.py").write_text(code, encoding="utf-8")
    _write_skill(tmp_path, "z_last")
    with caplog.at_level(logging.DEBUG, logger="cogno_cortex.loader"):
        assert [m.name for m in discover(tmp_path)] == ["broken", "odd", "z_last"]
    assert [r.getMessage() for r in caplog.records] == [
        f"event=skill_import_failed file=bad.py error={error}",
        f"event=skill_import_failed file=- error={error}",
    ]


def test_a_list_where_a_name_goes_costs_that_field_and_the_skills_still_register(tmp_path, caplog):
    """A list cannot be a registry key: it used to load, and then to stop ``register_all``."""
    _write_skill(tmp_path, "listed", "name:", "  - one", "  - two", "description:", "version:")
    _write_skill(tmp_path, "other")
    with caplog.at_level(logging.DEBUG, logger="cogno_cortex.loader"):
        found = discover(tmp_path)
    assert [r.getMessage() for r in caplog.records] == [
        "event=skill_field_invalid skill=listed field=name used=default"]
    assert [(m.name, m.description, m.version) for m in found] == [("listed", "", "0.1.0"),
                                                                   ("other", "", "0.1.0")]
    assert [s["function"]["name"] for s in build_dispatcher(found).tools_schema()] == ["listed",
                                                                                      "other"]
