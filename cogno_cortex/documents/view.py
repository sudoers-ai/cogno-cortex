"""The company-document view: a document store where every persona sees its own part of the company's.

A company keeps ONE copy of a document, under its own key, and each persona that uses it reads it by a
label (:mod:`~cogno_cortex.documents.readers`). Callers keep asking in the simpler language of one persona,
``owner_key(company, persona)`` and a bare profile, and :class:`PersonaDocumentView` turns each call into
the company's:

* **a reader** (:meth:`~PersonaDocumentView.readable_documents`, :meth:`~PersonaDocumentView.search`,
  :meth:`~PersonaDocumentView.read_served`) is asked for as the labels
  :meth:`~cogno_cortex.documents.readers.ReaderRules.reader_labels` gives it, so the inner store's own
  filter does the isolation. A reader with two labels gets the two answers added up;
* **the management of a document** (list, open, version, draft, original) is answered only for a document the
  persona is marked on. Any other does not exist to it, and the answer is the one for a missing document;
* **a write on a document that other personas use too** touches this persona's mark at most. Deleting
  unmarks it here; changing its readers is refused (:class:`SharedDocument`);
* **what works on a whole subtree** (purge, tombstones, stored bytes) goes straight through: a company's
  documents are inside the company's subtree.

It implements ``cogno_engram.ports.DocumentStore``. A store method that takes an owner and is not
translated here is refused when it is asked for, so a newer store cannot be read under a key this view
does not know.
"""

from __future__ import annotations

import inspect
import logging
from collections.abc import Sequence
from dataclasses import replace
from typing import Any, Optional

from cogno_engram.documents import (CLAIM_MISSING, COMMIT_DELETED, DISCARD_MISSING, VERSION_TEXT_LIMIT,
                                    KbSearchResult, hit_order_key)

from cogno_cortex.documents.readers import (ALL_PERSONAS_MARK, COMPANY_SEGMENT, LABEL_SEP, ReaderRules,
                                            company_owner_key, document_labels, personas_in,
                                            split_owner_key)

__all__ = ["PersonaDocumentView", "SharedDocument"]

log = logging.getLogger(__name__)

_OWNER_PARAMETERS = frozenset({"owner_key", "owner_prefix"})


class SharedDocument(Exception):
    """A change asked through one persona of a document that others use as well. It is made on the company's
    own page, where all of them are seen."""

    def __init__(self, document_id: str = "") -> None:
        super().__init__("the document is used by more than one persona")
        self.document_id = document_id


def _document_order(doc: Any) -> tuple:
    """The store's own order for the documents of a reader: when they were made, then the id."""
    created = getattr(doc, "created_at", None)
    return (created is None, 0 if created is None else created, str(doc.id))


def _used_vector(result: Any) -> bool:
    return any(hit.vector_score is not None for hit in result.hits)


class PersonaDocumentView:
    """``DocumentStore`` over ``inner``, whose documents are the companies' (module docstring).

    ``max_documents`` is how many documents one COMPANY may hold; it takes the place of the ceiling a caller
    passes for one persona. ``pass_other_keys``: UNSAFE. A key that is neither a persona's nor a company's
    is a ``ValueError``; ``True`` hands it to the inner store as it came, with the bare profile."""

    def __init__(self, inner: Any, rules: ReaderRules, *, max_documents: int,
                 pass_other_keys: bool = False) -> None:
        if isinstance(max_documents, bool) or not isinstance(max_documents, int) or max_documents < 1:
            raise ValueError("max_documents is a whole number, at least 1")
        if not isinstance(rules, ReaderRules):
            raise TypeError("rules is a ReaderRules")
        self._inner = inner
        self._rules = rules
        self._max_documents = max_documents
        self._pass_other_keys = pass_other_keys

    def __getattr__(self, name: str) -> Any:
        # Only what this class does not define arrives here: the width of the vectors, the sweeps that take
        # no owner, whatever a later store adds.
        if name.startswith("_"):
            raise AttributeError(name)
        value = getattr(self._inner, name)
        if callable(value) and _takes_an_owner(value):
            raise AttributeError(f"{name} takes an owner key and this view does not translate it")
        return value

    # ── the translation ──────────────────────────────────────────────────────────────────────────
    def _persona(self, owner_key: Any) -> "Optional[tuple[str, str]]":
        """``(the company's key, the persona)``, or ``None`` for a call that is the company's own."""
        parsed = split_owner_key(owner_key)
        if parsed is None:
            if self._pass_other_keys is not True:
                raise ValueError("not a document key of a persona or of a company")
            return None
        company, persona = parsed
        return None if persona == COMPANY_SEGMENT else (company_owner_key(company), persona)

    def _refused(self, op: str, reason: str) -> None:
        log.info("event=documents_view_refused op=%s reason=%s", op, reason)

    def _shown(self, doc: Any, owner_key: str, persona: str) -> Any:
        """The company's document as this persona sees it: under its key, with its simple profiles."""
        return replace(doc, owner_key=owner_key, profiles=self._rules.profiles_on(doc.profiles, persona))

    async def _marked(self, company: str, persona: str, document_id: str, op: str) -> Any:
        """The document when it exists and this persona uses it. ``None`` otherwise, and a line says so."""
        doc = await self._inner.get_document(company, document_id)
        if doc is None or not self._rules.profiles_on(doc.profiles, persona):
            self._refused(op, "not_for_persona")
            return None
        return doc

    # ── a reader ─────────────────────────────────────────────────────────────────────────────────
    async def readable_documents(self, owner_key: str, *, profile: str) -> "list[Any]":
        parsed = self._persona(owner_key)
        if parsed is None:
            return await self._inner.readable_documents(owner_key, profile=profile)
        company, persona = parsed
        found: "dict[str, Any]" = {}
        reads = 0
        for label in self._rules.reader_labels(profile, persona):
            docs = await self._inner.readable_documents(company, profile=label)
            reads += bool(docs)
            for doc in docs:
                found.setdefault(doc.id, doc)
        # Two answers are each in the store's order; added up, they are put back in it.
        rows = sorted(found.values(), key=_document_order) if reads > 1 else list(found.values())
        return [self._shown(doc, owner_key, persona) for doc in rows]

    async def read_served(self, owner_key: str, document_id: str, *, profile: str,
                          after: Optional[int] = None, limit: int = VERSION_TEXT_LIMIT) -> Any:
        parsed = self._persona(owner_key)
        if parsed is None:
            return await self._inner.read_served(owner_key, document_id, profile=profile,
                                                 after=after, limit=limit)
        company, persona = parsed
        for label in self._rules.reader_labels(profile, persona):
            served = await self._inner.read_served(company, document_id, profile=label, after=after,
                                                   limit=limit)
            if served is not None:
                return served
        return None

    async def search(self, owner_key: str, *, profile: str, text: str,
                     vector: "Optional[list[float]]" = None, embed_model: Optional[str] = None,
                     limit: int = 5, weights: Any = None) -> Any:
        parsed = self._persona(owner_key)
        if parsed is None:
            return await self._inner.search(owner_key, profile=profile, text=text, vector=vector,
                                            embed_model=embed_model, limit=limit, weights=weights)
        company, persona = parsed
        labels = self._rules.reader_labels(profile, persona)
        if not labels:
            return KbSearchResult()

        async def read(label: str, query: "Optional[list[float]]", model: Optional[str]) -> Any:
            return await self._inner.search(company, profile=label, text=text, vector=query,
                                            embed_model=model, limit=limit, weights=weights)

        shared = await read(labels[0], vector, embed_model)
        if len(labels) == 1:
            return shared
        own = await read(labels[1], vector, embed_model)
        if not own.hits and not own.models_unavailable:
            return shared
        # One search over both labels would use the vector for all the passages or for none, and would report
        # every model it could not use. A score is absolute, so the best of the two answers is the best of
        # the whole, cut once.
        models = tuple(sorted({*shared.models_unavailable, *own.models_unavailable}))
        degradations = tuple(sorted({*shared.degradations, *own.degradations}))
        if models and (_used_vector(shared) or _used_vector(own)):
            # One answer scored by vector and the other could not: two scales. Both again, by words.
            shared = await read(labels[0], None, None)
            own = await read(labels[1], None, None)
        hits = {hit.id: hit for hit in (*shared.hits, *own.hits)}
        return KbSearchResult(hits=tuple(sorted(hits.values(), key=hit_order_key)[:max(0, int(limit))]),
                              degradations=degradations, models_unavailable=models)

    # ── management, reading ──────────────────────────────────────────────────────────────────────
    async def list_documents(self, owner_key: str) -> "list[Any]":
        parsed = self._persona(owner_key)
        if parsed is None:
            return await self._inner.list_documents(owner_key)
        company, persona = parsed
        return [self._shown(doc, owner_key, persona) for doc in await self._inner.list_documents(company)
                if self._rules.profiles_on(doc.profiles, persona)]

    async def get_document(self, owner_key: str, document_id: str) -> Any:
        parsed = self._persona(owner_key)
        if parsed is None:
            return await self._inner.get_document(owner_key, document_id)
        company, persona = parsed
        doc = await self._inner.get_document(company, document_id)
        if doc is None or not self._rules.profiles_on(doc.profiles, persona):
            return None
        return self._shown(doc, owner_key, persona)

    async def _company_for(self, owner_key: str, document_id: str, op: str) -> Optional[str]:
        """The key to ask the inner store with: the company's when this persona uses the document, the
        caller's own when it is already the company's, ``None`` when the document is not this persona's."""
        parsed = self._persona(owner_key)
        if parsed is None:
            return owner_key
        company, persona = parsed
        return None if await self._marked(company, persona, document_id, op) is None else company

    async def get_original(self, owner_key: str, document_id: str, *,
                           version: Optional[int] = None) -> Any:
        key = await self._company_for(owner_key, document_id, "get_original")
        return None if key is None else await self._inner.get_original(key, document_id, version=version)

    async def version_text(self, owner_key: str, document_id: str, *, version: Optional[int] = None,
                           page: Optional[int] = None, after: Optional[int] = None,
                           limit: int = VERSION_TEXT_LIMIT) -> Any:
        key = await self._company_for(owner_key, document_id, "version_text")
        if key is None:
            return None
        return await self._inner.version_text(key, document_id, version=version, page=page, after=after,
                                              limit=limit)

    async def get_version(self, owner_key: str, document_id: str, version: int) -> Any:
        key = await self._company_for(owner_key, document_id, "get_version")
        return None if key is None else await self._inner.get_version(key, document_id, version)

    async def pending_drafts(self, owner_key: str) -> "list[Any]":
        parsed = self._persona(owner_key)
        if parsed is None:
            return await self._inner.pending_drafts(owner_key)
        company, persona = parsed
        out = []
        for draft in await self._inner.pending_drafts(company):
            doc = await self._inner.get_document(company, draft.document_id)
            if doc is not None and self._rules.profiles_on(doc.profiles, persona):
                out.append(draft)
        return out

    # ── management, writing ──────────────────────────────────────────────────────────────────────
    async def create_document(self, owner_key: str, *, title: str, profiles: "Sequence[str]",
                              media_type: str, max_documents: Optional[int] = None) -> Any:
        parsed = self._persona(owner_key)
        if parsed is None:
            return await self._inner.create_document(owner_key, title=title, profiles=profiles,
                                                     media_type=media_type, max_documents=max_documents)
        company, persona = parsed
        doc = await self._inner.create_document(company, title=title,
                                                profiles=document_labels(profiles, [persona]),
                                                media_type=media_type, max_documents=self._max_documents)
        return self._shown(doc, owner_key, persona)

    async def set_profiles(self, owner_key: str, document_id: str, profiles: "Sequence[str]") -> bool:
        parsed = self._persona(owner_key)
        if parsed is None:
            return await self._inner.set_profiles(owner_key, document_id, profiles)
        company, persona = parsed
        doc = await self._marked(company, persona, document_id, "set_profiles")
        if doc is None:
            return False
        if self._is_shared(doc, persona):
            self._refused("set_profiles", "shared_document")
            raise SharedDocument(document_id)
        # The caller was shown a document kept to some rooms as one the plain room reads, and sends that
        # back: `keep_restriction` is what stops it from opening the document to every room.
        stored = [label.split(LABEL_SEP, 1)[0] for label in doc.profiles if LABEL_SEP in label]
        readers = self._rules.keep_restriction(profiles, stored)
        return await self._inner.set_profiles(company, document_id, document_labels(readers, [persona]))

    async def delete_document(self, owner_key: str, document_id: str, *, actor: str = "") -> bool:
        parsed = self._persona(owner_key)
        if parsed is None:
            return await self._inner.delete_document(owner_key, document_id, actor=actor)
        company, persona = parsed
        doc = await self._marked(company, persona, document_id, "delete_document")
        if doc is None:
            return False
        if not self._is_shared(doc, persona):
            return await self._inner.delete_document(company, document_id, actor=actor)
        # The «every persona» mark goes too: it would bring this persona back at the next expansion.
        kept = sorted(label for label in doc.profiles if label != ALL_PERSONAS_MARK
                      and label.split(LABEL_SEP, 1)[1:] != [persona])
        await self._inner.set_profiles(company, document_id, kept)
        return True

    @staticmethod
    def _is_shared(doc: Any, persona: str) -> bool:
        return ALL_PERSONAS_MARK in doc.profiles or bool(personas_in(doc.profiles) - {persona})

    async def begin_version(self, owner_key: str, document_id: str, *, sha256: str, embed_model: str,
                            size_bytes: int, original: Any = None, now: Any = None) -> Any:
        key = await self._company_for(owner_key, document_id, "begin_version")
        if key is None:
            return None
        return await self._inner.begin_version(key, document_id, sha256=sha256, embed_model=embed_model,
                                               size_bytes=size_bytes, original=original, now=now)

    async def add_chunks(self, owner_key: str, document_id: str, version: int,
                         chunks: "Sequence[Any]") -> bool:
        key = await self._company_for(owner_key, document_id, "add_chunks")
        return False if key is None else await self._inner.add_chunks(key, document_id, version, chunks)

    async def commit_version(self, owner_key: str, document_id: str, version: int, *, pages: int) -> str:
        key = await self._company_for(owner_key, document_id, "commit_version")
        if key is None:
            return COMMIT_DELETED
        return await self._inner.commit_version(key, document_id, version, pages=pages)

    async def fail_version(self, owner_key: str, document_id: str, version: int, *, reason: str) -> bool:
        key = await self._company_for(owner_key, document_id, "fail_version")
        return False if key is None else await self._inner.fail_version(key, document_id, version,
                                                                        reason=reason)

    async def save_draft(self, owner_key: str, document_id: str, version: int, *, chunks: "Sequence[Any]",
                         pages: int, estimated_tokens: int, expires_at: Any) -> bool:
        key = await self._company_for(owner_key, document_id, "save_draft")
        if key is None:
            return False
        return await self._inner.save_draft(key, document_id, version, chunks=chunks, pages=pages,
                                            estimated_tokens=estimated_tokens, expires_at=expires_at)

    async def claim_draft(self, owner_key: str, document_id: str, version: int, *,
                          now: Any) -> "tuple[str, Any]":
        key = await self._company_for(owner_key, document_id, "claim_draft")
        if key is None:
            return CLAIM_MISSING, None
        return await self._inner.claim_draft(key, document_id, version, now=now)

    async def discard_draft(self, owner_key: str, document_id: str, version: int, *,
                            actor: str = "") -> str:
        key = await self._company_for(owner_key, document_id, "discard_draft")
        if key is None:
            return DISCARD_MISSING
        return await self._inner.discard_draft(key, document_id, version, actor=actor)

    # ── the subtree ──────────────────────────────────────────────────────────────────────────────
    async def purge_owner_subtree(self, owner_prefix: str, *, actor: str = "") -> int:
        return await self._inner.purge_owner_subtree(owner_prefix, actor=actor)

    async def tombstones(self, owner_prefix: str, *, limit: int = 100) -> "list[Any]":
        return await self._inner.tombstones(owner_prefix, limit=limit)

    async def stored_original_bytes(self, owner_prefix: str) -> int:
        return await self._inner.stored_original_bytes(owner_prefix)


def _takes_an_owner(method: Any) -> bool:
    """Is the first parameter of ``method`` an owner? A signature nobody can read counts as one."""
    try:
        first = next(iter(inspect.signature(method).parameters), "")
    except (TypeError, ValueError):
        return True
    return first in _OWNER_PARAMETERS
