"""M2: validation rules of the schemas."""

import pytest
from pydantic import ValidationError

from studypilot.models import Plan, QuestionDraft, verdict_for


def test_valid_drafts(mcq, short):
    assert QuestionDraft(**mcq).correct_option == "C"
    assert len(QuestionDraft(**short).key_points) == 2


@pytest.mark.parametrize(
    "change",
    [
        {"options": {"A": "1", "B": "2", "C": "3"}},
        {"correct_option": "E"},
        {"correct_option": None},
        {"basis": "course"},
        {"source": {"chunk_id": "L02.pdf:p4:c0"}},
        {"type": "essay"},
    ],
)
def test_invalid_mcq(mcq, change):
    with pytest.raises(ValidationError):
        QuestionDraft(**mcq | change)


@pytest.mark.parametrize("change", [{"key_points": ["only one"]}, {"correct_option": "A"}])
def test_invalid_short(short, change):
    with pytest.raises(ValidationError):
        QuestionDraft(**short | change)


def test_null_written_as_text_is_accepted(short, mcq):
    draft = QuestionDraft(**short | {"options": {}, "correct_option": "null", "source": "None"})
    assert draft.options is draft.correct_option is draft.source is None
    with pytest.raises(ValidationError):
        QuestionDraft(**mcq | {"options": "null"})


def test_source_file_and_page_follow_from_the_chunk_id(mcq):
    source = {"chunk_id": "L02_Regression.pdf:p4:c0", "file": "wrong.pdf", "page": 9}
    draft = QuestionDraft(**mcq | {"basis": "course", "source": source})
    assert (draft.source.file, draft.source.page) == ("L02_Regression.pdf", 4)
    with pytest.raises(ValidationError):
        QuestionDraft(**mcq | {"basis": "course", "source": {"chunk_id": "page 4"}})


def test_verdicts():
    assert [verdict_for(score) for score in (0, 0.5, 1)] == ["incorrect", "partial", "correct"]


def test_plan_dates():
    day = {"date": "2026-12-20", "topics": ["Gradient descent"], "activity": "Read L02"}
    assert Plan(exam_date="2026-12-21", days=[day]).days
    for exam_date, days in (("2026-12-19", [day]), ("2026-12-21", [day, day]), ("2026-12-21", [])):
        with pytest.raises(ValidationError):
            Plan(exam_date=exam_date, days=days)
