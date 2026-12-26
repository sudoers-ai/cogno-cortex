"""Who a person of the team IS in the company's Google account, and what may be written down as that.

Somebody who reads only their own courses is matched with ONE key that an administrator wrote beside their
record, and somebody who reads one calendar with one calendar's id. The key decides whose students and whose
agenda a person sees, so:

* It is never a name the person may change, an address the person typed, or a word of the conversation. The
  host takes it from the field that only its administrator writes.
* The comparison is EXACT (:func:`teacher_matches`). It takes no search by name: a near name is somebody else.

A teacher's key is their full name as Google shows it, or their Classroom user id, or the e-mail addresses of
their Google accounts. A door that stores one checks it with :func:`teacher_key_entries` and
:func:`teacher_key_refusal`, and a calendar's id with :func:`calendar_key_refusal`. The domain of an address
is the door's to compare, against :func:`~cogno_cortex.google.classroom.connected_domain`.

Every refusal is a code, for the host to say in its own words. Nothing here logs.
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections.abc import Callable, Iterable
from typing import Any, Literal, Optional

__all__ = ["KEY_HAS_BLANKS", "KEY_IS_ALIAS", "KEY_NOT_ONE_LINE", "KEY_TOO_LONG", "MAIN_CALENDAR",
           "MIXED_ENTRIES", "TeacherKeyRefused", "address_of_domain", "calendar_key_refusal", "email_domain",
           "how_teacher_matches", "is_email_key", "name_set", "positive", "teacher_key_entries",
           "teacher_key_refusal", "teacher_matches", "whole_name"]

#: Why a key is not stored, a closed set.
MIXED_ENTRIES = "mixed_entries"          # a list of addresses with something else in it
KEY_NOT_ONE_LINE = "key_not_one_line"    # a line break, a tab or another control character
KEY_TOO_LONG = "key_too_long"
KEY_HAS_BLANKS = "key_has_blanks"        # a calendar's id has none
KEY_IS_ALIAS = "key_is_alias"            # MAIN_CALENDAR, which is no calendar's id

#: What Google calls the main calendar of whatever account is connected. As somebody's key it would be another
#: calendar on the day another account is connected, so it is nobody's.
MAIN_CALENDAR = "primary"

_SEPARATORS = re.compile(r"[;,\s]+")
_CONTROLS = frozenset({"Cc", "Zl", "Zp"})

Fold = Callable[[str], str]


def name_set(parameter: str, names: Any) -> "frozenset[str]":
    """The set of names (of roles, of tools) that ``parameter`` was given. One text is no set: it holds each
    of its own letters, and part of a role is not a role."""
    given = tuple(names)
    if isinstance(names, str) or not all(isinstance(name, str) and name.strip() for name in given):
        raise TypeError(f"{parameter} is a set of names")
    return frozenset(given)


def positive(name: str, value: Any, *, whole: bool = True) -> None:
    """``ValueError`` unless ``value`` is a number above zero: a whole one, or any that is finite."""
    kinds: Any = int if whole else (int, float)
    if isinstance(value, bool) or not isinstance(value, kinds) or not 0 < value or (
            isinstance(value, float) and not math.isfinite(value)):
        raise ValueError(f"{name} is a {'whole ' if whole else ''}number above zero")


class TeacherKeyRefused(ValueError):
    """The key cannot be stored. ``reason`` is :data:`MIXED_ENTRIES`; ``entry`` is what is not an address, for
    a panel that shows it to whoever typed it. The message never has it."""

    def __init__(self, reason: str, entry: str = "") -> None:
        super().__init__(reason)
        self.reason = reason
        self.entry = entry


def is_email_key(key: Any) -> bool:
    """Has ``key`` the shape of one e-mail address? A name never has an ``@``."""
    text = str(key or "").strip()
    local, _, domain = text.partition("@")
    return bool(local) and "." in domain and " " not in text and text.count("@") == 1


def email_domain(address: Any) -> str:
    """The domain of an address, in lower case. ``""`` when it is not one."""
    text = str(address or "").strip().lower()
    return text.rpartition("@")[2] if is_email_key(text) else ""


def teacher_key_entries(raw: Any) -> "tuple[str, ...]":
    """The entries of a teacher's key: a list of addresses, or the one name or user id that it is.

    A key with an ``@`` is a LIST, separated by ``;``, ``,`` or blanks: in lower case, each address once, in
    their order. One entry that is no address refuses the whole (:class:`TeacherKeyRefused`). Nothing, or
    separators alone, is no entry at all."""
    text = str(raw or "").strip()
    if not _SEPARATORS.sub("", text):
        return ()
    if "@" not in text:
        return (text,)
    tokens = [token for token in _SEPARATORS.split(text) if token]
    for token in tokens:
        if not is_email_key(token):
            raise TeacherKeyRefused(MIXED_ENTRIES, token)
    return tuple(dict.fromkeys(token.lower() for token in tokens))


def _one_line(value: str) -> bool:
    return not any(unicodedata.category(ch) in _CONTROLS for ch in value)


def teacher_key_refusal(value: str, *, max_chars: int) -> Optional[str]:
    """Why ``value``, already trimmed, is not stored as a teacher's key. ``None`` when it may be."""
    if not _one_line(value):
        return KEY_NOT_ONE_LINE
    return KEY_TOO_LONG if len(value) > max_chars else None


def calendar_key_refusal(value: str, *, max_chars: int) -> Optional[str]:
    """Why ``value``, already trimmed, is not stored as a calendar's id. ``None`` when it may be."""
    if not _one_line(value):
        return KEY_NOT_ONE_LINE
    if " " in value:
        return KEY_HAS_BLANKS
    if value.lower() == MAIN_CALENDAR:
        return KEY_IS_ALIAS
    return KEY_TOO_LONG if len(value) > max_chars else None


def address_of_domain(addresses: "Iterable[str]", domain: Any) -> str:
    """The first of a person's own ``addresses`` in ``domain``, to suggest as their key. ``""`` when there is
    none, or no domain. A suggestion: an administrator still writes the key."""
    wanted = str(domain or "").strip().lower()
    if not wanted:
        return ""
    return next((address for address in addresses if email_domain(address) == wanted), "")


def whole_name(text: Any, fold: Optional[Fold]) -> str:
    """A name as it is compared: ``fold``, and each run of blanks as one space. Without ``fold`` its letters
    are compared as they are written."""
    name = str(text or "")
    return " ".join((fold(name) if fold is not None else name).split())


def how_teacher_matches(key: Any, user_id: Any, full_name: Any, email: Any = "", *,
                        fold: Optional[Fold] = None) -> 'Literal["", "email", "id", "name"]':
    """By what one course's teacher is the one ``key`` names, or ``""``.

    An address matches the same address and never a name. Anything else matches the user id, or the WHOLE full
    name: «Oda Brix» is not «Oda Brix Mell». A key that folds to nothing matches nobody."""
    wanted = str(key or "").strip()
    if not wanted:
        return ""
    if is_email_key(wanted):
        return "email" if wanted.lower() == str(email or "").strip().lower() else ""
    if wanted == str(user_id or "").strip():
        return "id"
    name = whole_name(wanted, fold)
    return "name" if name and name == whole_name(full_name, fold) else ""


def teacher_matches(key: Any, user_id: Any, full_name: Any, email: Any = "", *,
                    fold: Optional[Fold] = None) -> bool:
    """Is this course's teacher the one ``key`` names (:func:`how_teacher_matches`)?"""
    return bool(how_teacher_matches(key, user_id, full_name, email, fold=fold))
