"""Pages of text to overlapping chunks."""

import re

from studypilot.config import settings
from studypilot.models import Chunk

# Preferred places to cut, best first: paragraph, sentence, line, word.
BOUNDARIES = [re.compile(p) for p in (r"\n\n", r"[.!?:]\s", r"\n", r"\s")]


def _cut(text: str, start: int) -> int:
    """Return where the chunk that begins at `start` should end."""
    end = start + settings.CHUNK_SIZE
    if end >= len(text):
        return len(text)
    earliest = start + settings.CHUNK_SIZE // 2
    for boundary in BOUNDARIES:
        if cuts := [match.end() for match in boundary.finditer(text, earliest, end)]:
            return cuts[-1]
    return end


def _split(text: str) -> list[str]:
    pieces, start = [], 0
    while True:
        end = _cut(text, start)
        pieces.append(text[start:end].strip())
        if end >= len(text):
            return pieces
        overlap = end - settings.CHUNK_OVERLAP
        space = re.compile(r"\s").search(text, overlap, end - 1)  # begin the overlap at a whole word
        start = space.end() if space else overlap


def chunk_pages(file: str, pages: list[tuple[int, str]]) -> list[Chunk]:
    """Split pages into chunks; a chunk never crosses a page, so each has one page number."""
    return [
        Chunk(file=file, page=page, number=number, text=piece)
        for page, text in pages
        for number, piece in enumerate(filter(None, _split(text)))
    ]
