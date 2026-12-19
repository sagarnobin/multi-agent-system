"""RAG health check: is the index complete, citable and useful for search?"""

from collections import Counter
from collections.abc import Callable, Iterator

from studypilot import db, llm
from studypilot.config import settings
from studypilot.rag.index import course_index, coverage

MIN_TOPICS = 3
UNRELATED_QUERY = "photosynthesis in plants"
NOTHING = "nothing is indexed yet"


def _files() -> dict[str, int]:
    """Return the number of chunks recorded for each indexed file."""
    with db.connect() as connection:
        return {row["path"]: row["n_chunks"] for row in connection.execute("SELECT * FROM files ORDER BY path")}


def _topics(file: str) -> list[str]:
    with db.connect() as connection:
        rows = connection.execute("SELECT name FROM topics WHERE file = ? AND status = 'active' ORDER BY id", (file,))
        return [row["name"] for row in rows]


def _matches_database() -> tuple[bool, str]:
    expected = _files()
    stored = Counter(meta["file"] for _, meta, _, _ in course_index().contents())
    wrong = [
        f"{file}: {stored[file]} stored, {expected.get(file, 0)} expected"
        for file in sorted(expected.keys() | stored.keys())
        if stored[file] != expected.get(file, 0)
    ]
    if not expected and not stored:
        return False, NOTHING
    return not wrong, "; ".join(wrong) or f"{len(expected)} files, {stored.total()} chunks"


def _citable() -> tuple[bool, str]:
    contents = course_index().contents()
    bad = [i for i, meta, text, _ in contents if not (meta.get("file") and meta.get("page", 0) >= 1 and text.strip())]
    return bool(contents) and not bad, f"not citable: {bad[:3]}" if bad else f"{len(contents)} chunks with file and page"


def _embeddings_consistent() -> tuple[bool, str]:
    stored = {size for *_, size in course_index().contents()}
    fresh = len(llm.embed(["test"])[0])
    return stored == {fresh}, f"stored sizes {sorted(stored)}, model size {fresh}"


def _topics_exist() -> tuple[bool, str]:
    counts = {file: len(_topics(file)) for file in _files()}
    detail = ", ".join(f"{file}: {count} topics" for file, count in counts.items())
    return bool(counts) and min(counts.values()) >= MIN_TOPICS, detail or NOTHING


def _retrieval_works() -> tuple[bool, str]:
    passed, details = True, []
    for file in _files():
        topic = next(iter(_topics(file)), None)
        hits = course_index().search(topic) if topic else []
        found, score = any(hit.file == file for hit in hits), coverage(hits)
        passed &= found and score > settings.LOW_COVERAGE
        details.append(f"'{topic}' {'finds' if found else 'misses'} {file} (coverage {score})")
    return passed and bool(details), "; ".join(details) or NOTHING


def _unrelated_stays_low() -> tuple[bool, str]:
    score = coverage(course_index().search(UNRELATED_QUERY))
    return score < settings.LOW_COVERAGE, f"'{UNRELATED_QUERY}' has coverage {score}, limit {settings.LOW_COVERAGE}"


CHECKS: dict[str, Callable[[], tuple[bool, str]]] = {
    "index matches the database": _matches_database,
    "every chunk is citable": _citable,
    "embeddings are consistent": _embeddings_consistent,
    "topics exist": _topics_exist,
    "retrieval works": _retrieval_works,
    "unrelated queries stay low": _unrelated_stays_low,
}


def run_checks() -> Iterator[tuple[str, bool, str]]:
    """Yield (check name, passed, detail) for each of the six checks."""
    for name, check in CHECKS.items():
        try:
            yield name, *check()
        except llm.LLMError as error:
            yield name, False, str(error)
