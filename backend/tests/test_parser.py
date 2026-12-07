from types import SimpleNamespace

import pytest

from app.services.parsing import parser
from app.services.parsing.parser import ParsedDocument, parse_source


def test_page_at_returns_none_for_unpaged_documents() -> None:
    assert ParsedDocument("plain text").page_at(3) is None


def test_pdf_page_offsets_map_content_back_to_pages(monkeypatch) -> None:
    pages = ["Page one text.", "Retention is 30 days.", "Page three."]
    fake_reader = SimpleNamespace(
        pages=[SimpleNamespace(extract_text=lambda text=text: text) for text in pages]
    )
    monkeypatch.setattr(parser, "PdfReader", lambda _stream: fake_reader)

    parsed = parse_source("policy.pdf", b"%PDF-fake")

    assert parsed.page_count == 3
    retention_offset = parsed.content.index("Retention")
    assert parsed.page_at(0) == 1
    assert parsed.page_at(retention_offset) == 2
    assert parsed.page_at(parsed.content.index("Page three")) == 3
    assert parsed.page_at(len(parsed.content) - 1) == 3


def _fake_pdf(monkeypatch, pages):
    reader = SimpleNamespace(pages=[SimpleNamespace(extract_text=lambda text=text: text) for text in pages])
    monkeypatch.setattr(parser, "PdfReader", lambda _stream: reader)


def test_scanned_pdf_without_text_is_rejected_with_an_explanation(monkeypatch) -> None:
    _fake_pdf(monkeypatch, ["", "  ", ""])

    with pytest.raises(ValueError, match="No text could be extracted from 'scan.pdf'.*scanned.*OCR"):
        parse_source("scan.pdf", b"%PDF-fake")


def test_partly_scanned_pdf_gets_a_warning(monkeypatch) -> None:
    _fake_pdf(monkeypatch, ["Retention is 30 days for all customer records.", "", "Passwords need 12 characters minimum."])

    parsed = parse_source("mixed.pdf", b"%PDF-fake")

    assert parsed.warnings == [
        "1 of 3 pages have no extractable text (pages 2); they may be scanned images, which are not analysed."
    ]


def test_empty_text_file_is_rejected() -> None:
    with pytest.raises(ValueError, match="No text could be extracted from 'empty.txt'.$"):
        parse_source("empty.txt", b"   \n")
