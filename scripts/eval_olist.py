"""Run a small live question-to-SQL smoke evaluation against the local Olist database."""

import argparse
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

import yaml

from app.main import answer_question, gateway

CASES_PATH = Path(__file__).resolve().parents[1] / "evals" / "olist_smoke.yml"


def scalar(result) -> Decimal:
    if len(result.rows) != 1 or len(result.rows[0]) != 1:
        raise ValueError("Expected exactly one scalar result")
    try:
        return Decimal(str(next(iter(result.rows[0].values()))))
    except (InvalidOperation, TypeError) as exc:
        raise ValueError("Expected a numeric result") from exc


def normalize_value(value):
    if value is None:
        return ("null", "")
    if isinstance(value, bool):
        return ("bool", str(value))
    if isinstance(value, (int, float, Decimal)):
        return ("number", str(Decimal(str(value)).normalize()))
    if isinstance(value, (datetime, date)):
        return ("date", value.isoformat())
    return ("text", str(value))


def row_set(result):
    rows = [
        tuple(sorted((normalize_value(value) for value in row.values()), key=repr))
        for row in result.rows
    ]
    return sorted(rows, key=repr)


def main() -> int:
    if gateway is None:
        raise SystemExit("No source database is configured")

    cases = yaml.safe_load(CASES_PATH.read_text(encoding="utf-8"))["cases"]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", help="run only the case with this ID")
    args = parser.parse_args()
    if args.case:
        cases = [case for case in cases if case["id"] == args.case]
        if not cases:
            raise SystemExit(f"Unknown evaluation case: {args.case}")

    failures = 0
    for case in cases:
        try:
            response = answer_question(case["question"])
            expected_status = case.get("expected_status", "completed")
            if response.status != expected_status:
                raise ValueError(
                    f"expected status {expected_status}, received {response.status}"
                )
            if expected_status == "needs_clarification":
                if not response.clarification:
                    raise ValueError("clarification response was empty")
                print(f"PASS {case['id']}: clarification requested", flush=True)
                continue
            if response.result is None:
                raise ValueError("completed response did not include a result")

            expected_result = gateway.run(case["reference_sql"])
            if len(expected_result.rows) == 1 and len(expected_result.rows[0]) == 1:
                expected = scalar(expected_result)
                actual = scalar(response.result)
                passed = abs(actual - expected) <= Decimal(str(case.get("tolerance", 0)))
                summary = f"expected={expected} actual={actual}"
            else:
                expected_rows = row_set(expected_result)
                actual_rows = row_set(response.result)
                passed = actual_rows == expected_rows
                summary = f"expected_rows={len(expected_rows)} actual_rows={len(actual_rows)}"
                if not passed:
                    missing = [row for row in expected_rows if row not in actual_rows]
                    extra = [row for row in actual_rows if row not in expected_rows]
                    print(f"  missing rows (first 3): {missing[:3]}", flush=True)
                    print(f"  extra rows (first 3): {extra[:3]}", flush=True)
                    print(f"  generated SQL: {response.sql}", flush=True)
            if not passed:
                failures += 1
            print(f"{'PASS' if passed else 'FAIL'} {case['id']}: {summary}", flush=True)
        except Exception as exc:
            failures += 1
            print(f"FAIL {case['id']}: {type(exc).__name__}: {exc}", flush=True)

    print(f"Smoke evaluation: {len(cases) - failures}/{len(cases)} passed", flush=True)
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
