"""Tools about the learner: progress, exam date and study plan."""

from datetime import date

from studypilot import db
from studypilot.models import Plan, now
from studypilot.progress import all_progress, topic_mastery
from studypilot.tools import SYNC_HINT, ToolError, find_topic, ok, tool


def _days_left(exam_date: str) -> int:
    try:
        days = (date.fromisoformat(exam_date) - date.today()).days
    except ValueError:
        raise ToolError(f"'{exam_date}' is not a valid date. Use the form YYYY-MM-DD.") from None
    if days < 0:
        raise ToolError(f"{exam_date} is in the past (today is {date.today()}). Ask the student for the right date.")
    return days


@tool
def get_progress(topic: str = "") -> dict:
    """Return how well the student masters their course topics, weakest first.

    Args:
        topic: Optional course topic name; leave it empty for all topics.

    Returns:
        topics: a list of {topic, mastery, last_scores, formula, status, weak}. mastery goes from 0 to 1 and
        formula shows its calculation. status is "weak", "good" or "not tested"; never-tested topics
        count as weak.
    """
    if topic.strip():
        return ok(topics=[topic_mastery(find_topic(topic)["name"])])
    topics = all_progress()
    return ok(topics=topics) if topics else ok(topics=[], hint=SYNC_HINT)


@tool
def days_until_exam(exam_date: str) -> dict:
    """Return today's date and the number of days from today to the exam.

    Args:
        exam_date: The date of the exam as YYYY-MM-DD.
    """
    return ok(days=_days_left(exam_date), today=date.today().isoformat(), exam_date=exam_date)


@tool
def save_plan(exam_date: str, days: list[dict]) -> dict:
    """Save a study plan as the student's active plan, replacing the previous one.

    Call this only after the student has approved the plan you showed them.

    Args:
        exam_date: The date of the exam as YYYY-MM-DD.
        days: One entry per study day, in date order: {"date": "YYYY-MM-DD", "topics": ["topic name"],
            "activity": "what to read and which quiz to take"}. No day may be after the exam.

    Returns:
        plan_id: the number of the saved plan.
    """
    _days_left(exam_date)
    plan = Plan(exam_date=exam_date, days=days)
    with db.connect() as connection:
        connection.execute("UPDATE plans SET active = 0")
        cursor = connection.execute(
            "INSERT INTO plans (created_at, exam_date, plan_json) VALUES (?, ?, ?)",
            (now(), exam_date, plan.model_dump_json()),
        )
    return ok(plan_id=cursor.lastrowid)


@tool
def get_plan() -> dict:
    """Return the student's saved study plan.

    Returns:
        plan: {exam_date, days: [{date, topics, activity}]}, or null if no plan has been saved.
    """
    with db.connect() as connection:
        row = connection.execute("SELECT plan_json FROM plans WHERE active = 1 ORDER BY id DESC").fetchone()
    return ok(plan=Plan.model_validate_json(row["plan_json"]).model_dump(mode="json") if row else None)
