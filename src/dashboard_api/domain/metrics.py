"""Arithmetic shared by every section: windows, buckets, series, breakdowns, percentiles and the Metric shape."""

from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from statistics import fmean
from typing import Any

from dashboard_api.domain.facts import TurnFact
from dashboard_api.schemas.common import Better, BreakdownItem, Metric, MetricUnit, SeriesPoint, TimeSeries


@dataclass(frozen=True)
class Window:
    """The questions in one date window.

    Attributes:
        rows: Questions in the window, oldest first.
        start: First day (UTC).
        end: Last day (UTC), inclusive.
    """

    rows: list[TurnFact]
    start: date
    end: date

    @property
    def days(self) -> int:
        """Days in the window."""
        return (self.end - self.start).days + 1


def share(part: float, whole: float) -> float | None:
    """``part / whole``, or None when there's nothing to divide by.

    Args:
        part: Numerator.
        whole: Denominator.

    Returns:
        The share, or None.
    """
    return part / whole if whole else None


def mean(values: Iterable[float]) -> float | None:
    """Average, or None for no values.

    Args:
        values: Numbers.

    Returns:
        The mean, or None.
    """
    v = list(values)
    return fmean(v) if v else None


def percentile(values: Sequence[float], q: float) -> float | None:
    """Nearest-rank percentile, as the frontend's sample data computes it.

    Args:
        values: Numbers.
        q: Quantile between 0 and 1.

    Returns:
        The value at that rank, or None for no values.
    """
    if not values:
        return None
    s = sorted(values)
    return s[min(len(s) - 1, round(q * (len(s) - 1)))]


def people(rows: Iterable[TurnFact]) -> set[str]:
    """Distinct people.

    Args:
        rows: Questions.

    Returns:
        Person names.
    """
    return {t.person for t in rows}


def metric(
    key: str, unit: MetricUnit, better: Better, value: float | None, previous: float | None = None, **extra: Any
) -> Metric:
    """Build one figure.

    Args:
        key: Metric key the frontend knows.
        unit: How the value is formatted.
        better: Which direction is good.
        value: Current value.
        previous: Comparison value.
        **extra: ``scalable``, ``note``, ``text``, ``badge`` or ``unavailable_reason``.

    Returns:
        The metric.
    """
    return Metric(key=key, unit=unit, better=better, value=value, previous=previous, **extra)


def both(cur: Window, prev: Window | None, fn: Callable[[Window], float | None]) -> tuple[float | None, float | None]:
    """A figure for the current window and, when there is data, the comparison window.

    Args:
        cur: Current window.
        prev: Comparison window, or None.
        fn: Computes the figure for a window.

    Returns:
        ``(current, previous)``.
    """
    return fn(cur), (fn(prev) if prev is not None and prev.rows else None)


def unavailable(key: str, unit: MetricUnit, better: Better, reason: str, **extra: Any) -> Metric:
    """A figure that can't be computed yet, with the reason shown in its place.

    Args:
        key: Metric key.
        unit: Unit.
        better: Direction.
        reason: Shown instead of the comparison.
        **extra: Other Metric fields (e.g. ``badge``).

    Returns:
        The metric with a null value.
    """
    return metric(key, unit, better, None, None, unavailable_reason=reason, **extra)


def text_metric(key: str, text: str, note: str | None = None, **extra: Any) -> Metric:
    """A figure shown as text ("14:00", "Wed").

    Args:
        key: Metric key.
        text: What to show.
        note: Line under it.
        **extra: Other Metric fields.

    Returns:
        The metric.
    """
    return metric(key, "text", "none", None, None, text=text, note=note, **extra)


def buckets(start: date, end: date, granularity: str) -> list[tuple[date, date]]:
    """Day buckets, or Monday–Sunday buckets clipped to the window.

    Args:
        start: First day.
        end: Last day.
        granularity: ``day`` or ``week``.

    Returns:
        ``(first, last)`` day of each bucket.
    """
    out: list[tuple[date, date]] = []
    d = start
    while d <= end:
        last = min(end, d + timedelta(days=6 - d.weekday())) if granularity == "week" else d
        out.append((d, last))
        d = last + timedelta(days=1)
    return out


def series(
    w: Window,
    granularity: str,
    values_of: Callable[[list[TurnFact], tuple[date, date]], dict[str, float | None]],
    rows: list[TurnFact] | None = None,
) -> TimeSeries:
    """A time series over the window.

    Args:
        w: Window.
        granularity: ``day`` or ``week``.
        values_of: Values for the questions in one bucket.
        rows: Questions to bucket instead of ``w.rows`` (e.g. one type only).

    Returns:
        One point per bucket.
    """
    pool = w.rows if rows is None else rows
    by_day: dict[date, list[TurnFact]] = {}
    for t in pool:
        by_day.setdefault(t.start.date(), []).append(t)
    points = []
    for first, last in buckets(w.start, w.end, granularity):
        bucket_rows = [t for i in range((last - first).days + 1) for t in by_day.get(first + timedelta(days=i), [])]
        points.append(
            SeriesPoint(date_from=first, date_to=last, n=len(bucket_rows), values=values_of(bucket_rows, (first, last)))
        )
    return TimeSeries(granularity=granularity, points=points)


def breakdown(labels: Iterable[str], detail: Callable[[str], str | None] | None = None) -> list[BreakdownItem]:
    """Count each label, largest first.

    Args:
        labels: One label per counted item.
        detail: Tooltip text per label.

    Returns:
        Breakdown rows.
    """
    counts = Counter(labels)
    return [BreakdownItem(label=k, value=v, detail=detail(k) if detail else None) for k, v in counts.most_common()]


def round_to(value: float | None, digits: int) -> float | None:
    """Round, keeping None.

    Args:
        value: Number or None.
        digits: Decimal places.

    Returns:
        The rounded number, or None.
    """
    return None if value is None else round(value, digits)
