"""Source parsers used by the initial ingestion pipeline."""

from dataclasses import dataclass
from io import BytesIO
from pathlib import PurePath

from pypdf import PdfReader
from pypdf.errors import PdfReadError


SUPPORTED_TYPES = {".txt": "txt", ".md": "markdown", ".markdown": "markdown", ".pdf": "pdf"}


@dataclass(frozen=True)
class ParsedDocument:
    content: str
    page_count: int | None = None


def parse_source(filename: str, content: bytes) -> ParsedDocument:
    """Parse a supported source while preserving PDF page count."""
    extension = PurePath(filename).suffix.lower()
    source_type = SUPPORTED_TYPES.get(extension)
    if source_type is None:
        supported = ", ".join(sorted(SUPPORTED_TYPES))
        raise ValueError(f"Unsupported file type '{extension or 'unknown'}'. Supported: {supported}.")

    if source_type in {"txt", "markdown"}:
        try:
            return ParsedDocument(content.decode("utf-8"))
        except UnicodeDecodeError as error:
            raise ValueError("Text files must use UTF-8 encoding.") from error

    try:
        reader = PdfReader(BytesIO(content))
    except PdfReadError as error:
        raise ValueError("The PDF could not be parsed.") from error

    pages = [page.extract_text() or "" for page in reader.pages]
    return ParsedDocument("\n\n".join(pages), len(reader.pages))
