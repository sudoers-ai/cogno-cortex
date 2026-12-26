"""``export_report``: a period of the company's figures or agenda, as a PDF the person receives.

The tool reads nothing by itself and serves nothing by itself. The host puts a :class:`ReportDesk` in its
metadata on every turn, bound to one company and one person: who reads the rows, who draws the page, who keeps
the file and gives its address.

* **Everything happens when the tool runs, and nothing before.** A file is kept and sent, so the manifest says
  ``destructive`` and the call is held until the person says yes. Minutes may pass between the question and the
  yes, and an address that lives for some of them has to be made after it: the clock is read here, once, and
  not when the desk is built.
* **Whose rows they are is part of the question.** The source is asked with the company, the person AND their
  role, so that one who reads only their own rows gets only those. A person nobody could name is refused.
* **A report has an end.** A period of more than ``max_days`` days is refused before a row is read, and the page
  is drawn in a thread, so the others are answered meanwhile.
* **An address is the only success.** A source, a page or a store that fails, or a blank address, is
  ``failed``.

The address is the payload, for the host to attach. A link that opens once should not be written in the reply:
a chat application that previews it spends it. The evidence says the kind and how it ended, and neither the
address nor the dates.
"""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from types import MappingProxyType
from typing import Any, Literal, Optional, get_args

from cogno_cortex.base import BaseTool, ToolContext
from cogno_cortex.google.people import name_set, positive
from cogno_cortex.google.texts import ReportTexts
from cogno_cortex.types import SkillManifest, SkillResult

log = logging.getLogger(__name__)

__all__ = ["EXPORT_REPORT", "KINDS", "META_REPORT_DESK", "OUTCOMES", "ExportReportTool", "ReportDesk",
           "ReportFile", "ReportForm", "ReportRequest", "export_report_manifest"]

EXPORT_REPORT = "export_report"
#: Where the host puts the turn's desk in the tool's metadata. The model never fills it.
META_REPORT_DESK = "report_desk"

#: The reports there are. The alias IS the definition, as for the Workspace tool's actions.
ReportKind = Literal["statement", "agenda"]
KINDS: "tuple[str, ...]" = get_args(ReportKind)

#: Every ``outcome`` there is, and all but the first are refusals said by the text of the same name.
OUTCOMES: "frozenset[str]" = frozenset({"ok", "not_allowed", "not_configured", "no_caller", "bad_range",
                                        "inverted_range", "range_too_long", "failed"})

_DAY = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")


@dataclass(frozen=True)
class ReportRequest:
    """What the source is asked for: the rows of these days, both included, that THIS person of this company
    may read with this role."""

    company_id: str
    caller_id: str = field(repr=False)
    role: str
    date_from: date
    date_to: date


@dataclass(frozen=True)
class ReportFile:
    """The document, for the host to keep and serve to that company."""

    company_id: str
    filename: str
    media_type: str
    content: bytes = field(repr=False)
    created_at: datetime


@dataclass(frozen=True)
class ReportForm:
    """How one kind of report is made: ``read`` gives its rows, ``render(rows, generated_at)`` its bytes and
    ``filename`` its name. ``render`` runs in a thread, so it touches nothing of the event loop. The renderers of
    :mod:`cogno_cortex.skills.pdf_docs` fit, with labels of yours."""

    read: "Callable[[ReportRequest], Awaitable[Any]]" = field(repr=False)
    render: "Callable[[Any, datetime], bytes]" = field(repr=False)
    filename: str


@dataclass(frozen=True, kw_only=True)
class ReportDesk:
    """One person's turn.

    * ``role`` is the person's, resolved by the host. One that is not in ``readers``, compared as it is
      written, gets nothing: nobody is let in for having a role that nobody knows.
    * ``forms`` has the form of each of :data:`KINDS`. A kind without one is ``not_configured``.
    * ``publish`` keeps the file and gives the address it is served at, or ``None`` when the host has nowhere
      to serve it, which is ``not_configured`` too.
    * ``max_days``: the days of the longest period, its two ends included. More is ``range_too_long``.
    * ``clock`` gives the present instant, with its zone."""

    company_id: str
    caller_id: Optional[str] = field(repr=False)
    role: Optional[str]
    readers: "frozenset[str]"
    forms: "Mapping[str, ReportForm]" = field(repr=False)
    publish: "Optional[Callable[[ReportFile], Awaitable[str]]]" = field(repr=False)
    max_days: int
    clock: "Callable[[], datetime]" = field(repr=False)
    texts: ReportTexts = field(repr=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "readers", name_set("readers", self.readers))
        if not isinstance(self.texts, ReportTexts):
            raise TypeError("texts is a ReportTexts")
        positive("max_days", self.max_days)
        if unknown := set(self.forms) - set(KINDS):
            raise ValueError(f"there is no such report ({len(unknown)} unknown)")
        object.__setattr__(self, "forms", MappingProxyType(dict(self.forms)))


def _day(value: Any) -> Optional[date]:
    text = str(value or "")
    try:
        return date.fromisoformat(text) if _DAY.fullmatch(text) else None
    except ValueError:
        return None


def _draw(form: ReportForm, rows: Any, now: datetime) -> bytes:
    """The page, in the thread that draws it. A ``StopIteration`` is not handed over from one thread to another,
    and whoever waits for the page would wait for ever, so it leaves as another error."""
    try:
        return form.render(rows, now)
    except StopIteration as exc:
        raise RuntimeError("the page was not drawn") from exc


class ExportReportTool(BaseTool):
    """Make the document of a period and give its address, once the person has said yes."""

    kind: ReportKind = "statement"
    date_from: str = ""
    date_to: str = ""

    @property
    def name(self) -> str:
        return EXPORT_REPORT

    def _end(self, outcome: str, payload: str) -> SkillResult:
        log.info("event=export_report_call kind=%s outcome=%s", self.kind, outcome)
        return SkillResult(skill_name=self.name, payload=payload,
                           status="success" if outcome == "ok" else "error",
                           evidence=[f"export_report kind={self.kind} outcome={outcome}"],
                           metadata={"kind": self.kind, "outcome": outcome})

    async def run(self, context: ToolContext) -> SkillResult:
        desk = context.metadata.get(META_REPORT_DESK)
        if not isinstance(desk, ReportDesk):
            return self._end("not_configured", "Reports are not available.")
        outcome, url = await self._export(desk)
        return self._end(outcome, url if outcome == "ok" else desk.texts.say(outcome, days=desk.max_days))

    async def _export(self, desk: ReportDesk) -> "tuple[str, str]":
        """How it ended, and the address when it is ``ok``. The role is asked first: who may not have a report
        is not told that there is one."""
        role = desk.role
        if not isinstance(role, str) or role not in desk.readers:
            return "not_allowed", ""
        form = desk.forms.get(self.kind)
        if form is None or desk.publish is None or not str(desk.company_id or "").strip():
            return "not_configured", ""
        caller = str(desk.caller_id or "").strip()
        if not caller:
            return "no_caller", ""
        start, end = _day(self.date_from), _day(self.date_to)
        if start is None or end is None:
            return "bad_range", ""
        if end < start:
            return "inverted_range", ""
        if (end - start).days >= desk.max_days:
            return "range_too_long", ""
        try:
            now = desk.clock()
            if now.utcoffset() is None:
                raise ValueError("the clock has no time zone")
            rows = await form.read(ReportRequest(desk.company_id, caller, role, start, end))
            content = await asyncio.to_thread(_draw, form, rows, now)
            url = await desk.publish(ReportFile(desk.company_id, form.filename, "application/pdf", content,
                                                now))
        except Exception as exc:  # noqa: BLE001 (a callable of the host's: its text may quote a row)
            log.warning("event=export_report_failed kind=%s error=%s", self.kind, type(exc).__name__)
            return "failed", ""
        return ("ok", url) if isinstance(url, str) and url.strip() else ("failed", "")


def export_report_manifest(texts: ReportTexts, *, tags: "Iterable[str]" = ()) -> SkillManifest:
    """The tool as the model sees it, in the host's words. It is ``destructive``: whoever runs the turn holds
    the call and asks for a yes, instead of making the file at once."""
    return SkillManifest(
        name=EXPORT_REPORT, description=texts.say("tool"), tags=list(tags), tool_class=ExportReportTool,
        mutating=True, destructive=True,
        parameters={"type": "object", "required": ["kind", "date_from", "date_to"], "properties": {
            "kind": {"type": "string", "enum": list(KINDS), "description": texts.say("arg_kind")},
            "date_from": {"type": "string", "description": texts.say("arg_date_from")},
            "date_to": {"type": "string", "description": texts.say("arg_date_to")}}})
