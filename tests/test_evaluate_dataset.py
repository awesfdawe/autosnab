import json
import runpy
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "assets"


def test_open_dataset_scores_60(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LLM_API_KEY", "")
    submission_path = tmp_path / "submission.json"
    subprocess.run(
        [
            sys.executable,
            "-m",
            "autosnab.cli",
            "--input",
            str(ASSETS / "examples.json"),
            "--output",
            str(submission_path),
        ],
        cwd=ROOT,
        check=True,
    )
    examples = json.loads((ASSETS / "examples.json").read_text(encoding="utf-8"))
    expected = json.loads((ASSETS / "example_answers.json").read_text(encoding="utf-8"))
    submission = json.loads(submission_path.read_text(encoding="utf-8"))
    assert len(examples) == len(submission) == 24
    assert [row["request_id"] for row in submission] == [
        row["request_id"] for row in examples
    ]
    evaluate = runpy.run_path(str(ASSETS / "evaluate.py"))["evaluate"]
    summary = evaluate(expected, submission)
    assert summary["top1_accuracy"] == 1.0
    assert summary["correct_calculation_rate"] == 1.0
    assert summary["automated_score_out_of_60"] == 60.0
