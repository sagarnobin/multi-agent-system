"""M2: mastery and weak topics."""

import pytest

from studypilot import db
from studypilot.progress import all_progress, topic_mastery


@pytest.fixture
def add_scores():
    """Return a function that stores an active topic with its answers, oldest first."""

    def add(topic: str, *scores: float) -> None:
        with db.connect() as connection:
            connection.execute("INSERT OR IGNORE INTO quizzes VALUES ('QZ', 'now', 'completed', 1, 1)")
            connection.execute("INSERT INTO topics (name, summary, file) VALUES (?, 's', 'f')", (topic,))
            for n, score in enumerate(scores):
                connection.execute(
                    "INSERT INTO answers VALUES (?, 'QZ', ?, 'mcq', ?, NULL, 0, '2026-12-19T10:00:00')",
                    (f"{topic}-{n}", topic, score),
                )

    return add


def test_mastery_uses_the_last_five_answers(add_scores):
    add_scores("Gradient descent", 0, 0, 1, 0.5, 1, 0, 1)
    result = topic_mastery("gradient descent")
    assert result["formula"] == "0.70 = (1 + 0.5 + 1 + 0 + 1) / 5"
    assert (result["mastery"], result["status"], result["weak"]) == (0.7, "good", False)


def test_weakest_first_and_untested_counts_as_weak(add_scores):
    add_scores("Good", 1, 1)
    add_scores("Untested")
    add_scores("Bad", 0.5, 0)
    progress = all_progress()
    assert [(p["topic"], p["status"], p["weak"]) for p in progress] == [
        ("Bad", "weak", True), ("Untested", "not tested", True), ("Good", "good", False),
    ]


def test_archived_topics_are_left_out(add_scores):
    add_scores("Old", 1)
    with db.connect() as connection:
        connection.execute("UPDATE topics SET status = 'archived'")
    assert all_progress() == []
