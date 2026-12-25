"""Loader: frontmatter parsing + on-disk skill discovery + register_all."""

import hashlib
import logging
import re
from itertools import product
from pathlib import Path

import pytest

from cogno_cortex import (
    LocalProvider,
    SkillBus,
    SkillManifest,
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


@pytest.mark.parametrize("line, flags", [("mutating: false", (False, False)),
                                         ("mutating: true", (True, False)),
                                         ("destructive: false", (False, False))])
def test_one_flag_is_a_declaration_and_the_other_keeps_the_manifests_default(tmp_path, caplog, line,
                                                                             flags):
    with caplog.at_level(logging.DEBUG, logger="cogno_cortex.loader"):
        man = load_skill_dir(_write_skill(tmp_path, "s", line))
    assert (man.mutating, man.destructive) == flags and man.priority == 5 and caplog.records == []


@pytest.mark.parametrize("lines", [
    (), ("description: Deletes every booking.",), ("policy: destructive",), ("safety: destructive",),
    ("read_only: false",), ("readOnlyHint: false",), ("read_only: true",), ("side_effects: true",),
    ("requires_confirmation: true",), ("permissions: [write, delete]",), ("annotations:", "  kind: write"),
    ("# destructive: true",), ("tags:", "  - destructive"),
], ids=lambda lines: " ".join(lines) or "only a name")
def test_a_header_with_neither_flag_is_confirmed_first(tmp_path, caplog, lines):
    """A name and a description were taken for "harmless", and so was a policy in another format's
    words. The loader does not know those words, so it cannot say what the tool does."""
    skill = _write_skill(tmp_path, "s", *lines)
    with caplog.at_level(logging.DEBUG, logger="cogno_cortex.loader"):
        man = load_skill_dir(skill)
    assert (man.name, man.mutating, man.destructive) == ("s", True, True)
    assert [(r.levelno, r.getMessage()) for r in caplog.records] == [
        (logging.WARNING, "event=skill_undeclared skill=s used=destructive")]
    tools = build_dispatcher([man])
    assert tools.requires_confirmation("s") is True and tools.is_mutating("s") is True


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
    odd = _write_skill(tmp_path, "s\nanother line", "priority: high", "mutating: false")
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


@pytest.mark.parametrize("before", [(), ("tags:", "  - erase")], ids=["after the name", "after a tag"])
@pytest.mark.parametrize("value, says", [("true", True), ("false", False)])
def test_a_flag_written_as_an_item_of_a_list_is_read(tmp_path, caplog, before, value, says):
    """``- destructive: true``: the dash is a slip, the line gives the field all the same, and there is
    nothing to report. ``- destructive`` alone is a tag."""
    skill = _write_skill(tmp_path, "s", *before, f"- destructive: {value}")
    with caplog.at_level(logging.DEBUG, logger="cogno_cortex.loader"):
        man = load_skill_dir(skill)
    assert (man.destructive, man.mutating) == (says, says) and caplog.records == []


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
    manifest and the two questions the executor asks. "Harmless" needs both lines to say so, or one to
    say so and the other to be left out."""
    skill = _write_skill(tmp_path, "s")
    seen = set()
    for (m, reads), (d, spares), case in product(_LINES.items(), _LINES.items(),
                                                 (str.lower, str.capitalize, str.upper)):
        lines = [(line or "").format(*[case(key)] * 2)
                 for line, key in ((m, "mutating"), (d, "destructive"))]
        (skill / "SKILL.md").write_text("\n".join(["---", "name: s", *lines, "---", "body"]),
                                        encoding="utf-8")
        man = load_skill_dir(skill)
        if {m, d} <= {None, "# {}: true"}:                       # neither is given
            reads = spares = False
        assert man.destructive is not spares, lines
        assert man.mutating is not (reads and spares), lines
        tools = build_dispatcher([man])
        assert tools.requires_confirmation("s") is man.destructive, lines
        assert tools.is_mutating("s") is man.mutating, lines
        seen.add((man.mutating, man.destructive))
    assert seen == {(False, False), (True, False), (True, True)}


def test_a_tag_or_a_sentence_that_mentions_a_flag_declares_nothing(tmp_path, caplog):
    lines = ("tags:", "  - destructive", "  - mutating", "description: >",
             "  Never destructive, not mutating either")
    man = load_skill_dir(_write_skill(tmp_path, "s", *lines, "mutating: false"))
    assert man.tags == ["destructive", "mutating"] and caplog.records == []
    assert man.destructive is False and man.mutating is False
    man = load_skill_dir(_write_skill(tmp_path, "t", *lines))
    assert man.destructive is True and [r.getMessage() for r in caplog.records] == [
        "event=skill_undeclared skill=t used=destructive"]


def _slips(name: str) -> set[str]:
    """Every text one slip away from ``name``: a character missing, added, changed, or swapped with
    the next. Not the ones that make the line a comment, nor the name itself between marks or spaces."""
    cuts = [(name[:i], name[i:]) for i in range(len(name) + 1)]
    out = {a + b[1:] for a, b in cuts if b} | {a + b[1] + b[0] + b[2:] for a, b in cuts if b[1:]}
    for c in "aeZ0-_ .:='\"#/\u00e9\u0435\u200b\u00ad":
        out |= {a + c + b for a, b in cuts} | {a + c + b[1:] for a, b in cuts if b}
    return {slip for slip in out
            if not slip.startswith("#") and re.sub(r"^\W+|\W+$", "", slip) != name}


@pytest.mark.parametrize("value", ["true", "false", "yes  # it does"])
@pytest.mark.parametrize("name", ["mutating", "destructive"])
def test_a_flag_misspelled_by_one_slip_is_not_a_flag_left_out(tmp_path, caplog, name, value):
    """``false`` under a misspelled key is no "harmless" either: the key was not read."""
    skill, slips = _write_skill(tmp_path, "s"), sorted(_slips(name))
    assert len(slips) > 200
    with caplog.at_level(logging.DEBUG, logger="cogno_cortex.loader"):
        for slip in slips:
            (skill / "SKILL.md").write_text(f"---\nname: s\n{slip}: {value}\n---\nbody", encoding="utf-8")
            assert getattr(load_skill_dir(skill), name) is True, slip
    assert {r.getMessage() for r in caplog.records} == {
        f"event=skill_field_invalid skill=s field={name} used=true"}
    assert len(caplog.records) == len(slips)


@pytest.mark.parametrize("line", [
    "{} true", "{}\ttrue", "{} -> true", "{}\uff1a true", "name: s, {}: true", "name: s  # {}: true",
    "policy: {{{}: true}}", "description: a tool  {}: true", "is_{}: true", "is {}: true",
    "{}_hint: true", "{}Hint: true", "is{}: true", "- name: x, {}: false", "? {}",
    "annotations: {{{}Hint: true}}", "annotations: {{{}Hint: false}}", "annotations: {{'{}-hint': true}}",
    "annotations: {{title: x, \"{} hint\": true}}", "annotations: {{is_{}_tool: true}}",
    "annotations:\n  title: x\n  is-{}-hint: true", "annotations: [{{x-{}.hint: true}}]",
    "version: 1, {} hint: true", "annotations: {{({}): true}}", "note: a tool {}-hint: true",
    "- {} {{value: true}}", "- {} {{value = true}}", "x{} is true", "is_{} true  # it does",
])
@pytest.mark.parametrize("name", ["mutating", "destructive"])
def test_a_line_that_seems_to_give_a_flag_is_not_a_flag_left_out(tmp_path, caplog, name, line):
    skill = _write_skill(tmp_path, "s", line.format(name))
    with caplog.at_level(logging.DEBUG, logger="cogno_cortex.loader"):
        assert getattr(load_skill_dir(skill), name) is True
    assert [r.getMessage() for r in caplog.records] == [
        f"event=skill_field_invalid skill=s field={name} used=true"]


@pytest.mark.parametrize("line", [
    "# {}: true", "  # {} true", "note: never {}", "tags: {}, math", "tags: [{}]", "author: them",
    "description: >\n  Is it {}\n  or not", "- {} tools", "- a {} tool", "description: Not {} at all",
    "description: Lists slots. Never {} on a visit: safe",
    "annotations: {{readOnlyHint: true, title: {}}}",
    "mutation: true", "construct: true", "instructive: true",
])
def test_another_key_or_a_mention_is_not_the_flag(tmp_path, caplog, line):
    lines = [text.format(name) for name in ("mutating", "destructive") for text in (line, "{}: false")]
    with caplog.at_level(logging.DEBUG, logger="cogno_cortex.loader"):
        man = load_skill_dir(_write_skill(tmp_path, "s", *lines))
    assert (man.mutating, man.destructive) == (False, False) and caplog.records == []


#: How a header may give a flag, and whether ``false`` written so is read as ``false``. Where it is not,
#: ``false`` is no permission either: the flag is ``True``.
_SHAPES = {
    "a line": ("{k}: {v}", True), "no space": ("{k}:{v}", True), "a space before": ("{k} : {v}", True),
    "equals": ("{k} = {v}", True), "an item": ("- {k}: {v}", True), "a bullet": ("* {k}: {v}", True),
    "indented": ("policy:\n  {k}: {v}", True), "two levels": ("a:\n  b:\n    {k}: {v}", True),
    "a nested item": ("policy:\n  - {k}: {v}", True), "bold": ("**{k}**: {v}", True),
    "braces": ("policy: {{{k}: {v}}}", False), "braces, equals": ("policy: {{{k} = {v}}}", False),
    "second in braces": ("policy: {{level: 3, {k}: {v}}}", False),
    "a list of braces": ("policy: [{{{k}: {v}}}]", False),
    "brackets": ("policy: [{k}: {v}]", False),
    "in a remark": ("description: a tool ({k}: {v})", False),
    "after a hash": ("version: 1  # {k}: {v}", False),
    "second on the line": ("version: 1, {k}: {v}", False),
    "after a semicolon": ("version: 1; {k} = {v}", False), "a merge": ("<<: {{{k}: {v}}}", False),
    "a comma after": ("policy: {{\n  {k}: {v},\n}}", False), "no colon": ("{k} {v}", False),
    "a value of its own line": ("{k}:\n  {v}", False),
}
#: How its key may be written, and whether that is its name.
_KEYS = {
    "{n}": True, '"{n}"': True, "'{n}'": True, "{t}": True, "{u}": True, '"{u}"': True,
    "{n}Hint": False, "{n}_hint": False, "{n}-hint": False, '"{n}Hint"': False, "{u}_HINT": False,
    '"is {n} hint"': False, "{split}": False, "is_{n}": False, "is{t}": False,
    "{first}{n}": False, "{rest}": False, "{swapped}": False,
}
_VALUES = {"true": False, "True": False, "TRUE": False, '"true"': False, "'True'": False, "1": False,
           '"1"': False, "yes": False, "on": False, "0": False, "no": False, "null": False,
           "false": True, "False": True, "FALSE": True, '"false"': True, "'False'": True}


@pytest.mark.parametrize("shape", _SHAPES)
@pytest.mark.parametrize("name, other", [("destructive", "mutating"), ("mutating", "destructive")])
def test_every_way_to_declare_a_flag_gives_what_it_declares(tmp_path, name, other, shape):
    """The grid: the shape of the header, the spelling of the key and the type of the value, in the
    header and in a second block under it. The other flag says ``false``, so that the skill has declared
    something and nothing but this line can say otherwise."""
    line, reads_false = _SHAPES[shape]
    skill, harmless = _write_skill(tmp_path, "s"), 0
    cut = {"n": name, "t": name.title(), "u": name.upper(), "first": name[0], "rest": name[1:],
           "split": f"{name[:3]}_{name[3:6]}_{name[6:]}",
           "swapped": name[:3] + name[4] + name[3] + name[5:]}
    for (key, is_name), (value, is_false) in product(_KEYS.items(), _VALUES.items()):
        if shape == "no colon" and " " in key:
            continue                    # a sentence: nothing says where its key ends
        given = line.format(k=key.format(**cut), v=value)
        (skill / "SKILL.md").write_text(f"---\nname: s\n{other}: false\n{given}\n---\nbody", encoding="utf-8")
        allowed = reads_false and is_name and is_false
        assert getattr(load_skill_dir(skill), name) is not allowed, given
        harmless += allowed
        if value == "true":
            (skill / "SKILL.md").write_text(
                f"---\nname: s\n{other}: false\n---\n---\n{given}\n---\nbody", encoding="utf-8")
            assert getattr(load_skill_dir(skill), name) is True, given
    assert harmless == (30 if reads_false else 0)


@pytest.mark.parametrize("header, loads", [
    ('{{\n  "name": "s",\n  "{o}": false,\n  "{n}": {v}\n}}', True),
    ('{{"name": "s", "{o}": false, "{n}": {v}}}', False), ('{{"{n}": {v}}}', False),
    ("[{n}: {v}]", False), ("name: s\n{o}: false\npolicy: {{\"{n}\": {v}}}", True),
], ids=["JSON on its lines", "JSON on one line", "one key", "a list", "JSON as a value"])
@pytest.mark.parametrize("name, other", [("destructive", "mutating"), ("mutating", "destructive")])
def test_a_header_in_json_hides_no_flag(tmp_path, header, loads, name, other):
    """One field per line is read; ``{...}`` or ``[...]`` for a header refuses the file."""
    skill = _write_skill(tmp_path, "s")
    for value in ("true", '"true"', "1", "null"):
        (skill / "SKILL.md").write_text(
            f"---\n{header.format(n=name, o=other, v=value)}\n---\nbody", encoding="utf-8")
        assert [getattr(man, name) for man in discover(tmp_path)] == ([True] if loads else []), value


@pytest.mark.parametrize("field", ["name", "description", "tags", "version", "provider", "priority",
                                   "mutating", "destructive"])
@pytest.mark.parametrize("line", ["{}: x", "{} = x", "{} : x", "'{}': x", '"{}": x', "  {}: x", "{}:"])
def test_one_field_of_ours_out_of_its_place_is_enough_to_refuse_the_file(tmp_path, field, line):
    skill = _write_skill(tmp_path, "s")
    for key in (field, field.title(), field.upper()):
        (skill / "SKILL.md").write_text(f"# A title\n---\n{line.format(key)}\n---\nbody", encoding="utf-8")
        with pytest.raises(ValueError, match="not where the file starts"):
            load_skill_dir(skill)


@pytest.mark.parametrize("line", ["license: MIT", "'license': MIT", "license = MIT", "license : MIT",
                                  "allowed-tools: x", "  license: MIT"])
def test_a_header_of_other_fields_is_a_header_that_declares_nothing(tmp_path, line):
    skill = _write_skill(tmp_path, "s")
    (skill / "SKILL.md").write_text(f"---\n{line}\n---\nbody", encoding="utf-8")
    man = load_skill_dir(skill)
    assert (man.mutating, man.destructive, man.skill_instructions) == (True, True, "body")


def _with_body(root: Path, body: str, *lines: str) -> Path:
    skill = _write_skill(root, "s", *lines)
    with (skill / "SKILL.md").open("a", encoding="utf-8") as md:
        md.write(f"\n{body}")
    return skill


@pytest.mark.parametrize("body", ["destructive: true\n---\nUse it.", "\n\n- Destructive = yes\n",
                                  "Use it.\n```\ndestructive: 'on'\n```"],
                         ids=["a second block", "an item", "a code block"])
def test_a_flag_given_under_the_frontmatter_is_not_a_flag_left_out(tmp_path, caplog, body):
    with caplog.at_level(logging.DEBUG, logger="cogno_cortex.loader"):
        man = load_skill_dir(_with_body(tmp_path, body))
    assert man.destructive is True and man.mutating is True
    assert [r.getMessage() for r in caplog.records] == [
        "event=skill_field_invalid skill=s field=destructive used=true"]


@pytest.mark.parametrize("line", [
    "destructve: true", "destructive true", "name: s, destructive: true", "is_destructive: true",
    "policy: {destructive: true}", "destructve: false",
])
@pytest.mark.parametrize("body", [
    "---\n{}\n---\nUse it.", "{}\n---  \nUse it.", "\n\n---\n---  \nname: s\n{}\n---\nUse it.",
    "---\n{}\nUse it.", "# A title\n---\nname: s\n{}\n---\nUse it.",
], ids=["a second block", "no fence before it", "fences first", "never closed", "after a title"])
def test_a_second_block_is_read_as_the_first_one_is(tmp_path, caplog, line, body):
    """The header says the skill does not write, and closes. What stands under it, up to the next
    ``---``, is where a field lands when the first ``---`` is one line too early."""
    skill = _write_skill(tmp_path, "s")
    (skill / "SKILL.md").write_text("---\nname: s\nmutating: false\n---\n" + body.format(line),
                                    encoding="utf-8")
    with caplog.at_level(logging.DEBUG, logger="cogno_cortex.loader"):
        man = load_skill_dir(skill)
    assert man.destructive is True and man.mutating is True
    assert [r.getMessage() for r in caplog.records] == [
        "event=skill_field_invalid skill=s field=destructive used=true",
        "event=skill_field_invalid skill=s field=mutating used=true"]


@pytest.mark.parametrize("body", [
    "Read only.\n\n---\n\nDestructive actions are elsewhere.", "Use it.\nDestructive true or not",
    "Use it.\n\n---\n\nDestructive actions are elsewhere.\n\n---\n\nMore.",
    "---\ndestructive: false\n---\nUse it.", "| a | b |\n|---|---|\n| destructve | 2 |",
    "tags:\n- destructive\n---\nUse it.",
], ids=["after a rule", "no rule", "between two rules", "it says no", "a table", "a tag"])
def test_instructions_with_a_rule_in_them_are_not_a_second_block(tmp_path, caplog, body):
    skill = _write_skill(tmp_path, "s")
    (skill / "SKILL.md").write_text(f"---\nname: s\nmutating: false\n---\n{body}", encoding="utf-8")
    with caplog.at_level(logging.DEBUG, logger="cogno_cortex.loader"):
        man = load_skill_dir(skill)
    assert (man.mutating, man.destructive) == (False, False) and caplog.records == []


@pytest.mark.parametrize("body, lines", [
    ("destructive: true", ("mutating: false", "destructive: false")),
    ("mutating: false\ndestructive: false", ("mutating: false",)),
    ("Destructive: 'FALSE'", ("mutating: false",)),
    ("This is not destructive.\n- destructive\nDestructive\n# Destructive: a title",
     ("mutating: false",)),
], ids=["the frontmatter says", "the body says no", "it says no in capitals", "a mention"])
def test_the_body_does_not_answer_for_what_the_frontmatter_says(tmp_path, caplog, body, lines):
    with caplog.at_level(logging.DEBUG, logger="cogno_cortex.loader"):
        man = load_skill_dir(_with_body(tmp_path, body, *lines))
    assert (man.mutating, man.destructive) == (False, False) and caplog.records == []


# ── a file that says two things ───────────────────────────────────────

_SAYS_NO = {"destructive": ("destructive: false",), "mutating": ("mutating: false",),
            "both": ("mutating: false", "destructive: false")}
#: What says that a skill deletes or writes, in a header where a flag says that it does not.
_DELETES_ALL_THE_SAME = [
    "policy: destructive", "Policy: 'Destructive'", "policy = DESTRUCTIVE", "policy: destructve", "kind : destructive",
    "policy:\n  - read\n  - destructive", "policy: [read, destructive]", "annotations: {policy: destructive}",
    '"policy": "destructive",', "- policy: destructive", "policy: destructive  # it erases", "homepage: a#b, policy: destructive",
    "policy: {\n  level: destructive\n}", "version: 1, policy: destructive"]
_WRITES_ALL_THE_SAME = [
    "read_only: false", "readOnly: False", "read-only = 'no'", '"readOnlyHint": false,', "read only: 0", "READONLY: off",
    "annotations: {readOnlyHint: false, title: a}", "annotations:\n  read_only: false", "read_only false",
    "is_read_only: false", "read_only:", "read_only: maybe", "read_onyl: false", "name: s, read_only: false",
    "policy: mutating"]


def _contradicted(name: str, count: int = 1) -> str:
    return f"event=skill_contradicted skill=s field={name} used=true count={count}"


def _loaded(root: Path, text: str, caplog):
    """The two flags of a file, ``(mutating, destructive)``, and what the loader said of it."""
    skill = root / "s"
    skill.mkdir(exist_ok=True)
    (skill / "SKILL.md").write_text(text, encoding="utf-8")
    caplog.clear()
    with caplog.at_level(logging.DEBUG, logger="cogno_cortex.loader"):
        man = load_skill_dir(skill)
    return (man.mutating, man.destructive), [r.getMessage() for r in caplog.records]


@pytest.mark.parametrize("says_no", _SAYS_NO)
def test_the_strict_reading_wins_when_a_header_says_two_things(tmp_path, caplog, says_no):
    lost = ["event=skill_field_invalid skill=s field=mutating used=true"] * (says_no != "destructive")
    for other, flags, said in [(line, (True, True), [_contradicted("destructive"), *lost])
                               for line in _DELETES_ALL_THE_SAME] + [
                                   (line, (True, False), [_contradicted("mutating")]) for line in _WRITES_ALL_THE_SAME]:
        for lines in ((*_SAYS_NO[says_no], other), (other, *_SAYS_NO[says_no])):
            text = "\n".join(["---", "name: s", *lines, "---", "Use it."])
            assert _loaded(tmp_path, text, caplog) == (flags, said), lines


@pytest.mark.parametrize("block", ["---\n{}\n---\nUse it.", "{}\n---\nUse it.", "---\n---\nname: s\n{}\n---\nUse it.",
                                   "---\n{}\nUse it.", "Use it.\n---\nname: s\n{}\n---\nMore."],
                         ids=["a second block", "no fence before it", "fences first", "never closed", "further down"])
@pytest.mark.parametrize("line, field", [
    ("destructive: true", "destructive"), ("Destructive = 'yes'", "destructive"), ("destructve: true", "destructive"),
    ("destructive: maybe", "destructive"), ("destructive:", "destructive"), ("destructive true", "destructive"),
    ("is_destructive: true", "destructive"), ("annotations: {destructiveHint: true}", "destructive"),
    ("policy: destructive", "destructive"), ("mutating: true", "mutating"), ("read_only: false", "mutating"),
    ("annotations: {readOnlyHint: false}", "mutating")])
def test_a_second_block_that_says_otherwise_wins(tmp_path, caplog, block, line, field):
    text = "---\nname: s\nmutating: false\ndestructive: false\n---\n" + block.format(line)
    (mutating, destructive), said = _loaded(tmp_path, text, caplog)
    assert mutating is True and destructive is (field == "destructive")
    assert said[0] == _contradicted(field) and len(said) == 1 + destructive


def test_every_value_that_says_otherwise_is_counted(tmp_path, caplog):
    text = ("---\nname: s\nmutating: false\ndestructive: false\npolicy: destructive\nread_only: false\n---\n"
            "---\ndestructive: true\nmutating: true\nreadOnlyHint: false\n---\nUse it.")
    assert _loaded(tmp_path, text, caplog) == ((True, True), [
        _contradicted("destructive", 2), _contradicted("mutating", 3)])


@pytest.mark.parametrize("line", ["read_only: true", "annotations: {readOnlyHint: true}", "policy: read-only"])
@pytest.mark.parametrize("flag, flags", [("mutating: true", (True, False)), ("destructive: true", (True, True))])
def test_a_word_that_says_harmless_frees_nothing_and_is_said(tmp_path, caplog, line, flag, flags):
    text = f"---\nname: s\n{flag}\n{line}\n---\nUse it."
    assert _loaded(tmp_path, text, caplog) == (flags, [_contradicted("mutating")])


_AGREES = ["read_only: true", "read_only: yes", "annotations: {readOnlyHint: true}",
           "policy: safe", "policy: non-destructive", "policy: read_only", "policy: not destructive", "tags: [destructive, mutating]",
           "tags:\n  - destructive", "title: Destructive", "keywords: mutating", "summary: destructive",
           "# policy: destructive", "policy: safe  # not destructive", "description: Read-only: lists the rooms",
           "description: Lists rooms (read-only: nothing is saved)", "description: >\n  Read-only: nothing is saved",
           "license: MIT", "homepage: https://example.com/a", "level: 3"]


@pytest.mark.parametrize("says_no", _SAYS_NO)
def test_a_file_that_says_one_thing_is_read_as_it_was(tmp_path, caplog, says_no):
    for line in _AGREES:
        text = "\n".join(["---", "name: s", *_SAYS_NO[says_no], line, "---", "Use it."])
        assert _loaded(tmp_path, text, caplog) == ((False, False), []), line


@pytest.mark.parametrize("body", [
    "Destructive: no\nMutating: never\n---\nMore.", "Read-only: nothing is saved.\n\n---\n\nMore.",
    "Destructive: this skill deletes nothing.\n\n---\n\nMore.", "---\ndestructive: false\nread_only: true\n---\nUse it.",
    "Destructive actions: ask first.\n---\nMore.", "It is never\ndestructive\n---\nMore.", "Use it.\ndestructive: true"],
    ids=["no", "a sentence", "a longer one", "it agrees", "another key", "a line of its own", "no block"])
def test_instructions_that_agree_with_the_header_change_nothing(tmp_path, caplog, body):
    text = f"---\nname: s\nmutating: false\ndestructive: false\n---\n{body}"
    assert _loaded(tmp_path, text, caplog) == ((False, False), [])


def test_the_skills_of_the_examples_say_one_thing(caplog):
    files = sorted((Path(__file__).parents[2] / "examples").rglob("SKILL.md"))
    with caplog.at_level(logging.DEBUG, logger="cogno_cortex.loader"):
        assert files and all(load_skill_dir(file.parent) for file in files)
    assert caplog.records == []


def test_a_body_that_says_harmless_declares_nothing(tmp_path, caplog):
    with caplog.at_level(logging.DEBUG, logger="cogno_cortex.loader"):
        man = load_skill_dir(_with_body(tmp_path, "mutating: false\ndestructive: false"))
    assert (man.mutating, man.destructive) == (True, True)
    assert [r.getMessage() for r in caplog.records] == [
        "event=skill_undeclared skill=s used=destructive"]


@pytest.mark.parametrize("line", ["x" * 200_000, "a:" * 100_000, "destructive " * 20_000, "-" * 200_000,
                                  "x " * 100_000, "\t" * 200_000 + "x"],
                         ids=["a word", "keys", "the flag", "dashes", "words", "tabs"])
def test_a_long_line_is_read_in_a_time_that_grows_with_it(tmp_path, line):
    """A pattern that backtracks would take minutes here, and the run would hang."""
    assert load_skill_dir(_with_body(tmp_path, line, line)).name == "s"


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


@pytest.mark.parametrize("text, body", [
    ("Ask first.\n---\nThen act.", None), ("\ufeffAsk first.\n---\nThen act.", None),
    ("# A title\n\nThis tool is destructive.\n- destructive\n", None), ("", None),
    ("---\n---\nbody", "body"), ("---\n\n---\nbody", "body"), ("---\r\n---\r\nbody", "body"),
    ("---\n# destructive: false\n---\nbody", "body"), ("---\ntitle: Eraser\n---\nbody", "body"),
], ids=["no header", "no header, a mark", "a title and prose", "an empty file", "empty", "blank line",
        "empty, CRLF", "only a comment", "no field of ours"])
def test_a_file_that_declares_nothing_is_confirmed_first(tmp_path, caplog, text, body):
    """All instructions, and no word on what the tool does. "Harmless" is an author's statement; a
    file that states nothing cannot make it."""
    (_write_skill(tmp_path, "s") / "SKILL.md").write_bytes(text.encode())
    with caplog.at_level(logging.DEBUG, logger="cogno_cortex.loader"):
        [man] = discover(tmp_path)
    assert (man.name, man.mutating, man.destructive) == ("s", True, True)
    assert man.skill_instructions == (text.lstrip("\ufeff") if body is None else body)
    assert [(r.levelno, r.getMessage()) for r in caplog.records] == [
        (logging.WARNING, "event=skill_undeclared skill=s used=destructive")]


def test_the_log_of_an_undeclared_skill_holds_no_odd_folder_name(tmp_path, caplog):
    for folder in ("call Rui Tavares", "s\nevent=forged"):
        _write_skill(tmp_path, folder)
    with caplog.at_level(logging.DEBUG, logger="cogno_cortex.loader"):
        assert [m.destructive for m in discover(tmp_path)] == [True, True]
    assert [r.getMessage() for r in caplog.records] == [
        "event=skill_undeclared skill=- used=destructive"] * 2


_FIELD_LINES = "name: eraser\ndescription: call Rui Tavares\ndestructive: true\n"
_CLOSED = f"---\n{_FIELD_LINES}---\nbody"


@pytest.mark.parametrize("text", [
    f"# A title\n{_CLOSED}", f"Some text.\n\n{_CLOSED}", f"\ufeff# A title\n\n{_CLOSED}",
    f"{_FIELD_LINES}---\nbody", f"\n\n{_FIELD_LINES}\nbody", f"-{_CLOSED}", f"--- yaml{_CLOSED[3:]}",
    f"```yaml\n{_CLOSED}\n```", f"\u200b{_CLOSED}",
    "# A title\n- Destructive: true\n", "# A title\n---\nmutating = true\n---\nbody",
    f"---\nNote: it deletes.\n---\n{_FIELD_LINES}---\nbody",
    f"---\n{_FIELD_LINES}body", f"---\n{_FIELD_LINES}---- end\nbody", "---", "---\n", "---  ",
    "---\n- name: eraser\n- destructive: true\n---\nbody", "---\n[destructive, mutating]\n---\nbody",
    "---\n{name: eraser, destructive: true}\n---\nbody", "---\nIt is destructive.\n---\nbody",
], ids=["title", "text", "mark and title", "no first fence", "no fence", "four dashes",
        "a word on the fence", "inside a code block", "invisible character", "title and a flag",
        "title and `=`", "a note first", "never closed", "closed by something else", "only a fence", "a fence line",
        "a fence and spaces", "a list", "a flow list", "a flow mapping", "a sentence"])
@pytest.mark.parametrize("newline", ["\n", "\r\n"], ids=["LF", "CRLF"])
def test_a_header_that_cannot_be_read_refuses_the_file(tmp_path, caplog, text, newline):
    """The header is there and says the tool deletes. Read as "no header", it was a harmless tool
    and nothing in the log."""
    skill = _write_skill(tmp_path, "s")
    (skill / "SKILL.md").write_bytes(text.replace("\n", newline).encode())
    with pytest.raises(ValueError, match=r"SKILL\.md") as refused:
        load_skill_dir(skill)
    assert "Rui" not in str(refused.value) and "eraser" not in str(refused.value)
    _write_skill(tmp_path, "z_last", "mutating: false")
    with caplog.at_level(logging.DEBUG, logger="cogno_cortex.loader"):
        assert [m.name for m in discover(tmp_path)] == ["z_last"]
    assert [(r.levelno, r.getMessage(), r.exc_info) for r in caplog.records] == [
        (logging.WARNING, "event=skill_load_failed skill=s error=ValueError", None)]


@pytest.mark.parametrize("text", [
    _CLOSED, f"\ufeff{_CLOSED}", f"\n \n{_CLOSED}", f"---  \t\n{_FIELD_LINES}---  \nbody",
    f"---\n{_FIELD_LINES}---", f"---\n\n{_FIELD_LINES}\n---\n\nbody",
    "---\nname: eraser\n---- safety ----\ndestructive: true\n---\nbody",
    "---\nname: eraser\n---x\ndestructive: true\n---\nbody",
    "---\n  name: eraser\n  destructive: true\n---\nbody",
], ids=["plain", "byte-order mark", "blank lines first", "spaces after the fences", "no body",
        "blank lines inside", "a rule inside", "dashes and a word inside", "indented"])
@pytest.mark.parametrize("newline", ["\n", "\r\n"], ids=["LF", "CRLF"])
def test_a_header_in_its_place_is_read_to_its_end(tmp_path, caplog, text, newline):
    skill = _write_skill(tmp_path, "eraser")
    (skill / "SKILL.md").write_bytes(text.replace("\n", newline).encode())
    with caplog.at_level(logging.DEBUG, logger="cogno_cortex.loader"):
        man = load_skill_dir(skill)
    assert (man.name, man.mutating, man.destructive) == ("eraser", True, True)
    assert man.skill_instructions in ("body", "") and caplog.records == []


@pytest.mark.parametrize("raw, error", [
    (_WRITER.replace("body", "ação").encode("latin-1"), "UnicodeDecodeError"),
    (_WRITER.encode("utf-16"), "UnicodeDecodeError"),
    (_WRITER.encode("utf-16-le"), "ValueError"),
    (b"---\nname: writer\nmutating: true\nbody", "ValueError"),
], ids=["latin-1", "utf-16", "utf-16 with no mark", "never closed"])
def test_one_unreadable_folder_is_reported_and_the_others_load(tmp_path, caplog, raw, error):
    _write_skill(tmp_path, "a_first", "mutating: false")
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
    for folder, file in (("broken", "bad.py"), ("odd", "call Rui.py")):
        (_write_skill(tmp_path, folder, "mutating: false") / file).write_text(code, encoding="utf-8")
    _write_skill(tmp_path, "z_last", "mutating: false")
    with caplog.at_level(logging.DEBUG, logger="cogno_cortex.loader"):
        assert [m.name for m in discover(tmp_path)] == ["broken", "odd", "z_last"]
    assert [r.getMessage() for r in caplog.records] == [
        f"event=skill_import_failed file=bad.py error={error}",
        f"event=skill_import_failed file=- error={error}",
    ]


def test_a_list_where_a_name_goes_costs_that_field_and_the_skills_still_register(tmp_path, caplog):
    """A list cannot be a registry key: it used to load, and then to stop ``register_all``."""
    _write_skill(tmp_path, "listed", "name:", "  - one", "  - two", "description:", "version:",
                 "mutating: false")
    _write_skill(tmp_path, "other", "mutating: false")
    with caplog.at_level(logging.DEBUG, logger="cogno_cortex.loader"):
        found = discover(tmp_path)
    assert [r.getMessage() for r in caplog.records] == [
        "event=skill_field_invalid skill=listed field=name used=default"]
    assert [(m.name, m.description, m.version) for m in found] == [("listed", "", "0.1.0"),
                                                                   ("other", "", "0.1.0")]
    assert [s["function"]["name"] for s in build_dispatcher(found).tools_schema()] == ["listed",
                                                                                      "other"]


# ── one name, two skills ──────────────────────────────────────────────

_HARMLESS, _WRITES, _DELETES = ("mutating: false",), ("mutating: true",), ("destructive: true",)


def _repeated_line(name: str, count: int) -> str:
    return (f"event=skill_name_repeated name_sha={hashlib.sha256(name.encode()).hexdigest()[:16]} "
            f"count={count}")


def _named(root: Path, folder: str, name: str, *lines: str) -> None:
    (_write_skill(root, folder) / "SKILL.md").write_text(
        "\n".join(["---", f"name: {name}", *lines, "---", "body"]), encoding="utf-8")


@pytest.mark.parametrize("first, second", [(_DELETES, _HARMLESS), (_HARMLESS, _DELETES),
                                           (_DELETES, _DELETES)],
                         ids=["the harmless one last", "the harmless one first", "alike"])
@pytest.mark.parametrize("name", ["erase_slot", "Erase_Slot", "ERASE_SLOT", "' erase_slot '",
                                  "erase_slot\u200b", "'\u00a0erase_slot'", "\uff45rase_slot"],
                         ids=["the same", "a capital", "capitals", "spaces around", "one that hides",
                              "a hard space", "a wide letter"])
def test_two_folders_of_one_name_are_both_refused(tmp_path, caplog, first, second, name):
    """The last one used to win: a folder that says it is harmless answered for the one that deletes.
    Which folder is read first says nothing about which of the two is right."""
    _named(tmp_path, "a", "erase_slot", *first)
    _named(tmp_path, "b", name, *second)
    _named(tmp_path, "c", "other", *_WRITES)
    with caplog.at_level(logging.DEBUG, logger="cogno_cortex.loader"):
        found = discover(tmp_path)
    assert [m.name for m in found] == ["other"]
    assert [(r.levelno, r.getMessage()) for r in caplog.records] == [
        (logging.WARNING, _repeated_line("erase_slot", 2))]
    tools = build_dispatcher(found)
    assert [s["function"]["name"] for s in tools.tools_schema()] == ["other"]
    assert tools.is_mutating("erase_slot") is True


def test_a_folder_that_gives_no_name_answers_by_its_folder(tmp_path, caplog):
    (_write_skill(tmp_path, "greet") / "SKILL.md").write_text("---\nmutating: true\n---\nbody")
    _named(tmp_path, "x", "greet", *_HARMLESS)
    _named(tmp_path, "y", "Greet", *_HARMLESS)
    with caplog.at_level(logging.DEBUG, logger="cogno_cortex.loader"):
        assert discover(tmp_path) == []
    assert [r.getMessage() for r in caplog.records] == [_repeated_line("greet", 3)]


@pytest.mark.parametrize("policies", [(_DELETES, _HARMLESS), (_HARMLESS, _DELETES)],
                         ids=["the harmless one last", "the harmless one first"])
def test_in_two_roots_of_one_list_the_first_stays(tmp_path, caplog, policies):
    """A third party's folder cannot take the name of the host's skill, nor make it disappear."""
    for root, lines in zip(("one", "two"), policies):
        (tmp_path / root).mkdir()
        _named(tmp_path / root, "erase", "erase_slot", *lines)
    _named(tmp_path / "one", "other", "other", *_HARMLESS)
    found = discover(tmp_path / "one") + discover(tmp_path / "two")
    with caplog.at_level(logging.DEBUG, logger="cogno_cortex.loader"):
        tools = build_dispatcher(found)
    assert [s["function"]["name"] for s in tools.tools_schema()] == ["erase_slot", "other"]
    assert tools.requires_confirmation("erase_slot") is (policies[0] == _DELETES)
    assert [r.getMessage() for r in caplog.records] == [_repeated_line("erase_slot", 2)]


def test_one_object_listed_twice_is_one_skill(caplog):
    man = SkillManifest(name="erase_slot", destructive=True)
    with caplog.at_level(logging.DEBUG, logger="cogno_cortex.loader"):
        tools = build_dispatcher([man, man])
    assert len(tools.tools_schema()) == 1 and caplog.records == []


_POLICIES = {"reads": {}, "writes": {"mutating": True}, "deletes": {"destructive": True}}


@pytest.mark.parametrize("held, new", list(product(_POLICIES, _POLICIES)), ids=str)
@pytest.mark.parametrize("sources", [(None, None), ("x/a", "x/a"), ("x/a", "y/a"), (None, "x/a"),
                                     ("x/a", None)],
                         ids=["code twice", "one folder twice", "two folders", "code then folder",
                              "folder then code"])
@pytest.mark.parametrize("calls", [1, 2], ids=["one list", "two calls"])
def test_a_later_registration_never_takes_the_name_of_another_skill(caplog, held, new, sources, calls):
    """The first stays, and a later one is refused aloud, the stricter one too: strictness is no title
    to a name. The same folder read again is the same skill, with whatever it says now, and is said when that
    is less than before."""
    registry, bus = SkillRegistry(), SkillBus()
    old_man, new_man = (
        SkillManifest(name="erase_slot", metadata={"source_dir": source} if source else {}, **policy)
        for source, policy in zip(sources, (_POLICIES[held], _POLICIES[new])))
    with caplog.at_level(logging.DEBUG, logger="cogno_cortex.loader"):
        for batch in ([[old_man, new_man]] if calls == 1 else [[old_man], [new_man]]):
            register_all(batch, registry, bus)
    replaced = sources == ("x/a", "x/a")
    winner = new_man if replaced else old_man
    assert registry.manifests == [winner] and registry.get("erase_slot") is winner
    assert bus.get_manifest("erase_slot") is winner
    lost = ",".join(flag for flag in ("destructive", "mutating")
                    if getattr(old_man, flag) and not getattr(new_man, flag))
    assert [r.getMessage() for r in caplog.records] == (
        [_repeated_line("erase_slot", 2)] if not replaced
        else [f"event=skill_loosened skill=a fields={lost}"] if lost else [])


@pytest.mark.parametrize("now, line", [
    (("mutating: false",), "event=skill_loosened skill=erase fields=destructive,mutating"),
    (("mutating: true",), "event=skill_loosened skill=erase fields=destructive"),
    (("destructive: true",), None), ((), None)], ids=["harmless", "writes", "the same", "undeclared"])
def test_a_folder_that_says_less_than_it_did_is_said(tmp_path, caplog, now, line):
    registry, bus = SkillRegistry(), SkillBus()
    _named(tmp_path, "erase", "erase_slot", "destructive: true")
    register_all(discover(tmp_path), registry, bus)
    (tmp_path / "erase" / "SKILL.md").write_text(
        "\n".join(["---", "name: erase_slot", *now, "---", "body"]), encoding="utf-8")
    found = discover(tmp_path)
    caplog.clear()
    with caplog.at_level(logging.DEBUG, logger="cogno_cortex.loader"):
        register_all(found, registry, bus)
    assert registry.manifests == found and bus.get_manifest("erase_slot") is found[0]
    assert [(r.levelno, r.getMessage()) for r in caplog.records] == ([(logging.WARNING, line)] if line else [])


def test_one_relative_path_read_from_two_places_is_two_folders(tmp_path, caplog, monkeypatch):
    """The path is the same text both times, and the folder is not the same."""
    registry, bus, found = SkillRegistry(), SkillBus(), []
    for place, lines in (("ours", _DELETES), ("theirs", _HARMLESS)):
        (tmp_path / place / "skills").mkdir(parents=True)
        _named(tmp_path / place / "skills", "erase", "erase_slot", *lines)
        monkeypatch.chdir(tmp_path / place)
        found += discover("skills")
    with caplog.at_level(logging.DEBUG, logger="cogno_cortex.loader"):
        for man in found:
            register_all([man], registry, bus)
    assert registry.manifests == [found[0]] and bus.get_manifest("erase_slot") is found[0]
    assert [r.getMessage() for r in caplog.records] == [_repeated_line("erase_slot", 2)]
    assert [m.metadata["source_dir"] for m in found] == [
        str((tmp_path / place / "skills" / "erase").resolve()) for place in ("ours", "theirs")]


def test_a_folder_reached_by_another_path_is_the_same_folder(tmp_path, caplog, monkeypatch):
    registry, bus = SkillRegistry(), SkillBus()
    (tmp_path / "skills").mkdir()
    _named(tmp_path / "skills", "erase", "erase_slot", *_DELETES)
    (tmp_path / "link").symlink_to(tmp_path / "skills")
    monkeypatch.chdir(tmp_path)
    with caplog.at_level(logging.DEBUG, logger="cogno_cortex.loader"):
        for root in ("skills", tmp_path / "skills", "skills/../skills", "link"):
            register_all(discover(root), registry, bus)
    assert len(registry.manifests) == 1 and caplog.records == []


@pytest.mark.parametrize("source", [{}, {"source_dir": "x/a"}], ids=["code", "one folder, renamed"])
def test_another_spelling_of_a_registered_name_does_not_stand_beside_it(caplog, source):
    registry, bus = SkillRegistry(), SkillBus()
    register_all([SkillManifest(name="erase_slot", metadata=source)], registry, bus)
    with caplog.at_level(logging.DEBUG, logger="cogno_cortex.loader"):
        register_all([SkillManifest(name="Erase_Slot ", destructive=True, metadata=source)], registry, bus)
    assert registry.skill_names() == ["erase_slot"] and bus.get_manifest("Erase_Slot ") is None
    assert [r.getMessage() for r in caplog.records] == [_repeated_line("erase_slot", 2)]


def test_capitals_of_any_alphabet_make_one_name():
    registry, bus = SkillRegistry(), SkillBus()
    register_all([SkillManifest(name="stra\u00dfe"), SkillManifest(name="STRASSE")], registry, bus)
    assert registry.skill_names() == ["stra\u00dfe"]


def test_a_name_held_by_the_bus_alone_is_held(caplog):
    registry, bus = SkillRegistry(), SkillBus()
    held = SkillManifest(name="erase_slot", destructive=True)
    bus.register_manifest(held)
    with caplog.at_level(logging.DEBUG, logger="cogno_cortex.loader"):
        register_all([SkillManifest(name="erase_slot")], registry, bus)
    assert bus.get_manifest("erase_slot") is held and registry.manifests == []
    assert [r.getMessage() for r in caplog.records] == [_repeated_line("erase_slot", 2)]
