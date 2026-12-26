"""Shared helpers for the ``cogno_cortex.documents`` tests. INVENTED data only.

Not a test module (no ``test_`` prefix). The company is a climbing gym, its personas a guide and a
cashier, its readers are the words below. Every store is the REAL in-memory one of ``cogno_engram``, so
who reads what is decided by the store's own filter and not by a double of it.
"""

from __future__ import annotations

import hashlib
from types import SimpleNamespace

from cogno_cortex.documents.company import CompanyDocuments
from cogno_cortex.documents.readers import ReaderRules, company_owner_key, room_key
from tests.unit.documents_support import MODEL_A, publish, store

GYM, RIVAL = "gym", "rival"
CATALOGUE = {"GUIDE": SimpleNamespace(system=False), "CASHIER": SimpleNamespace(),
             "INTERNAL": SimpleNamespace(system=True)}


def rules(**changes) -> ReaderRules:
    base = dict(roles=("VISITOR", "STAFF", "LEAD", "OWNER"), least="VISITOR", room="ROOM",
                also_reads={"LEAD": "STAFF"}, keyed_rooms=True)
    base.update(changes)
    return ReaderRules(**base)


RULES = rules()
WALL, CAVE = (f"ROOM#G{room_key(GYM, name)}" for name in ("wall-chat", "cave-chat"))
WALL_KEY, CAVE_KEY = room_key(GYM, "wall-chat"), room_key(GYM, "cave-chat")


def company(**changes) -> CompanyDocuments:
    """The rules of the gym: a «Waiver» stays with one persona and no room reads it; ``GUIDE/…`` is a
    target, one course of the guide."""
    base = dict(readers=RULES, one_persona=lambda title: title.startswith("Waiver"),
                never_read_by=lambda title: ("ROOM",) if title.startswith("Waiver") else (),
                is_target=lambda side: side.startswith("GUIDE/"))
    base.update(changes)
    return CompanyDocuments(**base)


async def shelf(*documents, owner: str = company_owner_key(GYM), st=None):
    """``(store, {title: id})`` with one published document per ``(title, labels)``."""
    st, ids = st or store(), {}
    for title, labels in documents:
        ids[title] = await publish(st, owner, title=title, profiles=labels, model=MODEL_A,
                                   chunks=[(f"the {title} text about ropes", ("Basics",), None, [0.0] * 7 + [1.0])])
    return st, ids


async def labels_of(st, document_id: str, owner: str = company_owner_key(GYM)) -> "tuple[str, ...]":
    return tuple((await st.get_document(owner, document_id)).profiles)


def sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()
