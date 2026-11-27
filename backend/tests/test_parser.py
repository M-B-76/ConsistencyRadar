from types import SimpleNamespace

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
