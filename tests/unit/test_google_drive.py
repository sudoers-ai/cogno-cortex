"""The Drive of a company: who may list and import, whose files, and how much of one."""

from __future__ import annotations

import logging

import pytest

from cogno_cortex.google.api import DRIVE_API, GoogleError, GoogleUsage
from cogno_cortex.google.drive import (GOOGLE_DOC, IMPORTABLE, OPERATIONS, REFUSALS, DriveContent, DriveFile, DrivePage,
                                       GoogleDrive, nothing_is_metered, valid_file_id)
from tests.unit.google_support import GRANTED, POTTERY, RIVAL, SCOPES, TOKENS, Answer, FakeGoogle, never

FILE = "file_0123-abc"
PDF = "application/pdf"


def drive(google, **changed) -> GoogleDrive:
    async def granted(company_id):
        return GRANTED

    async def token(company_id):
        return TOKENS[company_id]

    async def on_usage(company_id, usage):
        google.used.append((company_id, usage))
    google.used = []
    return GoogleDrive(**{"granted": granted, "token": token, "scopes": SCOPES, "http": google, "importers": {"CHIEF"},
                          "on_usage": on_usage, "max_bytes": 12, "timeout_s": 3.0, "download_timeout_s": 60.0, "page_size": 25,
                          "max_query_chars": 10, **changed})


def shelf(kind: str = PDF, content: bytes = b"%PDF", **about) -> FakeGoogle:
    """One file of a kind, and what its download gives."""
    google = FakeGoogle()

    def file(params):
        return Answer(content=content) if params.get("alt") == "media" else {"id": FILE, "mimeType": kind, "size": "4", **about}
    google.answers = {f"files/{FILE}": file, "files": {"files": [
        {"id": "a" * 12, "name": "Glazes", "mimeType": GOOGLE_DOC, "modifiedTime": "2031-01-01T00:00:00Z"},
        {"id": "b" * 12, "name": "Kiln.pdf", "mimeType": PDF, "size": "40"}, {"id": "c" * 12, "mimeType": "image/png"}]}}
    return google


async def refusal(asked) -> str:
    with pytest.raises(GoogleError) as refused:
        await asked
    assert refused.value.code in REFUSALS and refused.value.args == (refused.value.code,)
    assert refused.value.__cause__ is None and refused.value.__context__ is None
    return refused.value.code


# ── who, and whose ───────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("role", ["COACH", "GUEST", "", None, "chief", "CHIEF ", 7, ("CHIEF",), ["CHIEF"]], ids=repr)
async def test_a_role_that_may_not_import_is_refused_before_anything(role):
    google = shelf()
    source = drive(google, granted=never, token=never)
    assert await refusal(source.list_files(POTTERY, role=role)) == "not_allowed"
    assert await refusal(source.fetch(POTTERY, "../x", role=role)) == "not_allowed"
    assert google.asked == [] and google.used == []


async def test_each_company_has_its_own_grant_token_and_bill():
    google, asked = shelf(), []

    async def granted(company_id):
        asked.append(company_id)
        return GRANTED if company_id == POTTERY else None
    source = drive(google, granted=granted)
    await source.fetch(POTTERY, FILE, role="CHIEF")
    assert await refusal(source.fetch(RIVAL, FILE, role="CHIEF")) == "google_not_connected"
    assert await refusal(source.list_files(RIVAL, role="CHIEF")) == "google_not_connected"
    assert asked == [POTTERY, RIVAL, RIVAL]
    assert {sent.headers["Authorization"] for sent in google.asked} == {"Bearer tok-pottery"}
    assert google.used == [(POTTERY, GoogleUsage("drive_import", 2))]
    await drive(google).list_files(RIVAL, role="CHIEF")
    assert google.asked[-1].headers == {"Authorization": "Bearer tok-rival"}


@pytest.mark.parametrize("company", ["", " ", None], ids=repr)
async def test_a_company_nobody_named_is_not_connected(company):
    google = shelf()
    assert await refusal(drive(google, granted=never, token=never).fetch(company, FILE, role="CHIEF")) == "google_not_connected"


@pytest.mark.parametrize("granted, code", [(None, "google_not_connected"), (frozenset(), "needs_reconsent"), ({"read.agenda"}, "needs_reconsent"),
                                           ("read.files", "needs_reconsent"), ("raise", "google_not_connected")],
                         ids=["none", "empty", "another", "text", "unreadable"])
async def test_a_grant_that_does_not_cover_the_drive(granted, code, caplog):
    async def held(company_id):
        if granted == "raise":
            raise RuntimeError("tok-pottery")
        return granted
    google = shelf()
    assert await refusal(drive(google, granted=held).list_files(POTTERY, role="CHIEF")) == code
    assert google.asked == [] and google.used == []
    said = [r.getMessage() for r in caplog.records if r.levelname == "WARNING"]
    assert said == (["event=google_drive_vault_unreadable error=RuntimeError"] if granted == "raise" else [])


# ── the list ─────────────────────────────────────────────────────────────────────────────────────

async def test_the_files_that_can_be_imported():
    google = shelf()
    page = await drive(google).list_files(POTTERY, role="CHIEF")
    assert page == DrivePage((
        DriveFile("a" * 12, "Glazes", GOOGLE_DOC, "text/markdown", None, "2031-01-01T00:00:00Z"),
        DriveFile("b" * 12, "Kiln.pdf", PDF, PDF, 40, "")))
    assert page.complete
    kinds = " or ".join(f"mimeType = '{kind}'" for kind in IMPORTABLE)
    [sent] = google.asked
    assert (sent.api, sent.path, sent.params) == (DRIVE_API, "files", {
        "q": f"trashed = false and ({kinds})", "pageSize": 25, "orderBy": "modifiedTime desc",
        "fields": "nextPageToken, files(id, name, mimeType, size, modifiedTime)", "supportsAllDrives": "true",
        "includeItemsFromAllDrives": "true"})
    assert google.used == [(POTTERY, GoogleUsage("drive_files", 1))] and google.timeouts == [3.0]


@pytest.mark.parametrize("query, clause", [
    ("kiln", " and name contains 'kiln'"), ("  a \n b ", " and name contains 'a b'"), (" ", ""), (None, ""),
    ("' or '1'", r" and name contains '\' or \'1\''"), ("\\' or x", r" and name contains '\\\' or x'"),
    ("x" * 40, " and name contains '" + "x" * 10 + "'")], ids=repr)
async def test_a_name_to_look_for_stays_inside_its_quotes(query, clause):
    google = shelf()
    await drive(google).list_files(POTTERY, role="CHIEF", query=query)
    assert google.asked[0].params["q"].partition(")")[2] == clause


async def test_a_page_with_another_behind_it_is_not_complete(caplog):
    google = shelf()
    google.answers["files"]["nextPageToken"] = "p2"
    with caplog.at_level(logging.INFO):
        page = await drive(google).list_files(POTTERY, role="CHIEF", page_token=" p1 ")
        google.answers["files"].pop("nextPageToken")
        last = await drive(google).list_files(POTTERY, role="CHIEF", page_token=None)
    assert (page.next_page_token, page.complete, google.asked[0].params["pageToken"]) == ("p2", False, "p1")
    assert last.complete and "pageToken" not in google.asked[1].params and "p2" not in repr(page)
    assert caplog.messages == [f"event=google_drive_call op=drive_files outcome={end} count=1" for end in ("partial", "ok")]


@pytest.mark.parametrize("answer, code", [({"files": "x"}, "google_unavailable"), ({"files": [{"id": "1"}, "x"]}, "google_unavailable"),
                                          ({"files": 7}, "google_unavailable"),
                                          (Answer(text="<html>"), "google_unavailable"), (Answer(404), "drive_file_not_found"),
                                          (Answer(401), "needs_reconsent"), (Answer(403), "google_forbidden"),
                                          (OSError("x"), "google_unavailable")],
                         ids=["text", "row", "number", "html", "404", "401", "403", "down"])
async def test_a_list_that_cannot_be_read_is_refused_and_counted(answer, code):
    google = shelf()
    google.answers["files"] = answer
    assert await refusal(drive(google).list_files(POTTERY, role="CHIEF")) == code
    assert google.used == [(POTTERY, GoogleUsage("drive_files", 1))]


async def test_an_empty_drive():
    google = shelf()
    google.answers["files"] = {}
    assert await drive(google).list_files(POTTERY, role="CHIEF") == DrivePage(())


@pytest.mark.parametrize("size, read", [("40", 40), (40, 40), (0, 0), (None, None), ("", None), ("x", None), (True, None), ("-4", None),
                                        ("4.5", None), ("٤", None), ("9" * 19, None), (" 4", None)], ids=repr)
async def test_the_size_google_declares(size, read):
    google = shelf()
    google.answers["files"] = {"files": [{"mimeType": PDF, "size": size}]}
    [file] = (await drive(google).list_files(POTTERY, role="CHIEF")).files
    assert file == DriveFile("", "", PDF, PDF, read, "")


# ── one file ─────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("file_id, valid", [(FILE, True), ("a" * 10, True), ("a" * 200, True), ("a" * 9, False), ("a" * 201, False),
                                            ("../../files/x", False), (FILE + "\n", False), (FILE + "?a=1", False), ("é" * 12, False),
                                            ("", False), (None, False), (1234567890123, False)], ids=str)
async def test_an_id_that_is_none_never_reaches_an_address(file_id, valid):
    assert valid_file_id(file_id) is valid
    if not valid:
        google = shelf()
        assert await refusal(drive(google).fetch(POTTERY, file_id, role="CHIEF")) == "invalid_file_id" and google.asked == []


@pytest.mark.parametrize("kind", [PDF, "text/markdown", "text/x-markdown"])
async def test_a_file_is_downloaded_whole(kind):
    google = shelf(kind, b"x" * 12)
    assert await drive(google).fetch(POTTERY, FILE, role="CHIEF") == DriveContent(b"x" * 12, IMPORTABLE[kind])
    assert [(sent.path, sent.params) for sent in google.asked] == [
        (f"files/{FILE}", {"fields": "id, mimeType, size, trashed", "supportsAllDrives": "true"}),
        (f"files/{FILE}", {"alt": "media", "supportsAllDrives": "true"})]
    assert google.timeouts == [3.0, 60.0] and google.used == [(POTTERY, GoogleUsage("drive_import", 2))]


@pytest.mark.parametrize("google, code, requests", [
    (shelf("image/png"), "unsupported_type", 1), (shelf("application/vnd.google-apps.folder"), "unsupported_type", 1),
    (shelf(None), "unsupported_type", 1), (shelf(trashed=True), "drive_file_not_found", 1), (shelf(size="13"), "too_large", 1),
    (shelf(content=b"x" * 13), "too_large", 2), (shelf(content=b""), "empty_file", 2), (shelf(size="12", content=b"x" * 40), "too_large", 2)],
    ids=["image", "folder", "no type", "trashed", "declared", "one too many", "empty", "declared less"])
async def test_a_file_that_is_not_brought(google, code, requests):
    assert await refusal(drive(google).fetch(POTTERY, FILE, role="CHIEF")) == code
    assert google.used == [(POTTERY, GoogleUsage("drive_import", requests))]


async def test_a_document_comes_as_markdown():
    google = shelf(GOOGLE_DOC, size=None)
    google.answers[f"files/{FILE}/export"] = Answer(content=b"# Glazes")
    assert await drive(google).fetch(POTTERY, FILE, role="CHIEF") == DriveContent(b"# Glazes", "text/markdown")
    assert (google.asked[1].path, google.asked[1].params) == (f"files/{FILE}/export", {"mimeType": "text/markdown"})


@pytest.mark.parametrize("markdown, plain, code, requests", [
    (Answer(400), Answer(content=b"Glazes"), "", 3), (Answer(400), Answer(400), "google_unavailable", 3),
    (Answer(400), Answer(content=b"x" * 13), "too_large", 3), (Answer(500), Answer(content=b"Glazes"), "google_unavailable", 2),
    (Answer(content=b"x" * 13), Answer(content=b"x"), "too_large", 2), (Answer(content=b""), Answer(content=b"x"), "empty_file", 2),
    (Answer(403, text="exportSizeLimitExceeded"), Answer(content=b"x"), "too_large", 2),
    (Answer(403, text="no"), Answer(content=b"x"), "google_forbidden", 2)],
    ids=["plain", "neither", "plain too large", "down", "too large", "empty", "export limit", "forbidden"])
async def test_a_document_is_asked_for_as_plain_text_once_and_only_when_markdown_is_not_offered(markdown, plain, code, requests):
    google = shelf(GOOGLE_DOC, size=None)
    google.answers[f"files/{FILE}/export"] = lambda params: markdown if params["mimeType"] == "text/markdown" else plain
    if code:
        assert await refusal(drive(google).fetch(POTTERY, FILE, role="CHIEF")) == code
    else:
        assert await drive(google).fetch(POTTERY, FILE, role="CHIEF") == DriveContent(b"Glazes", "text/markdown")
    assert google.used == [(POTTERY, GoogleUsage("drive_import", requests))]
    assert [asked.params["mimeType"] for asked in google.asked[1:]] == ["text/markdown", "text/plain"][:requests - 1]


async def test_a_size_limit_is_only_what_google_forbids():
    google = shelf()
    google.answers["files"] = Answer(500, text="exportSizeLimitExceeded")
    assert await refusal(drive(google).list_files(POTTERY, role="CHIEF")) == "google_unavailable"


# ── what it leaves ───────────────────────────────────────────────────────────────────────────────

async def test_the_use_that_nobody_could_write_down_does_not_undo_an_import(caplog):
    async def broken(company_id, usage):
        raise RuntimeError(f"{company_id} Kiln.pdf")
    google = shelf()
    with caplog.at_level(logging.INFO):
        assert (await drive(google, on_usage=broken).fetch(POTTERY, FILE, role="CHIEF")).data == b"%PDF"
    assert [(r.levelname, r.getMessage()) for r in caplog.records] == [
        ("INFO", "event=google_drive_call op=drive_import outcome=ok count=2"),
        ("WARNING", "event=google_drive_ledger_failed op=drive_import error=RuntimeError")]


async def test_nothing_says_a_file_a_person_or_a_token(caplog):
    google = shelf(PDF, b"secret words")
    source = drive(google, on_usage=nothing_is_metered)
    with caplog.at_level(logging.DEBUG):
        page = await source.list_files(POTTERY, role="CHIEF", query="Glazes")
        content = await source.fetch(POTTERY, FILE, role="CHIEF")
        google.answers["files"] = OSError("Glazes tok-pottery")
        await refusal(source.list_files(POTTERY, role="CHIEF", query="Glazes"))
        await refusal(source.fetch(POTTERY, "x" * 9, role="CHIEF"))
    left = [repr(page), repr(page.files), repr(content), repr(source), *caplog.messages]
    assert len(caplog.messages) == 4 and caplog.messages[-1] == "event=google_drive_call op=drive_import outcome=invalid_file_id count=0"
    for text in left:
        assert not [word for word in ("Glazes", "Kiln", FILE, "a" * 12, "tok-", "secret", POTTERY) if word in text]


# ── what a host builds ───────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("changed, error", [
    ({"on_usage": None}, TypeError), ({"importers": "CHIEF"}, TypeError), ({"importers": {""}}, TypeError), ({"importers": [None]}, TypeError),
    ({"max_bytes": 0}, ValueError), ({"max_bytes": 1.5}, ValueError), ({"page_size": 0}, ValueError), ({"max_query_chars": -1}, ValueError),
    ({"timeout_s": 0}, ValueError), ({"download_timeout_s": float("inf")}, ValueError)])
def test_a_drive_that_is_none_does_not_build(changed, error):
    with pytest.raises(error):
        drive(FakeGoogle(), **changed)


@pytest.mark.parametrize("name", sorted(GoogleDrive.__dataclass_fields__))
def test_nothing_of_it_has_a_default(name):
    source = drive(FakeGoogle())
    with pytest.raises(TypeError, match=name):
        GoogleDrive(**{k: v for k, v in vars(source).items() if k != name})


def test_the_words_a_host_keys_its_tables_by():
    assert OPERATIONS == ("drive_files", "drive_import")
    assert dict(IMPORTABLE) == {
        "application/vnd.google-apps.document": "text/markdown", "application/pdf": "application/pdf",
        "text/markdown": "text/markdown", "text/x-markdown": "text/markdown"}
    assert REFUSALS == {"not_allowed", "google_not_connected", "needs_reconsent", "google_unavailable", "google_forbidden",
                        "drive_file_not_found", "invalid_file_id", "unsupported_type", "too_large", "empty_file"}


def test_what_a_repr_shows():
    shown = repr(drive(FakeGoogle()))
    assert [name for name in GoogleDrive.__dataclass_fields__ if f"{name}=" in shown] == [
        "scopes", "importers", "max_bytes", "timeout_s", "download_timeout_s", "page_size", "max_query_chars"]
