"""Quizzes on disk: one JSON file each, plus a row in the `quizzes` table."""

import re
from datetime import datetime, timedelta
from pathlib import Path

from studypilot import db
from studypilot.config import settings
from studypilot.models import Question, QuestionDraft, Quiz, now

QUIZ_ID = re.compile(r"QZ-\d{8}-\d{6}")


class QuizNotFound(LookupError):
    """There is no quiz or question with the given ID."""


def _path(quiz_id: str) -> Path:
    if not QUIZ_ID.fullmatch(quiz_id):
        raise QuizNotFound(f"'{quiz_id}' is not a valid quiz ID")
    return settings.QUIZ_DIR / f"{quiz_id}.json"


def new_quiz_id() -> str:
    """Return an unused quiz ID based on the current time."""
    moment = datetime.now()
    while _path(quiz_id := f"QZ-{moment:%Y%m%d-%H%M%S}").exists():
        moment += timedelta(seconds=1)
    return quiz_id


def create(drafts: list[QuestionDraft], topics: list[str]) -> Quiz:
    """Number the drafts, save them as a new quiz and return it."""
    quiz_id = new_quiz_id()
    questions = [
        Question(**draft.model_dump(), id=f"{quiz_id}-Q{number:02d}", number=number)
        for number, draft in enumerate(drafts, start=1)
    ]
    quiz = Quiz(quiz_id=quiz_id, created_at=now(), topics=topics, questions=questions)
    save(quiz)
    return quiz


def load(quiz_id: str) -> Quiz:
    """Read a quiz from its file."""
    path = _path(quiz_id)
    if not path.exists():
        raise QuizNotFound(f"There is no quiz {quiz_id}")
    return Quiz.model_validate_json(path.read_text(encoding="utf-8"))


def save(quiz: Quiz) -> None:
    """Write a quiz to its file and bring its database row up to date."""
    settings.ensure_dirs()
    path = _path(quiz.quiz_id)
    draft = path.with_suffix(".tmp")
    draft.write_text(quiz.model_dump_json(indent=2), encoding="utf-8")
    draft.replace(path)  # atomic, so a crash never leaves half a quiz
    with db.connect() as connection:
        connection.execute(
            "INSERT INTO quizzes VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT (quiz_id) DO UPDATE SET status = excluded.status, score = excluded.score",
            (quiz.quiz_id, quiz.created_at, quiz.status, len(quiz.questions), quiz.score),
        )


def question(question_id: str) -> tuple[Quiz, Question]:
    """Return a question together with the quiz it belongs to."""
    quiz = load(question_id.rpartition("-Q")[0])
    for item in quiz.questions:
        if item.id == question_id:
            return quiz, item
    raise QuizNotFound(f"There is no question {question_id}")


def public_view(question: Question) -> dict:
    """Return the part of a question that a student may see before answering."""
    return question.model_dump(include={"id", "number", "topic", "type", "question", "options"})


def latest_resumable() -> str | None:
    """Return the ID of the most recent unfinished quiz, or None."""
    with db.connect() as connection:
        row = connection.execute(
            "SELECT quiz_id FROM quizzes WHERE status IN ('paused', 'in_progress') ORDER BY quiz_id DESC LIMIT 1"
        ).fetchone()
    return row["quiz_id"] if row else None
