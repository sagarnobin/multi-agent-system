"""Shared fixtures: no test touches the network, the API key or the student's data."""

import re
import socket
import zlib

import pytest

from studypilot import llm
from studypilot.config import settings

GRADIENT_NOTES = """# Gradient descent

Gradient descent lowers a loss step by step. Each gradient descent step moves against the gradient.

The learning rate sets the step size. A learning rate that is too large makes gradient descent diverge.
"""
METRICS_NOTES = """# Evaluation metrics

Precision counts correct positives among predicted positives. Recall counts the positives that were found.

Evaluation metrics such as precision and recall matter when classes are imbalanced. Evaluation metrics differ.
"""
TOPICS = {
    "gradient.md": ["Gradient descent", "Learning rate", "Loss"],
    "metrics.txt": ["Evaluation metrics", "Precision", "Recall"],
}


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """Fail any test that tries to leave this computer."""
    connect = socket.socket.connect

    def local_only(self, address):
        if isinstance(address, tuple) and address[0] not in ("127.0.0.1", "::1", "localhost"):
            raise AssertionError(f"a test tried to reach {address[0]}")
        return connect(self, address)

    monkeypatch.setattr(socket.socket, "connect", local_only)


@pytest.fixture(autouse=True)
def isolated_settings(tmp_path):
    """Point the data and materials folders at a temporary folder and blank the key."""
    changes = {
        "DATA_DIR": tmp_path / "data",
        "MATERIALS_DIR": tmp_path / "materials",
        "LEHMUS_API_KEY": "",
        "LOW_COVERAGE": 0.5,  # fits fake_embed, not the real model
    }
    original = {name: getattr(settings, name) for name in changes}
    changes["MATERIALS_DIR"].mkdir()
    for name, value in changes.items():
        object.__setattr__(settings, name, value)  # the dataclass is frozen on purpose
    yield settings
    for name, value in original.items():
        object.__setattr__(settings, name, value)


@pytest.fixture
def mcq() -> dict:
    """A valid multiple-choice draft about a related idea."""
    return {
        "topic": "Gradient descent", "type": "mcq", "basis": "related",
        "question": "What happens if the learning rate is far too large?",
        "options": {"A": "Nothing", "B": "It is slow", "C": "It diverges", "D": "It stops"},
        "correct_option": "C",
        "model_answer": "Steps overshoot the minimum.",
        "key_points": ["overshoots the minimum"],
        "source": None,
    }


@pytest.fixture
def short() -> dict:
    """A valid short-answer draft about a related idea."""
    return {
        "topic": "Gradient descent", "type": "short", "basis": "related",
        "question": "Why move against the gradient?",
        "options": None, "correct_option": None,
        "model_answer": "The gradient points uphill, and we want a lower loss.",
        "key_points": ["gradient points uphill", "the goal is a lower loss"],
        "source": None,
    }


def fake_embed(texts: list[str]) -> list[list[float]]:
    """Deterministic vectors: texts that share words get similar vectors."""
    vectors = []
    for text in texts:
        vector = [0.0] * 512
        vector[0] = 0.01  # never all zeros
        text = text.removeprefix(settings.QUERY_PREFIX).removeprefix(settings.PASSAGE_PREFIX)
        for word in re.findall(r"[a-z]{4,}", text.lower()):
            vector[zlib.crc32(word.encode()) % 512] += 1
        vectors.append(vector)
    return vectors


def fake_chat_json(system: str, user: str, temperature: float) -> dict:
    """Fixed topics for the file named in the request."""
    file = re.search(r"File: (.+)", user)[1]
    return {"topics": [{"name": name, "summary": f"About {name}."} for name in TOPICS[file]]}


@pytest.fixture
def fake_llm(monkeypatch):
    """Replace the model and embedding calls by fakes."""
    monkeypatch.setattr(llm, "embed", fake_embed)
    monkeypatch.setattr(llm, "chat_json", fake_chat_json)


@pytest.fixture
def materials(fake_llm, isolated_settings):
    """A materials folder with two small course files, not synced yet."""
    folder = isolated_settings.MATERIALS_DIR
    (folder / "gradient.md").write_text(GRADIENT_NOTES, encoding="utf-8")
    (folder / "metrics.txt").write_text(METRICS_NOTES, encoding="utf-8")
    return folder


@pytest.fixture
def synced(materials):
    """The same folder, synced into the index."""
    from studypilot.rag.sync import sync

    sync()
    return materials
