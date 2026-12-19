"""M3: text extraction and chunking."""

from studypilot.config import settings
from studypilot.rag.chunking import chunk_pages
from studypilot.rag.extract import _clean, _drop_repeated_edges, extract


def test_clean_keeps_paragraphs():
    assert _clean("a   b \n c\n\n\n\nd ") == "a b\nc\n\nd"


def test_headers_and_footers_are_dropped():
    words = ["alpha", "beta", "gamma", "delta"]
    pages = [f"My course\nPage {n}\n{w} one\n{w} two\nMy course in the body\n{w} three\n{w} four\n{w} five"
             for n, w in enumerate(words, start=1)]
    for word, page in zip(words, _drop_repeated_edges(pages)):
        assert page.startswith(f"{word} one") and page.endswith(f"{word} five")
        assert "My course in the body" in page and "Page" not in page


def test_text_files_are_page_one_and_empty_files_have_no_pages(tmp_path):
    (tmp_path / "a.txt").write_text("Hello", encoding="utf-8")
    (tmp_path / "b.md").write_text("  \n ", encoding="utf-8")
    assert extract(tmp_path / "a.txt") == [(1, "Hello")]
    assert extract(tmp_path / "b.md") == []


def test_chunks_fit_overlap_and_lose_nothing():
    text = " ".join(f"Sentence number {n} says something new." for n in range(120))
    chunks = chunk_pages("a.md", [(1, text), (2, "Short page.")])
    first = [chunk.text for chunk in chunks if chunk.page == 1]
    assert all(len(piece) <= settings.CHUNK_SIZE and piece.endswith(".") for piece in first)
    assert all(any(f"number {n} says" in piece for piece in first) for n in range(120))
    for before, after in zip(first, first[1:]):
        assert after[:60] in before
    assert chunks[-1].id == "a.md:p2:c0" and chunks[-1].text == "Short page."


def test_text_without_spaces_is_still_split():
    pieces = chunk_pages("a.md", [(1, "x" * 2000)])
    assert len(pieces) > 2 and all(len(p.text) <= settings.CHUNK_SIZE for p in pieces)
