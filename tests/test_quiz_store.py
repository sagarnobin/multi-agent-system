"""M2: database schema and quiz files."""

import sqlite3

import pytest

from studypilot import db, quiz_store
from studypilot.models import QuestionDraft, Response


def test_schema():
    db.init()
    db.init()  # harmless the second time
    with db.connect() as connection:
        rows = connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        assert {row["name"] for row in rows} == {"files", "topics", "quizzes", "answers", "plans"}


def test_connection_rolls_back_and_enforces_foreign_keys():
    with pytest.raises(sqlite3.IntegrityError), db.connect() as connection:
        connection.execute("INSERT INTO files VALUES ('a', 'b', 1, 'now')")
        connection.execute("INSERT INTO answers VALUES ('q', 'no-quiz', 't', 'mcq', 1, NULL, 0, 'now')")
    with db.connect() as connection:
        assert not connection.execute("SELECT * FROM files").fetchall()


def test_quiz_round_trip(mcq, short):
    quiz = quiz_store.create([QuestionDraft(**mcq), QuestionDraft(**short)], ["Gradient descent"])
    assert [q.id for q in quiz.questions] == [f"{quiz.quiz_id}-Q01", f"{quiz.quiz_id}-Q02"]
    assert quiz_store.load(quiz.quiz_id) == quiz

    for question, score in zip(quiz.questions, (1, 0.5)):
        question.response = Response(answer="x", score=score, verdict="partial")
    quiz.status = "completed"
    quiz_store.save(quiz)
    with db.connect() as connection:
        rows = connection.execute("SELECT * FROM quizzes").fetchall()
    assert [(row["status"], row["n_questions"], row["score"]) for row in rows] == [("completed", 2, 0.75)]


def test_next_question_is_the_first_ungraded_one(mcq, short):
    quiz = quiz_store.create([QuestionDraft(**mcq), QuestionDraft(**short)], [])
    quiz.questions[0].response = Response(answer="C", score=1, verdict="correct")
    quiz.questions[1].response = Response(answer="pending")
    assert quiz.next_question.number == 2 and quiz.score is None


def test_ids_are_unique_and_checked(mcq):
    quizzes = [quiz_store.create([QuestionDraft(**mcq)], []) for _ in range(3)]
    assert len({quiz.quiz_id for quiz in quizzes}) == 3
    assert quiz_store.question(quizzes[0].questions[0].id)[1] == quizzes[0].questions[0]
    for bad in ("../secret-Q01", "QZ-20000101-000000-Q01", f"{quizzes[0].quiz_id}-Q09", ""):
        with pytest.raises(quiz_store.QuizNotFound):
            quiz_store.question(bad)
