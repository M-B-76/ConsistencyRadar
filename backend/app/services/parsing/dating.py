"""Find the date a document was last updated, to tell which of two sources is outdated.

The date an author states in the text ("Last updated: 3 March 2025",
"Effective date: 2025-01-01", front matter ``date: 2025-01-01``) wins over
file metadata, which often records an export rather than an edit. Metadata
used otherwise: DOCX core properties (modified, then created) and PDF
modification/creation dates. Configuration and code have no document date.
"""

from __future__ import annotations

from io import BytesIO
import re
from xml.etree import ElementTree
import zipfile

_STATED = re.compile(
    r"(?im)^[\W_]*(?:last\s+updated|updated(?:\s+on)?|last\s+modified|last\s+reviewed|revised(?:\s+on)?|"
    r"revision\s+date|effective(?:\s+date|\s+from|\s+as\s+of)?|version\s+date|published(?:\s+on)?|date)"
    r"\s*[:\-–]?\s*(?P<rest>.{4,60})$"
)
_CORE = {
    "dcterms": "http://purl.org/dc/terms/",
}
_TEXT_TYPES = {"txt", "markdown", "html", "pdf", "docx"}


def document_date(source_type: str, content: bytes, text: str) -> str | None:
    """ISO date (``2025-03-01`` or ``2025-03``) of the document's last update, if known."""
    if source_type not in _TEXT_TYPES:
        return None
    stated = stated_date(text)
    if stated:
        return stated
    if source_type == "docx":
        return _docx_date(content)
    if source_type == "pdf":
        return _pdf_date(content)
    return None


def stated_date(text: str) -> str | None:
    from app.services.claims.extractor import _date_value

    for match in _STATED.finditer(text[:3000]):
        value = _date_value(match.group("rest"))
        if value is not None:
            return value.normalized
    return None


def _docx_date(content: bytes) -> str | None:
    try:
        with zipfile.ZipFile(BytesIO(content)) as archive:
            root = ElementTree.fromstring(archive.read("docProps/core.xml"))
    except (zipfile.BadZipFile, KeyError, ElementTree.ParseError):
        return None
    for tag in ("modified", "created"):
        element = root.find(f"{{{_CORE['dcterms']}}}{tag}")
        if element is not None and element.text and re.match(r"\d{4}-\d{2}-\d{2}", element.text):
            return element.text[:10]
    return None


def _pdf_date(content: bytes) -> str | None:
    try:
        from pypdf import PdfReader

        metadata = PdfReader(BytesIO(content)).metadata
        when = metadata and (metadata.modification_date or metadata.creation_date)
    except Exception:  # broken or unusual metadata is not worth failing the upload
        return None
    return when.date().isoformat() if when else None
