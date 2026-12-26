"""What holds for ``cogno_cortex.documents`` as a whole: its imports and its log lines."""

from __future__ import annotations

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


def test_every_line_the_package_logs_is_in_the_catalogue():
    text = (ROOT / "LOGGING.md").read_text(encoding="utf-8")
    logged = {name: set(EVENT.findall(source)) for name, source in SOURCES.items()}
    assert set().union(*logged.values()) == {e for e in EVENT.findall(text) if e.startswith("documents_")}
    for name, events in logged.items():
        entry = re.search(rf"^- `cogno_cortex\.documents\.{name}` — (.*?)(?=^- )", text, re.S | re.M)
        assert set(re.findall(r"`(documents_\w+)`", entry.group(1) if entry else "")) == events, name


def test_a_line_carries_no_text_of_anybody():
    """Every value a line of this package may carry, by the name of its field."""
    fields = {f for source in SOURCES.values() for line in re.findall(r'"event=[^"]*"', source)
              for f in re.findall(r"(\w+)=%", line)}
    assert fields == {"configured", "documents", "doors", "error", "labels", "minimum", "op", "reason"}
