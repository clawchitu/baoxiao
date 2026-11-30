"""不变量（plan.md 3.3）：policy="boss" 下每个过夜 > 0 的行程，补贴在所有月份里加起来恰好出现一次，且在返回月。"""

from __future__ import annotations

import datetime as dt
import random
from decimal import Decimal

from app.rules import Entry, Trip, build_rows, month_of, nights, subsidy

T0 = dt.datetime(2026, 1, 1)


def months_between(a: dt.date, b: dt.date) -> list[str]:
    out, y, m = [], a.year, a.month
    while (y, m) <= (b.year, b.month):
        out.append(f"{y:04d}-{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def random_case(rng: random.Random):
    trips, entries = [], []
    for i in range(rng.randint(1, 6)):
        start = dt.date(2026, 1, 1) + dt.timedelta(days=rng.randint(0, 330))
        end = start + dt.timedelta(days=rng.choice([0, 0, 1, 2, 3, 5, 20, 40, 70]))
        trips.append(Trip(f"t{i}", f"地{i}", start, end, T0 + dt.timedelta(seconds=rng.randint(0, 999))))
    for j in range(rng.randint(0, 15)):
        when = dt.date(2025, 12, 1) + dt.timedelta(days=rng.randint(0, 420))
        amt = Decimal(rng.randint(1, 99999)) / 100
        stamp = T0 + dt.timedelta(seconds=rng.randint(0, 999))
        if rng.random() < 0.7:
            t = rng.choice(trips)
            if rng.random() < 0.6:  # 多数记在行程期间，少数提前或滞后
                when = t.start_date + dt.timedelta(days=rng.randint(0, (t.end_date - t.start_date).days))
            entries.append(Entry(f"e{j}", "trip", when, stamp, trip_id=t.id, amt_transport=amt))
        else:
            entries.append(Entry(f"e{j}", "local", when, stamp, client=rng.choice(["甲", "乙"]), amt_office=amt))
    return trips, entries


def test_subsidy_exactly_once_in_return_month():
    rng = random.Random(20261130)
    for _ in range(400):
        trips, entries = random_case(rng)
        dates = [t.start_date for t in trips] + [t.end_date for t in trips] + [e.date for e in entries]
        seen: dict[str, list[tuple[str, Decimal]]] = {t.id: [] for t in trips}
        for m in months_between(min(dates), max(dates)):
            for row in build_rows(m, trips, entries, [], policy="boss"):
                if row.kind == "local":
                    assert row.subsidy == 0
                if row.subsidy:
                    seen[row.trip_id].append((m, row.subsidy))  # type: ignore[index]
                assert row.subtotal == row.transport + row.lodging + row.entertain + row.office + row.subsidy
        for t in trips:
            if nights(t.start_date, t.end_date) > 0:
                assert seen[t.id] == [(month_of(t.end_date), subsidy(t))], (t, seen[t.id])
            else:
                assert seen[t.id] == []
