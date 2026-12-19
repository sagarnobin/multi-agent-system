"""Incremental sync of the materials folder into the index, the database and the topics."""

import hashlib
import logging
import time
from dataclasses import dataclass, field
from pathlib import Path

from pydantic import ValidationError
from pypdf.errors import PyPdfError

from studypilot import db, llm, prompts
from studypilot.config import settings
from studypilot.models import Chunk, Topic, TopicList, now
from studypilot.rag.check import run_checks
from studypilot.rag.chunking import chunk_pages
from studypilot.rag.extract import FILE_TYPES, extract
from studypilot.rag.index import course_index

log = logging.getLogger(__name__)


@dataclass
class SyncReport:
    """What a sync did: file names per outcome, new chunks, new topics, failed health checks."""

    added: list[str] = field(default_factory=list)
    updated: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    unchanged: list[str] = field(default_factory=list)
    unreadable: list[str] = field(default_factory=list)
    chunks: int = 0
    topics: list[str] = field(default_factory=list)
    failed_checks: list[str] = field(default_factory=list)

    @property
    def message(self) -> str:
        """One line that sums up the sync."""
        text = (
            f"{len(self.added)} added, {len(self.updated)} updated, {len(self.removed)} removed, "
            f"{len(self.unchanged)} unchanged; {self.chunks} chunks and {len(self.topics)} topics indexed."
        )
        if self.unreadable:
            text += f" No readable text in: {', '.join(self.unreadable)}."
        if self.failed_checks:
            text += f" Health check problems: {', '.join(self.failed_checks)}."
        return text


def _embed(name: str, chunks: list[Chunk]) -> list[list[float]]:
    """Embed chunks batch by batch, so that the log shows how far it has got."""
    size = settings.EMBED_BATCH
    batches = [chunks[start : start + size] for start in range(0, len(chunks), size)]
    log.info("[sync] %s: embedding %d chunks...", name, len(chunks))
    vectors = []
    for number, batch in enumerate(batches, start=1):
        vectors += llm.embed([settings.PASSAGE_PREFIX + chunk.text for chunk in batch])
        log.info("[sync] %s: embedding batch %d/%d... done", name, number, len(batches))
    return vectors


def _extract_topics(name: str, text: str) -> list[Topic]:
    """Ask the model for the key topics, offering the file's earlier topic names for reuse."""
    with db.connect() as connection:
        earlier = [row["name"] for row in connection.execute("SELECT name FROM topics WHERE file = ?", (name,))]
    request = f"File: {name}\nEarlier topic names: {earlier}\n\nText:\n{text[: settings.TOPIC_TEXT_CHARS]}"
    reply = llm.chat_json(prompts.load("topic_extraction"), request, settings.AGENT_TEMPERATURE)
    try:
        return TopicList.model_validate(reply).topics[: settings.TOPIC_MAX]
    except ValidationError as error:
        raise llm.LLMError(f"Topic extraction for {name} returned unusable topics") from error


def _archive_topics(connection, name: str) -> None:
    connection.execute("UPDATE topics SET status = 'archived' WHERE file = ?", (name,))


def _index_file(name: str, digest: str, chunks: list[Chunk], text: str) -> list[str]:
    """Embed, store and extract topics for one file; return its topic names."""
    vectors = _embed(name, chunks)
    course_index().replace_file(name, chunks, vectors)
    log.info("[sync] %s: storing in vector index... done", name)
    topics = _extract_topics(name, text)
    log.info("[sync] %s: extracting topics... %d topics", name, len(topics))
    # The files row is written last and together with the topics: if anything above
    # fails, the file still counts as not indexed and the next sync tries it again.
    with db.connect() as connection:
        _archive_topics(connection, name)
        connection.executemany(
            "INSERT INTO topics (name, summary, file) VALUES (?, ?, ?) "
            "ON CONFLICT (name, file) DO UPDATE SET summary = excluded.summary, status = 'active'",
            [(topic.name, topic.summary, name) for topic in topics],
        )
        connection.execute("INSERT OR REPLACE INTO files VALUES (?, ?, ?, ?)", (name, digest, len(chunks), now()))
    return [topic.name for topic in topics]


def _remove_file(name: str) -> None:
    course_index().delete_file(name)
    with db.connect() as connection:
        _archive_topics(connection, name)
        connection.execute("DELETE FROM files WHERE path = ?", (name,))


def _read(path: Path) -> list[tuple[int, str]]:
    try:
        return extract(path)
    except (PyPdfError, OSError) as error:
        log.warning("[sync] %s: cannot be read (%s)", path.name, error)
        return []


def sync() -> SyncReport:
    """Bring the index, database and topics in line with the materials folder."""
    started = time.monotonic()
    report = SyncReport()
    paths = sorted(p for p in settings.MATERIALS_DIR.glob("*") if p.suffix.lower() in FILE_TYPES)
    digests = {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in paths}
    with db.connect() as connection:
        known = {row["path"]: row["sha256"] for row in connection.execute("SELECT path, sha256 FROM files")}

    report.unchanged = [name for name, digest in digests.items() if known.get(name) == digest]
    report.removed = sorted(known.keys() - digests.keys())
    changed = [path for path in paths if path.name not in report.unchanged]
    n_new = sum(path.name not in known for path in changed)
    log.info(
        "[sync] Scanning %s/: %d files (%d new, %d changed, %d removed, %d unchanged)",
        settings.MATERIALS_DIR.name, len(paths), n_new, len(changed) - n_new, len(report.removed), len(report.unchanged),
    )

    for name in report.removed:
        _remove_file(name)
        log.info("[sync] %s: removed from the index", name)
    for path in changed:
        name = path.name
        pages = _read(path)
        log.info("[sync] %s: extracting text... %d pages", name, len(pages))
        chunks = chunk_pages(name, pages)
        if not chunks:
            _remove_file(name)
            report.unreadable.append(name)
            log.warning("[sync] %s: no readable text, skipped", name)
            continue
        log.info("[sync] %s: chunking... %d chunks", name, len(chunks))
        report.topics += _index_file(name, digests[name], chunks, "\n\n".join(text for _, text in pages))
        report.chunks += len(chunks)
        (report.updated if name in known else report.added).append(name)

    log.info(
        "[sync] Finished in %.0f s: %d files indexed, %d chunks, %d topics.",
        time.monotonic() - started, len(report.added) + len(report.updated), report.chunks, len(report.topics),
    )
    if report.added or report.updated or report.removed:
        log.info("[sync] Running RAG health check...")
        for check, passed, detail in run_checks():
            log.info("[sync] %s  %s: %s", "PASS" if passed else "FAIL", check, detail)
            if not passed:
                report.failed_checks.append(check)
    return report
