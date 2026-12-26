"""Four tools for the people who run a company to arrange its documents by talking.

List them, say which personas use one, say who reads it, delete it. Each calls the rule a panel calls
(:class:`~cogno_cortex.documents.company.CompanyDocuments`), so there is nothing here that a panel can do
otherwise. Six things are held in this module, whatever was checked before the call:

* **Who asks.** Every tool reads the caller's role from the host's own :class:`TeamDocuments` and refuses a
  role that is not in ``arrangers``. Reading documents is not arranging them: with ``document_set_readers``
  a reader could open to themselves what only others read. Without the object, there is no tool.
* **Where they ask.** In a group chat everybody reads the answer, so there the tools know the documents that
  the room itself reads and no other, whatever the role of who asks. The rest are not listed, and their ids
  are not found. A value that is not a room's is refused, never taken for a private conversation.
* **What no model may read** is not in the store the tools get: a sealed document is not listed, and nothing
  here changes who reads it.
* **The document in the question is the document changed.** A write takes the title beside the id, for the
  confirmation to show, and does nothing when the two are not of the same document.
* **A write says it writes**: ``mutating``, and ``destructive`` for the deletion, so the host's confirmation
  gate holds it. Nothing here opens a gate of its own.
* **A title is somebody's text.** It is made safe before it goes back to the model, and it is in no
  ``evidence``.

The sentences the model reads are :class:`TeamWording`, to be replaced by a host that measured its own.
"""

from __future__ import annotations

from abc import abstractmethod
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, List, Optional

from pydantic import Field

from cogno_anima.security.prompt_guard import sanitize_untrusted
from cogno_engram.textfold import fold

from cogno_cortex.base import BaseTool, ToolContext
from cogno_cortex.documents.company import ONE_PERSONA, CompanyDocumentError, CompanyDocuments
from cogno_cortex.documents.readers import InvalidProfiles, company_owner_key, sealed
from cogno_cortex.types import SkillManifest, SkillResult

__all__ = ["COMPANY_DOCUMENTS", "DOCUMENT_DELETE", "DOCUMENT_SET_PERSONAS", "DOCUMENT_SET_READERS",
           "META_TEAM_DOCUMENTS", "TEAM_TOOL_NAMES", "CompanyDocumentsTool", "DocumentDeleteTool",
           "DocumentSetPersonasTool", "DocumentSetReadersTool", "TeamDocuments", "TeamWording",
           "team_manifests"]

#: Where the host puts the turn's :class:`TeamDocuments` in the tools' metadata. The model never fills it.
META_TEAM_DOCUMENTS = "team_documents"

COMPANY_DOCUMENTS = "company_documents"
DOCUMENT_SET_PERSONAS = "document_set_personas"
DOCUMENT_SET_READERS = "document_set_readers"
DOCUMENT_DELETE = "document_delete"
TEAM_TOOL_NAMES = frozenset({COMPANY_DOCUMENTS, DOCUMENT_SET_PERSONAS, DOCUMENT_SET_READERS,
                             DOCUMENT_DELETE})


@dataclass(frozen=True)
class TeamWording:
    """What the model reads. ``readers`` and ``choose_reader`` name the host's own readers, so they have no
    default; the rest are plain sentences about the tools."""

    #: How ``readers`` is described in the schema, for example ``"Any of STAFF, OWNER, ROOM; at least one."``
    readers: str
    #: The answer to readers that cannot be stored.
    choose_reader: str
    list_documents: str = (
        "Lists this company's documents: for each one its id, title, the personas that use it (or all "
        "personas), who may read it and whether it is ready. Team only; read-only.")
    set_personas: str = (
        "Sets which personas use a document: `personas`, a list of persona ids, or `all: true` for every "
        "persona, including personas activated later. Taking a document to another persona is marking it — "
        "nothing is uploaded or indexed again and nothing is charged. Saves only after the person confirms.")
    set_readers: str = (
        "Sets who may read a document, at least one reader. Takes effect on the next search; nothing is "
        "indexed again. Saves only after the person confirms.")
    delete: str = (
        "Deletes a document from every persona, with all its versions; it cannot be undone. To remove it "
        "from one persona only, use document_set_personas instead. Deletes only after the person confirms.")
    document_id: str = "The id company_documents returns."
    title: str = ("The document's title, exactly as company_documents returns it: the question to the person "
                  "shows it.")
    personas: str = "The persona ids that use the document."
    all: str = "true for every persona, including ones activated later."
    not_the_team: str = "The company-documents tools are for the team, not a visitor."
    unavailable: str = "Documents are not available."
    not_found: str = "No document with that id."
    other_title: str = ("Nothing was changed. The title is not the title of that document: read "
                        "company_documents and give the id and the title of the same one.")
    one_persona: str = "This document stays with one persona only."
    choose_persona: str = "Mark at least one persona of the catalog."


@dataclass(frozen=True)
class TeamDocuments:
    """What the four tools act on, for ONE caller. The host builds it on every turn.

    * ``store`` is the WRITABLE store. What is kept here is ``seal(store)``.
    * ``role`` is the caller's, resolved by the host. ``arrangers`` are the roles that may arrange documents;
      the least privileged role may not be one. ``registry`` is the catalogue of personas.
    * ``room`` is the profile of the group chat this turn is in
      (:meth:`~cogno_cortex.documents.readers.ReaderRules.room_profile`), ``None`` in a private conversation.
    * ``seal`` takes the documents no model may read out of the store
      (:func:`~cogno_cortex.documents.readers.sealed`), and
      :func:`~cogno_cortex.documents.readers.model_reads_every_document` says that there are none.

    ``room`` and ``seal`` are given by name and have no default: what a host forgot would open something."""

    store: Any
    company_id: str
    role: Optional[str]
    arrangers: "frozenset[str]"
    rules: CompanyDocuments
    wording: TeamWording
    room: Optional[str] = field(kw_only=True)
    seal: "Callable[[Any], Any]" = field(kw_only=True)
    registry: "Optional[Mapping[str, Any]]" = None
    caller_id: str = ""

    def __post_init__(self) -> None:
        if isinstance(self.arrangers, str):
            raise TypeError("arrangers is a set of roles, not one role")
        arrangers, readers = frozenset(self.arrangers), self.rules.readers
        if not arrangers <= set(readers.roles) or readers.least in arrangers:
            raise ValueError("arrangers are declared roles, and never the least privileged one")
        object.__setattr__(self, "arrangers", arrangers)
        object.__setattr__(self, "store", sealed(self.store, self.seal))

    @property
    def may_arrange(self) -> bool:
        """Is the caller one of ``arrangers``? A role nobody can read is not."""
        try:
            return self.rules.readers.profile_of(self.role) in self.arrangers
        except TypeError:
            return False

    def may_show(self, doc: Any) -> bool:
        """May ``doc`` be spoken of where this turn is? In a room, only when the room reads it."""
        return self.room is None or self.rules.read_in_room(doc, self.room)


class _Refused(Exception):
    """A call that does nothing: what the model is told, and the closed label of why."""

    def __init__(self, payload: str, evidence: str) -> None:
        super().__init__(evidence)
        self.payload = payload
        self.evidence = evidence


class _TeamTool(BaseTool):
    """What the four have in common: who may call them, and which document a call is about."""

    async def run(self, context: ToolContext) -> SkillResult:
        try:
            payload, evidence = await self._act(self._desk(context))
        except _Refused as refused:
            return SkillResult(skill_name=self.name, payload=refused.payload, status="error",
                               evidence=[refused.evidence])
        return SkillResult(skill_name=self.name, payload=payload, status="success", evidence=[evidence])

    @abstractmethod
    async def _act(self, desk: TeamDocuments) -> "tuple[dict[str, Any], str]":
        """Do it: ``(payload, evidence)``, or :class:`_Refused`."""

    @staticmethod
    def _desk(context: ToolContext) -> TeamDocuments:
        desk = context.metadata.get(META_TEAM_DOCUMENTS)
        if not isinstance(desk, TeamDocuments):
            raise _Refused(TeamWording.unavailable, "config_error: no team documents")
        if not desk.may_arrange:
            raise _Refused(desk.wording.not_the_team, "role_denied")
        if desk.room is not None and not desk.rules.readers.is_room(desk.room):
            raise _Refused(desk.wording.unavailable, "config_error: not a room")
        if desk.store is None or not str(desk.company_id or "").strip():
            raise _Refused(desk.wording.unavailable, "config_error: no store or company")
        return desk


async def _stored(desk: TeamDocuments, document_id: str) -> Any:
    """The company's document with this id, as it is stored now."""
    doc = await desk.store.get_document(company_owner_key(desk.company_id), str(document_id or ""))
    if doc is None:
        raise _Refused(desk.wording.not_found, "not_found")
    return doc


async def _named(desk: TeamDocuments, document_id: str, title: str) -> Any:
    """:func:`_stored`, when ``title`` is that document's own. A blank title names nothing. One that may not
    be spoken of in this room is not found, like an id that never was."""
    doc = await _stored(desk, document_id)
    if not desk.may_show(doc):
        raise _Refused(desk.wording.not_found, "not_found")
    said = fold(_safe_title(title))
    if not said or said != fold(_safe_title(getattr(doc, "title", ""))):
        raise _Refused(desk.wording.other_title, f"other_title document_id={doc.id}")
    return doc


async def _changed(desk: TeamDocuments, document_id: str) -> "tuple[dict[str, Any], str]":
    """The answer to a write, read again from the store: what was written, not what was asked. A room that no
    longer reads the document is still answered: it was the one that asked."""
    doc = await _stored(desk, document_id)
    personas, every = desk.rules.personas_of(doc)
    return ({"id": doc.id, "personas": list(personas), "all_personas": every,
             "readers": list(desk.rules.readers_of(doc))},
            f"id={doc.id} personas={len(personas)} all={every}")


def _safe_title(title: Any) -> str:
    return " ".join(sanitize_untrusted(str(title or ""), TEAM_TOOL_NAMES).split())


class CompanyDocumentsTool(_TeamTool):
    """The company's documents: id, title, personas, readers, and whether each is ready."""

    @property
    def name(self) -> str:
        return COMPANY_DOCUMENTS

    async def _act(self, desk: TeamDocuments) -> "tuple[dict[str, Any], str]":
        rows = []
        for doc in await desk.rules.documents(desk.store, desk.company_id):
            if not desk.may_show(doc):
                continue
            personas, every = desk.rules.personas_of(doc)
            rows.append({"id": doc.id, "title": _safe_title(getattr(doc, "title", "")),
                         "personas": list(personas), "all_personas": every,
                         "readers": list(desk.rules.readers_of(doc)),
                         "ready": getattr(doc, "active", None) is not None})
        return {"documents": rows}, f"n={len(rows)}"


class DocumentSetPersonasTool(_TeamTool):
    """Which personas use a document: a list of ids, or ``all`` for every one, the later ones too."""

    document_id: str = ""
    title: str = ""
    personas: List[str] = Field(default_factory=list)
    all: bool = False

    @property
    def name(self) -> str:
        return DOCUMENT_SET_PERSONAS

    async def _act(self, desk: TeamDocuments) -> "tuple[dict[str, Any], str]":
        doc = await _named(desk, self.document_id, self.title)
        try:
            await desk.rules.set_personas(desk.store, desk.company_id, doc,
                                          personas=None if self.all else self.personas,
                                          all_personas=self.all, registry=desk.registry)
        except CompanyDocumentError as exc:
            words = desk.wording
            raise _Refused(words.one_persona if exc.reason == ONE_PERSONA else words.choose_persona,
                           f"refused reason={exc.reason}") from None
        return await _changed(desk, self.document_id)


class DocumentSetReadersTool(_TeamTool):
    """Who may read a document. The rooms of one kept to some rooms stay the same."""

    document_id: str = ""
    title: str = ""
    readers: List[str] = Field(default_factory=list)

    @property
    def name(self) -> str:
        return DOCUMENT_SET_READERS

    async def _act(self, desk: TeamDocuments) -> "tuple[dict[str, Any], str]":
        doc = await _named(desk, self.document_id, self.title)
        try:
            await desk.rules.set_readers(desk.store, desk.company_id, doc, self.readers)
        except InvalidProfiles as exc:
            raise _Refused(desk.wording.choose_reader, f"refused reason={exc.reason}") from None
        return await _changed(desk, self.document_id)


class DocumentDeleteTool(_TeamTool):
    """Delete a document from every persona, with all its versions."""

    document_id: str = ""
    title: str = ""

    @property
    def name(self) -> str:
        return DOCUMENT_DELETE

    async def _act(self, desk: TeamDocuments) -> "tuple[dict[str, Any], str]":
        doc = await _named(desk, self.document_id, self.title)
        if not await desk.rules.delete(desk.store, desk.company_id, doc,
                                       actor=str(desk.caller_id or "") or "team"):
            raise _Refused(desk.wording.not_found, "not_found")
        return {"id": doc.id, "deleted": True}, f"id={doc.id} deleted=true"


def _object(properties: "dict[str, Any]", required: "list[str]") -> "dict[str, Any]":
    return {"type": "object", "properties": properties, "required": required}


def team_manifests(wording: TeamWording) -> "tuple[SkillManifest, ...]":
    """The four manifests, the reading first. The tags are matched against the words of a turn, so the
    Portuguese ones are data."""
    which = {"document_id": {"type": "string", "description": wording.document_id},
             "title": {"type": "string", "description": wording.title}}
    names = {"type": "array", "items": {"type": "string"}}
    return (
        SkillManifest(
            name=COMPANY_DOCUMENTS, description=wording.list_documents, tool_class=CompanyDocumentsTool,
            tags=["documents", "documentos", "material", "company", "empresa", "listar", "list"],
            parameters=_object({}, []), mutating=False, destructive=False),
        SkillManifest(
            name=DOCUMENT_SET_PERSONAS, description=wording.set_personas,
            tool_class=DocumentSetPersonasTool,
            tags=["documents", "documentos", "personas", "levar", "marcar", "move"],
            parameters=_object({**which, "personas": {**names, "description": wording.personas},
                                "all": {"type": "boolean", "description": wording.all}},
                               ["document_id", "title"]),
            mutating=True, destructive=False),
        SkillManifest(
            name=DOCUMENT_SET_READERS, description=wording.set_readers, tool_class=DocumentSetReadersTool,
            tags=["documents", "documentos", "readers", "leitores", "perfis", "profiles"],
            parameters=_object({**which, "readers": {**names, "description": wording.readers}},
                               ["document_id", "title", "readers"]),
            mutating=True, destructive=False),
        SkillManifest(
            name=DOCUMENT_DELETE, description=wording.delete, tool_class=DocumentDeleteTool,
            tags=["documents", "documentos", "excluir", "delete", "apagar"],
            parameters=_object(dict(which), ["document_id", "title"]), mutating=True, destructive=True),
    )
