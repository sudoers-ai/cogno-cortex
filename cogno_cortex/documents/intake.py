"""What a file goes through before it is a document: its type, its title, the reader of PDFs, its pace.

Pure rules for the door a host opens. None of them stores anything, and none writes a sentence for a person:
a refusal is a label, and the words are the host's.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Optional
from urllib.parse import unquote

from cogno_anima.security.detector import PiiDetector, default_detector
from cogno_engram.documents import MEDIA_MARKDOWN, MEDIA_PDF

__all__ = ["EXTRACTOR_ABSENT", "EXTRACTOR_OK", "EXTRACTOR_UNSAFE", "EXTRACTOR_UNVERIFIED",
           "TITLE_HAS_PERSONAL_DATA", "TITLE_INVALID", "TitleRefusal", "bounded_rate", "checked_extractor",
           "job_timeout_s", "media_type_of", "open_doors", "title_from_header", "title_refusal"]

log = logging.getLogger(__name__)

# ── the declared type ────────────────────────────────────────────────────────────────────────────

_MEDIA_TYPES = {"text/markdown": MEDIA_MARKDOWN, "text/x-markdown": MEDIA_MARKDOWN,
                "application/pdf": MEDIA_PDF}


def media_type_of(content_type: Optional[str]) -> Optional[str]:
    """The store's media type for a ``Content-Type`` header, its parameters aside. ``None`` for anything
    else: a file is never guessed into a type nobody declared."""
    return _MEDIA_TYPES.get(str(content_type or "").split(";", 1)[0].strip().lower())


# ── the title ────────────────────────────────────────────────────────────────────────────────────

TITLE_INVALID = "invalid_title"                          # blank, too long, or with a control character
TITLE_HAS_PERSONAL_DATA = "title_has_personal_data"


@dataclass(frozen=True)
class TitleRefusal:
    """Why a title is not stored. ``data_type`` is the KIND of personal data found (``"EMAIL"``), for the
    host to name it; the value that was found is nowhere."""

    reason: str
    data_type: str = ""


def title_from_header(raw: Optional[str]) -> Optional[str]:
    """A title sent percent-encoded in a request header. ``None`` when it is absent or is not UTF-8.

    A header and not the query string, because the address of a request is written in access logs before any
    rule here runs, and the title may be the one that is about to be refused."""
    if raw is None:
        return None
    try:
        return unquote(raw, encoding="utf-8", errors="strict")
    except UnicodeDecodeError:
        return None


def title_refusal(raw: Any, *, max_chars: int,
                  detector: Optional[PiiDetector] = None) -> Optional[TitleRefusal]:
    """``None`` when ``raw`` may be a document's title.

    A title goes into prompts and is read by everybody the document is open to, so it is refused and never
    cleaned: blank, longer than ``max_chars``, with a control character, or with personal data that
    ``detector`` finds (the ecosystem's own by default). If the detector raises, so does this."""
    text = raw.strip() if isinstance(raw, str) else ""
    if not text or len(text) > max_chars or any(ord(ch) < 32 or ord(ch) == 127 for ch in text):
        return TitleRefusal(TITLE_INVALID)
    found = (detector or default_detector()).detect(text)
    return TitleRefusal(TITLE_HAS_PERSONAL_DATA, str(found[0])) if found else None


# ── the reader of PDFs, and the proof that it is shut in ─────────────────────────────────────────

EXTRACTOR_OK = "ok"                  # built, and measured shut
EXTRACTOR_ABSENT = "absent"          # its package is not installed
EXTRACTOR_UNSAFE = "unsafe"          # a door measured open
EXTRACTOR_UNVERIFIED = "unverified"  # the measurement itself failed

#: What a parser of hostile files must not reach, as its own report names them.
_DOORS = ("socket", "raw_socket", "open", "memory")


def open_doors(report: Any) -> "tuple[str, ...]":
    """The doors a self-check says are open; empty when all are shut.

    A report nobody can read, and a door it does not mention, count as OPEN. ``inherited`` is the list of
    descriptors the worker was born with, and has to be an empty list."""
    if not isinstance(report, dict):
        return (*_DOORS, "inherited")
    doors = [door for door in _DOORS if str(report.get(door, "allowed")) == "allowed"]
    if report.get("inherited") != []:
        doors.append("inherited")
    return tuple(doors)


async def checked_extractor(make: "Callable[[], Any]", *,
                            timeout_s: float) -> "tuple[Optional[Any], str]":
    """``(extractor, EXTRACTOR_OK)``, or ``(None, why)``.

    ``make`` builds an extractor that has ``await selfcheck(timeout_s=…)``, and raises ``ImportError`` when
    its package is missing. The file it will read is hostile, so what keeps it in is MEASURED from the
    inside: a door found open, or a check that did not finish, leaves the host without a PDF reader. Each
    upload then says so, instead of a parser running with a door open and nobody knowing. Both are an ERROR
    in the log, because the package is there and does not do its work; a missing package is a WARNING."""
    try:
        extractor = make()
    except ImportError:
        log.warning("event=documents_extractor_absent")
        return None, EXTRACTOR_ABSENT
    try:
        report = await extractor.selfcheck(timeout_s=timeout_s)
    except Exception as exc:  # noqa: BLE001 — a check that failed proves no door shut
        log.error("event=documents_extractor_unverified error=%s", type(exc).__name__)
        return None, EXTRACTOR_UNVERIFIED
    doors = open_doors(report)
    if doors:
        log.error("event=documents_extractor_unsafe doors=%s", ",".join(doors))
        return None, EXTRACTOR_UNSAFE
    return extractor, EXTRACTOR_OK


# ── the pace of the indexing ─────────────────────────────────────────────────────────────────────

#: A configured rate is read up to this many characters. Past it nobody typed it on purpose.
_MAX_RATE_CHARS = 18


def bounded_rate(raw: Any, *, default: int, minimum: int = 1) -> int:
    """A configured rate that protects somebody else's traffic, for example tokens per minute.

    Blank, not a number, zero, negative or absurdly long is ``default``: never «no ceiling». Below
    ``minimum``, a rate at which the work could not end in time, it is raised to it, and a line says so."""
    text = str(raw if raw is not None else "").strip()
    try:
        value = int(text) if text.isascii() and len(text) <= _MAX_RATE_CHARS else 0
    except ValueError:
        value = 0
    if value <= 0:
        value = default
    if value < minimum:
        log.warning("event=documents_rate_raised configured=%d minimum=%d", value, minimum)
        return minimum
    return value


def job_timeout_s(estimated_tokens: int, tokens_per_minute: int, *, slack: float, extra_s: float) -> float:
    """How long ONE indexing job may take: what its estimate takes at the pace, times ``slack``, plus
    ``extra_s`` to put the new version in place. A host keeps it, for its largest document at its slowest
    pace, under the age at which it calls a job dead. ``ValueError`` when the numbers give no deadline."""
    if not all(isinstance(n, (int, float)) and math.isfinite(n)
               for n in (estimated_tokens, tokens_per_minute, slack, extra_s)):
        raise ValueError("a deadline needs four finite numbers")
    seconds = slack * (max(0, int(estimated_tokens)) / max(1, int(tokens_per_minute))) * 60.0 + extra_s
    if not 0 < seconds < math.inf:
        raise ValueError("a deadline is more than zero seconds")
    return seconds
