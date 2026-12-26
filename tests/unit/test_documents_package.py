"""What holds for ``cogno_cortex.documents`` as a whole: its imports and its log lines."""

from __future__ import annotations

import ast
import inspect
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SOURCES = {path.stem: path.read_text(encoding="utf-8") for path in (ROOT / "cogno_cortex" / "documents").glob("*.py")}
EVENT = re.compile(r"event=(\w+)")


def test_the_package_itself_needs_no_extra():
    """The modules need the extra ``documents``; importing the package, or the library, does not."""
    code = ("import sys, cogno_cortex, cogno_cortex.documents as d; "
            "assert not [m for m in sys.modules if m.startswith(('cogno_engram', d.__name__ + '.'))]")
    subprocess.run([sys.executable, "-c", code], check=True, cwd=ROOT, env={"PYTHONPATH": str(ROOT)})


def test_the_package_lists_each_of_its_modules():
    assert set(re.findall(r"~cogno_cortex\.documents\.(\w+)", SOURCES["__init__"])) == set(SOURCES) - {"__init__"}


def test_the_example_of_the_readme_prints_what_it_says(capsys):
    section = (ROOT / "README.md").read_text(encoding="utf-8").split("## A company's documents")[1]
    block = section.split("```python\n")[1].split("```")[0]
    exec(compile(block, "README.md", "exec"), {"__name__": "readme"})   # noqa: S102 — our own document
    assert capsys.readouterr().out.strip() == block.rstrip().rsplit("# ", 1)[1]


def test_the_wiring_of_the_host_guide_names_what_exists():
    """The names of the two calls in ``docs/HOST_INTEGRATION.md``, against the ones they take."""
    from cogno_cortex.documents.team import TeamDocuments
    from cogno_cortex.documents.turn import documents_for_turn
    section = (ROOT / "docs" / "HOST_INTEGRATION.md").read_text(encoding="utf-8").split("\n## 12. ", 1)[1]
    block = section.split("```python\n")[1].split("```")[0]
    for made in (documents_for_turn, TeamDocuments):
        [call] = [node for node in ast.walk(ast.parse(block)) if isinstance(node, ast.Call)
                  and getattr(node.func, "id", "") == made.__name__]
        inspect.signature(made).bind(*call.args, **{k.arg: k.value for k in call.keywords if k.arg})
        assert {"room", "seal"} <= {k.arg for k in call.keywords}


def test_every_line_the_package_logs_is_in_the_catalogue():
    text = (ROOT / "LOGGING.md").read_text(encoding="utf-8")
    logged = {name: set(EVENT.findall(source)) for name, source in SOURCES.items()}
    assert set().union(*logged.values()) == {e for e in EVENT.findall(text) if e.startswith("documents_")}
    for name, events in logged.items():
        entry = re.search(rf"^- `cogno_cortex\.documents\.{name}` — (.*?)(?=^- )", text, re.S | re.M)
        assert set(re.findall(r"`(documents_\w+)`", entry.group(1) if entry else "")) == events, name


def test_the_catalogue_says_the_level_of_every_line():
    text = (ROOT / "LOGGING.md").read_text(encoding="utf-8")
    called = {(name, level.upper(), event) for name, source in SOURCES.items()
              for level, event in re.findall(r'log\.(\w+)\(\s*"event=(\w+)', source)}
    assert {event for _, _, event in called} == {e for source in SOURCES.values() for e in EVENT.findall(source)}
    policy = {level: set(EVENT.findall(section)) for level, section in re.findall(
        r"^- \*\*(\w+)\*\*(.*?)(?=^- \*\*|^## )", text.split("## Level policy")[1], re.S | re.M)}
    for name, level, event in called:
        assert {at for at, events in policy.items() if event in events} == {level}, event
        entry = re.search(rf"^- `cogno_cortex\.documents\.{name}` — (.*?)(?=^- )", text, re.S | re.M)
        said = re.findall(r"\b(ERROR|WARNING|INFO|DEBUG)\b|`(documents_\w+)`", entry.group(1) if entry else "")
        before = [at for at, _ in said[:[e for _, e in said].index(event)] if at]
        assert before[-1:] == [level], event


def test_a_line_carries_no_text_of_anybody():
    """Every value a line of this package may carry, by the name of its field."""
    fields = {f for source in SOURCES.values() for line in re.findall(r'"event=[^"]*"', source)
              for f in re.findall(r"(\w+)=%", line)}
    assert fields == {"configured", "documents", "doors", "error", "labels", "minimum", "op", "reason"}
