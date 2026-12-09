import asyncio
import zipfile
from io import BytesIO
from types import SimpleNamespace

import pytest
from fastapi import UploadFile
from starlette.datastructures import Headers

from app.services.ingestion.service import IngestionService
from app.services.parsing import dating
from app.services.parsing.parser import parse_source
from app.services.storage.local import LocalSourceStorage


@pytest.mark.parametrize(("text", "expected"), [
    ("# Retention policy\n\nLast updated: 3 March 2025\n\nData is kept.", "2025-03-03"),
    ("---\ntitle: Policy\ndate: 2024-11-20\n---\nBody", "2024-11-20"),
    ("Effective date - January 2026\nRules follow.", "2026-01"),
    ("No date here at all.", None),
])
def test_stated_dates(text, expected) -> None:
    assert parse_source("doc.md", text.encode()).document_date == expected


def test_docx_core_properties_date() -> None:
    buffer = BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("word/document.xml",
                         '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                         "<w:body><w:p><w:r><w:t>Data is kept for 30 days.</w:t></w:r></w:p></w:body></w:document>")
        archive.writestr("docProps/core.xml",
                         '<cp:coreProperties xmlns:cp="x" xmlns:dcterms="http://purl.org/dc/terms/">'
                         "<dcterms:modified>2025-06-30T10:00:00Z</dcterms:modified></cp:coreProperties>")

    assert parse_source("policy.docx", buffer.getvalue()).document_date == "2025-06-30"


def test_config_and_code_have_no_document_date() -> None:
    assert parse_source("app.yaml", b"date: 2025-01-01\nretention: 30\n").document_date is None


def test_conflicts_between_dated_documents_name_the_older_one(tmp_path) -> None:
    service = IngestionService(
        f"sqlite:///{(tmp_path / 'dates.db').as_posix()}", storage=LocalSourceStorage(tmp_path / "storage")
    )
    try:
        project = service.create_project("Dated")
        for filename, text in {
            "readme.md": "Last updated: 2024-02-01\n\nThe session timeout is 30 minutes.",
            "runbook.md": "Last updated: 2026-01-15\n\nThe session timeout is 60 minutes.",
        }.items():
            upload = UploadFile(file=BytesIO(text.encode()), filename=filename,
                                headers=Headers({"content-type": "text/markdown"}))
            asyncio.run(service.ingest(project.id, upload))
        service.analyze(project.id)
        finding = service.list_findings(project.id)[0]
        group = service.finding_groups(project.id)[0]
        documents = {d.filename: d.document_date for d in service.list_documents(project.id)}
    finally:
        service.dispose()

    assert documents == {"readme.md": "2024-02-01", "runbook.md": "2026-01-15"}
    assert "'readme.md' (updated 2024-02-01) is older than 'runbook.md' (updated 2026-01-15)" in finding.recommendation
    assert "most recently updated source is 'runbook.md'" in group.recommendation
