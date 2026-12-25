"""Every file under ``examples/`` imports, and the offline host runs. Nothing here uses a network."""

import importlib.util
from pathlib import Path

import pytest

EXAMPLES = Path(__file__).resolve().parents[2] / "examples"
FILES = sorted(p.relative_to(EXAMPLES).as_posix() for p in EXAMPLES.rglob("*.py"))


def _load(name: str):
    spec = importlib.util.spec_from_file_location(f"example_{Path(name).stem}", EXAMPLES / name)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_there_are_examples_to_import():
    assert "host_min.py" in FILES and len(FILES) >= 2


@pytest.mark.parametrize("name", FILES)
def test_an_example_imports(name):
    """An example that names something the package no longer has fails here and not on the reader."""
    assert _load(name).__doc__


async def test_the_offline_host_prints_what_it_promises(capsys):
    await _load("host_min.py").main()
    said = capsys.readouterr().out
    assert "discovered: ['math']" in said and "execute math(12 * 8) -> 96.0 | ok: True" in said
