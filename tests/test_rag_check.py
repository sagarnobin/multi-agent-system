"""M3: the RAG health check."""

from studypilot.__main__ import main
from studypilot.rag.check import run_checks
from studypilot.rag.index import course_index


def test_all_six_checks_pass_on_a_healthy_index(synced, capsys):
    assert main(["rag-check"]) == 0
    assert capsys.readouterr().out.count("PASS") == 6


def test_a_missing_chunk_is_found(synced):
    course_index()._chunks.delete(ids=["gradient.md:p1:c0"])
    name, passed, detail = next(run_checks())
    assert (name, passed) == ("index matches the database", False)
    assert detail == "gradient.md: 0 stored, 1 expected"
    assert main(["rag-check"]) == 1


def test_an_empty_index_fails(fake_llm):
    results = {name: passed for name, passed, _ in run_checks()}
    assert not results["index matches the database"] and not results["retrieval works"]
