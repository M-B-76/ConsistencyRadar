"""Source parsers used by the ingestion pipeline.

Every parser returns plain text plus provenance metadata that maps text
offsets back to the source: PDF page boundaries and section headings
(Markdown ``#`` headings, HTML ``<h1>``-``<h6>``, DOCX heading styles).
"""

from bisect import bisect_right
from dataclasses import dataclass, field, replace
from html.parser import HTMLParser
from io import BytesIO
from pathlib import PurePath
import re
from xml.etree import ElementTree
import zipfile

from pypdf import PdfReader
from pypdf.errors import PdfReadError

from app.services.parsing.config import is_openapi, load_config, render_config, render_openapi
from app.services.parsing.dating import document_date
from app.services.parsing.tables import read_csv, read_xlsx, render_tables
from app.services.parsing.code import PYTHON_EXTENSIONS, render_python, render_script
from app.services.parsing.manifests import manifest_kind, render_manifest


SUPPORTED_TYPES = {
    ".txt": "txt",
    ".md": "markdown",
    ".markdown": "markdown",
    ".pdf": "pdf",
    ".docx": "docx",
    ".html": "html",
    ".htm": "html",
    ".json": "json",
    ".yaml": "yaml",
    ".yml": "yaml",
    ".toml": "toml",
    ".env": "env",
    ".ini": "ini",
    ".cfg": "ini",
    ".csv": "csv",
    ".tsv": "csv",
    ".xlsx": "xlsx",
    ".py": "code",
    ".js": "code",
    ".mjs": "code",
    ".cjs": "code",
    ".ts": "code",
    ".jsx": "code",
    ".tsx": "code",
}
# Source types whose text is ``key = value`` configuration lines.
CONFIG_TYPES = {"json", "yaml", "toml", "env", "ini", "openapi", "csv", "xlsx", "code", "manifest"}


def source_type_for(filename: str) -> str | None:
    """The source type for a filename, including dotfiles such as ``.env.production``."""
    name = PurePath(filename).name.lower()
    if name == ".env" or name.startswith(".env."):
        return "env"
    if manifest_kind(name):
        return "manifest"
    return SUPPORTED_TYPES.get(PurePath(name).suffix)


@dataclass(frozen=True)
class ParsedDocument:
    content: str
    page_count: int | None = None
    page_offsets: list[int] = field(default_factory=list)
    """Start offset of each page in ``content`` (PDF only, 1 entry per page)."""
    section_offsets: list[tuple[int, str]] = field(default_factory=list)
    """(start offset, heading) for each section, in document order."""
    detected_type: str | None = None
    """A more specific type found in the content (e.g. ``openapi`` for a YAML file)."""
    warnings: list[str] = field(default_factory=list)
    """Problems the reader should know about, e.g. pages without extractable text."""
    document_date: str | None = None
    """When the document was last updated (ISO date), from its text or metadata."""

    def page_at(self, offset: int) -> int | None:
        """Return the 1-based page containing ``offset``, or None for unpaged sources."""
        if not self.page_offsets:
            return None
        return max(bisect_right(self.page_offsets, offset), 1)

    def section_at(self, offset: int) -> str | None:
        """Return the heading of the section containing ``offset``, if any."""
        starts = [start for start, _heading in self.section_offsets]
        index = bisect_right(starts, offset) - 1
        return self.section_offsets[index][1] if index >= 0 else None


def parse_source(filename: str, content: bytes) -> ParsedDocument:
    """Parse a supported source into text with page and section provenance."""
    source_type = source_type_for(filename)
    if source_type is None:
        extension = PurePath(filename).suffix.lower()
        supported = ", ".join(sorted(SUPPORTED_TYPES))
        raise ValueError(f"Unsupported file type '{extension or 'unknown'}'. Supported: {supported}.")
    if source_type == "manifest":
        rendered, sections = render_manifest(manifest_kind(filename), _decode_text(content))
        parsed = ParsedDocument(rendered, section_offsets=sections)
    else:
        parsed = _parse(source_type, content, PurePath(filename).suffix.lower())
    if not parsed.content.strip():
        if source_type == "code":
            raise NoCheckableContent(
                f"No checkable facts found in '{PurePath(filename).name}' "
                "(constants, API routes, or request models)."
            )
        hint = (
            " It may be a scanned document (images of text); OCR is not supported yet."
            if source_type == "pdf"
            else ""
        )
        raise ValueError(f"No text could be extracted from '{PurePath(filename).name}'.{hint}")
    return replace(parsed, document_date=document_date(source_type, content, parsed.content))


class NoCheckableContent(ValueError):
    """A source file with nothing to compare, e.g. code without constants or routes."""


def _parse(source_type: str, content: bytes, extension: str = "") -> ParsedDocument:
    if source_type == "code":
        text = _decode_text(content)
        rendered, sections = render_python(text) if extension in PYTHON_EXTENSIONS else render_script(text)
        return ParsedDocument(rendered, section_offsets=sections)
    if source_type == "txt":
        return ParsedDocument(_decode_text(content))
    if source_type == "markdown":
        return _parse_markdown(_decode_text(content))
    if source_type == "html":
        return _parse_html(_decode_text(content))
    if source_type == "docx":
        return _parse_docx(content)
    if source_type == "csv":
        rendered, sections = render_tables([("table", read_csv(_decode_text(content)))])
        return ParsedDocument(rendered, section_offsets=sections)
    if source_type == "xlsx":
        rendered, sections = render_tables(read_xlsx(content))
        return ParsedDocument(rendered, section_offsets=sections)
    if source_type in CONFIG_TYPES:
        return _parse_config(source_type, _decode_text(content))
    return _parse_pdf(content)


def _parse_config(kind: str, text: str) -> ParsedDocument:
    data = load_config(kind, text)
    if is_openapi(data):
        rendered, sections = render_openapi(data)
        return ParsedDocument(rendered, section_offsets=sections, detected_type="openapi")
    rendered, sections = render_config(data)
    return ParsedDocument(rendered, section_offsets=sections)


def _decode_text(content: bytes) -> str:
    """UTF-8 (with or without BOM), falling back to Windows-1252 for legacy files."""
    try:
        return content.decode("utf-8-sig")
    except UnicodeDecodeError:
        try:
            return content.decode("cp1252")
        except UnicodeDecodeError as error:
            raise ValueError("Text files must use UTF-8 or Windows-1252 encoding.") from error


_MARKDOWN_HEADING = re.compile(r"^#{1,6}[ \t]+(.+?)[ \t#]*$", re.MULTILINE)


def _parse_markdown(text: str) -> ParsedDocument:
    sections = [(match.start(), match.group(1).strip()) for match in _MARKDOWN_HEADING.finditer(text)]
    return ParsedDocument(text, section_offsets=sections)


def _parse_pdf(content: bytes) -> ParsedDocument:
    try:
        reader = PdfReader(BytesIO(content))
        pages = [page.extract_text() or "" for page in reader.pages]
    except (PdfReadError, ValueError, KeyError) as error:
        raise ValueError("The PDF could not be parsed.") from error

    offsets: list[int] = []
    position = 0
    for page_text in pages:
        offsets.append(position)
        position += len(page_text) + 2  # account for the "\n\n" page separator
    warnings = []
    empty = [number for number, text in enumerate(pages, start=1) if len(text.strip()) < 20]
    if pages and empty and len(empty) < len(pages):
        listed = ", ".join(map(str, empty[:10])) + ("…" if len(empty) > 10 else "")
        warnings.append(
            f"{len(empty)} of {len(pages)} pages have no extractable text (pages {listed}); "
            "they may be scanned images, which are not analysed."
        )
    return ParsedDocument("\n\n".join(pages), len(pages), offsets, warnings=warnings)


class _TextBuilder:
    """Accumulates blocks of text separated by blank lines, tracking headings."""

    def __init__(self) -> None:
        self.parts: list[str] = []
        self.length = 0
        self.sections: list[tuple[int, str]] = []

    def add_block(self, text: str, heading: bool = False) -> None:
        text = " ".join(text.split())
        if not text:
            return
        if self.parts:
            self.parts.append("\n\n")
            self.length += 2
        if heading:
            self.sections.append((self.length, text))
        self.parts.append(text)
        self.length += len(text)

    def add_lines(self, lines: list[str]) -> None:
        """A block whose line breaks are meaningful (table rows)."""
        lines = [" ".join(line.split()) for line in lines]
        lines = [line for line in lines if line.strip(" |")]
        if lines:
            if self.parts:
                self.parts.append("\n\n")
                self.length += 2
            block = "\n".join(lines)
            self.parts.append(block)
            self.length += len(block)

    def build(self, **extra) -> ParsedDocument:
        return ParsedDocument("".join(self.parts), section_offsets=self.sections, **extra)


class _HTMLTextExtractor(HTMLParser):
    _BLOCKS = {
        "p", "div", "li", "dt", "dd", "blockquote", "pre", "section", "article",
        "header", "footer", "main", "aside", "figcaption", "caption", "br", "hr",
        "ul", "ol", "dl", "table", "form", "address", "body",
    }
    _HEADINGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
    _SKIPPED = {"script", "style", "noscript", "template", "svg", "head", "nav"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.builder = _TextBuilder()
        self._buffer: list[str] = []
        self._skip_depth = 0
        self._heading = False
        self._rows: list[str] | None = None
        self._cells: list[str] | None = None

    def handle_starttag(self, tag, attrs):
        if tag in self._SKIPPED:
            self._skip_depth += 1
        elif self._skip_depth:
            return
        elif tag == "table":
            self._flush()
            self._rows = []
        elif tag == "tr" and self._rows is not None:
            self._cells = []
        elif tag in {"td", "th"} and self._cells is not None:
            self._buffer = []
        elif tag in self._HEADINGS:
            self._flush()
            self._heading = True
        elif tag in self._BLOCKS:
            self._flush()

    def handle_endtag(self, tag):
        if tag in self._SKIPPED:
            self._skip_depth = max(0, self._skip_depth - 1)
        elif self._skip_depth:
            return
        elif tag in {"td", "th"} and self._cells is not None:
            self._cells.append(" ".join("".join(self._buffer).split()))
            self._buffer = []
        elif tag == "tr" and self._rows is not None and self._cells is not None:
            self._rows.append(" | ".join(self._cells))
            self._cells = None
        elif tag == "table" and self._rows is not None:
            self.builder.add_lines(self._rows)
            self._rows = None
        elif tag in self._HEADINGS:
            self._flush(heading=True)
            self._heading = False
        elif tag in self._BLOCKS:
            self._flush()

    def handle_data(self, data):
        if not self._skip_depth:
            self._buffer.append(data)

    def _flush(self, heading: bool = False) -> None:
        if self._cells is not None:
            return  # inside a table cell: keep collecting
        self.builder.add_block("".join(self._buffer), heading=heading)
        self._buffer = []

    def close(self):
        super().close()
        self._flush()


def _parse_html(text: str) -> ParsedDocument:
    extractor = _HTMLTextExtractor()
    extractor.feed(text)
    extractor.close()
    return extractor.builder.build()


_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def _parse_docx(content: bytes) -> ParsedDocument:
    try:
        with zipfile.ZipFile(BytesIO(content)) as archive:
            root = ElementTree.fromstring(archive.read("word/document.xml"))
            heading_styles = _docx_heading_styles(archive)
    except (zipfile.BadZipFile, KeyError, ElementTree.ParseError) as error:
        raise ValueError("The DOCX file could not be parsed.") from error

    body = root.find(f"{_W}body")
    builder = _TextBuilder()
    for element in body if body is not None else []:
        if element.tag == f"{_W}p":
            builder.add_block(_docx_paragraph_text(element), heading=_is_heading(element, heading_styles))
        elif element.tag == f"{_W}tbl":
            rows = []
            for row in element.iter(f"{_W}tr"):
                cells = [
                    " ".join(_docx_paragraph_text(p) for p in cell.iter(f"{_W}p"))
                    for cell in row.iter(f"{_W}tc")
                ]
                rows.append(" | ".join(cells))
            builder.add_lines(rows)
    return builder.build()


def _docx_paragraph_text(paragraph) -> str:
    parts = []
    for node in paragraph.iter():
        if node.tag == f"{_W}t" and node.text:
            parts.append(node.text)
        elif node.tag == f"{_W}tab":
            parts.append(" ")
        elif node.tag in {f"{_W}br", f"{_W}cr"}:
            parts.append(" ")
    return "".join(parts)


def _docx_heading_styles(archive: zipfile.ZipFile) -> set[str]:
    """Style ids whose name is a heading or title (ids are localized, names are not)."""
    styles = {"Title"} | {f"Heading{level}" for level in range(1, 10)}
    try:
        root = ElementTree.fromstring(archive.read("word/styles.xml"))
    except (KeyError, ElementTree.ParseError):
        return styles
    for style in root.iter(f"{_W}style"):
        name = style.find(f"{_W}name")
        if name is not None and re.match(r"(heading \d|title)$", name.get(f"{_W}val", ""), re.I):
            styles.add(style.get(f"{_W}styleId", ""))
    return styles


def _is_heading(paragraph, heading_styles: set[str]) -> bool:
    properties = paragraph.find(f"{_W}pPr")
    if properties is None:
        return False
    style = properties.find(f"{_W}pStyle")
    if style is not None and style.get(f"{_W}val") in heading_styles:
        return True
    return properties.find(f"{_W}outlineLvl") is not None
