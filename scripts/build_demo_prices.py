"""Generate the demo's fictitious prices: python scripts/build_demo_prices.py [--stdout]

No market data goes in. Each series is a seeded random walk pinned to the demo's own trade prices and to
round, made-up end values.
"""

import math
import random
import sys
from datetime import date, timedelta
from pathlib import Path

START, END = date(2022, 8, 1), date(2023, 6, 23)
TARGET = Path(__file__).resolve().parents[1] / "src/finn_book/demo/prices.csv"
# ticker: (daily volatility, the days whose value is fixed)
SERIES: dict[str, tuple[float, dict[date, float]]] = {
    "IBOV": (0.007, {START: 100_000, END: 110_000}),
    "MGLU3": (0.018, {START: 2.60, date(2022, 12, 16): 2.37, date(2023, 1, 16): 3.85, END: 3.00}),
    "TTEN3": (0.010, {START: 9.00, date(2023, 1, 2): 9.36, END: 11.00}),
    "WEGE3": (0.009, {START: 27.00, date(2022, 8, 30): 28.39, date(2022, 9, 12): 31.72, END: 35.00}),
}


def weekdays() -> list[date]:
    days = [START + timedelta(days=n) for n in range((END - START).days + 1)]
    return [day for day in days if day.weekday() < 5]


def walk(ticker: str, volatility: float, pins: dict[date, float]) -> list[tuple[date, int]]:
    rng = random.Random(f"mybudget-demo-{ticker}")  # noqa: S311 - reproducible, not secret
    days = weekdays()
    fixed = sorted(pins)
    points = {day: math.log(pins[day]) for day in fixed}
    for left, right in zip(fixed, fixed[1:], strict=False):
        between = [day for day in days if left <= day <= right]
        drift = [0.0]
        for _ in between[1:]:
            drift.append(drift[-1] + (rng.random() - 0.5) * 2 * volatility)
        last = len(between) - 1
        for step, day in enumerate(between[1:-1], start=1):
            share = step / last
            straight = points[left] + (points[right] - points[left]) * share
            points[day] = straight + drift[step] - drift[-1] * share  # a bridge: both ends stay pinned
    return [(day, round(math.exp(points[day]) * 100) * 10_000) for day in days]


def render() -> str:
    lines = ["ticker,date,close_e6"]
    for ticker, (volatility, pins) in sorted(SERIES.items()):
        lines += [f"{ticker},{day.isoformat()},{value}" for day, value in walk(ticker, volatility, pins)]
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    if "--stdout" in sys.argv:
        sys.stdout.write(render())
    else:
        TARGET.write_text(render(), encoding="utf-8")
