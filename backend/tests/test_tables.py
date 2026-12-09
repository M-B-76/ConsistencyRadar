import asyncio
import zipfile
from io import BytesIO

import pytest
from fastapi import UploadFile
from starlette.datastructures import Headers

from app.services.ingestion.service import IngestionService
from app.services.parsing.parser import parse_source
from app.services.storage.local import LocalSourceStorage

NS = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
REL = 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'


def _xlsx(sheets: dict[str, list[list[object]]]) -> bytes:
    shared: list[str] = []

    def cell(ref: str, value) -> str:
        if isinstance(value, bool):
            return f'<c r="{ref}" t="b"><v>{int(value)}</v></c>'
        if isinstance(value, (int, float)):
            return f'<c r="{ref}"><v>{value}</v></c>'
        shared.append(str(value))
        return f'<c r="{ref}" t="s"><v>{len(shared) - 1}</v></c>'

    buffer = BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        workbook_sheets, rels = [], []
        for number, (name, rows) in enumerate(sheets.items(), start=1):
            xml_rows = "".join(
                f'<row r="{r}">' + "".join(cell(f"{chr(65 + c)}{r}", v) for c, v in enumerate(row) if v != "") + "</row>"
                for r, row in enumerate(rows, start=1)
            )
            archive.writestr(f"xl/worksheets/sheet{number}.xml", f"<worksheet {NS}><sheetData>{xml_rows}</sheetData></worksheet>")
            workbook_sheets.append(f'<sheet name="{name}" sheetId="{number}" r:id="rId{number}"/>')
            rels.append(f'<Relationship Id="rId{number}" Target="worksheets/sheet{number}.xml" '
                        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet"/>')
        archive.writestr("xl/workbook.xml", f"<workbook {NS} {REL}><sheets>{''.join(workbook_sheets)}</sheets></workbook>")
        archive.writestr("xl/_rels/workbook.xml.rels",
                         '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                         + "".join(rels) + "</Relationships>")
        archive.writestr("xl/sharedStrings.xml",
                         f"<sst {NS}>" + "".join(f"<si><t>{s}</t></si>" for s in shared) + "</sst>")
    return buffer.getvalue()


RETENTION = {
    "Retention": [
        ["Data type", "Retention", "Encrypted"],
        ["Invoices", "7 years", True],
        ["Chat transcripts", "30 days", False],
        ["Access logs", 90, ""],
    ],
    "Passwords": [["Setting", "Value"], ["Minimum password length", 8]],
}


def test_xlsx_cells_become_labelled_lines_per_sheet() -> None:
    parsed = parse_source("policy.xlsx", _xlsx(RETENTION))

    assert parsed.content.split("\n\n") == [
        "Invoices Retention = 7 years\nInvoices Encrypted = true\n"
        "Chat transcripts Retention = 30 days\nChat transcripts Encrypted = false\n"
        "Access logs Retention = 90",
        "Minimum password length Value = 8",
    ]
    assert parsed.section_at(parsed.content.index("Minimum")) == "Passwords"


def test_csv_with_semicolons_and_awkward_labels() -> None:
    text = "Item;Limit (MB);Owner\nUpload (images);10 MB;Platform\n2024 budget;;Finance\n"

    lines = parse_source("limits.csv", text.encode()).content.splitlines()

    assert lines == [
        "Upload images Limit MB = 10 MB",
        "Upload images Owner = Platform",
        "row 2024 budget Owner = Finance",
    ]


def test_invalid_xlsx_is_rejected() -> None:
    with pytest.raises(ValueError, match="XLSX file could not be parsed"):
        parse_source("broken.xlsx", b"not a zip")


def test_spreadsheet_values_contradict_prose_and_violate_rules(tmp_path) -> None:
    service = IngestionService(
        f"sqlite:///{(tmp_path / 'tables.db').as_posix()}", storage=LocalSourceStorage(tmp_path / "storage")
    )
    try:
        project = service.create_project("Matrix")
        for filename, content in {
            "retention.xlsx": _xlsx(RETENTION),
            "privacy-policy.md": b"Chat transcripts are retained for 90 days.",
        }.items():
            upload = UploadFile(file=BytesIO(content), filename=filename,
                                headers=Headers({"content-type": "application/octet-stream"}))
            asyncio.run(service.ingest(project.id, upload))
        service.create_rule(project.id, "Passwords must be at least 12 characters.")

        service.analyze(project.id)
        findings = service.list_findings(project.id)
    finally:
        service.dispose()

    texts = {frozenset((f.claim_a.text, f.claim_b.text)): f.finding_type for f in findings}
    assert texts[frozenset(("Chat transcripts Retention = 30 days", "Chat transcripts are retained for 90 days."))] == "contradiction"
    assert texts[frozenset(("Passwords must be at least 12 characters.", "Minimum password length Value = 8"))] == "compliance_violation"
    assert len(findings) == 2


def test_xlsx_date_cells_become_iso_dates() -> None:
    buffer = BytesIO(_xlsx({"Reviews": [["Policy", "Next review", "Retention"], ["Backups", 45748, 35]]}))
    with zipfile.ZipFile(buffer, "a") as archive:
        # Style 1 is a custom date format, style 0 the general number format.
        archive.writestr("xl/styles.xml",
                         f'<styleSheet {NS}><numFmts count="1"><numFmt numFmtId="164" formatCode="dd/mm/yyyy"/></numFmts>'
                         '<cellXfs count="2"><xf numFmtId="0"/><xf numFmtId="164"/></cellXfs></styleSheet>')
        sheet = archive.read("xl/worksheets/sheet1.xml").decode()
    content = buffer.getvalue()
    rebuilt = BytesIO()
    with zipfile.ZipFile(BytesIO(content)) as source, zipfile.ZipFile(rebuilt, "w") as target:
        for item in source.infolist():
            data = source.read(item.filename)
            if item.filename == "xl/worksheets/sheet1.xml":
                data = sheet.replace('<c r="B2">', '<c r="B2" s="1">').encode()
            if item.filename not in {i.filename for i in target.infolist()}:
                target.writestr(item.filename, data)

    lines = parse_source("reviews.xlsx", rebuilt.getvalue()).content.splitlines()

    assert "Backups Next review = 2025-04-01" in lines
    assert "Backups Retention = 35" in lines
