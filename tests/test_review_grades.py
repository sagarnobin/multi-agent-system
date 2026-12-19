"""Review tool for the reference grades: scripted input on a copy of the dataset."""

import json
import shutil

import pytest
import review_grades
import scoring


@pytest.fixture
def dataset(tmp_path, monkeypatch):
    """A copy of grading.json in which Claude set every score to 0.5."""
    path = tmp_path / "grading.json"
    shutil.copy(scoring.DATASETS_DIR / "grading.json", path)
    rows = [row | {"human_score": 0.5, "scored_by": "claude"} for row in json.loads(path.read_text(encoding="utf-8"))]
    path.write_text(json.dumps(rows), encoding="utf-8")
    monkeypatch.setattr(scoring, "DATASETS_DIR", tmp_path)
    return path


def run(monkeypatch, dataset, entries: list, start: int = 1) -> list[tuple]:
    """Feed the entries to the tool; return (human_score, scored_by) of every case in the file."""
    script = iter(entries)

    def answer(_prompt: str) -> str:
        entry = next(script)
        if entry is KeyboardInterrupt:
            raise KeyboardInterrupt
        return entry

    monkeypatch.setattr("builtins.input", answer)
    review_grades.review(start)
    assert next(script, None) is None, "not all the input was used"
    return [(row["human_score"], row["scored_by"]) for row in json.loads(dataset.read_text(encoding="utf-8"))]


def test_enter_score_keep_and_skip(monkeypatch, dataset, capsys):
    before = json.loads(dataset.read_text(encoding="utf-8"))
    result = run(monkeypatch, dataset, ["0.67", "", "s", "S", "0.5"] + ["1"] * 10)
    assert result == [(0.67, "user"), (0.5, "user"), (0.5, "claude"), (0.5, "claude"), (0.5, "user")] + [(1, "user")] * 10
    after = json.loads(dataset.read_text(encoding="utf-8"))
    assert [row["student_answer"] for row in after] == [row["student_answer"] for row in before]
    output = capsys.readouterr().out
    assert "Case 15 of 15" in output and "Current score:  0.5 (by claude)" in output
    assert "Scored by you: 13 of 15. In this session: 11 changed value, 2 skipped." in output


def test_invalid_input_is_asked_again(monkeypatch, dataset):
    result = run(monkeypatch, dataset, ["2", "-0.1", "abc", "nan", "0,5", "0", KeyboardInterrupt])
    assert result == [(0, "user")] + [(0.5, "claude")] * 14


def test_stop_keeps_the_work_and_start_resumes(monkeypatch, dataset, capsys):
    run(monkeypatch, dataset, ["1", "0", KeyboardInterrupt])
    assert "--start 3" in capsys.readouterr().out
    result = run(monkeypatch, dataset, ["0.25", KeyboardInterrupt], start=3)
    assert result == [(1, "user"), (0, "user"), (0.25, "user")] + [(0.5, "claude")] * 12


def test_enter_needs_a_current_score(monkeypatch, dataset):
    rows = json.loads(dataset.read_text(encoding="utf-8"))
    rows[0]["human_score"] = None
    dataset.write_text(json.dumps(rows), encoding="utf-8")
    assert run(monkeypatch, dataset, ["", "1", KeyboardInterrupt])[0] == (1, "user")
