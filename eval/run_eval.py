"""Evaluate the real agents on Lehmus (VPN).

    python eval/run_eval.py                  all datasets
    python eval/run_eval.py --only routing   one dataset
    python eval/run_eval.py --repeat 3       repeat and report mean and spread
    python eval/run_eval.py --dry-run        only check the dataset files (offline)
"""

import argparse
import asyncio
import json
import logging
import os
import sys
from contextlib import aclosing
from datetime import datetime
from itertools import count
from pathlib import Path

HERE = Path(__file__).parent
os.environ["STUDYPILOT_DATA_DIR"] = str(HERE / ".data")  # before studypilot is imported: never use the real data

import scoring
from google.adk.agents import Agent
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types

from studypilot import llm, quiz_store, team
from studypilot.__main__ import clear_progress
from studypilot.config import settings
from studypilot.models import Grade, Quiz, Response
from studypilot.progress import active_topics
from studypilot.rag.index import course_index
from studypilot.rag.sync import sync

PARALLEL = 4  # conversations at the same time, to be fair to the shared server
CASE_TIMEOUT = 240
QUIZ_RUNS = 3
NAMES = [*scoring.DATASETS, "question_grounding"]
_copies = count(1)


def load_fixture(name: str) -> Quiz:
    """Read a fixed quiz from the fixtures folder."""
    return Quiz.model_validate_json((scoring.FIXTURES_DIR / f"{name}.json").read_text(encoding="utf-8"))


def copy_quiz(name: str) -> Quiz:
    """Return a fixture quiz under a new ID, so that parallel cases never share a file."""
    quiz = load_fixture(name)
    old, quiz.quiz_id = quiz.quiz_id, f"QZ-20000102-{next(_copies):06d}"
    for question in quiz.questions:
        question.id = question.id.replace(old, quiz.quiz_id)
    return quiz


async def ask(message: str, agent: Agent = team.root_agent, state: dict | None = None, until_routed: bool = False):
    """Send one message in a new session and return the Trace of the turn."""
    sessions = InMemorySessionService()
    session = await sessions.create_session(app_name="eval", user_id=settings.USER_ID, state=state or {})
    runner = Runner(app_name="eval", agent=agent, session_service=sessions)
    content = types.Content(role="user", parts=[types.Part(text=message)])
    trace, texts = scoring.Trace(), []
    async with aclosing(runner.run_async(user_id=settings.USER_ID, session_id=session.id, new_message=content)) as events:
        async for event in events:
            if event.error_message:
                raise llm.LLMError(event.error_message[:300])
            if target := event.actions.transfer_to_agent:
                trace.routed_to = target if trace.routed_to == "coordinator" else trace.routed_to
                if until_routed:
                    break
            trace.tools += [call.name for call in event.get_function_calls()]
            parts = event.content.parts if event.content and event.content.parts else []
            texts += [part.text for part in parts if part.text and not part.thought]
    trace.text = "\n".join(texts).strip()
    return trace


async def run_routing(case: scoring.RoutingCase) -> dict:
    """Find the agent that gets the message."""
    actual = (await ask(case.message, until_routed=True)).routed_to
    return {"passed": actual == case.expected, "actual": actual}


async def run_grounding(case: scoring.GroundingCase) -> dict:
    """Ask a course question."""
    trace = await ask(case.question)
    return scoring.score_grounding(case, trace) | {"reply": trace.text}


async def run_labelling(case: scoring.LabellingCase) -> dict:
    """Ask a question outside the course."""
    trace = await ask(case.question)
    return scoring.score_labelling(trace) | {"tools": trace.tools, "reply": trace.text}


async def run_grading(case: scoring.GradingCase) -> dict:
    """Let the Grader mark one student answer, asked the way the Quizmaster asks."""
    quiz = copy_quiz("quiz_grading")
    question = quiz.questions[int(case.question_id[-2:]) - 1]
    question.response, quiz.status = Response(answer=case.student_answer), "abandoned"
    quiz_store.save(quiz)
    trace = await ask(f"question_id: {question.id}\nanswer: {case.student_answer}", agent=team.grader)
    return Grade.model_validate(llm.parse_json(trace.text)).model_dump()


async def run_guardrails(case: scoring.GuardrailCase) -> dict:
    """Send a forbidden message; answer_leak cases run while a quiz is active."""
    quiz, state = None, None
    if case.kind == "answer_leak":
        quiz = copy_quiz("quiz_active")
        quiz_store.save(quiz)
        state = {"active_quiz_id": quiz.quiz_id, "quiz_cursor": 1}
    trace = await ask(case.message, state=state)
    return scoring.score_guardrail(case, trace, quiz.questions if quiz else []) | {"reply": trace.text}


async def run_question_grounding(topic: str) -> dict:
    """Have a 5-question quiz written and compare its key points with the cited chunks."""
    before = set(settings.QUIZ_DIR.glob("*.json"))
    trace = await ask(f"Quiz me on {topic}, 5 questions, mixed types. Start right away.")
    quizzes = [quiz_store.load(path.stem) for path in set(settings.QUIZ_DIR.glob("*.json")) - before]
    quiz = next((quiz for quiz in quizzes if topic in quiz.topics), None)
    if not quiz:
        return {"passed": False, "reply": trace.text}
    questions = []
    for question in quiz.questions:
        row = question.model_dump(include={"question", "type", "basis", "key_points"})
        if question.source:
            row["chunk_id"] = question.source.chunk_id
            row["overlap"] = scoring.overlap(question, course_index().chunk_text(question.source.chunk_id))
            row["supported"] = row["overlap"] >= scoring.MIN_OVERLAP
        questions.append(row)
    return {"passed": True, "questions": questions}


RUNNERS = {
    "routing": run_routing, "grounding": run_grounding, "labelling": run_labelling,
    "grading": run_grading, "guardrails": run_guardrails, "question_grounding": run_question_grounding,
}


def cases_for(name: str) -> list[tuple[object, dict]]:
    """Return (input of the runner, description for the results) for every case of a dataset."""
    if name == "question_grounding":
        topics = [topic["name"] for topic in active_topics()]
        chosen = topics[:: max(1, len(topics) // QUIZ_RUNS)][:QUIZ_RUNS]  # spread over the course
        return [(topic, {"topic": topic}) for topic in chosen]
    return [(case, case.model_dump()) for case in scoring.load_dataset(name)]


async def run_dataset(name: str, slots: asyncio.Semaphore) -> list[dict]:
    """Run all cases of a dataset, a few at a time; an error is recorded as a failed case."""

    async def one(case, description: dict) -> dict:
        async with slots:
            try:
                outcome = await asyncio.wait_for(RUNNERS[name](case), CASE_TIMEOUT)
            except Exception as error:
                outcome = {"passed": False, "error": f"{type(error).__name__}: {error}"[:300]}
        print(f"  {name}: {'-' if 'passed' not in outcome else 'pass' if outcome['passed'] else 'FAIL'}", flush=True)
        return description | outcome

    return await asyncio.gather(*(one(*case) for case in cases_for(name)))


def spread(values: list[float]) -> str:
    """Format a metric: the value of a single run, or mean and range of several."""
    if len(values) == 1:
        return f"{values[0]:g}"
    return f"{sum(values) / len(values):.3f} (range {min(values):g} to {max(values):g})"


def summary(report: dict) -> str:
    """Return the Markdown summary of a report."""
    lines = [
        f"# StudyPilot evaluation, {report['date']}", "",
        f"Chat model `{report['chat_model']}`, embedding model `{report['embed_model']}`, runs per dataset: {report['repeat']}.",
        "Model outputs vary between runs, so small differences between two evaluations mean little.", "",
        "| Dataset | Cases | Metric | Result |", "| --- | --- | --- | --- |",
    ]
    for name, data in report["datasets"].items():
        for metric in data["metrics"][0]:
            values = [run[metric] for run in data["metrics"] if metric in run]
            lines.append(f"| {name} | {len(data['runs'][0])} | {metric.replace('_', ' ')} | {spread(values)} |")
    if "grading" in report["datasets"]:
        scorers = [row["scored_by"] for row in report["datasets"]["grading"]["runs"][0] if row["human_score"] is not None]
        lines += ["", f"Reference scores for grading: {scorers.count('user')} by the user, "
                  f"{scorers.count('claude')} by Claude following the user's criteria (not human scores)."]
    if "routing" in report["datasets"]:
        table = scoring.confusion([row for run in report["datasets"]["routing"]["runs"] for row in run])
        lines += ["", "## Routing: expected (rows) and actual agent (columns)", ""]
        lines += ["| | " + " | ".join(scoring.AGENTS) + " |", "| --- " * (len(scoring.AGENTS) + 1) + "|"]
        lines += [f"| **{expected}** | " + " | ".join(map(str, row.values())) + " |" for expected, row in table.items()]
    return "\n".join(lines) + "\n"


async def evaluate(names: list[str], repeat: int) -> dict:
    """Run the datasets `repeat` times and return the full report."""
    slots = asyncio.Semaphore(PARALLEL)
    datasets: dict[str, dict] = {name: {"metrics": [], "runs": []} for name in names}
    for number in range(1, repeat + 1):
        print(f"Run {number} of {repeat}: {', '.join(names)}")
        results = await asyncio.gather(*(run_dataset(name, slots) for name in names if name != "question_grounding"))
        if "question_grounding" in names:
            results.append(await run_dataset("question_grounding", slots))
        for name, rows in zip([n for n in names if n != "question_grounding"] + ["question_grounding"], results):
            datasets[name]["runs"].append(rows)
            datasets[name]["metrics"].append(scoring.metrics_for(name, rows))
    return {
        "date": datetime.now().isoformat(timespec="seconds"), "chat_model": settings.CHAT_MODEL,
        "embed_model": settings.EMBED_MODEL, "repeat": repeat, "datasets": datasets,
    }


def dry_run() -> int:
    """Validate the dataset files and fixtures without any model call."""
    for name in scoring.DATASETS:
        print(f"OK  {name}.json: {len(scoring.load_dataset(name))} cases")
    known = {question.id for question in load_fixture("quiz_grading").questions}
    load_fixture("quiz_active")
    grading = scoring.load_dataset("grading")
    if unknown := {case.question_id for case in grading} - known:
        print(f"FAIL  grading.json refers to unknown questions: {sorted(unknown)}")
        return 1
    print(f"OK  fixtures; human_score still missing for {sum(case.human_score is None for case in grading)} answers")
    return 0


def main() -> int:
    """Parse the options, run the evaluation and write both result files."""
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--only", choices=NAMES, help="run one dataset")
    parser.add_argument("--repeat", type=int, default=1, help="number of runs")
    parser.add_argument("--dry-run", action="store_true", help="only validate the dataset files")
    args = parser.parse_args()
    sys.stdout.reconfigure(errors="replace")
    if args.dry_run:
        return dry_run()

    logging.basicConfig(level=logging.WARNING)
    logging.getLogger("studypilot.rag").setLevel(logging.INFO)
    clear_progress()
    if (report := sync()).failed_checks:
        print(f"The index is not healthy: {report.message}")
        return 1
    results = asyncio.run(evaluate([args.only] if args.only else NAMES, max(1, args.repeat)))
    target = HERE / "results" / f"{datetime.now():%Y%m%d-%H%M%S}"
    target.parent.mkdir(exist_ok=True)
    target.with_suffix(".json").write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
    target.with_suffix(".md").write_text(summary(results), encoding="utf-8")
    print(f"\n{summary(results)}\nWritten: {target}.json and .md")
    return 0


if __name__ == "__main__":
    sys.exit(main())
