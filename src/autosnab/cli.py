import argparse
import asyncio
from pathlib import Path

import msgspec

from .core.matcher import match_requests


async def run(input_path: Path, output_path: Path) -> None:
    rows = msgspec.json.decode(input_path.read_text(encoding="utf-8-sig"))
    batch = await match_requests([row["text"] for row in rows], mode="batch")
    submission = []
    for row, result in zip(rows, batch.results, strict=True):
        best = result.selected
        submission.append(
            {
                "request_id": row["request_id"],
                "status": result.status,
                "offer_id": best.offer_id if best else None,
                "packs": best.packs if best else None,
                "quantity": best.quantity if best else None,
                "unit": result.unit,
                "total_rub": best.total_rub if best else None,
            }
        )
    encoded = msgspec.json.Encoder(decimal_format="number").encode(submission)
    output_path.write_bytes(msgspec.json.format(encoded, indent=2) + b"\n")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    asyncio.run(run(args.input, args.output))


if __name__ == "__main__":
    main()
