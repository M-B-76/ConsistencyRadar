"""Turn spreadsheets (CSV, TSV, XLSX) into checkable ``row column = value`` lines.

Policy and configuration matrices often live in spreadsheets: one row per
item, one column per attribute. Each cell becomes a line such as
``Invoices Retention = 7 years``, which the claim extractor reads like a
configuration setting, so it can be compared with prose ("Invoices are
retained for 7 years") and checked against rules.

The first row is the header; the first non-empty cell of a row labels it.
XLSX is read with the standard library: cells formatted as dates become ISO
dates, formulas show their last computed value.
"""

from __future__ import annotations

import csv
from datetime import date, timedelta
from io import BytesIO, StringIO
import re
from xml.etree import ElementTree
import zipfile

from app.services.parsing.config import _join_groups, _line

MAX_LINES = 5000
_SHEET_NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_REL_NS = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
_KEY_UNSAFE = re.compile(r"[^\w .\-/{}]+")


class TableParseError(ValueError):
    pass


def read_csv(text: str) -> list[list[str]]:
    sample = text[:4096]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    return [row for row in csv.reader(StringIO(text), dialect)]


def read_xlsx(content: bytes) -> list[tuple[str, list[list[str]]]]:
    try:
        with zipfile.ZipFile(BytesIO(content)) as archive:
            shared = _shared_strings(archive)
            date_styles = _date_styles(archive)
            sheets = []
            for name, path in _sheet_paths(archive):
                root = ElementTree.fromstring(archive.read(path))
                sheets.append((name, _sheet_rows(root, shared, date_styles)))
            return sheets
    except (zipfile.BadZipFile, KeyError, ElementTree.ParseError) as error:
        raise TableParseError("The XLSX file could not be parsed.") from error


def render_tables(tables: list[tuple[str, list[list[str]]]]) -> tuple[str, list[tuple[int, str]]]:
    """Render tables as ``label header = value`` lines, one section per table."""
    groups: dict[str, list[str]] = {}
    count = 0
    for name, rows in tables:
        rows = [[cell.strip() for cell in row] for row in rows if any(cell.strip() for cell in row)]
        if len(rows) < 2:
            continue
        header, body = rows[0], rows[1:]
        lines = groups.setdefault(name, [])
        for row in body:
            label = next((cell for cell in row if cell), "")
            label_index = row.index(label) if label else -1
            for index, value in enumerate(row):
                if index == label_index or not value or count >= MAX_LINES:
                    continue
                column = header[index] if index < len(header) and header[index] else f"column {index + 1}"
                line = _line(_safe_key(f"{label} {column}"), value)
                if line:
                    lines.append(line)
                    count += 1
    return _join_groups(groups)


def _safe_key(key: str) -> str:
    """Keys must start with a letter and use characters the claim extractor reads as a key."""
    key = " ".join(_KEY_UNSAFE.sub(" ", key).split())
    return key if key[:1].isalpha() else f"row {key}"


def _shared_strings(archive: zipfile.ZipFile) -> list[str]:
    try:
        root = ElementTree.fromstring(archive.read("xl/sharedStrings.xml"))
    except KeyError:
        return []
    return ["".join(t.text or "" for t in item.iter(f"{_SHEET_NS}t")) for item in root.iter(f"{_SHEET_NS}si")]


def _sheet_paths(archive: zipfile.ZipFile) -> list[tuple[str, str]]:
    workbook = ElementTree.fromstring(archive.read("xl/workbook.xml"))
    rels = ElementTree.fromstring(archive.read("xl/_rels/workbook.xml.rels"))
    targets = {rel.get("Id"): rel.get("Target") for rel in rels}
    paths = []
    for sheet in workbook.iter(f"{_SHEET_NS}sheet"):
        target = targets.get(sheet.get(f"{_REL_NS}id"), "")
        target = target.lstrip("/")
        paths.append((sheet.get("name") or "Sheet", target if target.startswith("xl/") else f"xl/{target}"))
    return paths


_BUILTIN_DATE_FORMATS = set(range(14, 23)) | {45, 46, 47}
_EXCEL_EPOCH = date(1899, 12, 30)


def _date_styles(archive: zipfile.ZipFile) -> set[int]:
    """Indexes of cell styles whose number format is a date."""
    try:
        root = ElementTree.fromstring(archive.read("xl/styles.xml"))
    except KeyError:
        return set()
    custom = {}
    for fmt in root.iter(f"{_SHEET_NS}numFmt"):
        code = re.sub(r'"[^"]*"|\[[^\]]*\]|\\.', "", fmt.get("formatCode", "")).lower()
        custom[int(fmt.get("numFmtId", "0"))] = bool(re.search(r"[dy]", code)) or bool(
            re.search(r"(?<![hs:])m", code) and not re.search(r"[hs]", code)
        )
    cell_formats = root.find(f"{_SHEET_NS}cellXfs")
    styles = set()
    for index, xf in enumerate(cell_formats if cell_formats is not None else []):
        format_id = int(xf.get("numFmtId", "0"))
        if format_id in _BUILTIN_DATE_FORMATS or custom.get(format_id):
            styles.add(index)
    return styles


def _serial_date(text: str) -> str | None:
    try:
        serial = float(text)
    except ValueError:
        return None
    if not 1 <= serial < 2958466:  # Excel's date range
        return None
    return (_EXCEL_EPOCH + timedelta(days=int(serial))).isoformat()


def _sheet_rows(root, shared: list[str], date_styles: set[int] = frozenset()) -> list[list[str]]:
    rows = []
    for row in root.iter(f"{_SHEET_NS}row"):
        cells: dict[int, str] = {}
        for cell in row.iter(f"{_SHEET_NS}c"):
            column = _column_index(cell.get("r", ""))
            kind = cell.get("t")
            value = cell.find(f"{_SHEET_NS}v")
            if kind == "inlineStr":
                text = "".join(t.text or "" for t in cell.iter(f"{_SHEET_NS}t"))
            elif value is None or value.text is None:
                continue
            elif kind == "s":
                index = int(value.text)
                text = shared[index] if index < len(shared) else ""
            elif kind == "b":
                text = "true" if value.text == "1" else "false"
            elif date_styles and int(cell.get("s", "0")) in date_styles and _serial_date(value.text):
                text = _serial_date(value.text)
            else:
                text = value.text
                if re.fullmatch(r"-?\d+\.0+", text):
                    text = text.split(".")[0]
            cells[column if column is not None else len(cells)] = text
        if cells:
            rows.append([cells.get(index, "") for index in range(max(cells) + 1)])
    return rows


def _column_index(reference: str) -> int | None:
    letters = re.match(r"[A-Z]+", reference)
    if not letters:
        return None
    index = 0
    for letter in letters.group():
        index = index * 26 + (ord(letter) - 64)
    return index - 1
