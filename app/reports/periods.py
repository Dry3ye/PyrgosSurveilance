"""Report periods in the configured local timezone, half-open, converted to UTC.

Weekly: Monday 00:00 (inclusive) to the next Monday 00:00 (exclusive).
Monthly: the 1st 00:00 (inclusive) to the next 1st 00:00 (exclusive).

A report for a period is due at ``delivery_hour`` local on the day the period ends.
The weekly and monthly schedules are independent; they coincide on the first Monday of a
month, and each is generated on its own.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from typing import Literal
from zoneinfo import ZoneInfo

ReportType = Literal["weekly", "monthly"]


@dataclass(frozen=True)
class Period:
    report_type: ReportType
    label: str
    local_start: datetime  # aware, in the reporting timezone
    local_end: datetime  # exclusive

    @property
    def start_utc(self) -> datetime:
        return self.local_start.astimezone(timezone.utc)

    @property
    def end_utc(self) -> datetime:
        return self.local_end.astimezone(timezone.utc)


def _midnight(day: date, tz: ZoneInfo) -> datetime:
    return datetime.combine(day, time(0, 0), tzinfo=tz)


def weekly_period(day: date, tz: ZoneInfo) -> Period:
    """The Monday-to-Monday period that contains ``day``."""
    monday = day - timedelta(days=day.weekday())
    iso = monday.isocalendar()
    return Period(
        "weekly",
        f"{iso.year}-W{iso.week:02d}",
        _midnight(monday, tz),
        _midnight(monday + timedelta(days=7), tz),
    )


def monthly_period(year: int, month: int, tz: ZoneInfo) -> Period:
    start = date(year, month, 1)
    end = date(year + (month == 12), month % 12 + 1, 1)
    return Period("monthly", f"{year}-{month:02d}", _midnight(start, tz), _midnight(end, tz))


def period_containing(report_type: ReportType, day: date, tz: ZoneInfo) -> Period:
    if report_type == "weekly":
        return weekly_period(day, tz)
    return monthly_period(day.year, day.month, tz)


def scheduled_at(period: Period, delivery_hour: int, tz: ZoneInfo) -> datetime:
    """When the period's report is due: ``delivery_hour`` local on the day it ends."""
    end_day = period.local_end.date()
    return datetime.combine(end_day, time(delivery_hour, 0), tzinfo=tz)


def closed_periods_due(
    report_type: ReportType,
    *,
    now_utc: datetime,
    rollout: date,
    delivery_hour: int,
    tz: ZoneInfo,
) -> list[Period]:
    """Closed periods whose report is due at ``now_utc``, oldest first.

    Periods starting before ``rollout`` are never included.  The currently open period
    never qualifies, because its delivery time lies after its end.
    """
    now_local = now_utc.astimezone(tz)
    cur = period_containing(report_type, now_local.date(), tz)
    out: list[Period] = []
    while True:
        cand = period_containing(report_type, cur.local_start.date() - timedelta(days=1), tz)
        if cand.local_start.date() < rollout:
            break
        # Due times are not monotone across a period boundary (a period can end after
        # "now" while an earlier one has already been due), so skip rather than stop.
        if scheduled_at(cand, delivery_hour, tz) <= now_utc:
            out.append(cand)
        cur = cand
    out.reverse()
    return out
