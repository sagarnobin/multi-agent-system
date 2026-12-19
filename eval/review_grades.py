"""Review the reference grades of the grading evaluation (offline).

    python eval/review_grades.py             all cases
    python eval/review_grades.py --start 6   continue from case 6
"""

import argparse
import json
import sys

import scoring
from pydantic import TypeAdapter, ValidationError

from studypilot.models import Question, Score

PROMPT = "Your score (0 to 1, Enter = keep current, s = skip): "


def save(cases: list[scoring.GradingCase]) -> None:
    """Write all cases, one per line; the old file is only replaced by a complete new one."""
    path = scoring.DATASETS_DIR / "grading.json"
    rows = ",\n".join("  " + json.dumps(case.model_dump(), ensure_ascii=False) for case in cases)
    partial = path.with_suffix(".tmp")
    partial.write_text(f"[\n{rows}\n]\n", encoding="utf-8")
    partial.replace(path)


def show(number: int, total: int, case: scoring.GradingCase, question: Question) -> None:
    """Print everything needed to grade one answer."""
    print(f"\n=== Case {number} of {total} ===\nQuestion:       {question.question}\nModel answer:   {question.model_answer}")
    print("Key points:", *question.key_points, sep="\n  - ")
    print(f"\nStudent answer: {case.student_answer}\n\nCurrent score:  {case.human_score} (by {case.scored_by})")


def ask_score(current: float | None) -> float | None:
    """Ask until the input is valid; return the score, or None to skip the case."""
    while True:
        entry = input(PROMPT).strip().lower()
        if entry == "s":
            return None
        if not entry and current is not None:
            return current
        try:
            return TypeAdapter(Score).validate_python(entry)
        except ValidationError:
            print("Please enter a number from 0 to 1, such as 0.67.")


def review(start: int = 1) -> None:
    """Go through the cases from number `start`, saving after each one, and print a summary."""
    cases = scoring.load_dataset("grading")
    questions = {question.id: question for question in scoring.load_fixture("quiz_grading").questions}
    changed = skipped = 0
    try:
        for number, case in enumerate(cases[start - 1 :], start):
            show(number, len(cases), case, questions[case.question_id])
            score = ask_score(case.human_score)
            if score is None:
                skipped += 1
                continue
            changed += score != case.human_score
            case.human_score, case.scored_by = score, "user"
            save(cases)
    except (KeyboardInterrupt, EOFError):
        print(f"\nStopped. Continue with: python eval/review_grades.py --start {number}")
    by_user = sum(case.scored_by == "user" for case in cases)
    print(f"\nScored by you: {by_user} of {len(cases)}. In this session: {changed} changed value, {skipped} skipped.")


def main() -> None:
    """Parse the options and start the review."""
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    total = scoring.DATASETS["grading"][1]
    parser.add_argument("--start", type=int, default=1, choices=range(1, total + 1), metavar="N", help="first case")
    sys.stdout.reconfigure(errors="replace")
    review(parser.parse_args().start)


if __name__ == "__main__":
    main()
