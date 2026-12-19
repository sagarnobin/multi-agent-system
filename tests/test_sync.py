"""M3: incremental sync with fake embeddings and fixed topics."""

import logging

import pytest

from studypilot import db, llm
from studypilot.models import CHUNK_ID
from studypilot.rag.index import course_index, coverage
from studypilot.rag.sync import sync


def active_topics(file: str) -> list[str]:
    with db.connect() as connection:
        rows = connection.execute("SELECT name FROM topics WHERE file = ? AND status = 'active'", (file,))
        return [row["name"] for row in rows]


def test_first_sync_adds_then_nothing_changes(synced):
    with db.connect() as connection:
        assert connection.execute("SELECT COUNT(*) FROM files").fetchone()[0] == 2
    report = sync()
    assert report.unchanged == ["gradient.md", "metrics.txt"]
    assert not (report.added or report.updated or report.removed or report.chunks)
    contents = course_index().contents()
    assert contents and all(CHUNK_ID.fullmatch(i) and meta["page"] >= 1 for i, meta, _, _ in contents)


def test_edit_reindexes_and_reuses_topics(synced, monkeypatch):
    requests = []

    def chat_json(system, user, temperature):
        requests.append(user)
        names = ["Gradient descent", "Momentum", "Loss"]
        return {"topics": [{"name": name, "summary": "s"} for name in names]}

    monkeypatch.setattr(llm, "chat_json", chat_json)
    (synced / "gradient.md").write_text("Momentum speeds up gradient descent.", encoding="utf-8")
    report = sync()
    assert report.updated == ["gradient.md"] and report.unchanged == ["metrics.txt"]
    assert "'Learning rate'" in requests[0]
    assert sorted(active_topics("gradient.md")) == ["Gradient descent", "Loss", "Momentum"]
    assert course_index().search("momentum")[0].text == "Momentum speeds up gradient descent."


def test_delete_removes_chunks_and_archives_topics(synced):
    (synced / "gradient.md").unlink()
    assert sync().removed == ["gradient.md"]
    assert {meta["file"] for _, meta, _, _ in course_index().contents()} == {"metrics.txt"}
    assert active_topics("gradient.md") == []


def test_failure_leaves_the_file_for_the_next_sync(materials, monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(llm, "chat_json", lambda *_: {"topics": []})
        with pytest.raises(llm.LLMError):
            sync()
    assert sync().added == ["gradient.md", "metrics.txt"]


def test_unreadable_files_are_reported(materials):
    (materials / "broken.pdf").write_bytes(b"not a pdf")
    (materials / "empty.txt").write_text("", encoding="utf-8")
    (materials / "image.png").write_bytes(b"ignored")
    report = sync()
    assert report.unreadable == ["broken.pdf", "empty.txt"] and len(report.added) == 2


def test_search_filters_by_file_and_measures_coverage(synced):
    index = course_index()
    hits = index.search("gradient descent")
    assert hits[0].file == "gradient.md" and coverage(hits) > 0.5
    assert {hit.file for hit in index.search("gradient descent", files=["metrics.txt"])} == {"metrics.txt"}
    assert index.has_chunk("gradient.md:p1:c0") and not index.has_chunk("gradient.md:p9:c0")
    assert coverage([]) == 0


def test_progress_messages_appear_in_order(materials, caplog):
    caplog.set_level(logging.INFO)
    sync()
    log = "\n".join(record.getMessage() for record in caplog.records)
    stages = ["extracting text", "chunking", "embedding 1 chunks", "embedding batch 1/1", "storing", "extracting topics"]
    expected = ["Scanning materials/: 2 files (2 new"]
    expected += [f"{file}: {stage}" for file in ("gradient.md", "metrics.txt") for stage in stages]
    expected += ["Finished in", "Running RAG health check", "PASS  index matches"]
    positions = [log.index(text) for text in expected]
    assert positions == sorted(positions)
