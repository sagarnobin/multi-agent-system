"""Course files to pages of clean text."""

import re
from collections import Counter
from pathlib import Path

from pypdf import PdfReader

FILE_TYPES = (".pdf", ".md", ".txt")
EDGE_LINES = 3  # headers and footers are looked for in this many lines at each end of a page


def _clean(text: str) -> str:
    """Collapse repeated spaces and blank lines, keeping line and paragraph breaks."""
    text = re.sub(r"[^\S\n]+", " ", text)
    return re.sub(r"\n{2,}", "\n\n", re.sub(r" ?\n ?", "\n", text)).strip()


def _drop_repeated_edges(pages: list[str]) -> list[str]:
    """Remove header and footer lines: those that recur on most pages, page numbers aside."""

    def edges(lines: list[str]) -> set[int]:
        return {i for i in range(len(lines)) if i < EDGE_LINES or i >= len(lines) - EDGE_LINES}

    def key(line: str) -> str:
        return re.sub(r"\d+", "#", line)

    split = [page.split("\n") for page in pages]
    counts = Counter(k for lines in split for k in {key(lines[i]) for i in edges(lines)} if k)
    repeated = {k for k, count in counts.items() if count > 2 and count > len(pages) / 2}
    return [
        "\n".join(line for i, line in enumerate(lines) if i not in edges(lines) or key(line) not in repeated).strip()
        for lines in split
    ]


def extract(path: Path) -> list[tuple[int, str]]:
    """Return (page number, text) for every page with text; text files are one page."""
    if path.suffix.lower() == ".pdf":
        pages = _drop_repeated_edges([_clean(page.extract_text()) for page in PdfReader(path).pages])
    else:
        pages = [_clean(path.read_text(encoding="utf-8", errors="replace"))]
    return [(number, text) for number, text in enumerate(pages, start=1) if text]
