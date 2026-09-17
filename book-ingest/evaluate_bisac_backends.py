#!/usr/bin/env python3
"""Read-only comparison of recorded/OpenRouter and TypeSafe BISAC results."""

from __future__ import annotations

import argparse
import json
import time
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import bisac_openrouter
import bisac_typesafe

DEFAULT_AUDIT = Path("/mnt/raid/media/library-ingest/bisac-audit.jsonl")


def _overlap(left: list[str], right: list[str]) -> float:
    union = set(left) | set(right)
    return len(set(left) & set(right)) / len(union) if union else 1.0


def _percentile(values: list[float], fraction: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    return ordered[round((len(ordered) - 1) * fraction)]


def _load_gold(path: Path | None) -> dict[str, list[str]]:
    if path is None:
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, dict):
        return {str(isbn): list(subjects) for isbn, subjects in data.items()}
    return {str(item["isbn"]): list(item["subjects"]) for item in data}


def _gold_metrics(predicted: list[str], expected: list[str]) -> dict[str, Any]:
    predicted_set = set(predicted)
    expected_set = set(expected)
    shared = predicted_set & expected_set
    return {
        "same_primary": bool(predicted and expected and predicted[0] == expected[0]),
        "precision": len(shared) / len(predicted_set) if predicted_set else 0.0,
        "recall": len(shared) / len(expected_set) if expected_set else 0.0,
        "set_overlap": _overlap(predicted, expected),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=DEFAULT_AUDIT)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--gold", type=Path, help="reviewed JSON mapping ISBNs to ordered BISAC code lists")
    parser.add_argument("--limit", type=int)
    parser.add_argument(
        "--rerun-openrouter",
        action="store_true",
        help="spend new OpenRouter calls instead of comparing with the recorded classification",
    )
    args = parser.parse_args()

    records = [json.loads(line) for line in args.input.read_text(encoding="utf-8").splitlines() if line.strip()]
    if args.limit is not None:
        records = records[: args.limit]
    gold = _load_gold(args.gold)
    comparisons: list[dict[str, Any]] = []
    for index, record in enumerate(records, 1):
        print(f"[{index}/{len(records)}] {record['metadata'].get('title') or record['isbn']}", flush=True)
        old = record.get("classification")
        if args.rerun_openrouter:
            started = time.monotonic()
            old = asdict(bisac_openrouter.classify(record["isbn"], record["metadata"], record["google_books_preliminary_hints"]))
            old["latency_seconds"] = round(time.monotonic() - started, 3)
        comparison: dict[str, Any] = {
            "isbn": record["isbn"],
            "title": record["metadata"].get("title", ""),
            "openrouter": old,
        }
        try:
            started = time.monotonic()
            jev = asdict(bisac_typesafe.classify(
                record["isbn"], record["metadata"], record["google_books_preliminary_hints"]
            ))
            jev["wall_seconds"] = round(time.monotonic() - started, 3)
            comparison["typesafe"] = jev
            old_codes = list((old or {}).get("subjects") or [])
            comparison["agreement"] = {
                "same_primary": bool(old_codes and jev["subjects"] and old_codes[0] == jev["subjects"][0]),
                "set_overlap": _overlap(old_codes, jev["subjects"]),
            }
            expected = gold.get(str(record["isbn"]))
            if expected:
                comparison["gold"] = {
                    "subjects": expected,
                    "openrouter": _gold_metrics(old_codes, expected),
                    "typesafe": _gold_metrics(jev["subjects"], expected),
                }
        except Exception as error:
            comparison["typesafe_error"] = f"{type(error).__name__}: {error}"
        comparisons.append(comparison)

    successful = [item for item in comparisons if "typesafe" in item]
    reviewed = [item for item in successful if "gold" in item]
    latencies = [float(item["typesafe"]["wall_seconds"]) for item in successful]
    usages = [item["typesafe"].get("details", {}).get("usage", {}) for item in successful]
    report = {
        "created_at": datetime.now(timezone.utc).isoformat(),
        "source": str(args.input),
        "note": "Agreement with historical OpenRouter output is not a correctness score; review disagreements manually.",
        "summary": {
            "records": len(comparisons),
            "typesafe_successes": len(successful),
            "typesafe_failures": len(comparisons) - len(successful),
            "same_primary_as_recorded": sum(item["agreement"]["same_primary"] for item in successful),
            "mean_set_overlap_with_recorded": (
                sum(item["agreement"]["set_overlap"] for item in successful) / len(successful)
                if successful else None
            ),
            "typesafe_latency_seconds": {
                "p50": _percentile(latencies, 0.50),
                "p95": _percentile(latencies, 0.95),
            },
            "typesafe_tokens": {
                "input": sum(int(usage.get("input_tokens", 0)) for usage in usages),
                "output": sum(int(usage.get("output_tokens", 0)) for usage in usages),
            },
            "reviewed_records": len(reviewed),
            "gold_primary_accuracy": {
                backend: (
                    sum(item["gold"][backend]["same_primary"] for item in reviewed) / len(reviewed)
                    if reviewed else None
                )
                for backend in ("openrouter", "typesafe")
            },
            "gold_mean_set_overlap": {
                backend: (
                    sum(item["gold"][backend]["set_overlap"] for item in reviewed) / len(reviewed)
                    if reviewed else None
                )
                for backend in ("openrouter", "typesafe")
            },
        },
        "comparisons": comparisons,
    }
    rendered = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        args.output.write_text(rendered, encoding="utf-8")
        print(f"Wrote {args.output}")
    else:
        print(rendered)
    return 0 if len(successful) == len(comparisons) else 1


if __name__ == "__main__":
    raise SystemExit(main())
