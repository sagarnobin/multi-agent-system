"""M4: the quiz tools, from saving a quiz to disputing a grade."""

import json
from types import SimpleNamespace

import pytest

from studypilot import db, quiz_store
from studypilot.tools import quiz as tools

SECRETS = ("model_answer", "key_points", "correct_option")
GRADE = {"score": 0.5, "verdict": "partial", "feedback": "Good start.", "covered": ["a"], "missed": ["b"]}


@pytest.fixture
def context(synced):
    """A fake ToolContext over a synced course."""
    return SimpleNamespace(state={})


@pytest.fixture
def start(context, mcq, short):
    """Return a function that saves a quiz (by default one mcq, one short) and returns its question IDs."""

    def save(*drafts) -> list[str]:
        result = tools.save_quiz(list(drafts or (mcq, short)), ["Gradient descent"], context)
        assert result["status"] == "ok", result
        assert not any(secret in json.dumps(result) for secret in SECRETS)
        return [question.id for question in quiz_store.load(result["quiz_id"]).questions]

    return save


def test_save_quiz_sets_the_state(start, context):
    ids = start()
    assert context.state == {"active_quiz_id": ids[0].rpartition("-Q")[0], "quiz_cursor": 1}


def test_save_quiz_rejects_bad_input(context, mcq):
    def message(*questions, topics=("Gradient descent",)):
        result = tools.save_quiz(list(questions), list(topics), context)
        assert result["status"] == "error"
        return result["message"]

    assert "1 to 20" in message() and "1 to 20" in message(*[mcq] * 21)
    problems = message(mcq | {"topic": "Optimisation"}, mcq, mcq | {"options": {"A": "x"}})
    assert "Question 1" in problems and "Question 3" in problems and "Question 2" not in problems
    assert "not a course topic" in message(mcq | {"topic": "Optimisation"})
    assert "not a course topic" in message(mcq, topics=["Optimisation"])
    assert "no chunk" in message(mcq | {"basis": "course", "source": {"chunk_id": "gradient.md:p1:c9"}})
    assert not context.state


def test_topic_names_are_normalised(start, mcq):
    ids = start(mcq | {"topic": "gradient DESCENT"})
    assert quiz_store.question(ids[0])[1].topic == "Gradient descent"


def test_second_quiz_is_refused_while_one_is_active(start, context, mcq):
    start()
    assert "still active" in tools.save_quiz([mcq], ["Gradient descent"], context)["message"]


@pytest.mark.parametrize(
    ("answer", "score"),
    [("B", 0), ("C", 1), ("c", 1), ("option c", 1), ("(C)", 1), ("My answer is C.", 1), ("C) It diverges", 1),
     ("it diverges", 1), ("  ", 0)],
)
def test_mcq_is_scored_in_code(start, context, mcq, answer, score):
    result = tools.submit_answer(start(mcq)[0], answer, context)
    assert (result["graded"], result["score"], result["correct_option"]) == (True, score, "C")
    assert result["next"]["summary"]["score"] == score
    assert bool(result["next"]["summary"]["review"]) == (score == 0)


@pytest.mark.parametrize("answer", ["E", "a large rate is bad", "no idea"])
def test_unclear_mcq_answer_is_not_scored(start, context, mcq, answer):
    ids = start(mcq)
    assert "A, B, C or D" in tools.submit_answer(ids[0], answer, context)["message"]
    assert quiz_store.question(ids[0])[1].response is None


def test_whole_quiz(start, context):
    first, second = start()
    assert "current question" in tools.submit_answer(second, "x", context)["message"]
    result = tools.submit_answer(first, "C", context)
    assert result["next"]["question"]["id"] == second and context.state["quiz_cursor"] == 2
    assert not any(secret in json.dumps(result["next"]) for secret in SECRETS)

    assert "submit_answer first" in tools.record_result(second, **GRADE, tool_context=context)["message"]
    assert "not answered" in tools.get_answer_key(second)["message"]
    pending = tools.submit_answer(second, "Uphill is bad", context)
    assert pending["needs_grading"] and not any(secret in json.dumps(pending) for secret in SECRETS)
    assert "already has an answer" in tools.submit_answer(second, "again", context)["message"]
    key = tools.get_answer_key(second)
    assert key["student_answer"] == "Uphill is bad" and len(key["key_points"]) == 2 and key["current_grade"] is None

    assert "less than or equal" in tools.record_result(second, **GRADE | {"score": 2}, tool_context=context)["message"]
    summary = tools.record_result(second, **GRADE, tool_context=context)["next"]["summary"]
    assert summary == {"score": 0.75, "by_topic": {"Gradient descent": 0.75}, "review": ["b"]}
    assert context.state == {"active_quiz_id": None, "quiz_cursor": None}
    assert quiz_store.load(first.rpartition("-Q")[0]).status == "completed"


def test_empty_short_answer_is_skipped_without_grading(start, context, short):
    result = tools.submit_answer(start(short)[0], "", context)
    assert (result["graded"], result["score"], result["verdict"]) == (True, 0, "incorrect")


def test_pause_and_resume_return_the_same_question(start, context):
    first, second = start()
    expected = tools.submit_answer(first, "C", context)["next"]
    assert tools.set_quiz_status("pause", context)["quiz_status"] == "paused"
    assert "No quiz is active" in tools.submit_answer(second, "x", context)["message"]
    new_session = SimpleNamespace(state={})
    resumed = tools.set_quiz_status("resume", new_session)
    assert resumed["next"] == expected and resumed["waiting_for_grade"] is False
    assert not any(secret in json.dumps(resumed) for secret in SECRETS)


def test_resume_with_an_ungraded_answer_says_so(start, context, short):
    question_id = start(short)[0]
    tools.submit_answer(question_id, "Uphill", context)
    tools.set_quiz_status("pause", context)
    assert tools.set_quiz_status("resume", context)["waiting_for_grade"] is True
    assert tools.record_result(question_id, **GRADE, tool_context=context)["status"] == "ok"


def test_abandon_and_invalid_actions(start, context, mcq):
    start()
    assert "must be" in tools.set_quiz_status("delete", context)["message"]
    assert tools.set_quiz_status("abandon", context)["quiz_status"] == "abandoned"
    assert "no quiz to resume" in tools.set_quiz_status("resume", context)["message"]
    start(mcq)


def test_one_dispute_per_question(start, context, short):
    question_id = start(short)[0]
    dispute = {"decision": "revised", "new_score": 1.0, "reason": "Same meaning.", "argument": "I said downhill."}
    assert "no grade" in tools.revise_result(question_id, **dispute)["message"]
    tools.submit_answer(question_id, "Uphill", context)
    tools.record_result(question_id, **GRADE, tool_context=context)
    result = tools.revise_result(question_id, **dispute)
    assert (result["old_score"], result["new_score"], result["quiz_score"]) == (0.5, 1, 1)
    assert "already disputed" in tools.revise_result(question_id, **dispute)["message"]
    with db.connect() as connection:
        row = connection.execute("SELECT * FROM answers").fetchone()
    assert (row["score"], row["original_score"], row["disputed"]) == (1, 0.5, 1)
    assert tools.get_answer_key(question_id)["current_grade"]["verdict"] == "correct"


def test_upheld_dispute_keeps_the_score(start, context, mcq):
    question_id = start(mcq)[0]
    tools.submit_answer(question_id, "A", context)
    result = tools.revise_result(question_id, "upheld", 1.0, "Still wrong.", "But I meant C!")
    assert result["new_score"] == 0


def test_history_shows_mistakes_but_no_open_answers(start, context, mcq, short):
    first, _ = start()
    tools.submit_answer(first, "A", context)
    history = tools.get_quiz_history()
    quiz = history["quizzes"][0]
    assert history["resumable"] == quiz["quiz_id"] and quiz["score"] is None
    assert [m["your_answer"] for m in quiz["mistakes"]] == ["A"]
    assert short["model_answer"] not in json.dumps(history)
