"""Contribution decomposition with an explicit reconciliation check."""

import math
from decimal import Decimal, InvalidOperation
from typing import Any


class ContributionError(ValueError):
    """Raised when contribution inputs are incomplete or do not reconcile."""


def _number(value: Any, field: str) -> float:
    if value is None or isinstance(value, bool):
        raise ContributionError(f"{field} must be a finite number")
    try:
        number = float(Decimal(str(value)))
    except (InvalidOperation, ValueError, TypeError, OverflowError) as exc:
        raise ContributionError(f"{field} must be a finite number") from exc
    if not math.isfinite(number):
        raise ContributionError(f"{field} must be a finite number")
    return number


def decompose_contributions(rows: list[dict[str, Any]], top_n: int = 10) -> dict[str, Any]:
    if not rows:
        raise ContributionError("The query returned no segments")
    if not 1 <= top_n <= 100:
        raise ContributionError("top_n must be between 1 and 100")

    expected = {"segment", "baseline", "current", "overall_baseline", "overall_current"}
    seen: set[str] = set()
    segments = []
    overall_baseline = None
    overall_current = None
    for index, row in enumerate(rows):
        missing = expected - row.keys()
        if missing:
            raise ContributionError("Query rows must include segment, baseline, current, "
                                    "overall_baseline, and overall_current columns")
        if row["segment"] is None:
            label = "(null)"
        else:
            label = str(row["segment"])
        if label in seen:
            raise ContributionError(f"Duplicate segment value at row {index + 1}")
        seen.add(label)
        baseline = _number(row["baseline"], "baseline")
        current = _number(row["current"], "current")
        row_overall_baseline = _number(row["overall_baseline"], "overall_baseline")
        row_overall_current = _number(row["overall_current"], "overall_current")
        if overall_baseline is None:
            overall_baseline = row_overall_baseline
            overall_current = row_overall_current
        elif not (
            math.isclose(overall_baseline, row_overall_baseline, rel_tol=1e-12, abs_tol=1e-9)
            and math.isclose(overall_current, row_overall_current, rel_tol=1e-12, abs_tol=1e-9)
        ):
            raise ContributionError("Overall totals must be constant on every query row")
        segments.append({"segment": label, "baseline": baseline, "current": current,
                         "contribution": current - baseline})

    change = overall_current - overall_baseline
    segment_baseline = sum(row["baseline"] for row in segments)
    segment_current = sum(row["current"] for row in segments)
    contribution_sum = sum(row["contribution"] for row in segments)
    baseline_tolerance = max(1e-8, abs(overall_baseline) * 1e-9)
    current_tolerance = max(1e-8, abs(overall_current) * 1e-9)
    change_tolerance = max(1e-8, abs(change) * 1e-9)
    if not math.isclose(segment_baseline, overall_baseline, rel_tol=1e-9,
                        abs_tol=baseline_tolerance):
        raise ContributionError("Segment baseline values do not reconcile to the overall baseline")
    if not math.isclose(segment_current, overall_current, rel_tol=1e-9,
                        abs_tol=current_tolerance):
        raise ContributionError("Segment current values do not reconcile to the overall current total")
    if not math.isclose(contribution_sum, change, rel_tol=1e-9, abs_tol=change_tolerance):
        raise ContributionError("Segment contributions do not reconcile to the overall change")

    for row in segments:
        row["share_of_change_percent"] = (
            row["contribution"] / change * 100 if change != 0 else None
        )
    segments.sort(key=lambda row: abs(row["contribution"]), reverse=True)
    return {
        "verified": True,
        "overall_baseline": overall_baseline,
        "overall_current": overall_current,
        "overall_change": change,
        "segments_returned": len(segments),
        "segments": segments[:top_n],
    }
