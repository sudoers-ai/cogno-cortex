"""What holds for ``cogno_cortex.google`` as a whole: its imports, its requests, its document and its log lines."""

from __future__ import annotations

import ast
import dataclasses
import inspect
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SOURCES = {path.stem: path.read_text(encoding="utf-8") for path in (ROOT / "cogno_cortex" / "google").glob("*.py")}
EVENT = re.compile(r"event=(\w+)")


def _imported(source: str) -> "set[str]":
    names: "set[str]" = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            names |= {alias.name for alias in node.names}
        elif isinstance(node, ast.ImportFrom):
            names.add(node.module or "")
    return names


def test_the_package_itself_needs_no_extra():
    """The modules need the extra ``web``; importing the package, or the library, does not."""
    code = ("import sys, cogno_cortex, cogno_cortex.google as g; "
            "assert not [m for m in sys.modules if m.startswith(('anyio', g.__name__ + '.'))]")
    subprocess.run([sys.executable, "-c", code], check=True, cwd=ROOT, env={"PYTHONPATH": str(ROOT)})


def test_without_the_extra_the_import_says_which_one():
    code = ("import sys; sys.modules['anyio'] = None\n"
            "try: import cogno_cortex.google.api\n"
            "except ImportError as exc: assert 'cogno-cortex[web]' in str(exc)\n"
            "else: raise AssertionError")
    subprocess.run([sys.executable, "-c", code], check=True, cwd=ROOT, env={"PYTHONPATH": str(ROOT)})


def test_a_report_is_exported_without_the_extra():
    code = ("import sys, cogno_cortex.google.report, cogno_cortex.google.people, cogno_cortex.google.names; "
            "assert not {'anyio', 'cogno_cortex.google.api'} & set(sys.modules)")
    subprocess.run([sys.executable, "-c", code], check=True, cwd=ROOT, env={"PYTHONPATH": str(ROOT)})


def test_the_package_lists_each_of_its_modules():
    assert set(re.findall(r"~cogno_cortex\.google\.(\w+)", SOURCES["__init__"])) == set(SOURCES) - {"__init__"}


def test_one_module_makes_requests_and_it_can_only_read():
    assert [name for name, source in SOURCES.items() if "httpx" in _imported(source)] == ["api"]
    called = {node.func.attr for node in ast.walk(ast.parse(SOURCES["api"])) if isinstance(node, ast.Call)
              and isinstance(node.func, ast.Attribute) and ast.unparse(node.func.value) == "self._session"}
    assert called == {"get", "stream"}
    assert re.findall(r'\.stream\("(\w+)"', SOURCES["api"]) == ["GET"]


def test_no_module_reads_the_machines_clock_zone_or_environment():
    for name, source in SOURCES.items():
        assert not {"os", "time", "zoneinfo", "locale"} & _imported(source), name
        assert not re.search(r"\b(datetime|date)\.(now|today|utcnow)\(|astimezone\(\)", source), name


def test_the_document_lists_every_module_and_every_option():
    text = (ROOT / "docs" / "GOOGLE_ACCOUNT.md").read_text(encoding="utf-8")
    assert set(re.findall(r"^\| `(\w+)` \|", text, re.M)) == set(SOURCES) - {"__init__"}
    for option in ("every_matching_student", "announcement_days_in_utc", "settings_from_environment", "every_assignment_read"):
        assert f"`{option}=True`" in text


def test_the_example_of_the_readme_prints_what_it_says(capsys):
    section = (ROOT / "README.md").read_text(encoding="utf-8").split("## A company's Google account")[1]
    block = section.split("```python\n")[1].split("```")[0]
    exec(compile(block, "README.md", "exec"), {"__name__": "readme"})   # noqa: S102 — our own document
    assert capsys.readouterr().out.strip() == block.rstrip().rsplit("# ", 1)[1]


def test_the_wiring_of_the_host_guide_names_what_exists():
    from cogno_cortex.google.access import WorkspaceAccess
    section = (ROOT / "docs" / "HOST_INTEGRATION.md").read_text(encoding="utf-8").split("\n## 13. ", 1)[1]
    block = inspect.cleandoc(section.split("```python\n")[1].split("```")[0])
    [call] = [node for node in ast.walk(ast.parse(block)) if isinstance(node, ast.Call)
              and getattr(node.func, "id", "") == "WorkspaceAccess"]
    inspect.signature(WorkspaceAccess).bind(**{k.arg: k.value for k in call.keywords if k.arg})


def test_what_a_host_builds_and_what_a_call_gives_cannot_be_changed_afterwards():
    from cogno_cortex.google import access, api, classroom, drive, names, report, workspace
    kept = [thing for module in (access, api, classroom, drive, names, report, workspace) for thing in vars(module).values()
            if isinstance(thing, type) and dataclasses.is_dataclass(thing) and thing.__module__ == module.__name__]
    assert len(kept) > 15 and all(thing.__dataclass_params__.frozen for thing in kept)


def test_every_line_the_package_logs_is_in_the_catalogue():
    text = (ROOT / "LOGGING.md").read_text(encoding="utf-8")
    logged = {name: set(EVENT.findall(source)) for name, source in SOURCES.items()}
    assert set().union(*logged.values()) == {e for e in EVENT.findall(text) if e.startswith(("google_", "export_"))}
    for name, events in logged.items():
        entry = re.search(rf"^- `cogno_cortex\.google\.{name}` — (.*?)(?=^- )", text, re.S | re.M)
        assert set(re.findall(r"`((?:google|export)_\w+)`", entry.group(1) if entry else "")) == events, name


def test_the_catalogue_says_the_level_of_every_line():
    text = (ROOT / "LOGGING.md").read_text(encoding="utf-8")
    called = {(name, level.upper(), event) for name, source in SOURCES.items()
              for level, event in re.findall(r'log\.(\w+)\(\s*"event=(\w+)', source)}
    assert {event for _, _, event in called} == {e for source in SOURCES.values() for e in EVENT.findall(source)}
    policy = {level: set(EVENT.findall(section)) for level, section in re.findall(
        r"^- \*\*(\w+)\*\*(.*?)(?=^- \*\*|^## )", text.split("## Level policy")[1], re.S | re.M)}
    for name, level, event in called:
        assert {at for at, events in policy.items() if event in events} == {level}, event
        entry = re.search(rf"^- `cogno_cortex\.google\.{name}` — (.*?)(?=^- )", text, re.S | re.M)
        said = re.findall(r"\b(ERROR|WARNING|INFO|DEBUG)\b|`((?:google|export)_\w+)`", entry.group(1) if entry else "")
        before = [at for at, _ in said[:[e for _, e in said].index(event)] if at]
        assert before[-1:] == [level], event


def test_a_line_carries_no_text_of_anybody():
    """Every value a line of this package may carry, by the name of its field."""
    fields = {f for source in SOURCES.values() for line in re.findall(r'"event=[^"]*"', source)
              for f in re.findall(r"(\w+)=%", line)}
    assert fields == {"action", "count", "error", "kind", "op", "outcome"}
