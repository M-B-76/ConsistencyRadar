import pytest

from app.services.parsing.chunker import chunk_text


def test_chunker_preserves_order_and_offsets() -> None:
    text = "First paragraph.\n\nSecond paragraph."

    chunks = chunk_text(text, max_characters=20, overlap=0)

    assert [chunk.sequence for chunk in chunks] == [0, 1]
    assert [text[chunk.start_offset : chunk.end_offset] for chunk in chunks] == [
        chunk.content for chunk in chunks
    ]


@pytest.mark.parametrize(
    ("max_characters", "overlap"),
    [(0, 0), (10, 10), (10, 11)],
)
def test_chunker_rejects_invalid_configuration(max_characters: int, overlap: int) -> None:
    with pytest.raises(ValueError):
        chunk_text("content", max_characters, overlap)
