import argparse
import asyncio
import json
import math
import time
from pathlib import Path
from typing import Any

import httpx
import msgspec

from autosnab.app import _build_default_service
from autosnab.models import BatchRequestItem, BatchResultItem


def _numbers_equal(actual: Any, expected: Any) -> bool:
    return (
        type(actual) in (int, float)
        and math.isfinite(actual)
        and abs(actual - expected) <= 1e-6
    )


def evaluate_submission(
    expected: list[dict[str, Any]],
    submission: list[dict[str, Any]],
) -> dict[str, Any]:
    actual_by_id = {item["request_id"]: item for item in submission}
    if len(actual_by_id) != len(submission):
        raise ValueError("Duplicate request_id")

    unknown_ids = set(actual_by_id) - {item["request_id"] for item in expected}
    if unknown_ids:
        raise ValueError(f"Unknown request_id: {sorted(unknown_ids)}")

    total = len(expected)
    positive = sum(item["status"] != "no_match" for item in expected)
    matches = 0
    calculations = 0
    details: list[dict[str, Any]] = []

    for exp in expected:
        act = actual_by_id.get(exp["request_id"], {})
        null_fields = ("offer_id", "packs", "quantity", "total_rub")
        match = (
            act.get("status") == exp["status"]
            and "offer_id" in act
            and act["offer_id"] == exp["offer_id"]
        )
        if exp["status"] == "no_match":
            match = (
                match
                and act.get("unit") == exp["unit"]
                and all(k in act and act[k] is None for k in null_fields)
            )

        arithmetic = (
            exp["status"] != "no_match"
            and match
            and act.get("unit") == exp["unit"]
            and all(
                _numbers_equal(act.get(k), exp[k])
                for k in ("packs", "quantity", "total_rub")
            )
        )
        matches += int(match)
        calculations += int(arithmetic)
        entry: dict[str, Any] = {
            "request_id": exp["request_id"],
            "match_correct": bool(match),
            "calculation_correct": (
                bool(arithmetic) if exp["status"] != "no_match" else None
            ),
        }
        if not match or (exp["status"] != "no_match" and not arithmetic):
            entry["expected"] = exp
            entry["actual"] = act
        details.append(entry)

    top1_accuracy = matches / total if total else 0.0
    calc_rate = calculations / positive if positive else 0.0
    score = round(35 * top1_accuracy + 25 * calc_rate, 4) if total and positive else 0.0
    return {
        "top1_accuracy": top1_accuracy,
        "correct_calculation_rate": calc_rate,
        "automated_score_out_of_60": score,
        "details": details,
    }


async def _run_local(items: list[BatchRequestItem]) -> list[BatchResultItem]:
    service = _build_default_service()
    return await service.evaluate_batch(items)


async def _run_remote(
    items: list[BatchRequestItem],
    api_url: str,
) -> list[BatchResultItem]:
    url = f"{api_url.rstrip('/')}/evaluate"
    payload = json.loads(msgspec.json.encode(items))
    async with httpx.AsyncClient(timeout=120.0) as client:
        response = await client.post(url, json=payload)
        response.raise_for_status()
        return msgspec.json.decode(response.content, type=list[BatchResultItem])


def _print_report(
    items: list[BatchRequestItem],
    submission: list[dict[str, Any]],
    report: dict[str, Any],
    elapsed_s: float,
) -> None:
    text_by_id = {item.request_id: item.text for item in items}
    detail_by_id = {item["request_id"]: item for item in report["details"]}
    print(f"Checked {len(submission)} requests in {elapsed_s:.2f}s:")
    for row in submission:
        req_id = row["request_id"]
        detail = detail_by_id[req_id]
        ok = detail["match_correct"] and (detail["calculation_correct"] is not False)
        mark = "OK" if ok else "FAIL"
        offer_id = row["offer_id"] or "-"
        packs = str(row["packs"]) if row["packs"] is not None else "-"
        qty = str(row["quantity"]) if row["quantity"] is not None else "-"
        unit = row["unit"] or "-"
        total = f"{row['total_rub']} ₽" if row["total_rub"] is not None else "-"
        print(
            f"  [{mark:<4}] {req_id} | {row['status']:<8} | {offer_id:<4} | "
            f"{packs:>3} уп. | {qty:>5} {unit:<3} | {total:>8} | "
            f"{text_by_id.get(req_id, '')}"
        )
        if not ok:
            print(f"         expected={detail['expected']} actual={detail['actual']}")
    print(
        f"\ntop1_accuracy={report['top1_accuracy']:.4f} | "
        f"correct_calculation_rate={report['correct_calculation_rate']:.4f} | "
        f"automated_score_out_of_60={report['automated_score_out_of_60']}"
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="autosnab-check",
        description="Run AutoSnab check on examples.json against example_answers.json.",
    )
    parser.add_argument(
        "--input",
        type=Path,
        default=Path("examples.json"),
        help="Path to requests JSON (default: examples.json)",
    )
    parser.add_argument(
        "--expected",
        type=Path,
        default=Path("example_answers.json"),
        help="Path to expected answers JSON (default: example_answers.json)",
    )
    parser.add_argument(
        "--api-url",
        type=str,
        default=None,
        help="Optional running server URL (uses local service if omitted)",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="json_output",
        help="Print JSON report only",
    )
    args = parser.parse_args(argv)

    items = msgspec.json.decode(args.input.read_bytes(), type=list[BatchRequestItem])
    expected = json.loads(args.expected.read_text(encoding="utf-8"))

    started = time.perf_counter()
    results = asyncio.run(
        _run_remote(items, args.api_url) if args.api_url else _run_local(items)
    )
    elapsed_s = time.perf_counter() - started
    submission: list[dict[str, Any]] = json.loads(msgspec.json.encode(results))
    report = evaluate_submission(expected, submission)

    if args.json_output:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        _print_report(items, submission, report, elapsed_s)

    return 0 if report["automated_score_out_of_60"] == 60.0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
