"""The vector index: course chunks in ChromaDB, embedded by `llm.embed`."""

from functools import lru_cache
from pathlib import Path

import chromadb

from studypilot import llm
from studypilot.config import settings
from studypilot.models import Chunk


class Hit(Chunk):
    """A search result with its cosine distance to the query."""

    distance: float


def coverage(hits: list[Hit]) -> float:
    """Return how well the best hit matches, from 0 to 1 (higher is better)."""
    if not hits:
        return 0.0
    return round(min(1.0, max(0.0, 1 - min(hit.distance for hit in hits))), 3)


class CourseIndex:
    """The `course_chunks` collection."""

    def __init__(self, path: Path) -> None:
        client = chromadb.PersistentClient(path, chromadb.config.Settings(anonymized_telemetry=False))
        self._chunks = client.get_or_create_collection(
            "course_chunks", metadata={"hnsw:space": "cosine"}, embedding_function=None
        )

    def replace_file(self, file: str, chunks: list[Chunk], vectors: list[list[float]]) -> None:
        """Store the chunks of a file in place of whatever was stored for it before."""
        self.delete_file(file)
        self._chunks.add(
            ids=[chunk.id for chunk in chunks],
            documents=[chunk.text for chunk in chunks],
            metadatas=[{"file": c.file, "page": c.page, "chunk": c.number} for c in chunks],
            embeddings=vectors,
        )

    def delete_file(self, file: str) -> None:
        """Remove every chunk of a file."""
        self._chunks.delete(where={"file": file})

    def search(self, query: str, k: int = settings.TOP_K, files: list[str] | None = None) -> list[Hit]:
        """Return the k chunks closest to the query, best first, optionally from some files only."""
        if not self._chunks.count():
            return []
        found = self._chunks.query(
            query_embeddings=llm.embed([settings.QUERY_PREFIX + query]),
            n_results=k,
            where={"file": {"$in": files}} if files else None,
        )
        rows = zip(found["documents"][0], found["metadatas"][0], found["distances"][0])
        return [
            Hit(file=meta["file"], page=meta["page"], number=meta["chunk"], text=text, distance=distance)
            for text, meta, distance in rows
        ]

    def has_chunk(self, chunk_id: str) -> bool:
        """Return whether a chunk with this ID is stored."""
        return bool(self._chunks.get(ids=[chunk_id], include=[])["ids"])

    def chunk_text(self, chunk_id: str) -> str:
        """Return the text of a chunk, or an empty string if it is no longer stored."""
        return next(iter(self._chunks.get(ids=[chunk_id], include=["documents"])["documents"]), "")

    def contents(self) -> list[tuple[str, dict, str, int]]:
        """Return (ID, metadata, text, vector length) of every chunk, for the health check."""
        rows = self._chunks.get(include=["documents", "metadatas", "embeddings"])
        sizes = [len(vector) for vector in rows["embeddings"]]
        return list(zip(rows["ids"], rows["metadatas"], rows["documents"], sizes))


@lru_cache(maxsize=1)
def _open(path: Path) -> CourseIndex:
    settings.ensure_dirs()
    return CourseIndex(path)


def course_index() -> CourseIndex:
    """Return the index of the current data folder, opened once."""
    return _open(settings.CHROMA_DIR)
