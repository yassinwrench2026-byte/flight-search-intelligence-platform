"""Analytics helpers for observed fare trends and carbon-emission summaries."""

from __future__ import annotations

from decimal import Decimal
from typing import Any


def summarize_observed_fares(observations: list[dict[str, Any]]) -> dict[str, Any]:
    """
    Summarize stored historical fare observations.
    Explicitly labels all metrics as observed historical snapshots, not predictive forecasts.
    """
    if not observations:
        return {
            "count": 0,
            "min_price": None,
            "max_price": None,
            "avg_price": None,
            "currency": None,
            "note": "No historical observations stored yet.",
        }

    prices = [Decimal(str(row["total_price"])) for row in observations if row.get("total_price") is not None]
    if not prices:
        return {
            "count": len(observations),
            "min_price": None,
            "max_price": None,
            "avg_price": None,
            "currency": observations[0].get("currency"),
            "note": "Stored observations do not contain numeric fares.",
        }

    avg = (sum(prices) / Decimal(len(prices))).quantize(Decimal("0.01"))
    return {
        "count": len(prices),
        "min_price": min(prices),
        "max_price": max(prices),
        "avg_price": avg,
        "currency": observations[0].get("currency", "INR"),
        "note": "Observed historical search snapshots only (not predictive price forecasts).",
    }
