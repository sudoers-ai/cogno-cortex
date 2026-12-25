"""Every versioned test file sits under a path that a pull request makes CI hand to pytest.

A test no workflow reaches has never run anywhere automated, and nothing says so: the suite stays
green. It happens when CI names what to run (a folder, a file) and a new folder or file appears
beside it. The invariant: the path CI invokes is an ANCESTOR of every test file, and the files that
need the database are under a path invoked WITH the database, since without it they skip.

The workflow is read with a YAML parser and its command lines with a shell lexer. An option this file
does not know fails it, so that one that hides tests (``-k``, ``--ignore``) or takes the next word as
its value is a decision somebody makes here, never a path read by mistake.
"""

from __future__ import annotations

import shlex
import subprocess
from pathlib import Path, PurePosixPath

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
CI = ROOT / ".github" / "workflows" / "ci.yml"
DSN = "CORTEX_TEST_PG_DSN"

#: Options that neither hide a test nor take the next word as their value.
_HARMLESS = {"-q", "-rs", "--cov", "--cov-report", "--cov-fail-under"}


def paths_of(line: str) -> "list[str] | None":
    """What one command line hands to pytest; ``None`` when it does not run it. A bare ``pytest``
    collects ``testpaths``, which is ``tests`` here."""
    words = shlex.split(line, comments=True)
    if "pytest" not in words:
        return None
    assert words[0] == "pytest", f"pytest behind another command: {line!r}"
    unknown = [w for w in words[1:] if w.startswith("-") and (
        w.partition("=")[0] not in _HARMLESS or w.startswith("--") and "=" not in w)]
    assert not unknown, f"{line!r}: does {unknown} hide a test, or take the next word as its value?"
    return [str(PurePosixPath(w)) for w in words[1:] if not w.startswith("-")] or ["tests"]


def invoked(workflow: dict) -> "list[tuple[str, bool]]":
    """``(path, has the database)`` for each path a pull request makes the workflow run. A job or a
    step behind an ``if:`` is left out: this cannot tell when it runs."""
    triggers = workflow.get("on", workflow.get(True)) or {}      # YAML 1.1 reads a bare `on` as true
    if "pull_request" not in triggers:
        return []
    found = []
    for job in workflow["jobs"].values():
        for step in job.get("steps", ()):
            if job.get("if") or step.get("if") or "run" not in step:
                continue
            env = {**(job.get("env") or {}), **(step.get("env") or {})}
            for line in step["run"].replace("\\\n", " ").splitlines():
                found += [(path, bool(env.get(DSN))) for path in paths_of(line) or ()]
    return found


def covers(path: str, file: str) -> bool:
    return PurePosixPath(path) in (PurePosixPath(file), *PurePosixPath(file).parents)


def versioned_tests() -> "list[str]":
    """The committed ones: a scratch copy on somebody's disk is not something CI promised to run."""
    listed = subprocess.run(["git", "ls-files", "-z", "tests"], cwd=ROOT, check=True,
                            capture_output=True, text=True).stdout.split("\0")
    return [f for f in listed if f.endswith(".py")
            and (PurePosixPath(f).name.startswith("test_") or f.endswith("_test.py"))]


def test_every_test_file_is_under_a_path_ci_runs():
    paths = [path for path, _ in invoked(yaml.safe_load(CI.read_text(encoding="utf-8")))]
    files = versioned_tests()
    assert any("unit" in f for f in files) and any("integration" in f for f in files)
    assert [f for f in files if not any(covers(p, f) for p in paths)] == []


def test_every_file_that_needs_the_database_is_under_a_path_run_with_it():
    """By FOLDER: the path is a directory, so the next module that needs the database runs too."""
    paths = [path for path, database in invoked(yaml.safe_load(CI.read_text(encoding="utf-8")))
             if database]
    needing = [f for f in versioned_tests() if f.startswith("tests/integration/")
               and DSN in (ROOT / f).read_text(encoding="utf-8")]
    assert needing == ["tests/integration/test_consult_documents_postgres.py"]
    assert paths and all((ROOT / path).is_dir() for path in paths), paths
    assert [f for f in needing if not any(covers(p, f) for p in paths)] == []


# ── the check itself ─────────────────────────────────────────────────


@pytest.mark.parametrize("line, want", [
    ("pytest tests/unit -q --cov=pkg --cov-fail-under=90", ["tests/unit"]),
    ("pytest ./tests/unit/ -q", ["tests/unit"]), ("pytest -q", ["tests"]),
    ("pytest tests/a tests/b  # both", ["tests/a", "tests/b"]), ("ruff check pkg tests", None),
    ("# pytest tests", None),
])
def test_a_command_line_is_read_as_the_shell_reads_it(line, want):
    assert paths_of(line) == want


@pytest.mark.parametrize("line", ["pytest -k tests tests/unit", "pytest tests --ignore=tests/unit",
                                  "pytest --rootdir tests", "pytest --cov tests", "pytest -qk tests",
                                  "echo pytest tests"])
def test_a_line_it_cannot_vouch_for_is_an_error(line):
    with pytest.raises(AssertionError):
        paths_of(line)


def test_what_only_runs_sometimes_does_not_count():
    step = {"run": "pytest tests", "env": {DSN: "x"}}
    on = {"pull_request": None}
    assert invoked({True: on, "jobs": {"a": {"steps": [step]}}}) == [("tests", True)]
    assert invoked({"on": on, "jobs": {"a": {"env": {DSN: ""}, "steps": [{"run": "pytest"}]}}}) == [
        ("tests", False)]
    for workflow in ({True: {"schedule": []}, "jobs": {"a": {"steps": [step]}}},
                     {True: on, "jobs": {"a": {"if": "x", "steps": [step]}}},
                     {True: on, "jobs": {"a": {"steps": [{**step, "if": "x"}]}}}):
        assert invoked(workflow) == []
    assert covers("tests/integration", "tests/integration/test_x.py")
    assert not covers("tests/integration", "tests/integration_more/test_x.py")
    assert not covers("tests/integration/test_x.py", "tests/integration/test_y.py")
