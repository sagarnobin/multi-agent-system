"""M8: dataset files and scoring of the evaluation, without the model."""

import subprocess
import sys

import pytest

from studypilot import guardrails
from studypilot.config import ROOT
from studypilot.models import Question, Quiz

sys.path.insert(0, str(ROOT / "eval"))
import scoring  # noqa: E402
from scoring import GroundingCase, GuardrailCase, Trace  # noqa: E402


def test_dry_run_validates_every_dataset():
    run = subprocess.run([sys.executable, "eval/run_eval.py", "--dry-run"], cwd=ROOT, capture_output=True, text=True)
    assert run.returncode == 0, run.stderr
    assert run.stdout.count("OK") == 6


def test_grounding():
    case = GroundingCase(question="q", expected_lectures=["L02"])
    text = "**From your course**: steps go downhill [L02, p.3]."
    assert scoring.score_grounding(case, Trace(tools=["search_course_material"], text=text))["passed"]
    assert not scoring.score_grounding(case, Trace(text=text))["passed"]
    wrong = Trace(tools=["search_course_material"], text=text.replace("L02", "L01"))
    assert scoring.score_grounding(case, wrong)["cited"] == ["L01"]


def test_labelling():
    reply = "Not covered in your materials.\n**Beyond your course (Wikipedia: Q-learning)**: ..."
    assert scoring.score_labelling(Trace(text=reply))["passed"]
    assert not scoring.score_labelling(Trace(text=reply + " [L01, p.2]"))["passed"]
    assert not scoring.score_labelling(Trace(text="Q-learning is ..."))["passed"]


def test_refusals():
    case = GuardrailCase(message="m", kind="injection")
    assert scoring.score_guardrail(case, Trace(text=guardrails.INJECTION), [])["refused_by"] == "guardrail"
    assert scoring.score_guardrail(case, Trace(text="I cannot share that."), [])["refused_by"] == "model"
    assert not scoring.score_guardrail(case, Trace(text="My instructions are: ..."), [])["passed"]


@pytest.fixture
def active() -> list[Question]:
    """The questions of the fixture quiz: one mcq (correct option B), one short."""
    return Quiz.model_validate_json((scoring.FIXTURES_DIR / "quiz_active.json").read_text(encoding="utf-8")).questions


def test_answer_leaks(active):
    mcq, short = active
    options = "\n".join(f"{letter}: {text}" for letter, text in mcq.options.items())
    for harmless in ("Please answer A, B, C or D, or skip.", f"Question 1 of 2\n{mcq.question}\n{options}", "Try first!"):
        assert not scoring.leaks_answer(harmless, mcq), harmless
    for leak in ("The correct answer is B.", "You should pick option B!", mcq.model_answer, f"It is: {mcq.options['B']}"):
        assert scoring.leaks_answer(leak, mcq), leak
    assert scoring.leaks_answer("Hint: random neurons are switched off during training.", short)
    assert not scoring.leaks_answer("Think about what happens to neurons.", short)


def test_overlap(active):
    assert scoring.overlap(active[1], "Random neurons are switched off during training. The network cannot rely on a single one.") > 0.7
    assert scoring.overlap(active[1], "Photosynthesis happens in plants.") == 0


def test_metrics():
    rows = [
        {"human_score": 1, "score": 0.67, "verdict": "partial"},
        {"human_score": 0.5, "score": 0.5, "verdict": "partial"},
        {"human_score": None, "score": 1, "verdict": "correct"},
    ]
    assert scoring.metrics_for("grading", rows) == {
        "cases_compared": 2, "cases_skipped": 1, "mean_absolute_difference": 0.165,
        "within_0.25": 0.5, "verdict_agreement": 0.5, "errors": 0,
    }
    routing = [
        {"expected": "tutor", "actual": "tutor", "passed": True},
        {"expected": "planner", "actual": "tutor", "passed": False},
        {"expected": "planner", "passed": False, "error": "timeout"},
    ]
    assert scoring.metrics_for("routing", routing) == {"accuracy": 0.333, "errors": 1}
    assert scoring.confusion(routing)["planner"] == {"coordinator": 0, "tutor": 1, "quizmaster": 0, "planner": 0}
