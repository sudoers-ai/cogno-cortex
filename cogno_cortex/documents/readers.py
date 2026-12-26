"""Who may read a document: the reader's vocabulary, the keys and the labels.

``cogno_engram``'s document store answers one question: may THIS profile read a document published to
THESE profiles? It compares two strings and knows nothing of a company, a persona, a role or a group
chat. This module writes both sides of that comparison, so every other module of the package asks here
and none composes a key or a label by hand.

**The owner key** is ``<company>/kb/<persona>``, the company first, so that whatever erases a company's
subtree reaches its documents. A COMPANY document has the persona segment ``*``.

**The label** of a company document is ``PROFILE@PERSONA``, one per pair, so the store's own profile
filter keeps the personas apart on every search. A set of labels is always a product, the same profiles
on every persona (:func:`split_labels` refuses anything else).

**A room** (a group chat) is a reader of its own and never one of the people in it: :attr:`ReaderRules.room`
is a profile no person holds. A document that only SOME rooms read stores ``<ROOM>#G<key>``, where the key
is a digest of the company and the group.

**The seal** is the other question: which documents may no MODEL read, whoever its reader is. The host answers
it with a wrapper of the store, and has to say so when there are none (:func:`model_reads_every_document`).

Nothing here logs, and no exception carries the text it refused.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, Optional

__all__ = [
    "ALL_PERSONAS_MARK", "COMPANY_SEGMENT", "KB_SEGMENT", "LABEL_SEP", "ROOM_KEY_MARK",
    "FORBIDDEN_READER", "NO_PROFILE", "UNKNOWN_PROFILE",
    "InvalidProfiles", "NotALabelProduct", "ReaderRules",
    "company_label_plan", "company_owner_key", "document_labels", "document_personas",
    "model_reads_every_document", "owner_key", "persona_label", "personas_in", "room_key", "sealed",
    "split_labels", "split_owner_key",
]

#: The middle segment of every document owner key. A stored key is never rewritten, so this and the four
#: marks below are the storage format: a document written with another value is a document nobody finds.
KB_SEGMENT = "kb"
#: The persona segment of a company document's key. No persona may be called this (:func:`owner_key`).
COMPANY_SEGMENT = "*"
#: Between the profile and the persona of a label. Neither side may hold it.
LABEL_SEP = "@"
#: Beside the labels of a document every persona uses, the ones that will exist later included. It has no
#: :data:`LABEL_SEP`, so it is never read as a label: the product over today's personas is written out too.
ALL_PERSONAS_MARK = "ALL_PERSONAS"
#: Between the room profile and one room's key.
ROOM_KEY_MARK = "#G"

_KEY_SEP = "/"
_NAME = re.compile(r"[A-Z][A-Z0-9_]*")
_ROOM_KEY = re.compile(r"[0-9a-f]{16}")

#: Why :class:`InvalidProfiles` was raised, a closed set.
UNKNOWN_PROFILE = "unknown_profile"      # a name the host never declared
NO_PROFILE = "no_profile"                # nobody at all was named
FORBIDDEN_READER = "forbidden_reader"    # a reader this document may never be opened to

#: How many refused names :attr:`InvalidProfiles.unknown` keeps, and how much of each.
_MAX_UNKNOWN = 20
_MAX_UNKNOWN_CHARS = 32


class InvalidProfiles(ValueError):
    """A set of readers that cannot be stored. ``reason`` is :data:`UNKNOWN_PROFILE`, :data:`NO_PROFILE`
    or :data:`FORBIDDEN_READER`. ``unknown`` holds the start of the refused names, for a host that shows
    them to whoever typed them; the message never does."""

    def __init__(self, reason: str, unknown: "Iterable[str]" = ()) -> None:
        super().__init__(reason)
        self.reason = reason
        self.unknown: "tuple[str, ...]" = tuple(sorted(set(unknown)))[:_MAX_UNKNOWN]


class NotALabelProduct(ValueError):
    """Labels that are not the same profiles on every persona (:func:`split_labels`)."""


# ── the keys ─────────────────────────────────────────────────────────────────────────────────────

def _segment(value: Any, what: str) -> str:
    text = str(value).strip() if value else ""
    if not text:
        raise ValueError(f"a document key needs a {what}")
    if _KEY_SEP in text:
        raise ValueError(f"the {what} of a document key must not contain {_KEY_SEP!r}")
    return text


def company_owner_key(company_id: str) -> str:
    """The owner key of a company's own documents: ``<company>/kb/*``. Blank, or with a ``/`` in it, is a
    ``ValueError``: a document is always somebody's."""
    return _KEY_SEP.join((_segment(company_id, "company"), KB_SEGMENT, COMPANY_SEGMENT))


def owner_key(company_id: str, persona_id: str) -> str:
    """The owner key of one persona's documents: ``<company>/kb/<persona>``. A persona called
    :data:`COMPANY_SEGMENT` is refused: its key would be the company's."""
    persona = _segment(persona_id, "persona")
    if persona == COMPANY_SEGMENT:
        raise ValueError(f"a persona must not be called {COMPANY_SEGMENT!r}")
    return _KEY_SEP.join((_segment(company_id, "company"), KB_SEGMENT, persona))


def split_owner_key(key: Any) -> "Optional[tuple[str, str]]":
    """``(company, persona)`` of an :func:`owner_key`, where the persona is :data:`COMPANY_SEGMENT` for a
    company's key. ``None`` for any other shape."""
    parts = str(key or "").split(_KEY_SEP)
    if len(parts) != 3 or parts[1] != KB_SEGMENT:
        return None
    return parts[0], parts[2]


# ── the seal: what no model may read ─────────────────────────────────────────────────────────────

def sealed(store: Any, seal: "Callable[[Any], Any]") -> Any:
    """``store`` without the documents ``seal`` keeps from every model, whoever is reading. ``None`` when
    there is no store.

    ``seal`` takes a store and returns it with those documents missing from it: not listed, not found by id,
    not searched. Anything that cannot be called is a ``TypeError``, ``None`` first of all: a seal nobody
    passed is not a company with nothing to seal. :func:`model_reads_every_document` says that one."""
    if not callable(seal):
        raise TypeError("seal takes a store; model_reads_every_document says that nothing is sealed")
    return None if store is None else seal(store)


def model_reads_every_document(store: Any) -> Any:
    """The seal that keeps nothing back: ``store`` as it is.

    To be written by name where a seal goes, because of what it opens: every document its reader may read
    reaches the model, one that was only ever meant for people included, such as a contract still being
    written."""
    return store


# ── the labels ───────────────────────────────────────────────────────────────────────────────────

def _label_side(value: Any, what: str) -> str:
    text = str(value or "").strip()
    if not text:
        raise ValueError(f"a reader label needs a {what}")
    if LABEL_SEP in text:
        raise ValueError(f"the {what} of a reader label must not contain {LABEL_SEP!r}")
    return text


def persona_label(profile: str, persona: str) -> str:
    """``PROFILE@PERSONA``. The one place the two sides are joined: it is this string that keeps one
    persona's document out of another persona's turn."""
    return f"{_label_side(profile, 'profile')}{LABEL_SEP}{_label_side(persona, 'persona')}"


def document_labels(profiles: "Iterable[str]", personas: "Iterable[str]") -> "tuple[str, ...]":
    """One label per pair, sorted, each once. No profile or no persona is no label, and a document with no
    label is read by nobody. :data:`ALL_PERSONAS_MARK` is the caller's to add."""
    names = tuple(personas)
    return tuple(sorted({persona_label(p, x) for p in profiles for x in names}))


def split_labels(labels: "Iterable[str]") -> "tuple[tuple[str, ...], tuple[str, ...]]":
    """``(profiles, personas)``, the inverse of :func:`document_labels`, or :class:`NotALabelProduct`.

    A document read by two profiles on one persona and by one of them on another has no single answer to
    «who reads it»; picking one would change who does. :data:`ALL_PERSONAS_MARK` and blanks are left out."""
    pairs: "set[tuple[str, str]]" = set()
    for raw in labels or ():
        label = str(raw or "").strip()
        if not label or label == ALL_PERSONAS_MARK:
            continue
        profile, _, persona = label.partition(LABEL_SEP)
        if not profile or not persona or LABEL_SEP in persona:
            raise NotALabelProduct("not a reader label")
        pairs.add((profile, persona))
    profiles, personas = {p for p, _ in pairs}, {x for _, x in pairs}
    if len(pairs) != len(profiles) * len(personas):
        raise NotALabelProduct("the labels are not the same profiles on every persona")
    return tuple(sorted(profiles)), tuple(sorted(personas))


def personas_in(labels: "Iterable[str]") -> "set[str]":
    """The persona side of every label, without asking whether they are a product."""
    return {label.split(LABEL_SEP, 1)[1] for label in labels or () if LABEL_SEP in label}


def document_personas(registry: "Optional[Mapping[str, Any]]") -> "tuple[str, ...]":
    """The personas a document may be marked for: every id of ``registry`` whose spec does not say
    ``system``. Sorted; no registry is no persona."""
    return tuple(sorted(name for name, spec in (registry or {}).items()
                        if not getattr(spec, "system", False)))


def company_label_plan(key: str, profiles: "Iterable[str]") -> "tuple[str, tuple[str, ...]]":
    """``(company key, labels)`` a document of one persona becomes when it turns into a company document:
    the same readers, on that persona only. ``ValueError`` when ``key`` is not one persona's."""
    parsed = split_owner_key(key)
    if parsed is None or parsed[1] == COMPANY_SEGMENT:
        raise ValueError("not the document key of one persona")
    company, persona = parsed
    return company_owner_key(company), document_labels(profiles, [persona])


# ── the rooms ────────────────────────────────────────────────────────────────────────────────────

def room_key(company_id: str, group_id: str) -> str:
    """The 16 hexadecimal digits that name one group of one company inside a label.

    A digest, because the id of a chat may hold :data:`LABEL_SEP`; over the company too, so the same group
    id in two companies is two keys. Blank on either side is a ``ValueError``: there is no key for «some
    room». It identifies a room as well as the id does, so it goes to no log line and no prompt."""
    company, group = str(company_id or "").strip(), str(group_id or "").strip()
    if not company or not group:
        raise ValueError("a room key needs a company and a group id")
    return hashlib.sha256(f"{company}\x00{group}".encode("utf-8")).hexdigest()[:16]


@dataclass(frozen=True)
class ReaderRules:
    """The host's readers. Every name is the host's and none has a default.

    * ``roles``: every role a person may hold, and so every role a document may be published to.
    * ``least``: the role of a person nobody can place. Absent, blank and unknown all read as this one.
    * ``room``: the profile of a group chat. Not a role: a person who presents it is refused.
    * ``also_reads``: a role that also reads what is published to ONE other, ``{"LEAD": "STAFF"}``. It is
      not followed further, and ``least`` may not be in it.
    * ``keyed_rooms``: may a room present its own key (:meth:`room_profile`)? Only ``True`` says yes, and
      only a host whose store is wrapped in the company view should: the view is what turns one room into
      the two labels it reads.
    * ``fold_unicode_case``: UNSAFE. ``"admın"``, with a dotless i, becomes ``"ADMIN"`` when it is put in
      capitals. By default a role that is not plain ASCII is a role nobody declared; ``True`` accepts it.
    """

    roles: "tuple[str, ...]"
    least: str
    room: str
    also_reads: "Mapping[str, str]" = field(default_factory=dict, hash=False)
    keyed_rooms: bool = False
    fold_unicode_case: bool = False

    def __post_init__(self) -> None:
        if isinstance(self.roles, str):
            raise TypeError("roles is a sequence of names, not one name")
        roles = tuple(self.roles)
        for name in (*roles, self.room):
            if not isinstance(name, str) or _NAME.fullmatch(name) is None or name == ALL_PERSONAS_MARK:
                raise ValueError("a reader name is capitals, digits and underscores, and is not a mark")
        if len(set(roles)) != len(roles) or self.room in roles:
            raise ValueError("every role once, and the room profile is not a role")
        if self.least not in roles:
            raise ValueError("the least privileged role must be one of the roles")
        also = dict(self.also_reads)
        if any(k not in roles or v not in roles or k == v for k, v in also.items()):
            raise ValueError("also_reads goes from one role to another")
        if self.least in also:
            raise ValueError("the least privileged role reads its own documents only")
        object.__setattr__(self, "roles", roles)
        object.__setattr__(self, "also_reads", MappingProxyType(also))

    # ── people ───────────────────────────────────────────────────────────────────────────────────
    @property
    def profiles(self) -> "tuple[str, ...]":
        """Everything a document may be published to: the roles and the room, sorted."""
        return tuple(sorted((*self.roles, self.room)))

    def normalize(self, role: Optional[str]) -> str:
        """``role`` trimmed and in capitals; blank or absent is ``least``. A name nobody declared stays
        itself, to be compared and refused. Text that is not ASCII is ``least`` (``fold_unicode_case``)."""
        if role and not isinstance(role, str):
            raise TypeError("a role is text")
        text = (role or "").strip()
        if not text.isascii() and self.fold_unicode_case is not True:
            return self.least
        return text.upper() or self.least

    def profile_of(self, role: Optional[str]) -> str:
        """The profile a PERSON of ``role`` reads with. A role nobody declared is ``least``, never more."""
        name = self.normalize(role)
        return name if name in self.roles else self.least

    def published_to(self, raw: "Iterable[Any]") -> "tuple[str, ...]":
        """The readers somebody chose, ready to store, or :class:`InvalidProfiles`.

        One name nobody declared refuses the whole set: dropping it in silence would publish the document to
        fewer people than were asked for, and nobody would know. So does an empty set. The room is accepted
        beside the roles; a room's own key is not, because it is :func:`room_key`'s to make."""
        items = [raw] if isinstance(raw, str) else raw
        if not isinstance(items, Iterable):
            raise InvalidProfiles(NO_PROFILE)
        chosen: "set[str]" = set()
        unknown: "set[str]" = set()
        for item in items:
            text = str(item or "").strip()
            if not text:
                continue
            name = text.upper() if text.isascii() or self.fold_unicode_case is True else ""
            if name in self.profiles:
                chosen.add(name)
            elif len(unknown) < _MAX_UNKNOWN:
                unknown.add(text[:_MAX_UNKNOWN_CHARS])
        if unknown:
            raise InvalidProfiles(UNKNOWN_PROFILE, unknown)
        if not chosen:
            raise InvalidProfiles(NO_PROFILE)
        return tuple(sorted(chosen))

    # ── rooms ────────────────────────────────────────────────────────────────────────────────────
    def profile_of_room_key(self, key: Any) -> str:
        """``<ROOM>#G<key>`` for a well-formed :func:`room_key`, else ``ValueError``."""
        if not isinstance(key, str) or _ROOM_KEY.fullmatch(key) is None:
            raise ValueError("not a room key")
        return f"{self.room}{ROOM_KEY_MARK}{key}"

    def room_key_in(self, profile: Any) -> Optional[str]:
        """The key of a well-formed ``<ROOM>#G<key>``. ``None`` for the plain room, a role and anything
        malformed."""
        head = self.room + ROOM_KEY_MARK
        if not isinstance(profile, str) or not profile.startswith(head):
            return None
        key = profile[len(head):]
        return key if _ROOM_KEY.fullmatch(key) else None

    def room_profile(self, company_id: str, group: Any) -> str:
        """The profile one group chat reads with. ``group`` has a ``tenant_id`` and a ``group_id``.

        Its own key when the group is known, belongs to ``company_id`` and ``keyed_rooms`` is on. The plain
        room profile otherwise, which reads what EVERY group reads and never a document kept to some."""
        company = str(company_id or "").strip()
        if self.keyed_rooms is not True or str(getattr(group, "tenant_id", "") or "").strip() != company:
            return self.room
        try:
            return self.profile_of_room_key(room_key(company, getattr(group, "group_id", "")))
        except ValueError:
            return self.room

    def room_profile_of_key(self, key: Any) -> str:
        """:meth:`room_profile` for a caller that kept only the key. It fails the same way."""
        if self.keyed_rooms is not True:
            return self.room
        try:
            return self.profile_of_room_key(key)
        except ValueError:
            return self.room

    def is_room(self, profile: Any) -> bool:
        """Is ``profile`` a room's, plain or with a well-formed key?"""
        return profile == self.room or self.room_key_in(profile) is not None

    def base(self, profile: str) -> str:
        """The profile as a person is shown it: the room's name for every ``<ROOM>#…`` form, a malformed one
        included, so that a rule about rooms sees all of them. Everything else as it is."""
        return self.room if str(profile).startswith(f"{self.room}#") else profile

    def restricted_rooms(self, stored: "Iterable[str]") -> "tuple[str, ...]":
        """The room profiles of a document only SOME rooms read, sorted. Empty when every room reads it, or
        none does. ``stored`` are the profile sides of its labels."""
        sides = {str(p) for p in stored or ()}
        if self.room in sides:
            return ()
        return tuple(sorted(p for p in sides if self.base(p) == self.room))

    def keep_restriction(self, profiles: "Iterable[str]",
                         stored: "Iterable[str]") -> "tuple[str, ...]":
        """``profiles`` as a caller that knows nothing of room keys means them.

        Such a caller was shown the plain room for a restricted document (:meth:`base`) and sends it back.
        Written as it came, it would open the document to every room, so over a restricted document the
        plain room means the same rooms as before."""
        wanted = {str(p) for p in profiles or ()}
        rooms = self.restricted_rooms(stored)
        if rooms and self.room in wanted:
            wanted = (wanted - {self.room}) | set(rooms)
        return tuple(sorted(wanted))

    # ── both ─────────────────────────────────────────────────────────────────────────────────────
    def reader_labels(self, profile: str, persona: str) -> "tuple[str, ...]":
        """The labels ONE reader of ``persona`` may read. The only place a profile becomes more than one.

        One label for a role; two for a role in ``also_reads`` and for a room with a key, what it shares
        first and its own second. A ``#`` form that is not a well-formed room is nobody: no label at all."""
        shared = self.also_reads.get(profile)
        if "#" in str(profile):
            if not self.is_room(profile):
                return ()
            shared = self.room
        own = persona_label(profile, persona)
        return (own,) if shared is None else (persona_label(shared, persona), own)

    def profiles_on(self, labels: "Iterable[str]", persona: str) -> "tuple[str, ...]":
        """The profiles a document's ``labels`` give it on ``persona``, as :meth:`base` shows them. Empty
        when the persona does not use the document."""
        out = set()
        for label in labels or ():
            profile, sep, who = label.partition(LABEL_SEP)
            if sep and who == persona and profile:
                out.add(self.base(profile))
        return tuple(sorted(out))
