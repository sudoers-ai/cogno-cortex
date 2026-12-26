"""The report of a period: who may have it, whose rows it has, and that only an address is a success."""

from __future__ import annotations

import asyncio
import logging
from datetime import date, datetime, timezone

import pytest

from cogno_cortex.base import ToolContext
from cogno_cortex.google.report import (KINDS, META_REPORT_DESK, OUTCOMES, ExportReportTool, ReportDesk, ReportFile, ReportForm,
                                        ReportRequest, export_report_manifest)
from tests.unit.google_support import NOW, POTTERY, REPORT, RIVAL

WEEK = {"date_from": "2031-03-01", "date_to": "2031-03-07"}
ADDRESS = "https://files.test/abc"


class Office:
    """The host's side: it keeps what it is asked and what it is given."""

    def __init__(self) -> None:
        self.asked: "list[ReportRequest]" = []
        self.drawn: list = []
        self.kept: "list[ReportFile]" = []
        self.ticks = 0

    def clock(self) -> datetime:
        self.ticks += 1
        return NOW

    def form(self, kind: str) -> ReportForm:
        async def rows(request):
            self.asked.append(request)
            return [kind, request.caller_id]

        def draw(rows, at):
            self.drawn.append((rows, at))
            return f"%PDF {rows}".encode()
        return ReportForm(rows, draw, f"{kind}.pdf")

    async def publish(self, file):
        self.kept.append(file)
        return ADDRESS

    def desk(self, **changed) -> ReportDesk:
        return ReportDesk(**{"company_id": POTTERY, "caller_id": "u7", "role": "COACH", "readers": {"COACH", "CHIEF"},
                             "forms": {kind: self.form(kind) for kind in KINDS}, "publish": self.publish, "clock": self.clock,
                             "texts": REPORT, **changed})


async def export(desk, **args):
    return await ExportReportTool(**{**WEEK, **args}).run(ToolContext(metadata={META_REPORT_DESK: desk}))


@pytest.mark.parametrize("kind", KINDS)
async def test_a_report_is_read_for_one_person_drawn_kept_and_its_address_given(kind):
    office = Office()
    said = await export(office.desk(), kind=kind)
    assert (said.status, said.payload, said.metadata) == ("success", ADDRESS, {"kind": kind, "outcome": "ok"})
    assert said.evidence == [f"export_report kind={kind} outcome=ok"]
    assert office.asked == [ReportRequest(POTTERY, "u7", "COACH", date(2031, 3, 1), date(2031, 3, 7))]
    assert office.drawn == [([kind, "u7"], NOW)] and office.ticks == 1
    assert office.kept == [ReportFile(POTTERY, f"{kind}.pdf", "application/pdf", f"%PDF {[kind, 'u7']}".encode(), NOW)]


@pytest.mark.parametrize("changed, args, outcome", [
    ({"role": "GUEST"}, {}, "not_allowed"), ({"role": ""}, {}, "not_allowed"), ({"role": None}, {}, "not_allowed"),
    ({"role": "coach"}, {}, "not_allowed"), ({"role": "OWNER"}, {}, "not_allowed"), ({"role": ["COACH"]}, {}, "not_allowed"),
    ({"role": "GUEST", "forms": {}, "caller_id": ""}, {"date_from": "soon"}, "not_allowed"),
    ({"forms": {}}, {}, "not_configured"), ({"publish": None}, {}, "not_configured"), ({"company_id": " "}, {}, "not_configured"),
    ({"company_id": None}, {}, "not_configured"),
    ({"caller_id": ""}, {}, "no_caller"), ({"caller_id": " "}, {}, "no_caller"), ({"caller_id": None}, {"date_from": "soon"}, "no_caller"),
    ({}, {"date_from": ""}, "bad_range"), ({}, {"date_to": ""}, "bad_range"), ({}, {"date_from": "2031-3-1"}, "bad_range"),
    ({}, {"date_from": "2031-02-30"}, "bad_range"), ({}, {"date_to": " 2031-03-07"}, "bad_range"), ({}, {"date_to": "2031-03-07\n"}, "bad_range"),
    ({}, {"date_to": "２０31-03-07"}, "bad_range"), ({}, {"date_to": "20310307"}, "bad_range"),
    ({}, {"date_to": "2031-02-28"}, "inverted_range")], ids=str)
async def test_what_is_refused_before_a_row_is_read(changed, args, outcome):
    office = Office()
    said = await export(office.desk(**changed), **args)
    assert (said.status, said.payload, said.metadata["outcome"]) == ("error", outcome, outcome)
    assert (office.asked, office.kept, office.ticks) == ([], [], 0)


async def test_a_period_nobody_gave_is_no_period():
    tool = ExportReportTool()
    assert (tool.date_from, tool.date_to) == ("", "")
    said = await tool.run(ToolContext(metadata={META_REPORT_DESK: Office().desk()}))
    assert said.metadata == {"kind": "statement", "outcome": "bad_range"}


async def test_a_period_may_be_one_day_and_an_id_is_trimmed():
    office = Office()
    said = await export(office.desk(caller_id=" u7 "), date_to="2031-03-01")
    assert said.status == "success" and office.asked[0].caller_id == "u7"


async def test_each_company_and_each_person_gets_their_own_rows():
    office = Office()
    for company, person in ((POTTERY, "u7"), (RIVAL, "u7"), (POTTERY, "u8")):
        await export(office.desk(company_id=company, caller_id=person))
    assert [(q.company_id, q.caller_id) for q in office.asked] == [(POTTERY, "u7"), (RIVAL, "u7"), (POTTERY, "u8")]
    assert [file.company_id for file in office.kept] == [POTTERY, RIVAL, POTTERY]


@pytest.mark.parametrize("where", ["read", "render", "publish", "clock", "naive clock", "no address", "blank address", "no text"])
async def test_only_an_address_is_a_success(where, caplog):
    office = Office()

    async def broken(*args):
        raise RuntimeError("Ilka Mell owes 900")

    def broken_now(*args):
        raise RuntimeError("Ilka Mell owes 900")

    def gives(value):
        async def publish(file):
            return value
        return {"publish": publish}
    form = office.form("statement")
    changed = {"read": {"forms": {"statement": ReportForm(broken, form.render, "x.pdf")}},
               "render": {"forms": {"statement": ReportForm(form.read, broken_now, "x.pdf")}},
               "publish": {"publish": broken}, "clock": {"clock": broken_now}, "naive clock": {"clock": lambda: datetime(2031, 3, 4)},
               "no address": gives(None), "blank address": gives("  "), "no text": gives(b"https://x")}[where]
    with caplog.at_level(logging.DEBUG):
        said = await export(office.desk(**changed))
    assert (said.status, said.payload, said.metadata) == ("error", "failed", {"kind": "statement", "outcome": "failed"})
    raised = {"naive clock": ["ValueError"], "no address": [], "blank address": [], "no text": []}.get(where, ["RuntimeError"])
    assert [(r.levelname, r.getMessage()) for r in caplog.records] == [
        *(("WARNING", f"event=export_report_failed kind=statement error={name}") for name in raised),
        ("INFO", "event=export_report_call kind=statement outcome=failed")]


async def test_a_turn_that_is_cancelled_is_not_a_report_that_failed():
    async def cancelled(request):
        raise asyncio.CancelledError
    office = Office()
    with pytest.raises(asyncio.CancelledError):
        await export(office.desk(forms={"statement": ReportForm(cancelled, office.form("x").render, "x.pdf")}))


async def test_building_the_desk_reads_no_clock_and_makes_no_file():
    office = Office()
    office.desk()
    export_report_manifest(REPORT)
    ExportReportTool(**WEEK)
    assert (office.ticks, office.asked, office.kept) == (0, [], [])


async def test_what_it_leaves_has_no_address_no_person_and_no_day(caplog):
    office = Office()
    with caplog.at_level(logging.DEBUG):
        said = await export(office.desk())
    left = [*caplog.messages, *said.evidence, repr(said.metadata), repr(office.desk()), repr(office.asked), repr(office.kept)]
    for text in left:
        assert not [word for word in (ADDRESS, "u7", "%PDF") if word in text]
    assert caplog.messages == ["event=export_report_call kind=statement outcome=ok"]


@pytest.mark.parametrize("metadata", [{}, {META_REPORT_DESK: None}, {META_REPORT_DESK: {"role": "CHIEF"}}], ids=["absent", "none", "a dict"])
async def test_without_the_hosts_object_there_are_no_reports(metadata):
    said = await ExportReportTool(**WEEK).run(ToolContext(metadata=metadata))
    assert (said.status, said.payload, said.metadata["outcome"]) == ("error", "Reports are not available.", "not_configured")


def test_a_report_that_does_not_exist():
    for kind in ("ledger", "", None):
        with pytest.raises(ValueError):
            ExportReportTool(kind=kind, **WEEK)
    with pytest.raises(ValueError, match="1 unknown") as said:
        Office().desk(forms={"ledger": Office().form("ledger")})
    assert "ledger" not in str(said.value)


def test_the_texts_of_a_desk_are_a_whole_table():
    with pytest.raises(TypeError):
        Office().desk(texts={"failed": "x"})


@pytest.mark.parametrize("readers", ["COACH", {""}, {None}], ids=["text", "blank", "none"])
def test_readers_that_are_no_set_of_roles(readers):
    with pytest.raises(TypeError):
        Office().desk(readers=readers)


@pytest.mark.parametrize("name", sorted(ReportDesk.__dataclass_fields__))
def test_nothing_of_the_desk_has_a_default(name):
    with pytest.raises(TypeError, match=name):
        ReportDesk(**{k: v for k, v in vars(Office().desk()).items() if k != name})


def test_the_words_a_host_keys_its_tables_by_and_what_a_repr_shows():
    assert (KINDS, META_REPORT_DESK, ExportReportTool(**WEEK).name) == (("statement", "agenda"), "report_desk", "export_report")
    shown = repr(Office().desk())
    assert [name for name in ReportDesk.__dataclass_fields__ if f"{name}=" in shown] == ["company_id", "role", "readers"]


def test_the_forms_of_a_desk_are_a_copy():
    office, forms = Office(), {}
    desk = office.desk(forms=forms)
    forms["statement"] = office.form("statement")
    assert dict(desk.forms) == {}


def test_the_manifest_says_that_it_changes_something():
    manifest = export_report_manifest(REPORT, tags=iter(["ink"]))
    assert (manifest.name, manifest.mutating, manifest.destructive, manifest.tags) == ("export_report", True, False, ["ink"])
    assert manifest.parameters == {"type": "object", "required": ["kind", "date_from", "date_to"], "properties": {
        "kind": {"type": "string", "enum": ["statement", "agenda"], "description": "arg_kind"},
        "date_from": {"type": "string", "description": "arg_date_from"},
        "date_to": {"type": "string", "description": "arg_date_to"}}}
    assert list(manifest.parameters["properties"]) == list(ExportReportTool.model_fields)


def test_every_refusal_has_a_text():
    for outcome in OUTCOMES - {"ok"}:
        assert REPORT.say(outcome) == outcome


async def test_the_renderers_of_this_library_fit():
    pytest.importorskip("fpdf")
    from cogno_cortex.skills.pdf_docs import Statement, StatementRow, render_statement

    async def rows(request):
        return Statement(tenant="Pottery", period="March", rows=(StatementRow(date(2031, 3, 2), "Clay", -1250),))
    office = Office()
    form = ReportForm(rows, lambda data, at: render_statement(data, generated_at=at), "statement.pdf")
    assert (await export(office.desk(forms={"statement": form}, clock=lambda: datetime.now(timezone.utc)))).payload == ADDRESS
    assert office.kept[0].content.startswith(b"%PDF")
