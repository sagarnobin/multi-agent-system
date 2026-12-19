"""Mastery per topic, always returned together with its calculation."""

from studypilot import db
from studypilot.config import settings


def active_topics() -> list[dict]:
    """Return the active topics as {name, summary, files}, merging topics shared by several files."""
    topics: dict[str, dict] = {}
    with db.connect() as connection:
        for row in connection.execute("SELECT * FROM topics WHERE status = 'active' ORDER BY file, id"):
            topic = {"name": row["name"], "summary": row["summary"], "files": []}
            topics.setdefault(row["name"].casefold(), topic)["files"].append(row["file"])
    return list(topics.values())


def topic_mastery(name: str) -> dict:
    """Return the mastery of one topic: the mean score of its most recent answers."""
    with db.connect() as connection:
        rows = connection.execute(
            "SELECT score FROM answers WHERE topic = ? COLLATE NOCASE "
            "ORDER BY answered_at DESC, rowid DESC LIMIT ?",
            (name, settings.MASTERY_WINDOW),
        ).fetchall()
    scores = [row["score"] for row in reversed(rows)]
    if not scores:
        return {"topic": name, "mastery": None, "last_scores": [], "formula": "", "status": "not tested", "weak": True}
    mastery = sum(scores) / len(scores)
    weak = mastery < settings.WEAK_THRESHOLD
    return {
        "topic": name,
        "mastery": round(mastery, 2),
        "last_scores": scores,
        "formula": f"{mastery:.2f} = ({' + '.join(f'{score:g}' for score in scores)}) / {len(scores)}",
        "status": "weak" if weak else "good",
        "weak": weak,
    }


def all_progress() -> list[dict]:
    """Return the mastery of every active topic, weakest first.

    Topics that were never tested count as weak: they come after the topics with
    proven low scores and before the good ones.
    """
    topics = [topic_mastery(topic["name"]) for topic in active_topics()]

    def rank(topic: dict) -> tuple[float, bool]:
        untested = topic["mastery"] is None
        return (settings.WEAK_THRESHOLD if untested else topic["mastery"], not untested)

    return sorted(topics, key=rank)
