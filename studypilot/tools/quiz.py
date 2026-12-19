"""Tools that create, run, grade and look back at quizzes.

Only `get_answer_key` returns the key of a question that is still open; every other
tool shows open questions through `quiz_store.public_view`.
"""

import re

from google.adk.tools.tool_context import ToolContext
from pydantic import ValidationError

from studypilot import db, quiz_store
from studypilot.config import settings
from studypilot.models import Dispute, Grade, Question, QuestionDraft, Quiz, Response, verdict_for
from studypilot.rag.index import course_index
from studypilot.tools import ToolError, explain, find_topic, ok, tool

# "c", "C.", "option c", "my answer is (C)" or "C) It diverges"
LETTER = re.compile(r"\W*(?:(?:my|the|answer|option|choice|is|it's|its)\W+)*([a-d])(?:\W*|[).:]\s.*)", re.I | re.S)


def _set_active(context: ToolContext, quiz: Quiz | None) -> None:
    """Keep only the quiz ID and the number of the next question in the session state."""
    question = quiz.next_question if quiz else None
    context.state["active_quiz_id"] = quiz.quiz_id if question else None
    context.state["quiz_cursor"] = question.number if question else None


def _active_quiz(context: ToolContext) -> Quiz | None:
    quiz_id = context.state.get("active_quiz_id")
    quiz = quiz_store.load(quiz_id) if quiz_id else None
    return quiz if quiz and quiz.status == "in_progress" else None


def _current(context: ToolContext, question_id: str) -> tuple[Quiz, Question]:
    """Return the active quiz and its current question, which must be the given one."""
    quiz = _active_quiz(context)
    if not quiz:
        raise ToolError("No quiz is active. Resume one with set_quiz_status('resume') or create one with save_quiz.")
    question = quiz.next_question
    if question.id != question_id:
        raise ToolError(f"The current question is {question.id} (number {question.number}), not {question_id}.")
    return quiz, question


def _summary(quiz: Quiz) -> dict:
    by_topic: dict[str, list[float]] = {}
    for question in quiz.questions:
        by_topic.setdefault(question.topic, []).append(question.response.score)
    return {
        "score": quiz.score,
        "by_topic": {topic: round(sum(scores) / len(scores), 2) for topic, scores in by_topic.items()},
        "review": [point for question in quiz.questions for point in question.response.missed],
    }


def _next(quiz: Quiz) -> dict:
    """Return the next question, as the student may see it, or the summary of a finished quiz."""
    if question := quiz.next_question:
        return {"question": quiz_store.public_view(question), "n_questions": len(quiz.questions)}
    return {"summary": _summary(quiz)}


def _record(context: ToolContext, quiz: Quiz, question: Question, answer: str, grade: Grade) -> dict:
    """Store a graded answer, move on, and return what comes next."""
    question.response = Response(answer=answer, **grade.model_dump())
    if not quiz.next_question:
        quiz.status = "completed"
    quiz_store.save(quiz)
    with db.connect() as connection:
        connection.execute(
            "INSERT INTO answers (question_id, quiz_id, topic, qtype, score, answered_at) VALUES (?, ?, ?, ?, ?, ?)",
            (question.id, quiz.quiz_id, question.topic, question.type, grade.score, question.response.answered_at),
        )
    _set_active(context, quiz)
    return _next(quiz)


def _chosen_option(answer: str, options: dict[str, str]) -> str:
    """Return the option letter a student means by a letter, a phrase or the option's text."""
    if match := LETTER.fullmatch(answer):
        return match[1].upper()
    for letter, text in options.items():
        if answer.strip().casefold() == text.strip().casefold():
            return letter
    raise ToolError("That is not one of the options. Ask the student to answer A, B, C or D, or to skip.")


def _parse_draft(data: dict) -> QuestionDraft:
    """Validate one drafted question; its topic must be a course topic and its source an indexed chunk."""
    draft = QuestionDraft.model_validate(data)
    draft.topic = find_topic(draft.topic)["name"]
    if draft.source and not course_index().has_chunk(draft.source.chunk_id):
        raise ToolError(f"there is no chunk {draft.source.chunk_id}. Use a chunk_id from a search.")
    return draft


def _parse_drafts(questions: list[dict]) -> list[QuestionDraft]:
    """Validate all drafts and report every problem at once, so that one correction is enough."""
    drafts, problems = [], []
    for number, data in enumerate(questions, start=1):
        try:
            drafts.append(_parse_draft(data))
        except ValidationError as error:
            problems.append(f"Question {number}: {explain(error)}")
        except ToolError as error:
            problems.append(f"Question {number}: {error}")
    if problems:
        raise ToolError("\n".join(problems))
    return drafts


@tool
def save_quiz(questions: list[dict], topics: list[str], tool_context: ToolContext) -> dict:
    """Save a new quiz and start it. Call this once, with all questions, before asking the first one.

    Args:
        questions: 1 to 20 questions in the order to ask them. Each one is an object with these fields:
            topic: the exact name of a course topic.
            type: "mcq" or "short".
            basis: "course" if a retrieved passage answers it, "related" if it goes a little beyond the passages.
            question: the question text.
            options: for mcq, an object with exactly the keys A, B, C and D; for short, null.
            correct_option: for mcq, the letter of the right option; for short, null.
            model_answer: a complete correct answer in one to three sentences.
            key_points: the separate facts a full answer contains; a short question needs 2 to 4.
            source: for basis "course", {"chunk_id": "..."} from search_course_material; for "related", null.
        topics: The names of the course topics that the quiz covers.

    Returns:
        quiz_id, n_questions and first_question. Show first_question to the student without any hint at the answer.
    """
    if quiz := _active_quiz(tool_context):
        raise ToolError(f"Quiz {quiz.quiz_id} is still active. Continue it, or pause or abandon it first.")
    if not 1 <= len(questions) <= settings.QUIZ_MAX:
        raise ToolError(f"A quiz has 1 to {settings.QUIZ_MAX} questions, not {len(questions)}.")
    quiz = quiz_store.create(_parse_drafts(questions), [find_topic(topic)["name"] for topic in topics])
    _set_active(tool_context, quiz)
    first = quiz_store.public_view(quiz.questions[0])
    return ok(quiz_id=quiz.quiz_id, n_questions=len(quiz.questions), first_question=first)


@tool
def submit_answer(question_id: str, answer: str, tool_context: ToolContext) -> dict:
    """Submit the student's answer to the current question, exactly as they wrote it.

    Args:
        question_id: The id of the current question.
        answer: The student's own words, or an empty string if they skip the question.

    Returns:
        If graded is true (mcq or skipped): score, verdict, correct_option, explanation and next.
        next holds the next question, or the summary after the last one.
        If needs_grading is true (short answer): call the grader next, then record_result.
    """
    quiz, question = _current(tool_context, question_id)
    if question.response:
        raise ToolError("This question already has an answer. Call the grader with it, then record_result.")
    points = question.key_points or [question.model_answer]
    if not answer.strip():
        grade = Grade(score=0, verdict="incorrect", feedback="Skipped.", missed=points)
    elif question.type == "mcq":
        right = _chosen_option(answer, question.options) == question.correct_option
        grade = Grade(
            score=int(right), verdict=verdict_for(right), covered=points if right else [], missed=[] if right else points
        )
    else:
        question.response = Response(answer=answer)
        quiz_store.save(quiz)
        return ok(graded=False, needs_grading=True, question_id=question_id)
    following = _record(tool_context, quiz, question, answer, grade)
    return ok(
        graded=True, score=grade.score, verdict=grade.verdict,
        correct_option=question.correct_option, explanation=question.model_answer, next=following,
    )


@tool
def get_answer_key(question_id: str) -> dict:
    """Return the answer key of a question the student has already answered.

    Args:
        question_id: The id of the question to grade or review.

    Returns:
        question, type, model_answer, key_points, source_text (the course passage behind the question, if any),
        student_answer (the original answer) and current_grade (null before the first grading).
    """
    _, question = quiz_store.question(question_id)
    if not question.response:
        raise ToolError("The student has not answered this question yet.")
    return ok(
        **question.model_dump(include={"question", "type", "options", "correct_option", "model_answer", "key_points"}),
        source_text=course_index().chunk_text(question.source.chunk_id) if question.source else "",
        student_answer=question.response.answer,
        current_grade=question.response.model_dump(include=set(Grade.model_fields)) if question.graded else None,
    )


@tool
def record_result(
    question_id: str, score: float, verdict: str, feedback: str, covered: list[str], missed: list[str],
    tool_context: ToolContext,
) -> dict:
    """Record the grader's result for the current short answer. Pass its values on unchanged.

    Args:
        question_id: The id of the question that was graded.
        score: The grader's score, from 0 to 1.
        verdict: "correct", "partial" or "incorrect".
        feedback: The grader's feedback for the student.
        covered: The key points the answer contained.
        missed: The key points the answer did not contain.

    Returns:
        next: the next question, or the summary (score, by_topic, review) after the last one.
    """
    quiz, question = _current(tool_context, question_id)
    if not question.response:
        raise ToolError("There is no answer to grade yet. Call submit_answer first.")
    grade = Grade(score=score, verdict=verdict, feedback=feedback, covered=covered, missed=missed)
    grade.verdict = verdict_for(score)  # the score decides if the two disagree
    return ok(next=_record(tool_context, quiz, question, question.response.answer, grade))


@tool
def revise_result(question_id: str, decision: str, new_score: float, reason: str, argument: str) -> dict:
    """Record the grader's decision on a dispute. Each question can be disputed only once.

    Args:
        question_id: The id of the disputed question.
        decision: "revised" if the grader changed the score, "upheld" if not.
        new_score: The grader's score after the review, from 0 to 1.
        reason: The grader's reason.
        argument: What the student argued.

    Returns:
        old_score, new_score, decision and quiz_score (null while the quiz is still running).
    """
    quiz, question = quiz_store.question(question_id)
    if not question.graded:
        raise ToolError("This question has no grade to dispute yet.")
    response = question.response
    if response.dispute:
        raise ToolError("This question was already disputed once, so its grade is final.")
    old = response.score
    score = new_score if decision == "revised" else old
    revised = Grade(score=score, verdict=verdict_for(score))
    response.dispute = Dispute(argument=argument, decision=decision, original_score=old, reason=reason)
    response.score, response.verdict = revised.score, revised.verdict
    quiz_store.save(quiz)
    with db.connect() as connection:
        connection.execute(
            "UPDATE answers SET score = ?, original_score = ?, disputed = 1 WHERE question_id = ?",
            (score, old, question_id),
        )
    return ok(old_score=old, new_score=score, decision=decision, quiz_score=quiz.score)


@tool
def set_quiz_status(action: str, tool_context: ToolContext) -> dict:
    """Pause, resume or abandon a quiz.

    Args:
        action: "pause" stops the active quiz for now; "resume" continues the most recent unfinished quiz;
            "abandon" ends it for good.

    Returns:
        quiz_id and quiz_status. After "resume" also next (the question to ask) and waiting_for_grade: if that is
        true, the question was already answered, so call the grader and record_result instead of asking it again.
    """
    quiz = _active_quiz(tool_context)
    if not quiz and action != "pause" and (quiz_id := quiz_store.latest_resumable()):
        quiz = quiz_store.load(quiz_id)
    if not quiz:
        raise ToolError(f"There is no quiz to {action}.")
    statuses = {"pause": "paused", "resume": "in_progress", "abandon": "abandoned"}
    if action not in statuses:
        raise ToolError("action must be 'pause', 'resume' or 'abandon'.")
    quiz.status = statuses[action]
    quiz_store.save(quiz)
    _set_active(tool_context, quiz if action == "resume" else None)
    result = ok(quiz_id=quiz.quiz_id, quiz_status=quiz.status)
    if action == "resume":
        result |= {"next": _next(quiz), "waiting_for_grade": quiz.next_question.response is not None}
    return result


@tool
def get_quiz_history(limit: int = 5) -> dict:
    """Return the student's recent quizzes, newest first, with the mistakes made in them.

    Args:
        limit: How many quizzes to return.

    Returns:
        quizzes: a list of {quiz_id, date, topics, status, score, mistakes}; each mistake has question_id, topic,
        question, your_answer, score and model_answer. score is null for a quiz that was not finished.
        resumable: the quiz_id of an unfinished quiz that can be resumed, or null.
    """
    with db.connect() as connection:
        rows = connection.execute("SELECT quiz_id FROM quizzes ORDER BY quiz_id DESC LIMIT ?", (max(1, limit),)).fetchall()
    quizzes = [
        {
            "quiz_id": quiz.quiz_id, "date": quiz.created_at, "topics": quiz.topics,
            "status": quiz.status, "score": quiz.score,
            "mistakes": [
                {
                    "question_id": q.id, "topic": q.topic, "question": q.question,
                    "your_answer": q.response.answer, "score": q.response.score, "model_answer": q.model_answer,
                }
                for q in quiz.questions if q.graded and q.response.score < 1
            ],
        }
        for quiz in (quiz_store.load(row["quiz_id"]) for row in rows)
    ]
    return ok(quizzes=quizzes, resumable=quiz_store.latest_resumable())
