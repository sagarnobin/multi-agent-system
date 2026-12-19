"""Every schema of the project: course chunks, topics, quizzes, grades and plans."""

import re
from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

Score = Annotated[float, Field(ge=0, le=1)]
Verdict = Literal["correct", "partial", "incorrect"]
QuizStatus = Literal["in_progress", "paused", "completed", "abandoned"]
Text = Annotated[str, Field(min_length=1)]

CHUNK_ID = re.compile(r"(?P<file>.+):p(?P<page>\d+):c\d+")


def now() -> str:
    """Return the current local time in ISO 8601 format, to the second."""
    return datetime.now().isoformat(timespec="seconds")


def verdict_for(score: float) -> Verdict:
    """Return the verdict that belongs to a score between 0 and 1."""
    return "correct" if score >= 1 else "incorrect" if score <= 0 else "partial"


class Chunk(BaseModel):
    """A piece of one page of a course file."""

    file: str
    page: int = Field(ge=1)
    number: int
    text: Text

    @property
    def id(self) -> str:
        """The chunk ID, such as `L02.pdf:p3:c1`."""
        return f"{self.file}:p{self.page}:c{self.number}"


class Topic(BaseModel):
    """A key topic of a course file."""

    name: Text
    summary: Text


class TopicList(BaseModel):
    """What topic extraction must return."""

    topics: list[Topic] = Field(min_length=3)


class Source(BaseModel):
    """The chunk a question is based on; file and page always follow from its ID."""

    chunk_id: str
    file: str
    page: int

    @model_validator(mode="before")
    @classmethod
    def _read_chunk_id(cls, data: dict) -> dict:
        match = CHUNK_ID.fullmatch(str(data.get("chunk_id", ""))) if isinstance(data, dict) else None
        if not match:
            raise ValueError("source needs the chunk_id of a search result, like 'L02.pdf:p3:c1'")
        return {"chunk_id": match.group(), "file": match["file"], "page": int(match["page"])}


class QuestionDraft(BaseModel):
    """A question as the Quizmaster writes it, before it gets an ID."""

    topic: Text
    type: Literal["mcq", "short"]
    basis: Literal["course", "related"]
    question: Text
    options: dict[str, str] | None = None
    correct_option: str | None = None
    model_answer: Text
    key_points: list[Text] = []
    source: Source | None = None

    @field_validator("options", "correct_option", "source", mode="before")
    @classmethod
    def _read_null(cls, value: object) -> object:
        """Accept the ways in which the model writes "no value" instead of null."""
        return None if value in ("null", "None", "", {}) else value

    @model_validator(mode="after")
    def _check_type_and_basis(self) -> "QuestionDraft":
        if self.type == "mcq":
            if sorted(self.options or {}) != ["A", "B", "C", "D"]:
                raise ValueError("an mcq needs exactly four options: A, B, C and D")
            if self.correct_option not in self.options:
                raise ValueError("correct_option must be A, B, C or D")
        else:
            if self.options is not None or self.correct_option is not None:
                raise ValueError("a short question has no options and no correct_option")
            if len(self.key_points) < 2:
                raise ValueError("a short question needs at least two key_points")
        if (self.basis == "course") != (self.source is not None):
            raise ValueError("a course question needs a source; a related question has source null")
        return self


class Grade(BaseModel):
    """The result of marking one answer."""

    score: Score
    verdict: Verdict
    feedback: str = ""
    covered: list[str] = []
    missed: list[str] = []


class Dispute(BaseModel):
    """The one review a student may ask for on a question."""

    argument: str
    decision: Literal["revised", "upheld"]
    original_score: Score
    reason: str


class Response(Grade):
    """A student's answer and its grade; the score stays null until it is graded."""

    answer: str
    answered_at: str = Field(default_factory=now)
    score: Score | None = None
    verdict: Verdict | None = None
    dispute: Dispute | None = None


class Question(QuestionDraft):
    """A saved question."""

    id: str
    number: int
    response: Response | None = None

    @property
    def graded(self) -> bool:
        """Whether the question has been answered and scored."""
        return self.response is not None and self.response.score is not None


class Quiz(BaseModel):
    """A whole quiz, as stored in its JSON file."""

    quiz_id: str
    created_at: str
    status: QuizStatus = "in_progress"
    topics: list[str]
    questions: list[Question]

    @property
    def next_question(self) -> Question | None:
        """The first question without a grade, or None when the quiz is finished."""
        return next((question for question in self.questions if not question.graded), None)

    @property
    def score(self) -> float | None:
        """The mean score over all questions, or None while some are not graded."""
        if self.next_question:
            return None
        return round(sum(q.response.score for q in self.questions) / len(self.questions), 2)


class PlanDay(BaseModel):
    """One day of a study plan."""

    date: date
    topics: list[str]
    activity: Text


class Plan(BaseModel):
    """A day-by-day study plan up to the exam."""

    exam_date: date
    days: list[PlanDay] = Field(min_length=1)

    @model_validator(mode="after")
    def _check_dates(self) -> "Plan":
        dates = [day.date for day in self.days]
        if dates != sorted(set(dates)):
            raise ValueError("plan days must be in date order, one entry per date")
        if dates[-1] > self.exam_date:
            raise ValueError("plan days must not be after the exam date")
        return self
