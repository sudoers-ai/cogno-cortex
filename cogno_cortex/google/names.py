"""Finding a course, an assignment, a student or a calendar BY NAME: the caller's rule, or an equal name.

How near two names have to be is a policy of the application, and one it should have once. So nothing in
this package carries a rule of its own:

* With ``search_name=None`` only an exactly equal name counts, and nothing is suggested.
* A caller passes its rule, called as ``search_name(query, [(id, label), …], said="")``. A thing with two
  names is listed once under each, the one it is shown by first. ``query`` is the name looked for and
  ``said`` what the person wrote. The answer is read by attribute: ``.outcome``, ``.chosen`` (one entry, when
  the outcome is ``"sure"``) and ``.options`` (what it would ask about). Each has ``.id`` and a ``.score``.

Several options fit alike when the outcome is ``"ask"`` and each has a score of 1, which says that every word
looked for is in its name. Any other option only looks like it, and nobody here acts on one: it is a name to
ask about. An id that was not listed is no answer. A rule that raises is no rule: the equal name decides.

This is never how the package finds out WHO is asking. That comparison is in
:mod:`~cogno_cortex.google.people`, it is exact, and it takes no rule.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from typing import Any, Optional

log = logging.getLogger(__name__)

__all__ = ["Found", "NameSearches", "SearchName", "find_name"]

SearchName = Callable[..., Any]


@dataclass(frozen=True)
class NameSearches:
    """One ``search_name`` for each kind of thing, for a caller whose rule is not the same for all."""

    course: Optional[SearchName] = None
    assignment: Optional[SearchName] = None
    student: Optional[SearchName] = None
    calendar: Optional[SearchName] = None

    @classmethod
    def of(cls, search_name: Any) -> "NameSearches":
        """What a ``search_name`` parameter was given: one rule for all, one for each, or none."""
        if isinstance(search_name, cls):
            return search_name
        if search_name is not None and not callable(search_name):
            raise TypeError("search_name is a callable, a NameSearches or None")
        return cls(search_name, search_name, search_name, search_name)


@dataclass(frozen=True)
class Found:
    """What a search gave, as ids: the ``one`` that was named, or ``several`` that fit alike, or those that
    are only ``near``. At most one of the three holds something."""

    one: str = ""
    several: "tuple[str, ...]" = ()
    near: "tuple[str, ...]" = ()


def _of(ids: "Iterable[str]") -> Found:
    each = tuple(dict.fromkeys(ids))
    return Found(one=each[0]) if len(each) == 1 else Found(several=each)


def _fits_whole(option: Any) -> bool:
    score = getattr(option, "score", None)
    return isinstance(score, (int, float)) and not isinstance(score, bool) and score >= 1


def find_name(query: str, entries: "Sequence[tuple[str, str]]", search_name: Optional[SearchName], *,
              said: str = "") -> Found:
    """Which of ``entries`` (``(id, label)`` pairs) ``query`` is. A blank ``query`` is none of them."""
    wanted = query.strip()
    if not wanted:
        return Found()
    if search_name is not None:
        try:
            answer = search_name(wanted, list(entries), said=said)
            return _read(answer, {id_ for id_, _ in entries})
        except Exception as exc:  # noqa: BLE001 (the rule is the host's: a broken one finds nothing)
            log.warning("event=google_name_search_failed error=%s", type(exc).__name__)
    return _of(id_ for id_, label in entries if label == wanted)


def _read(answer: Any, listed: "set[str]") -> Found:
    outcome = getattr(answer, "outcome", None)
    if outcome == "sure":
        chosen = getattr(getattr(answer, "chosen", None), "id", None)
        return Found(one=chosen) if isinstance(chosen, str) and chosen in listed else Found()
    options = [o for o in getattr(answer, "options", None) or ()
               if isinstance(getattr(o, "id", None), str) and o.id in listed]
    whole = tuple(dict.fromkeys(o.id for o in options if _fits_whole(o)))
    if outcome == "ask" and len(whole) > 1:
        return Found(several=whole)
    return Found(near=tuple(dict.fromkeys(o.id for o in options)))
