"""Two documents as PDF bytes, a statement of amounts and an agenda: PURE, data in and bytes out.

NOT a skill: there is no tool here and no manifest. It is what a report tool of yours calls once it
has read the rows, checked who is asking and got its confirmation. This module never learns any of
that: no clock, no network, no store, no file.

**The same data renders the same bytes**, so two runs can be compared and a file can be addressed by
its hash. ``fpdf2`` stamps a ``/CreationDate`` from the system clock, and derives the document's
``/ID`` from the content and that date, so one date fixed is all it takes. That is why
``generated_at`` is a PARAMETER and why it is required. It must carry its time zone: ``fpdf2`` reads a
date without one in the zone of the machine, so the same data would give other bytes on another
server, and a ``ValueError`` says so first.

**Every word on the page is yours**, through :class:`PdfLabels`: the titles, the columns, how a day
is written, how an amount is. The defaults are plain English with ISO dates and no currency.

**Amounts are integer cents**, from the row to the page. A float is how a ledger prints
``0.30000000000000004``.

**The core font covers Latin-1 and nothing else.** ``fpdf2`` raises on a character outside it (an
emoji in a name, or the euro sign: write ``EUR``), and its message quotes that character. The rows are
somebody else's text, so log the exception's TYPE, never its message; or replace what the font cannot
draw before you call.

Nothing here is logged. ``fpdf2`` comes with the ``pdf`` extra (``pip install "cogno-cortex[pdf]"``)
and is imported when a document is rendered, not when this module is.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Callable

__all__ = [
    "Agenda", "AgendaSlot", "PdfLabels", "Statement", "StatementRow", "format_cents",
    "render_agenda", "render_statement",
]


# ── the data ─────────────────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class StatementRow:
    """One line, already resolved. ``amount_cents`` is signed: income is positive."""

    day: date
    description: str
    amount_cents: int
    client: str = ""


@dataclass(frozen=True)
class Statement:
    """The rows, and the header the reader sees. ``period`` is in the caller's words."""

    tenant: str
    period: str
    rows: "tuple[StatementRow, ...]" = ()

    @property
    def total_cents(self) -> int:
        return sum(r.amount_cents for r in self.rows)


@dataclass(frozen=True)
class AgendaSlot:
    """One appointment, already resolved to the strings the page shows."""

    day: date
    time: str                         # "14:30"
    who: str
    what: str = ""


@dataclass(frozen=True)
class Agenda:
    """The appointments of a period. With none, the page says so (:attr:`PdfLabels.no_slots`)."""

    tenant: str
    period: str
    slots: "tuple[AgendaSlot, ...]" = ()


# ── the words ────────────────────────────────────────────────────────────────────────────

def format_cents(cents: int, *, symbol: str = "", thousands: str = ",", decimal: str = ".") -> str:
    """``123456`` → ``"1,234.56"``. Integer cents in, never a float, and exact at any size. The sign
    goes first: ``"-$5.00"``. ``symbol`` is written as it is, a space of its own included."""
    whole, rest = divmod(abs(cents), 100)
    return f"{'-' if cents < 0 else ''}{symbol}{f'{whole:,}'.replace(',', thousands)}{decimal}{rest:02d}"


def _iso_day(day: date) -> str:
    return day.strftime("%Y-%m-%d")


def _generated_on(at: datetime) -> str:
    return f"Generated on {_iso_day(at)}"


@dataclass(frozen=True)
class PdfLabels:
    """Every word of the two documents that is not a row. Build one per language, once.

    ``day`` and ``generated`` write a date for the reader, ``money`` an amount (see
    :func:`format_cents`). The columns are four in each document, in the order of the page."""

    statement: str = "Statement"
    agenda: str = "Agenda"
    period: str = "Period"
    statement_columns: "tuple[str, str, str, str]" = ("Date", "Description", "Client", "Amount")
    agenda_columns: "tuple[str, str, str, str]" = ("Date", "Time", "Who", "What")
    total: str = "Total"
    no_slots: str = "No appointments in this period."
    generated: "Callable[[datetime], str]" = _generated_on
    day: "Callable[[date], str]" = _iso_day
    money: "Callable[[int], str]" = format_cents


_ENGLISH = PdfLabels()


# ── the page ─────────────────────────────────────────────────────────────────────────────

def _pdf(generated_at: datetime) -> Any:
    """A fresh document, with its creation date fixed."""
    if generated_at.utcoffset() is None:
        raise ValueError("generated_at has no time zone: the bytes would depend on the machine's")
    try:
        from fpdf import FPDF
    except ModuleNotFoundError as exc:
        # Say what to install: the package is not called what the import is.
        raise RuntimeError(
            "cogno_cortex.skills.pdf_docs needs the optional dependency: pip install "
            "\"cogno-cortex[pdf]\" (the package is `fpdf2`; the import name is `fpdf`)."
        ) from exc
    doc = FPDF()
    doc.set_creation_date(generated_at)
    doc.set_auto_page_break(auto=True, margin=15)
    return doc


def _header(pdf: Any, labels: PdfLabels, *, tenant: str, title: str, period: str,
            generated_at: datetime) -> None:
    pdf.add_page()
    pdf.set_font("Helvetica", "B", 16)
    pdf.cell(0, 10, tenant, new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", "B", 12)
    pdf.cell(0, 8, title, new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", size=9)
    pdf.cell(0, 6, f"{labels.period}: {period}", new_x="LMARGIN", new_y="NEXT")
    pdf.cell(0, 6, labels.generated(generated_at), new_x="LMARGIN", new_y="NEXT")
    pdf.ln(4)


def _columns(pdf: Any, widths: "tuple[int, ...]", names: "tuple[str, ...]") -> None:
    pdf.set_font("Helvetica", "B", 9)
    for width, name in zip(widths, names, strict=True):
        pdf.cell(width, 7, name, border="B")
    pdf.ln(7)
    pdf.set_font("Helvetica", size=9)


def render_statement(doc_data: Statement, *, generated_at: datetime,
                     labels: PdfLabels = _ENGLISH) -> bytes:
    """The statement, as PDF bytes: one line per row and the total. A long description or client is
    cut to its column (60 and 22 characters)."""
    pdf = _pdf(generated_at)
    _header(pdf, labels, tenant=doc_data.tenant, title=labels.statement, period=doc_data.period,
            generated_at=generated_at)
    _columns(pdf, (22, 95, 35, 33), labels.statement_columns)
    for row in doc_data.rows:
        pdf.cell(22, 6, labels.day(row.day))
        pdf.cell(95, 6, row.description[:60])
        pdf.cell(35, 6, row.client[:22])
        pdf.cell(33, 6, labels.money(row.amount_cents), align="R")
        pdf.ln(6)
    pdf.ln(2)
    pdf.set_font("Helvetica", "B", 10)
    pdf.cell(152, 8, labels.total, border="T")
    pdf.cell(33, 8, labels.money(doc_data.total_cents), border="T", align="R")
    return bytes(pdf.output())


def render_agenda(doc_data: Agenda, *, generated_at: datetime,
                  labels: PdfLabels = _ENGLISH) -> bytes:
    """The agenda, as PDF bytes: one line per slot, or the sentence that says there is none. A long
    ``who`` or ``what`` is cut to its column (44 and 48 characters)."""
    pdf = _pdf(generated_at)
    _header(pdf, labels, tenant=doc_data.tenant, title=labels.agenda, period=doc_data.period,
            generated_at=generated_at)
    _columns(pdf, (22, 18, 70, 75), labels.agenda_columns)
    for slot in doc_data.slots:
        pdf.cell(22, 6, labels.day(slot.day))
        pdf.cell(18, 6, slot.time)
        pdf.cell(70, 6, slot.who[:44])
        pdf.cell(75, 6, slot.what[:48])
        pdf.ln(6)
    if not doc_data.slots:
        pdf.set_font("Helvetica", "I", 9)
        pdf.cell(0, 6, labels.no_slots)
    return bytes(pdf.output())
