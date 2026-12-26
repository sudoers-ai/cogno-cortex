"""A file of the company's Google Drive as the source of a document. READ-ONLY.

An administrator picks a file in a panel, :class:`GoogleDrive` reads it, and the host hands the bytes to the
same door an upload goes through. A model never lists the Drive and never reads from it: what it reads later
is the document, by the document's own readers.

* **Who.** Every call says the ``role`` of whoever asks, and one that is not in ``importers`` is refused
  before anything else. The panel's own guard stays where it is: this one is for the caller that forgot it.
* **Whose.** The company is an argument of every call. The grant and the token are asked with it, and nothing
  of one call is kept for the next.
* **What.** A Google document (as Markdown, or as plain text when Google does not offer Markdown for it), a
  PDF or a Markdown file. The title of the document is the administrator's to write: a file's name is the text
  of whoever shared it.
* **How much.** ``max_bytes``, first against the size Google declares and then against the bytes as they come.
  A file is whole or it is an error.

The name of a file, its id and its content are in no log line, no exception and no ``repr``.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, Mapping, Optional

from cogno_cortex.google.access import company_token
from cogno_cortex.google.api import (DRIVE_API, GOOGLE_FORBIDDEN, GOOGLE_NOT_CONNECTED, GOOGLE_UNAVAILABLE,
                                     NEEDS_RECONSENT, NOT_ALLOWED, GoogleClient, GoogleError, GoogleUsage,
                                     HttpFactory, ScopeRules, error_code, positive)
from cogno_cortex.google.people import name_set

log = logging.getLogger(__name__)

__all__ = ["DRIVE", "DRIVE_FILE_NOT_FOUND", "EMPTY_FILE", "GOOGLE_DOC", "IMPORTABLE", "INVALID_FILE_ID",
           "OPERATIONS", "REFUSALS", "TOO_LARGE", "UNSUPPORTED_TYPE", "DriveContent", "DriveFile",
           "DrivePage", "GoogleDrive", "nothing_is_metered", "valid_file_id"]

#: The feature, as ``ScopeRules.needs`` names it.
DRIVE = "drive"

#: The two operations: a closed set, for the log and for whoever counts the use.
LIST = "drive_files"
IMPORT = "drive_import"
OPERATIONS: "tuple[str, ...]" = (LIST, IMPORT)

GOOGLE_DOC = "application/vnd.google-apps.document"
#: What can be imported, by Google's type, and the media type of the document it becomes.
IMPORTABLE: "Mapping[str, str]" = MappingProxyType({
    GOOGLE_DOC: "text/markdown",
    "application/pdf": "application/pdf",
    "text/markdown": "text/markdown",
    "text/x-markdown": "text/markdown",
})

DRIVE_FILE_NOT_FOUND = "drive_file_not_found"
INVALID_FILE_ID = "invalid_file_id"
UNSUPPORTED_TYPE = "unsupported_type"
TOO_LARGE = "too_large"
EMPTY_FILE = "empty_file"
REFUSALS: "frozenset[str]" = frozenset({
    NOT_ALLOWED, GOOGLE_NOT_CONNECTED, NEEDS_RECONSENT, GOOGLE_UNAVAILABLE, GOOGLE_FORBIDDEN,
    DRIVE_FILE_NOT_FOUND, INVALID_FILE_ID, UNSUPPORTED_TYPE, TOO_LARGE, EMPTY_FILE})

_NO_CONVERSION = "no_conversion"        # Google does not offer that export: tried once more as plain text

#: An id is written into the path of a request, so nothing else may be in it.
_FILE_ID = re.compile(r"[A-Za-z0-9_-]{10,200}")
_DIGITS = re.compile(r"[0-9]{1,18}")


@dataclass(frozen=True)
class DriveFile:
    """One file that can be imported, for the panel that shows it. ``size`` is ``None`` when Google gives
    none, as for its own documents."""

    id: str = field(repr=False)
    name: str = field(repr=False)
    mime_type: str
    media_type: str
    size: Optional[int]
    modified_time: str


@dataclass(frozen=True)
class DrivePage:
    """One page of the files. ``complete`` is ``False`` while there is another to ask for."""

    files: "tuple[DriveFile, ...]"
    next_page_token: str = field(default="", repr=False)

    @property
    def complete(self) -> bool:
        return not self.next_page_token


@dataclass(frozen=True)
class DriveContent:
    """A file, whole."""

    data: bytes = field(repr=False)
    media_type: str


def valid_file_id(file_id: Any) -> bool:
    return isinstance(file_id, str) and _FILE_ID.fullmatch(file_id) is not None


async def nothing_is_metered(company_id: str, usage: GoogleUsage) -> None:
    """The ``on_usage`` of a host that counts nothing, to be written by its name."""


def _explain(status: int, body: str) -> str:
    if status == 403 and "exportsizelimitexceeded" in body.lower():
        return TOO_LARGE
    return error_code(status, body, DRIVE_FILE_NOT_FOUND)


def _size(value: Any) -> Optional[int]:
    text = str(value)
    return int(text) if _DIGITS.fullmatch(text) else None


def _named(text: str) -> str:
    """The clause that keeps the files whose name holds ``text``, with the two characters that would end it
    escaped."""
    escaped = text.replace("\\", "\\\\").replace("'", "\\'")
    return f" and name contains '{escaped}'"


@dataclass(frozen=True, kw_only=True)
class GoogleDrive:
    """The Drive of each company, for a panel.

    * ``granted(company_id)``: the set of scopes of the company's grant, or ``None``. What it raises is «not
      connected». ``token(company_id)``: a valid access token. ``scopes`` says what the feature
      :data:`DRIVE` needs.
    * ``importers``: the roles that may list and import, compared as they are written.
    * ``on_usage(company_id, usage)`` is told of each operation that Google received, whatever it ended in. It
      is required; :func:`nothing_is_metered` says that nobody counts. What it raises does not undo an import.
    * ``timeout_s`` bounds a request and ``download_timeout_s`` a download, whole.
    * ``page_size`` files a page, ``max_query_chars`` of a name to look for."""

    granted: "Callable[[str], Awaitable[Optional[frozenset[str]]]]" = field(repr=False)
    token: "Callable[[str], Awaitable[str]]" = field(repr=False)
    scopes: ScopeRules
    http: HttpFactory = field(repr=False)
    importers: "frozenset[str]"
    on_usage: "Callable[[str, GoogleUsage], Awaitable[Any]]" = field(repr=False)
    max_bytes: int
    timeout_s: float
    download_timeout_s: float
    page_size: int
    max_query_chars: int

    def __post_init__(self) -> None:
        object.__setattr__(self, "importers", name_set("importers", self.importers))
        if not callable(self.on_usage):
            raise TypeError("on_usage is a callable; nothing_is_metered says that nobody counts")
        for name in ("max_bytes", "page_size", "max_query_chars"):
            positive(name, getattr(self, name))
        for name in ("timeout_s", "download_timeout_s"):
            positive(name, getattr(self, name), whole=False)

    async def list_files(self, company_id: str, *, role: Optional[str], query: str = "",
                         page_token: str = "") -> DrivePage:
        """One page of the files that can be imported, the last changed first. ``query`` keeps the ones whose
        name holds it. :class:`~cogno_cortex.google.api.GoogleError` when it is refused."""
        async def read(sent: "list[GoogleClient]") -> DrivePage:
            self._admit(role)
            token = await self._token(company_id)
            kinds = " or ".join(f"mimeType = '{kind}'" for kind in IMPORTABLE)
            named = " ".join(str(query or "").split())[:self.max_query_chars]
            asked: "dict[str, Any]" = {
                "q": f"trashed = false and ({kinds}){_named(named) if named else ''}",
                "pageSize": self.page_size, "orderBy": "modifiedTime desc",
                "fields": "nextPageToken, files(id, name, mimeType, size, modifiedTime)",
                "supportsAllDrives": "true", "includeItemsFromAllDrives": "true"}
            if str(page_token or "").strip():
                asked["pageToken"] = str(page_token).strip()
            async with self._client(token, self.timeout_s, sent) as google:
                data = await google.read_one("files", asked)
            rows = data.get("files") or []
            if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
                raise GoogleError(GOOGLE_UNAVAILABLE)
            files = tuple(DriveFile(id=str(row.get("id") or ""), name=str(row.get("name") or ""),
                                    mime_type=kind, media_type=IMPORTABLE[kind], size=_size(row.get("size")),
                                    modified_time=str(row.get("modifiedTime") or ""))
                          for row in rows if (kind := str(row.get("mimeType") or "")) in IMPORTABLE)
            return DrivePage(files, str(data.get("nextPageToken") or ""))
        return await self._run(company_id, LIST, read)

    async def fetch(self, company_id: str, file_id: str, *, role: Optional[str]) -> DriveContent:
        """One file, whole, or :class:`~cogno_cortex.google.api.GoogleError`."""
        async def read(sent: "list[GoogleClient]") -> DriveContent:
            self._admit(role)
            if not valid_file_id(file_id):
                raise GoogleError(INVALID_FILE_ID)
            token = await self._token(company_id)
            path = f"files/{file_id}"
            async with self._client(token, self.timeout_s, sent) as google:
                about = await google.read_one(path, {"fields": "id, mimeType, size, trashed",
                                                     "supportsAllDrives": "true"})
            kind, size = str(about.get("mimeType") or ""), _size(about.get("size"))
            if kind not in IMPORTABLE:
                raise GoogleError(UNSUPPORTED_TYPE)
            if about.get("trashed"):
                raise GoogleError(DRIVE_FILE_NOT_FOUND)
            if size is not None and size > self.max_bytes:
                raise GoogleError(TOO_LARGE)
            async with self._client(token, self.download_timeout_s, sent) as google:
                data = (await self._export(google, path) if kind == GOOGLE_DOC else await google.download(
                    path, {"alt": "media", "supportsAllDrives": "true"}, max_bytes=self.max_bytes,
                    too_large=TOO_LARGE))
            if not data:
                raise GoogleError(EMPTY_FILE)
            return DriveContent(data, IMPORTABLE[kind])
        return await self._run(company_id, IMPORT, read)

    # ── what the two share ───────────────────────────────────────────────────────────────────────
    async def _export(self, google: GoogleClient, path: str) -> bytes:
        async def as_(kind: str, refused: str) -> bytes:
            return await google.download(f"{path}/export", {"mimeType": kind}, max_bytes=self.max_bytes,
                                         too_large=TOO_LARGE, refused_conversion=refused)
        offered, data = True, b""
        try:
            data = await as_("text/markdown", _NO_CONVERSION)
        except GoogleError as refused:
            if refused.code != _NO_CONVERSION:
                raise
            offered = False
        return data if offered else await as_("text/plain", "")

    def _admit(self, role: Any) -> None:
        if not isinstance(role, str) or role not in self.importers:
            raise GoogleError(NOT_ALLOWED)

    async def _token(self, company_id: str) -> str:
        """The company's token, once its grant and the scopes in it were looked at. Nothing is sent before."""
        granted: Any = None
        if isinstance(company_id, str) and company_id.strip():
            try:
                granted = await self.granted(company_id)
            except Exception as exc:  # noqa: BLE001 (a grant nobody can read is no grant)
                log.warning("event=google_drive_vault_unreadable error=%s", type(exc).__name__)
        if granted is None:
            raise GoogleError(GOOGLE_NOT_CONNECTED)
        if not self.scopes.allow(DRIVE, granted):
            raise GoogleError(NEEDS_RECONSENT)
        return await company_token(self.token, company_id)

    def _client(self, token: str, timeout_s: float, sent: "list[GoogleClient]") -> GoogleClient:
        client = GoogleClient(token, base=DRIVE_API, http=self.http, timeout_s=timeout_s, explain=_explain)
        sent.append(client)
        return client

    async def _run(self, company_id: str, operation: str,
                   read: "Callable[[list[GoogleClient]], Awaitable[Any]]") -> Any:
        """``read``, and then one log line and, when Google received something, one ``on_usage``."""
        sent: "list[GoogleClient]" = []
        outcome = GOOGLE_UNAVAILABLE
        try:
            got = await read(sent)
            outcome = "ok" if not isinstance(got, DrivePage) or got.complete else "partial"
            return got
        except GoogleError as refused:
            outcome = refused.code
            raise
        finally:
            requests = sum(client.requests for client in sent)
            log.info("event=google_drive_call op=%s outcome=%s count=%d", operation, outcome, requests)
            if requests:
                await self._meter(company_id, GoogleUsage(operation, requests))

    async def _meter(self, company_id: str, usage: GoogleUsage) -> None:
        try:
            await self.on_usage(company_id, usage)
        except Exception as exc:  # noqa: BLE001 (what was read was read)
            log.warning("event=google_drive_ledger_failed op=%s error=%s", usage.operation,
                        type(exc).__name__)
