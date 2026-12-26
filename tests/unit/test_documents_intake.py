"""The door of a new file: its type, its title, the reader of PDFs and the pace."""

from __future__ import annotations

from dataclasses import FrozenInstanceError

import pytest
from cogno_engram.documents import MEDIA_MARKDOWN, MEDIA_PDF

from cogno_cortex.documents.intake import (EXTRACTOR_ABSENT, EXTRACTOR_OK, EXTRACTOR_UNSAFE,
                                           EXTRACTOR_UNVERIFIED, TITLE_HAS_PERSONAL_DATA, TITLE_INVALID,
                                           TitleRefusal, bounded_rate, checked_extractor, job_timeout_s,
                                           media_type_of, open_doors, title_from_header, title_refusal)

SHUT = {"socket": "denied", "raw_socket": "denied", "open": "denied", "memory": "denied", "inherited": []}


@pytest.mark.parametrize("header,media", [
    ("text/markdown", MEDIA_MARKDOWN), (" Text/X-Markdown ; charset=utf-8", MEDIA_MARKDOWN), ("application/pdf", MEDIA_PDF),
    ("text/plain", None), ("", None), (None, None), ("pdf", None)])
def test_a_type_is_declared_and_never_guessed(header, media):
    assert media_type_of(header) == media


@pytest.mark.parametrize("raw,title", [(None, None), ("", ""), ("Rope%20care%C3%A9", "Rope careé"), ("%ff", None)])
def test_a_title_in_a_header(raw, title):
    assert title_from_header(raw) == title


@pytest.mark.parametrize("raw", [None, 7, "", "  ", "x" * 13, "two\nlines", "a\x7fb", "a\x00"], ids=repr)
def test_a_title_that_cannot_be_one(raw):
    assert title_refusal(raw, max_chars=12) == TitleRefusal(TITLE_INVALID)


def test_a_title_with_personal_data_is_refused_by_kind():
    assert title_refusal(" " + "x" * 12 + " ", max_chars=12) is None
    found = title_refusal("Write to ana@example.com", max_chars=80)
    assert found is not None and found.reason == TITLE_HAS_PERSONAL_DATA
    assert "ana" not in repr(found) and found.data_type
    with pytest.raises(FrozenInstanceError):
        found.reason = ""  # type: ignore[misc]

    class Nothing:
        def detect(self, text): return []

    class Broken:
        def detect(self, text): raise RuntimeError

    assert title_refusal("Write to ana@example.com", max_chars=80, detector=Nothing()) is None
    with pytest.raises(RuntimeError):
        title_refusal("Fine", max_chars=80, detector=Broken())


@pytest.mark.parametrize("report,doors", [
    (SHUT, ()), (None, ("socket", "raw_socket", "open", "memory", "inherited")), ({**SHUT, "open": "allowed"}, ("open",)),
    ({k: v for k, v in SHUT.items() if k != "memory"}, ("memory",)), ({**SHUT, "inherited": [3]}, ("inherited",)),
    ({k: v for k, v in SHUT.items() if k != "inherited"}, ("inherited",))])
def test_what_is_not_proved_shut_is_open(report, doors):
    assert open_doors(report) == doors


class Extractor:
    def __init__(self, report): self.report = report

    async def selfcheck(self, *, timeout_s):
        assert timeout_s == 2.5
        if isinstance(self.report, Exception):
            raise self.report
        return self.report


def missing():
    raise ImportError("somewhere/private")


@pytest.mark.parametrize("report,state,line", [
    (SHUT, EXTRACTOR_OK, []), ({**SHUT, "open": "allowed", "socket": "allowed"}, EXTRACTOR_UNSAFE,
                               [("ERROR", "event=documents_extractor_unsafe doors=socket,open")]),
    (TimeoutError("private"), EXTRACTOR_UNVERIFIED, [("ERROR", "event=documents_extractor_unverified error=TimeoutError")]),
    (ImportError("private"), EXTRACTOR_ABSENT, [("WARNING", "event=documents_extractor_absent")])],
    ids=["ok", "unsafe", "unverified", "absent"])
async def test_an_extractor_is_used_when_it_was_measured_shut(report, state, line, caplog):
    made = Extractor(report)
    got = await checked_extractor(missing if state == EXTRACTOR_ABSENT else lambda: made, timeout_s=2.5)
    assert got == ((made if state == EXTRACTOR_OK else None), state)
    assert [(record.levelname, record.getMessage()) for record in caplog.records] == line


@pytest.mark.parametrize("raw,rate", [
    ("900", 900), ("1", 1), (" " * 20 + "700 ", 700), (800, 800), ("", 500), (None, 500), ("0", 500), ("-4", 500), ("fast", 500), ("٧٠٠", 500),
    ("9" * 19, 500), ("9" * 18, int("9" * 18)), ("499", 499)])
def test_a_rate_nobody_can_read_is_the_default_and_never_no_ceiling(raw, rate):
    assert bounded_rate(raw, default=500) == rate


def test_a_rate_too_low_to_finish_is_raised_and_said(caplog):
    assert bounded_rate("20", default=500, minimum=100) == bounded_rate("", default=50, minimum=100) == 100
    assert caplog.messages == ["event=documents_rate_raised configured=20 minimum=100",
                               "event=documents_rate_raised configured=50 minimum=100"]
    assert bounded_rate("100", default=500, minimum=100) == 100 and len(caplog.messages) == 2


def test_the_deadline_of_a_job():
    assert job_timeout_s(3000, 1000, slack=2.0, extra_s=10.0) == 370.0
    assert job_timeout_s(1, 60, slack=0.5, extra_s=0.0) == 0.5
    assert job_timeout_s(-5, 1000, slack=2.0, extra_s=10.0) == 10.0
    assert job_timeout_s(1000, 0, slack=1.0, extra_s=0.0) == 60000.0


@pytest.mark.parametrize("change", [{"slack": float("nan")}, {"extra_s": float("inf")}, {"extra_s": 0.0, "estimated_tokens": 0},
                                    {"slack": "2"}, {"estimated_tokens": float("inf")}, {"estimated_tokens": 10**9, "slack": 1e308}, {"tokens_per_minute": None}, {"extra_s": -999.0}], ids=repr)
def test_numbers_that_give_no_deadline_are_refused(change):
    kw = {"estimated_tokens": 10, "tokens_per_minute": 10, "slack": 1.0, "extra_s": 1.0, **change}
    with pytest.raises(ValueError):
        job_timeout_s(kw.pop("estimated_tokens"), kw.pop("tokens_per_minute"), **kw)
