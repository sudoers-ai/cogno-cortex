"""One turn's ``consult_documents``: what THIS reader may read, or no tool at all.

:mod:`cogno_cortex.skills.consult_documents` searches documents and knows no company, persona or role.
:func:`documents_for_turn` gives it the four things it must not choose: the owner key, the reader's profile,
the embedder with its floors, and the names that must not be forged inside a title. The profile is applied by
the store again on every search, not only when the tool is put on the table.

**Nothing readable, no tool.** A tool that could only ever answer «nothing here» teaches the executor to
promise a lookup it cannot make. A store that raises hides the tool as well, and the turn goes on without it.

**Two repairs of the call** (:class:`TurnDocuments`). A model that wants to NAME a document writes its title
where the tool expects the id of a reading to continue; that call becomes a search by its own question. And a
turn has a ceiling of readings, past which the store is not touched and the model is told to answer with what
it has.

**What a turn leaves behind** is a list of records without a word of the documents or of the question:
:func:`consult_trace` for whoever reads why, :func:`report_consult_usage` for whoever pays.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Optional

from cogno_anima.security.detector import default_detector
from cogno_anima.security.prompt_guard import sanitize_untrusted
from cogno_anima.tools import bind_delegated
from cogno_anima.types import ToolResult
from cogno_engram.textfold import fold
from cogno_homeo.vocabulary.names import (A_EN, A_PLURAL_PT, A_PT, AND_EN, AND_PT, IN_PT, OF_EN, OF_PT, THE_EN,
                                          THE_PT)

from cogno_cortex.dispatcher import build_dispatcher
from cogno_cortex.documents.readers import ReaderRules, owner_key, sealed
from cogno_cortex.skills.consult_documents import (CONSULT_DOCUMENTS, META_DOCUMENTS_ACCESS, VALID_CUTS,
                                                   VALID_MODES, VALID_OUTCOMES, DocumentsAccess, _is_name,
                                                   consult_documents_manifest, describe_documents)

__all__ = ["CappedConsult", "ConsultUsage", "DocumentsTurn", "OutlineRows", "TurnDocuments",
           "TurnSettings", "consult_trace", "consult_trace_entry", "consult_from_trace",
           "documents_for_turn", "names_a_document", "report_consult_usage", "turn_cap_message"]

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class OutlineRows:
    """How the host's scope guard writes the documents in its own prompt, so that the executor is never told
    of a section the guard did not see.

    ``rows(outline)`` yields ``(title, the sections written, how many were left out)`` under the guard's
    ceilings, and ``title_key(title)`` is the title as those rows spell it."""

    rows: "Callable[[Any], Iterable[tuple[str, Sequence[str], int]]]"
    title_key: "Callable[[str], str]"


@dataclass(frozen=True)
class TurnSettings:
    """What does not change from one turn to the next. The numbers have no default: the floors belong to the
    embedder and to the documents they were measured on, and the ceiling to who pays.

    * ``embed_model``: the label of the embedder (``cogno_engram.embed_model_label``).
    * ``hybrid_floor``, ``lexical_floor``, ``lexical_evidence_floor``, ``whole_doc_chars``,
      ``max_whole_chars``: :class:`~cogno_cortex.skills.consult_documents.DocumentsAccess`'s own.
    * ``max_consults``: how many times one turn may call the tool. A continuation counts.
    * ``outline_rows``: with it the description lists the sections the guard wrote; without it, titles only.
    * ``suggest_sections``: a reading that found nothing records the section titles it cut."""

    readers: ReaderRules
    embed_model: str
    hybrid_floor: float
    lexical_floor: float
    lexical_evidence_floor: float
    max_consults: int
    whole_doc_chars: int = 0
    max_whole_chars: int = 0
    outline_rows: Optional[OutlineRows] = None
    suggest_sections: bool = False

    def __post_init__(self) -> None:
        _ceiling(self.max_consults)


@dataclass
class DocumentsTurn:
    """What one turn gets. ``source`` goes on the table; ``titles`` and ``outline`` are safe for the scope
    guard to read; ``records`` is where every call leaves its record; ``access`` is the skill's, as built."""

    source: Any
    titles: "tuple[str, ...]"
    records: "list[Any]" = field(default_factory=list)
    access: Any = None
    outline: "tuple[tuple[str, tuple[str, ...]], ...]" = ()


async def documents_for_turn(store: Any, *, settings: TurnSettings, embedder: Any, company_id: str,
                             persona_id: str, role: Optional[str], room: Optional[str],
                             seal: "Callable[[Any], Any]", user_text: str = "",
                             tool_names: "Iterable[str]" = (),
                             withheld: "Optional[Callable[[Any], Any]]" = None,
                             build: "Callable[..., Any]" = build_dispatcher,
                             on_unreadable: "Optional[Callable[[], Any]]" = None
                             ) -> Optional[DocumentsTurn]:
    """The tool for THIS reader, or ``None`` when they have nothing to read.

    * ``role`` is the PERSON's, resolved by the host. A role nobody declared reads as the least privileged;
      a room's profile given as a role reads nothing.
    * ``room`` is the profile of the group chat this turn is in (:meth:`ReaderRules.room_profile`). With it
      the reader is the room, whatever the role of who wrote: the whole room reads the answer. A value that is
      not a room's reads nothing. ``None`` says the conversation is private, and that has to be said: with a
      default, a host that forgot the room would read out what only the writer may read.
    * ``seal`` wraps the store so that the documents no model may read are not in it
      (:func:`~cogno_cortex.documents.readers.sealed`). ``None`` is a ``TypeError``: a host that has no such
      document says so with :func:`~cogno_cortex.documents.readers.model_reads_every_document`.
    * ``withheld(document)`` is the rule of :func:`~cogno_cortex.documents.did_you_mean.readable_names`: may its
      NAME not be offered? Only ``False`` says no. It is REQUIRED with ``suggest_sections`` (a ``TypeError``
      without it), because how few sections are left would say that something was kept back; a host that keeps
      none passes ``every_name_may_be_offered``. A document kept back and a heading nobody may be told (personal
      data, a character nobody sees, the second document of one title) take no place among the sections a
      reading that found nothing records, so what is recorded is the same with that document and without it.
      One limit: a document indexed by ANOTHER embedder makes the store search by words alone, whoever may be
      told its name, so one that is kept back can still change which sections are recorded, though never add
      its own. Index every document with ``embed_model``. Without ``suggest_sections`` the rule is not called.
    * ``build`` makes the dispatcher from the manifests. A host that puts its own gate around every skill
      passes its own; the tool only reads.
    * ``on_unreadable`` hears that the store did not answer. The log line carries the class of the error."""
    store = sealed(store, seal)
    if withheld is not None and not callable(withheld):
        raise TypeError("withheld takes a document, or is None")
    if withheld is None and settings.suggest_sections is True:
        raise TypeError("suggest_sections needs withheld; every_name_may_be_offered says that no name is kept back")
    if store is None or embedder is None or not company_id or not persona_id:
        return None
    readers = settings.readers
    names = tuple(str(n) for n in tool_names if n)
    try:
        owner = owner_key(company_id, persona_id)
        profile = _reader(readers, role, room)
        if profile is None:
            return None
        documents = await store.readable_documents(owner, profile=profile)
    except Exception as exc:  # noqa: BLE001 — a store that cannot answer hides the tool, not the turn
        log.warning("event=documents_unreadable error=%s", type(exc).__name__)
        if on_unreadable is not None:
            on_unreadable()
        return None
    if not documents:
        return None
    records: "list[Any]" = []
    suggest = settings.suggest_sections is True
    guarded = {*names, CONSULT_DOCUMENTS}
    access = DocumentsAccess(store=store, embedder=embedder, embed_model=settings.embed_model,
                             owner_key=owner, profile=profile, hybrid_floor=settings.hybrid_floor,
                             lexical_floor=settings.lexical_floor,
                             lexical_evidence_floor=settings.lexical_evidence_floor,
                             user_text=user_text or "", tool_names=names, records=records,
                             whole_doc_chars=settings.whole_doc_chars,
                             max_whole_chars=settings.max_whole_chars, suggest_sections=suggest,
                             suggestible=None if withheld is None or not suggest
                             else _suggestible(documents, withheld, guarded))
    outline = _safe_outline(documents, guarded)
    titles = tuple(title for title, _ in outline)
    rows = settings.outline_rows
    manifest = consult_documents_manifest(
        describe_documents(documents, tool_names=names,
                           sections=None if rows is None else _sections_shown(documents, guarded, outline,
                                                                              rows)),
        reading=settings.max_whole_chars > 0, sections=suggest)
    source = TurnDocuments(build([manifest], metadata={META_DOCUMENTS_ACCESS: access}), titles, records,
                           max_consults=settings.max_consults)
    return DocumentsTurn(source=source, titles=titles, records=records, access=access, outline=outline)


def _suggestible(documents: "Iterable[Any]", withheld: "Callable[[Any], Any]",
                 names: "set[str]") -> "dict[str, tuple[str, ...]]":
    """The headings that may be offered of each document whose name may be, by its id. A rule that raises
    offers none of any."""
    try:
        told = [doc for doc in documents if withheld(doc) is False]
    except Exception as exc:  # noqa: BLE001 — a rule that cannot be read offers nothing, and the turn goes on
        log.warning("event=documents_names_unreadable error=%s", type(exc).__name__)
        return {}
    left = {title: tuple(filter(_is_name, sections)) for title, sections in _safe_outline(told, names)}
    return {str(getattr(doc, "id", "") or ""): left.pop(title) for doc in told
            if (title := _one_line(getattr(doc, "title", ""), names)) in left}


def _reader(readers: ReaderRules, role: Optional[str], room: Optional[str]) -> Optional[str]:
    """The ONE profile of this turn's reader, or ``None`` for nobody. A room mark that is not a room's never
    falls through to a role, where it would read as the least privileged PERSON and see a visitor's
    documents."""
    if room is not None:
        return room if readers.is_room(room) else None
    if readers.base(str(role or "")) == readers.room:
        return None
    return readers.profile_of(role)


# ── the texts other prompts read ─────────────────────────────────────────────────────────────────

def _one_line(text: Any, names: "set[str]") -> str:
    """Third-party text as one line that forges no tool call and no header."""
    return " ".join(sanitize_untrusted(str(text or ""), names).split())


def _safe_sections(doc: Any, names: "set[str]") -> "tuple[str, ...]":
    """The section headings of one document. A heading in which personal data is found is left out WHOLE: a
    title can be refused at upload, a heading inside the file never was."""
    detector = default_detector()
    out: "list[str]" = []
    for raw in getattr(doc, "sections", ()) or ():
        text = _one_line(raw, names)
        if text and text not in out and not detector.detect(text):
            out.append(text)
    return tuple(out)


def _safe_outline(documents: "Iterable[Any]",
                  names: "set[str]") -> "tuple[tuple[str, tuple[str, ...]], ...]":
    """``(title, sections)`` per document, in order. Two documents with one title are one line, the first."""
    out: "dict[str, tuple[str, ...]]" = {}
    for doc in documents:
        title = _one_line(getattr(doc, "title", ""), names)
        if title and title not in out:
            out[title] = _safe_sections(doc, names)
    return tuple(out.items())


def _sections_shown(documents: "Iterable[Any]", names: "set[str]", outline: Any,
                    rows: OutlineRows) -> "dict[str, tuple[str, ...]]":
    """The sections of each document, by its id, as the guard's rows write them. A document whose title the
    guard had already written has none: those rows are about the first."""
    shown = {title: tuple(sections) for title, sections, _ in rows.rows(outline)}
    out: "dict[str, tuple[str, ...]]" = {}
    taken: "set[str]" = set()
    for doc in documents:
        key = rows.title_key(_one_line(getattr(doc, "title", ""), names))
        out[str(getattr(doc, "id", "") or "")] = () if not key or key in taken else shown.get(key, ())
        taken.add(key)
    return out


# ── the source on the table ──────────────────────────────────────────────────────────────────────

def _ceiling(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError("max_consults is a whole number, at least 1")
    return value


def turn_cap_message(max_consults: int) -> str:
    """What the model reads instead of a reading past the ceiling. The number is the ceiling's own."""
    return (f"Document lookup limit reached: you have already consulted the documents {max_consults} times "
            "this turn, the most allowed. Do not call consult_documents again. Answer the contact now "
            "using what the earlier readings returned.")


@dataclass(frozen=True)
class CappedConsult:
    """The record of a call the ceiling refused. It read nothing and spent nothing."""

    turn_cap_reached: bool = True
    embedding_tokens: int = 0


class TurnDocuments:
    """The dispatcher of one turn's ``consult_documents``, with the ceiling and the repaired title.

    ``document`` exists to CONTINUE a reading the tool itself cut, by the id in its mark. When it is, spaces
    aside, one of the ``titles`` this reader was shown, it cannot be that: ``document`` and ``after`` are
    dropped and the call searches by its ``query``. Any other value goes on as it is and is refused by the
    skill, a title the reader was NOT shown included.

    The policy members are bound on the instance, so the wrapper answers the same policy questions as the
    source it wraps, no more and no fewer."""

    def __init__(self, inner: Any, titles: "Iterable[str]", records: "list[Any]", *,
                 max_consults: int) -> None:
        self._inner = inner
        self._titles = frozenset(filter(None, map(_flat, titles)))
        self._records = records
        self._max_consults = _ceiling(max_consults)
        self._consults = 0
        bind_delegated(self, inner, "is_mutating", "requires_confirmation")

    def tools_schema(self) -> "list[dict]":
        return self._inner.tools_schema()

    async def execute(self, name: str, arguments: dict) -> Any:
        if name == CONSULT_DOCUMENTS:
            self._consults += 1
            if self._consults > self._max_consults:
                self._records.append(CappedConsult())
                return ToolResult(output=turn_cap_message(self._max_consults), ok=True, side_effect=False)
            if isinstance(arguments, dict) and _flat(arguments.get("document")) in self._titles:
                arguments = {k: v for k, v in arguments.items() if k not in ("document", "after")}
        return await self._inner.execute(name, arguments)

    def __getattr__(self, name: str) -> Any:
        if name == "_inner":
            raise AttributeError(name)
        return getattr(self._inner, name)


def _flat(value: Any) -> str:
    return " ".join(str(value or "").split())


# ── does a message name a document? ──────────────────────────────────────────────────────────────

#: Words that name nothing, in the two languages titles are written in here. Folded. A word shared only
#: through one of these is no sign of a title; a number is, so there is none.
_FUNCTION_WORDS = (A_EN | THE_EN | OF_EN | AND_EN | THE_PT | A_PT | A_PLURAL_PT | OF_PT | IN_PT | AND_PT | frozenset(
    "at by for in on or to with ao aos ate com entre nas nos ou para por que sem se sobre".split()))
_WORD = re.compile(r"[a-z0-9]+")


def _pairs(text: Any) -> "set[tuple[str, str]]":
    """Every two distinctive words that are next to each other once the function words are out."""
    words = [w for w in _WORD.findall(fold(str(text or ""))) if w not in _FUNCTION_WORDS]
    return set(zip(words, words[1:]))


def names_a_document(outline: Any, user_text: str, *, offered: "Optional[Iterable[str]]",
                     rows: "Optional[Callable[[Any], Iterable[tuple[str, Sequence[str], int]]]]") -> bool:
    """Does the person's own message NAME one of the documents this turn shows?

    ``True`` when it shares two distinctive words in a row with a title or a section the guard writes
    (``rows``, :class:`OutlineRows`'s). One word is never enough: «rules» and «manual» are in everything.
    ``user_text`` is what the person wrote, not a translation, because the titles are the business's words.

    ``False`` when ``consult_documents`` is not among the ``offered`` tools, when there is no outline or no
    ``rows``, and when anything here raises."""
    try:
        if rows is None or not outline or CONSULT_DOCUMENTS not in {str(t) for t in offered or ()}:
            return False
        message = _pairs(user_text)
        return any(message & _pairs(phrase) for title, sections, _ in rows(outline)
                   for phrase in (title, *sections))
    except Exception:  # noqa: BLE001 — a question about the turn never fails it
        return False


# ── what the turn leaves ─────────────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class ConsultUsage:
    """The embedding one call spent: of the person's words, of the model's query, or of both, summed."""

    tokens: int


def report_consult_usage(records: Any, on_usage: "Callable[[ConsultUsage], Any]") -> int:
    """Hand ``on_usage`` one :class:`ConsultUsage` per call that spent tokens; returns how many.

    Whatever the call's outcome: a search that failed had already embedded the question. A call that spent
    nothing is not reported, and neither is one the embedder gave no count for: no number is made up here.
    ``on_usage`` is required and what it raises goes through, so usage is never lost in silence."""
    if not callable(on_usage):
        raise TypeError("on_usage must be callable: a reading nobody counts is a cost nobody sees")
    sent = 0
    for record in records if isinstance(records, list) else ():
        tokens = getattr(record, "embedding_tokens", 0)
        if isinstance(tokens, int) and not isinstance(tokens, bool) and tokens > 0:
            on_usage(ConsultUsage(tokens))
            sent += 1
    return sent


def _closed(value: Any, alphabet: "frozenset[str]") -> Optional[str]:
    return value if isinstance(value, str) and value in alphabet else None


def _unit_or_none(value: Any) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return round(float(value), 4) if 0 <= value <= 1 else None


def _length(value: Any) -> int:
    try:
        return len(value)
    except TypeError:
        return 0


def _count(value: Any) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def consult_trace_entry(record: Any, n: int) -> "dict[str, Any]":
    """What one call decided, as numbers and closed labels: never a text, a title, a passage or an id.

    Only what is named here is copied, so a field a later record gains does not reach a stored trace by
    itself. A label outside its closed set is ``None``. ``heading_match``, ``suggested``,
    ``section_requested`` and ``capped`` are written only when they happened: an entry without one of them
    says it did not, and an older entry stays comparable."""
    entry: "dict[str, Any]" = {
        "n": n,
        "outcome": _closed(getattr(record, "outcome", None), VALID_OUTCOMES),
        "cut_by": _closed(getattr(record, "cut_by", None), VALID_CUTS),
        "lexical_evidence": _unit_or_none(getattr(record, "lexical_evidence", None)),
        "lexical": bool(getattr(record, "lexical", False)),
        "floor": _unit_or_none(getattr(record, "floor", None)),
        "passages": _length(getattr(record, "hit_ids", ())),
        "shown": _count(getattr(record, "shown", 0)),
        "below_floor": _count(getattr(record, "below_floor", 0)),
        "variants": _length(getattr(record, "variants", ())),
        "mode": _closed(getattr(record, "mode", None), VALID_MODES),
        "whole": _length(getattr(record, "whole_ids", ())),
        "continued": getattr(record, "continued", False) is True,
        "has_more": getattr(record, "has_more", False) is True,
        "whole_requested": getattr(record, "whole_requested", False) is True,
    }
    if getattr(record, "turn_cap_reached", False) is True:
        entry["capped"] = True
    rescued = _count(getattr(record, "heading_match", 0))
    if rescued > 0:
        entry["heading_match"] = rescued
    suggested = getattr(record, "suggested_sections", ())
    if isinstance(suggested, (tuple, list)) and suggested:
        entry["suggested"] = len(suggested)
    if getattr(record, "section_requested", False) is True:
        entry["section_requested"] = True
    return entry


def consult_trace(records: Any) -> "Optional[list[dict[str, Any]]]":
    """One :func:`consult_trace_entry` per call, or ``None`` when there was no call: the caller then writes
    nothing, because «did not consult» is not «consulted and found nothing»."""
    if not isinstance(records, list) or not records:
        return None
    return [consult_trace_entry(record, n) for n, record in enumerate(records, 1)]


def consult_from_trace(entries: Any) -> "Optional[list[dict[str, Any]]]":
    """The entries of a STORED trace. Absent, empty or malformed is ``None``, never an empty list."""
    if not isinstance(entries, list):
        return None
    return [dict(entry) for entry in entries if isinstance(entry, Mapping)] or None
