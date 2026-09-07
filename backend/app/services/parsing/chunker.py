"""Deterministic, provenance-preserving document chunking."""

from dataclasses import dataclass


@dataclass(frozen=True)
class TextChunk:
    """A text window with offsets into the parsed document."""

    sequence: int
    content: str
    start_offset: int
    end_offset: int


def chunk_text(text: str, max_characters: int = 1000, overlap: int = 100) -> list[TextChunk]:
    """Split text into bounded windows, preferring paragraph boundaries."""
    if max_characters <= 0:
        raise ValueError("max_characters must be positive.")
    if overlap < 0 or overlap >= max_characters:
        raise ValueError("overlap must be non-negative and smaller than max_characters.")
    if not text:
        return []

    chunks: list[TextChunk] = []
    start = 0
    sequence = 0
    while start < len(text):
        proposed_end = min(start + max_characters, len(text))
        end = proposed_end
        if proposed_end < len(text):
            boundary = text.rfind("\n\n", start, proposed_end)
            if boundary > start:
                end = boundary
        if end <= start:
            end = proposed_end

        content = text[start:end].strip()
        if content:
            content_start = start + len(text[start:end]) - len(text[start:end].lstrip())
            content_end = content_start + len(content)
            chunks.append(TextChunk(sequence, content, content_start, content_end))
            sequence += 1

        if end >= len(text):
            break
        start = max(end - overlap, start + 1)

    return chunks
