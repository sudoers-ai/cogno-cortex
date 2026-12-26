"""The rules of a company's own documents: which personas use one, who reads it, in which rooms.

A panel and a conversation both let somebody arrange these documents. Both call :class:`CompanyDocuments`
and neither writes a label, so the two cannot come to disagree about a rule.

Every change here is a RELABEL, one write of the document's readers: nothing is uploaded, indexed or
charged again, and the next search already obeys it. The readers, the personas and the rooms of a document
are one set of labels, so a change of one keeps the other two.

A broken rule is a :class:`CompanyDocumentError` with a ``reason`` from a closed set; readers that cannot be
stored are :class:`~cogno_cortex.documents.readers.InvalidProfiles`. The words a person reads are the
host's. No title, id, persona or company reaches a log line.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Optional

from cogno_cortex.documents.readers import (ALL_PERSONAS_MARK, FORBIDDEN_READER, LABEL_SEP, InvalidProfiles,
                                            ReaderRules, company_owner_key, document_labels,
                                            document_personas, persona_label, room_key, split_labels)

__all__ = ["CompanyDocumentError", "CompanyDocuments", "INVALID_PERSONAS", "INVALID_ROOMS",
           "INVALID_TARGETS", "ONE_PERSONA", "company_rooms"]

log = logging.getLogger(__name__)

#: Why :class:`CompanyDocumentError` was raised, a closed set.
INVALID_PERSONAS = "invalid_personas"    # none, one the catalogue does not have, or a list beside «all»
ONE_PERSONA = "one_persona"              # a document kept to one persona, marked for more
INVALID_TARGETS = "invalid_targets"      # a target that does not exist, or that is not one
INVALID_ROOMS = "invalid_rooms"          # none, one that is not the company's, or nobody could say


class CompanyDocumentError(Exception):
    """A rule of a company document broken by the request. The message is for a developer."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def _armed(switch: Any, reason: str) -> bool:
    """``True`` arms, ``False`` and ``None`` do not, and any other value is a request nobody can read."""
    if switch is not None and not isinstance(switch, bool):
        raise CompanyDocumentError(reason)
    return switch is True


async def company_rooms(group_store: Any, company_id: str) -> "Optional[list[dict[str, Any]]]":
    """The company's groups, for a page that keeps a document to some of them: ``key`` (:func:`room_key`,
    never the group's id), ``name``, ``persona_id`` and ``enabled``, by name.

    ``group_store`` has ``list_groups(company_id)``. ``None`` when there is no store or it could not answer.
    That is not an empty list: «this company has no group» and «nobody knows» are two facts, and over the
    second no document may be kept to a room."""
    if group_store is None:
        return None
    try:
        rows = await group_store.list_groups(company_id)
    except Exception as exc:  # noqa: BLE001 — unknown groups refuse a choice, they do not fail a page
        log.warning("event=documents_rooms_unreadable error=%s", type(exc).__name__)
        return None
    out = [{"key": room_key(company_id, group.group_id), "name": str(group.name or ""),
            "persona_id": str(group.persona_id or ""), "enabled": bool(group.enabled)}
           for group in rows or () if str(getattr(group, "group_id", "") or "").strip()]
    return sorted(out, key=lambda room: (room["name"].casefold(), room["key"]))


@dataclass(frozen=True)
class CompanyDocuments:
    """The rules, for one host. The three callables have no default: ``None`` says the host has no such
    document, and that has to be said.

    * ``readers``: the host's :class:`~cogno_cortex.documents.readers.ReaderRules`.
    * ``one_persona(title)``: is this a document that stays with ONE persona and is never marked for all?
      Only ``False`` says no.
    * ``never_read_by(title)``: the profiles this document may never be opened to. Every method that chooses
      who reads asks: :meth:`new_labels`, :meth:`set_readers` and, because the rooms of a target are readers
      too, :meth:`set_targets`. If it raises, nothing is written.
    * ``is_target(persona_side)``: does the persona side of a label name a TARGET instead of a persona? A
      target is a narrower place inside a persona (one season, one course) whose rooms read documents of
      their own. Only ``True`` says yes.
    """

    readers: ReaderRules
    one_persona: "Optional[Callable[[str], bool]]"
    never_read_by: "Optional[Callable[[str], Iterable[str]]]"
    is_target: "Optional[Callable[[str], bool]]"

    # ── the two halves of a label set ────────────────────────────────────────────────────────────
    def split_targets(self, labels: "Iterable[str]") -> "tuple[tuple[str, ...], tuple[str, ...]]":
        """``(plain, targets)``: the labels of personas, with the «all» mark, and the labels of targets.
        The second are no part of the product of profiles and personas, so they come out before
        :func:`~cogno_cortex.documents.readers.split_labels` reads the first."""
        plain: "list[str]" = []
        targets: "list[str]" = []
        for raw in labels or ():
            label = str(raw or "").strip()
            if not label:
                continue
            _, sep, side = label.partition(LABEL_SEP)
            is_one = bool(sep) and self.is_target is not None and self.is_target(side) is True
            (targets if is_one else plain).append(label)
        return tuple(sorted(plain)), tuple(sorted(targets))

    def _product(self, doc: Any) -> "tuple[tuple[str, ...], tuple[str, ...]]":
        return split_labels(self.split_targets(doc.profiles)[0])

    # ── what a document says ─────────────────────────────────────────────────────────────────────
    def personas_of(self, doc: Any) -> "tuple[tuple[str, ...], bool]":
        """``(personas, all)``: who uses the document, and whether later personas will too."""
        return self._product(doc)[1], ALL_PERSONAS_MARK in doc.profiles

    def readers_of(self, doc: Any) -> "tuple[str, ...]":
        """Who may read the document, in the host's names. One kept to some rooms shows the plain room here;
        which rooms is :meth:`rooms_of`."""
        return tuple(sorted({self.readers.base(p) for p in self._product(doc)[0]}))

    def rooms_of(self, doc: Any) -> "Optional[tuple[str, ...]]":
        """The keys of the rooms the document is kept to, or ``None`` when it is kept to none (every room
        reads it, or no room does). The key of a group that is gone stays here: the document is still kept
        to it, and does not become everybody's."""
        rooms = self.readers.restricted_rooms(self._product(doc)[0])
        if not rooms:
            return None
        return tuple(sorted(key for key in map(self.readers.room_key_in, rooms) if key is not None))

    def targets_of(self, doc: Any) -> "tuple[str, ...]":
        """The targets the document is marked for, sorted, each once."""
        return tuple(sorted({label.partition(LABEL_SEP)[2]
                             for label in self.split_targets(doc.profiles)[1]}))

    def read_in_room(self, doc: Any, room: Any) -> bool:
        """Does the group chat whose profile is ``room`` read ``doc``, on one persona or another? A document
        for every room, or kept to this one. A ``room`` that is not a room's reads nothing, and a document
        that only a target's rooms read is not every room's."""
        if not self.readers.is_room(room):
            return False
        sides = (label.partition(LABEL_SEP) for label in self.split_targets(doc.profiles)[0])
        return any(persona and profile in (self.readers.room, room) for profile, _, persona in sides)

    # ── the rules ────────────────────────────────────────────────────────────────────────────────
    def refuse_readers(self, title: Any, readers: "Sequence[str]") -> "Sequence[str]":
        """``readers`` as they came, or :class:`InvalidProfiles` when the title says one of them may never
        read this document."""
        if self.never_read_by is not None:
            named = self.never_read_by(str(title or ""))
            refused = {named} if isinstance(named, str) else set(named)
            if refused.intersection(self.readers.base(reader) for reader in readers):
                raise InvalidProfiles(FORBIDDEN_READER)
        return readers

    def _one_persona_only(self, title: Any) -> bool:
        return self.one_persona is not None and self.one_persona(str(title or "")) is not False

    def _labels(self, profiles: "Sequence[str]", *, title: Any, personas: "Optional[Iterable[str]]",
                all_personas: bool, registry: "Optional[Mapping[str, Any]]") -> "tuple[str, ...]":
        """``profiles`` on the chosen personas, or on all of them. A list of personas beside «all» is a
        request that says two things."""
        catalogue = document_personas(registry)
        if _armed(all_personas, INVALID_PERSONAS):
            if personas:
                raise CompanyDocumentError(INVALID_PERSONAS)
            if self._one_persona_only(title):
                raise CompanyDocumentError(ONE_PERSONA)
            if not catalogue:
                raise CompanyDocumentError(INVALID_PERSONAS)
            return tuple(sorted((*document_labels(profiles, catalogue), ALL_PERSONAS_MARK)))
        chosen = {str(p or "").strip() for p in (personas or ())} - {""}
        if not chosen or not chosen <= set(catalogue):
            raise CompanyDocumentError(INVALID_PERSONAS)
        if len(chosen) != 1 and self._one_persona_only(title):
            raise CompanyDocumentError(ONE_PERSONA)
        return document_labels(profiles, sorted(chosen))

    def _with_rooms(self, readers: "Sequence[str]", stored: "Iterable[str]", *,
                    rooms: "Optional[Iterable[str]]", all_rooms: bool,
                    known_rooms: "Optional[Iterable[str]]") -> "tuple[str, ...]":
        """The profiles to store, where the plain room becomes the rooms that were chosen.

        * Neither ``rooms`` nor ``all_rooms``: the rooms the document has are kept, so a caller that knows
          nothing of rooms never opens a document that some of them hold.
        * ``all_rooms``: every room again, if the room is among the readers.
        * ``rooms``: those keys only. Refused when it is empty, when a key is not in ``known_rooms``
          (``None``: nobody could say), when the room is not a reader, and when ``all_rooms`` came too."""
        every_room = _armed(all_rooms, INVALID_ROOMS)
        if rooms is None:
            return tuple(sorted(readers)) if every_room else self.readers.keep_restriction(readers, stored)
        keys = {str(key or "").strip() for key in rooms}
        if (every_room or not keys or self.readers.room not in readers
                or known_rooms is None or not keys <= set(known_rooms)):
            raise CompanyDocumentError(INVALID_ROOMS)
        return tuple(sorted((set(readers) - {self.readers.room})
                            | {self.readers.profile_of_room_key(key) for key in keys}))

    # ── the actions ──────────────────────────────────────────────────────────────────────────────
    def new_labels(self, profiles: "Iterable[str]", *, title: str,
                   personas: "Optional[Iterable[str]]" = None, all_personas: bool = False,
                   registry: "Optional[Mapping[str, Any]]", rooms: "Optional[Iterable[str]]" = None,
                   known_rooms: "Optional[Iterable[str]]" = None) -> "tuple[str, ...]":
        """The labels a NEW document is created with. The host creates it, under
        :func:`~cogno_cortex.documents.readers.company_owner_key` and its own ceiling."""
        readers = self._with_rooms(self.refuse_readers(title, self.readers.published_to(profiles)), (),
                                   rooms=rooms, all_rooms=False, known_rooms=known_rooms)
        return self._labels(readers, title=title, personas=personas, all_personas=all_personas,
                            registry=registry)

    async def documents(self, store: Any, company_id: str, *, persona: Optional[str] = None) -> "list[Any]":
        """The company's documents in the store's order; with ``persona``, the ones it uses."""
        docs = await store.list_documents(company_owner_key(company_id))
        if not persona:
            return [*docs]
        wanted = str(persona).strip()
        return [doc for doc in docs
                if ALL_PERSONAS_MARK in doc.profiles or wanted in self._product(doc)[1]]

    async def set_personas(self, store: Any, company_id: str, doc: Any, *,
                           personas: "Optional[Iterable[str]]" = None, all_personas: bool = False,
                           registry: "Optional[Mapping[str, Any]]") -> bool:
        """WHICH personas use ``doc``. Its readers, its rooms and its targets stay."""
        plain, targets = self.split_targets(doc.profiles)
        labels = self._labels(split_labels(plain)[0], title=getattr(doc, "title", ""), personas=personas,
                              all_personas=all_personas, registry=registry)
        return await self._write(store, company_id, doc, {*labels, *targets})

    async def set_readers(self, store: Any, company_id: str, doc: Any,
                          profiles: "Optional[Iterable[str]]" = None, *,
                          rooms: "Optional[Iterable[str]]" = None, all_rooms: bool = False,
                          known_rooms: "Optional[Iterable[str]]" = None) -> bool:
        """WHO may read ``doc``. Its personas and its targets stay; ``profiles`` ``None`` keeps the readers
        it has, to change its rooms alone. Readers and rooms are ONE write: in two, the document would be
        open to every room in between."""
        plain, targets = self.split_targets(doc.profiles)
        stored, personas = split_labels(plain)
        readers = self.refuse_readers(getattr(doc, "title", ""),
                                      self.readers_of(doc) if profiles is None
                                      else self.readers.published_to(profiles))
        labels = document_labels(self._with_rooms(readers, stored, rooms=rooms, all_rooms=all_rooms,
                                                  known_rooms=known_rooms), personas)
        mark = {ALL_PERSONAS_MARK} if ALL_PERSONAS_MARK in plain else set()
        return await self._write(store, company_id, doc, {*labels, *mark, *targets})

    async def set_targets(self, store: Any, company_id: str, doc: Any, targets: "Iterable[str]", *,
                          known: "Optional[Iterable[str]]") -> bool:
        """The targets whose rooms read ``doc``, all of them; none clears them. Its readers and its personas
        stay. A target must be one of ``known`` (``None``: nobody could say) and be one to ``is_target``. A
        document that stays with one persona has no target, and one that no room may read gains none
        (:class:`InvalidProfiles`)."""
        if self._one_persona_only(getattr(doc, "title", "")):
            raise CompanyDocumentError(ONE_PERSONA)
        wanted = {str(target or "").strip() for target in targets or ()}
        if wanted and (known is None or self.is_target is None or not wanted <= set(known)
                       or any(self.is_target(target) is not True for target in wanted)):
            raise CompanyDocumentError(INVALID_TARGETS)
        if wanted:
            self.refuse_readers(getattr(doc, "title", ""), [self.readers.room])
        plain, _ = self.split_targets(doc.profiles)
        labels = {persona_label(self.readers.room, target) for target in wanted}
        return await self._write(store, company_id, doc, {*plain, *labels})

    async def delete(self, store: Any, company_id: str, doc: Any, *, actor: str = "") -> bool:
        """Delete ``doc`` for EVERY persona, with all its versions. To take it from one persona, use
        :meth:`set_personas` with the others."""
        return await store.delete_document(company_owner_key(company_id), doc.id, actor=actor)

    async def expand_all_personas(self, store: Any, company_ids: "Iterable[str]",
                                  registry: "Optional[Mapping[str, Any]]") -> "tuple[int, int]":
        """Give the documents marked for ALL personas the ones the catalogue gained since.

        Only labels that are missing are added: nobody loses a document, and one without the mark is not
        touched. A second run adds nothing. Returns ``(documents, labels)`` that were written."""
        personas = document_personas(registry)
        documents = added = 0
        for company_id in company_ids:
            for doc in await store.list_documents(company_owner_key(company_id)):
                if ALL_PERSONAS_MARK not in doc.profiles:
                    continue
                current = set(doc.profiles)
                missing = set(document_labels(self._product(doc)[0], personas)) - current
                if missing and await self._write(store, company_id, doc, current | missing):
                    documents += 1
                    added += len(missing)
        log.info("event=documents_personas_expanded documents=%d labels=%d", documents, added)
        return documents, added

    @staticmethod
    async def _write(store: Any, company_id: str, doc: Any, labels: "Iterable[str]") -> bool:
        return await store.set_profiles(company_owner_key(company_id), doc.id, sorted(labels))
