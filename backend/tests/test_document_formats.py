import asyncio
import zipfile
from io import BytesIO

import pytest
from fastapi import UploadFile
from starlette.datastructures import Headers

from app.services.ingestion.service import IngestionService
from app.services.parsing.parser import parse_source
from app.services.storage.local import LocalSourceStorage

W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'


def _paragraph(text: str, style: str | None = None) -> str:
    properties = f'<w:pPr><w:pStyle w:val="{style}"/></w:pPr>' if style else ""
    return f"<w:p>{properties}<w:r><w:t>{text}</w:t></w:r></w:p>"


def _docx(body: str, styles: str | None = None) -> bytes:
    buffer = BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("word/document.xml", f"<w:document {W}><w:body>{body}</w:body></w:document>")
        if styles:
            archive.writestr("word/styles.xml", f"<w:styles {W}>{styles}</w:styles>")
    return buffer.getvalue()


def test_docx_paragraphs_headings_and_tables() -> None:
    table = (
        "<w:tbl>"
        "<w:tr><w:tc>" + _paragraph("Data") + "</w:tc><w:tc>" + _paragraph("Retention") + "</w:tc></w:tr>"
        "<w:tr><w:tc>" + _paragraph("Invoices") + "</w:tc><w:tc>" + _paragraph("7 years") + "</w:tc></w:tr>"
        "</w:tbl>"
    )
    body = (
        _paragraph("Data Retention", "Heading1")
        + _paragraph("User data is retained for 30 days.")
        + table
        + _paragraph("Security", "Heading1")
        + _paragraph("Passwords must be at least 12 characters.")
    )

    parsed = parse_source("policy.docx", _docx(body))

    assert parsed.content.split("\n\n") == [
        "Data Retention",
        "User data is retained for 30 days.",
        "Data | Retention\nInvoices | 7 years",
        "Security",
        "Passwords must be at least 12 characters.",
    ]
    assert parsed.section_at(parsed.content.index("User data")) == "Data Retention"
    assert parsed.section_at(parsed.content.index("Passwords")) == "Security"
    assert parsed.section_at(0) == "Data Retention"


def test_docx_localized_heading_style_names() -> None:
    styles = '<w:style w:styleId="berschrift1"><w:name w:val="heading 1"/></w:style>'
    body = _paragraph("Aufbewahrung", "berschrift1") + _paragraph("Daten werden 30 Tage gespeichert.")

    parsed = parse_source("richtlinie.docx", _docx(body, styles))

    assert parsed.section_offsets == [(0, "Aufbewahrung")]


def test_invalid_docx_is_rejected() -> None:
    with pytest.raises(ValueError, match="DOCX file could not be parsed"):
        parse_source("broken.docx", b"not a zip file")


def test_html_text_headings_tables_and_skipped_elements() -> None:
    html = """<!doctype html><html><head><title>Ignored</title><style>p{}</style></head>
    <body><nav>Home | About</nav>
    <h1>Data &amp; Retention</h1>
    <p>User data is   retained
       for <b>30 days</b>.</p>
    <script>var x = "Passwords must be at least 4 characters.";</script>
    <table><tr><th>Item</th><th>Limit</th></tr><tr><td>Upload</td><td>10 MB</td></tr></table>
    <h2>Security</h2><ul><li>Passwords must be at least 12 characters.</li><li>MFA is required.</li></ul>
    </body></html>"""

    parsed = parse_source("policy.html", html.encode())

    assert parsed.content.split("\n\n") == [
        "Data & Retention",
        "User data is retained for 30 days.",
        "Item | Limit\nUpload | 10 MB",
        "Security",
        "Passwords must be at least 12 characters.",
        "MFA is required.",
    ]
    assert parsed.section_at(parsed.content.index("MFA")) == "Security"


def test_markdown_headings_become_sections() -> None:
    text = "# Policy\n\nIntro.\n\n## Data Retention ##\n\nUser data is retained for 30 days.\n"

    parsed = parse_source("policy.md", text.encode())

    assert parsed.section_at(parsed.content.index("Intro")) == "Policy"
    assert parsed.section_at(parsed.content.index("User data")) == "Data Retention"


def test_legacy_windows_text_is_decoded() -> None:
    text = "The organization’s policy keeps data for 30 days."

    parsed = parse_source("legacy.txt", text.encode("cp1252"))

    assert parsed.content == text
    assert parse_source("bom.txt", "﻿Hello".encode("utf-8")).content == "Hello"


def test_claims_from_docx_carry_their_section(tmp_path) -> None:
    service = IngestionService(
        f"sqlite:///{(tmp_path / 'formats.db').as_posix()}",
        storage=LocalSourceStorage(tmp_path / "storage"),
    )
    body = _paragraph("Data Retention", "Heading1") + _paragraph("User data is retained for 30 days.")
    project = service.create_project("Formats")
    upload = UploadFile(file=BytesIO(_docx(body)), filename="policy.docx",
                        headers=Headers({"content-type": "application/octet-stream"}))

    source = asyncio.run(service.ingest(project.id, upload))
    claims = service.list_claims(project.id, source.documents[0].id)
    service.dispose()

    assert source.source_type == "docx"
    assert [(claim.value, claim.section) for claim in claims] == [("30 days", "Data Retention")]
