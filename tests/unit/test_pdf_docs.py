"""The two documents: what reaches the page, that the words are the caller's, and that the same data is
the same bytes.

Every rule about the page runs twice: over a recorder that stands in for ``fpdf``, everywhere, and
over the real ``fpdf2``, which the ``dev`` extra installs. Without the library the second half skips,
and a skip looks like a pass, so ``test_ci_never_skips_the_real_library`` is red in a CI without it.

The shop, its clients and the amounts are invented.
"""

from __future__ import annotations

import ast
import builtins
import importlib.util
import inspect
import os
import re
import subprocess
import sys
import time
import types
import zlib
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

from cogno_cortex.skills import pdf_docs as mod
from cogno_cortex.skills.pdf_docs import (
    Agenda,
    AgendaSlot,
    PdfLabels,
    Statement,
    StatementRow,
    format_cents,
    render_agenda,
    render_statement,
)

AT = datetime(2026, 3, 9, 12, 0, tzinfo=timezone.utc)
HAS_FPDF = importlib.util.find_spec("fpdf") is not None

STATEMENT = Statement("Bike Shop", "March 2026", (
    StatementRow(date(2026, 3, 3), "wheel truing", 6500, "Robin"),
    StatementRow(date(2026, 3, 4), "spare parts", -18990),
))
AGENDA = Agenda("Bike Shop", "9 to 13 March", (
    AgendaSlot(date(2026, 3, 9), "14:30", "Robin", "check-up"),
))


class Recorder:
    """Stands in for ``fpdf.FPDF``: writes down every call, and its "document" is that list."""

    last: "Recorder"

    def __init__(self) -> None:
        self.calls: "list[tuple]" = []
        Recorder.last = self

    def __getattr__(self, name: str):
        def call(*args, **kwargs):
            self.calls.append((name, args, kwargs))
            return bytearray(b"%PDF" + repr(self.calls).encode()) if name == "output" else None
        return call

    def text(self) -> "list[str]":
        return [args[2] for name, args, _ in self.calls if name == "cell"]


@pytest.fixture
def recorder(monkeypatch) -> None:
    fake = types.ModuleType("fpdf")
    fake.FPDF = Recorder  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "fpdf", fake)


@pytest.fixture
def page(recorder):
    """Render over the recorder and hand back what was drawn."""

    def draw(doc, **kw) -> Recorder:
        out = (render_statement if isinstance(doc, Statement) else render_agenda)(
            doc, generated_at=kw.pop("generated_at", AT), **kw)
        assert isinstance(out, bytes) and out.startswith(b"%PDF")
        return Recorder.last
    return draw


@pytest.fixture(params=["recorder", "fpdf2"])
def library(request):
    if request.param == "recorder":
        request.getfixturevalue("recorder")
    elif not HAS_FPDF:
        pytest.skip("needs fpdf2: pip install \"cogno-cortex[pdf]\"")
    return request.param


def test_ci_never_skips_the_real_library():
    pyproject = (Path(__file__).resolve().parents[2] / "pyproject.toml").read_text(encoding="utf-8")
    extras = pyproject.split("[project.optional-dependencies]", 1)[1].split("\n[", 1)[0]
    for name in ("pdf", "dev"):
        block = re.search(rf"^{name} = \[(.*?)\]$", extras, re.S | re.M)
        assert block and '"fpdf2' in block.group(1), f"the `{name}` extra no longer installs fpdf2"
    in_ci = bool(os.environ.get("CI"))          # apart: a failed assert must not print the environment
    assert HAS_FPDF or not in_ci, "the real renderer is not tested in this CI"


# ── amounts ──────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("cents, plain, local", [
    (123456, "1,234.56", "€ 1.234,56"),
    (0, "0.00", "€ 0,00"),
    (7, "0.07", "€ 0,07"),
    (99, "0.99", "€ 0,99"),
    (-500, "-5.00", "-€ 5,00"),
    (-7, "-0.07", "-€ 0,07"),
    (100_000_000, "1,000,000.00", "€ 1.000.000,00"),
    ((2 ** 53 + 1) * 100, "9,007,199,254,740,993.00", "€ 9.007.199.254.740.993,00"),
])
def test_an_amount_is_integer_cents_to_the_page(cents, plain, local):
    assert format_cents(cents) == plain
    assert format_cents(cents, symbol="€ ", thousands=".", decimal=",") == local


def test_the_total_is_the_sum_of_the_rows():
    assert STATEMENT.total_cents == 6500 - 18990
    assert Statement("t", "p").total_cents == 0


# ── what reaches the page ────────────────────────────────────────────────────────────────

def test_the_whole_statement(page):
    assert page(STATEMENT).text() == [
        "Bike Shop", "Statement", "Period: March 2026", "Generated on 2026-03-09",
        "Date", "Description", "Client", "Amount",
        "2026-03-03", "wheel truing", "Robin", "65.00",
        "2026-03-04", "spare parts", "", "-189.90",
        "Total", "-124.90"]


def test_the_whole_agenda(page):
    drawn = page(AGENDA).text()
    assert drawn == ["Bike Shop", "Agenda", "Period: 9 to 13 March", "Generated on 2026-03-09",
                     "Date", "Time", "Who", "What", "2026-03-09", "14:30", "Robin", "check-up"]


def test_an_empty_agenda_says_so(page):
    assert page(Agenda("Bike Shop", "p")).text()[-1] == "No appointments in this period."


def test_every_word_is_the_callers(page):
    labels = PdfLabels(
        statement="Kontoauszug", agenda="Termine", period="Zeitraum",
        statement_columns=("Tag", "Text", "Kunde", "Betrag"),
        agenda_columns=("Tag", "Zeit", "Wer", "Was"), total="Summe", no_slots="Keine Termine.",
        generated=lambda at: f"Erstellt am {at.day}.{at.month}.",
        day=lambda d: f"{d:%d.%m.%Y}", money=lambda c: f"<{c}>")
    assert page(STATEMENT, labels=labels).text() == [
        "Bike Shop", "Kontoauszug", "Zeitraum: March 2026", "Erstellt am 9.3.",
        "Tag", "Text", "Kunde", "Betrag",
        "03.03.2026", "wheel truing", "Robin", "<6500>", "04.03.2026", "spare parts", "", "<-18990>",
        "Summe", "<-12490>"]
    assert page(Agenda("Bike Shop", "p"), labels=labels).text() == [
        "Bike Shop", "Termine", "Zeitraum: p", "Erstellt am 9.3.", "Tag", "Zeit", "Wer", "Was",
        "Keine Termine."]


def test_a_long_text_is_cut_to_its_column(page):
    row = StatementRow(date(2026, 3, 3), "d" * 100, 1, "c" * 100)
    assert page(Statement("t", "p", (row,))).text()[9:11] == ["d" * 60, "c" * 22]
    slot = AgendaSlot(date(2026, 3, 3), "09:00", "w" * 100, "x" * 100)
    assert page(Agenda("t", "p", (slot,))).text()[-2:] == ["w" * 44, "x" * 48]


def test_a_document_has_four_columns(page):
    three = PdfLabels(agenda_columns=("Date", "Time", "Who"))  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        page(AGENDA, labels=three)


def test_the_creation_date_is_set_before_anything_is_drawn(page):
    assert page(STATEMENT).calls[0] == ("set_creation_date", (AT,), {})


def _long(rows: int) -> "tuple[Statement, Agenda]":
    day = date(2026, 3, 9)
    return (Statement("Bike Shop", "2026", tuple(
                StatementRow(day, f"repair number {n:03d}", 100, "Robin") for n in range(rows))),
            Agenda("Bike Shop", "2026", tuple(
                AgendaSlot(day, "09:00", "Robin", f"repair number {n:03d}") for n in range(rows))))


def test_a_new_page_is_asked_for_before_the_first_one(page):
    """Without it, a long document has one page and its last rows are drawn below the paper."""
    for doc in _long(1):
        assert page(doc).calls[1:3] == [
            ("set_auto_page_break", (), {"auto": True, "margin": 15}), ("add_page", (), {})]


@pytest.mark.skipif(not HAS_FPDF, reason="needs fpdf2: pip install \"cogno-cortex[pdf]\"")
@pytest.mark.parametrize("rows, pages", [(1, 1), (120, 3)])
def test_a_long_document_goes_on_to_the_next_page_and_loses_no_row(rows, pages):
    statement, agenda = _long(rows)
    for blob in _both(statement, agenda):
        assert len(re.findall(rb"/Type\s*/Page\b", blob)) == pages
        streams = [zlib.decompress(s) for s in re.findall(rb"stream\r?\n(.*?)\r?\nendstream", blob, re.S)]
        drawn = [set(re.findall(rb"repair number (\d{3})", s)) for s in streams]
        drawn = [d for d in drawn if d]
        assert len(drawn) == pages, "a page with no row"
        assert sorted(n for d in drawn for n in d) == [b"%03d" % n for n in range(rows)]


def test_the_example_of_the_documentation_renders(library):
    """The block of `docs/HOST_INTEGRATION.md`, as a reader copies it."""
    guide = (Path(__file__).resolve().parents[2] / "docs" / "HOST_INTEGRATION.md").read_text("utf-8")
    section = guide.split("\n## 11. ", 1)[1].split("\n## ", 1)[0]
    [block] = re.findall(r"```python\n(.*?)```", section, re.S)
    names = {"name": "Fahrradladen", "rows": STATEMENT.rows, "now": AT}
    exec(compile(block, "HOST_INTEGRATION.md", "exec"), names)   # noqa: S102 — our own document
    assert names["pdf"].startswith(b"%PDF")  # type: ignore[attr-defined]
    if library == "recorder":
        drawn = Recorder.last.text()
        assert "-EUR 189,90" in drawn
        "".join(drawn).encode("latin-1")        # what the core font can draw


# ── the same data, the same bytes ────────────────────────────────────────────────────────

def _both(statement=STATEMENT, agenda=AGENDA, at=AT, **kw):
    return (render_statement(statement, generated_at=at, **kw),
            render_agenda(agenda, generated_at=at, **kw))


def test_the_same_data_renders_the_same_bytes(library):
    first = _both()
    if library == "fpdf2":
        time.sleep(1.1)                         # left alone, it stamps the second it runs in
    assert _both() == first
    assert all(doc.startswith(b"%PDF") for doc in first)


def test_a_row_and_a_slot_reach_the_bytes(library):
    """The total does not change here: a statement with a right total and no rows is the wrong
    document that nobody questions."""
    other_row = StatementRow(date(2026, 3, 3), "brake pads", 6500, "Robin")
    other_slot = AgendaSlot(date(2026, 3, 9), "14:30", "Sam", "check-up")
    changed = _both(Statement("Bike Shop", "March 2026", (other_row, STATEMENT.rows[1])),
                    Agenda("Bike Shop", "9 to 13 March", (other_slot,)))
    for before, after in zip(_both(), changed):
        assert before != after


def test_the_date_and_the_labels_reach_the_bytes(library):
    base = _both()
    later = _both(at=datetime(2026, 3, 10, 12, 0, tzinfo=timezone.utc))
    words = _both(labels=PdfLabels(period="When"))
    for before, after, renamed in zip(base, later, words):
        assert len({before, after, renamed}) == 3


def test_a_date_without_a_time_zone_is_refused(library):
    """`fpdf2` would read it in the zone of the machine: other bytes on another server."""
    for render, doc in ((render_statement, STATEMENT), (render_agenda, AGENDA)):
        with pytest.raises(ValueError, match="no time zone"):
            render(doc, generated_at=datetime(2026, 3, 9, 12, 0))  # type: ignore[operator]
        elsewhere = AT.astimezone(timezone(timedelta(hours=-3)))
        assert render(doc, generated_at=elsewhere).startswith(b"%PDF")  # type: ignore[operator]


@pytest.mark.skipif(not HAS_FPDF, reason="needs fpdf2: pip install \"cogno-cortex[pdf]\"")
def test_the_documents_own_date_is_the_callers():
    """A constant would be deterministic too, and the document would say it was made in another
    year than its header does."""
    for blob in _both():
        assert b"/CreationDate" in blob and AT.strftime("D:%Y%m%d%H%M%S").encode() in blob


# ── the dependency, and what the module may read ─────────────────────────────────────────

@pytest.mark.parametrize("doc", [STATEMENT, AGENDA])
def test_without_the_library_the_error_says_what_to_install(monkeypatch, doc):
    real = builtins.__import__

    def no_fpdf(name, *args, **kwargs):
        if name == "fpdf":
            raise ModuleNotFoundError("No module named 'fpdf'")
        return real(name, *args, **kwargs)

    monkeypatch.delitem(sys.modules, "fpdf", raising=False)
    monkeypatch.setattr(builtins, "__import__", no_fpdf)
    render = render_statement if doc is STATEMENT else render_agenda
    with pytest.raises(RuntimeError, match=r"cogno-cortex\[pdf\]"):
        render(doc, generated_at=AT)


def test_importing_the_module_does_not_import_the_library():
    code = "import sys, cogno_cortex.skills.pdf_docs; assert 'fpdf' not in sys.modules"
    env = dict(os.environ, PYTHONPATH=os.pathsep.join(p for p in sys.path if p))
    done = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True)
    assert done.returncode == 0, done.stderr


def test_the_generator_reads_no_clock_no_file_no_network_and_logs_nothing():
    tree = ast.parse(inspect.getsource(mod))
    imported = {(n.module or "").split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    imported |= {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import)
                 for a in n.names}
    assert imported == {"__future__", "dataclasses", "datetime", "typing", "fpdf"}
    called = {n.func.attr for n in ast.walk(tree)
              if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)}
    assert not called & {"now", "today", "utcnow", "open"}
