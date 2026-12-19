"""M7: the command line, above all what `reset` deletes and what it keeps."""

import subprocess

import httpx
import pytest

from studypilot import db, quiz_store
from studypilot.__main__ import main
from studypilot.models import QuestionDraft
from studypilot.progress import active_topics


def count(table: str) -> int:
    with db.connect() as connection:
        return connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


@pytest.fixture
def quiz(synced, mcq):
    """A synced course with one saved quiz."""
    return quiz_store.create([QuestionDraft(**mcq)], ["Gradient descent"])


def test_reset_needs_the_exact_word(quiz, monkeypatch):
    monkeypatch.setattr("builtins.input", lambda _: "yes")
    assert main(["reset"]) == 1
    assert quiz_store.load(quiz.quiz_id) == quiz


def test_reset_keeps_the_index_and_topics(quiz, monkeypatch):
    monkeypatch.setattr("builtins.input", lambda _: "RESET")
    assert main(["reset"]) == 0
    assert count("quizzes") == 0 and count("files") == 2 and len(active_topics()) == 6
    with pytest.raises(quiz_store.QuizNotFound):
        quiz_store.load(quiz.quiz_id)


def test_reset_all_also_deletes_topics_and_sessions(isolated_settings, monkeypatch):
    db.init()
    isolated_settings.SESSIONS_DB.write_text("chat")
    (isolated_settings.CHROMA_DIR / "index").write_text("vectors")
    monkeypatch.setattr("builtins.input", lambda _: "RESET")
    assert main(["reset", "--all"]) == 0
    assert list(isolated_settings.DATA_DIR.rglob("*")) == [isolated_settings.QUIZ_DIR]


def test_sync_command(materials, capsys):
    assert main(["sync"]) == 0
    assert "2 added" in capsys.readouterr().out


def test_web_needs_a_key_and_uses_the_sqlite_store(isolated_settings, monkeypatch):
    commands = []

    def run(command, **kwargs):
        commands.append(command)
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(subprocess, "run", run)
    assert main(["web"]) == 1 and not commands
    object.__setattr__(isolated_settings, "LEHMUS_API_KEY", "top-secret")
    assert main(["web"]) == 0
    assert commands[0][-1].startswith("sqlite:///") and commands[0][-1].endswith("/sessions.db")
    assert not any("top-secret" in part for part in commands[0])


def test_the_tests_cannot_reach_the_network():
    with pytest.raises(AssertionError, match="tried to reach"):
        httpx.get("http://192.0.2.1", timeout=2)
