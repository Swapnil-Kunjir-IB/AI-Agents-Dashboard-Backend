"""Disruptions: several failures with the same cause close together. Shared by Executive and Operations."""

from dataclasses import dataclass
from datetime import datetime, timedelta

from dashboard_api.domain.facts import TurnFact
from dashboard_api.domain.rules import Cause, cause_of, is_failed
from dashboard_api.services.store import RequestContext

#: Used when nothing has worked since: the disruption is shown as lasting this long after the last failure.
OPEN_END = timedelta(minutes=5)


@dataclass(frozen=True)
class Disruption:
    """One disruption.

    Attributes:
        cause: Failure cause shared by its questions.
        start: First failure.
        end: When the same kind of question next worked (an upper limit on recovery).
        rows: The failed questions, oldest first.
    """

    cause: str
    start: datetime
    end: datetime
    rows: list[TurnFact]

    @property
    def minutes(self) -> float:
        """Minutes from the first failure to the next success."""
        return (self.end - self.start).total_seconds() / 60

    @property
    def people(self) -> int:
        """Different people affected."""
        return len({t.person for t in self.rows})


def disruptions_in(ctx: RequestContext, rows: list[TurnFact]) -> list[Disruption]:
    """Group failures: same cause, each within the gap of the previous, at least the minimum count.

    Args:
        ctx: Request context (rules, and the lookup of the next success across all data).
        rows: Questions to look in, oldest first.

    Returns:
        Disruptions, oldest first.
    """
    th = ctx.cfg.thresholds
    gap = timedelta(minutes=th.disruption_gap_minutes)
    groups: list[list[TurnFact]] = []
    for t in sorted((t for t in rows if is_failed(t)), key=lambda t: t.start):
        c = cause_of(t)
        target = next((g for g in reversed(groups) if cause_of(g[0]) == c and t.start - g[-1].start <= gap), None)
        if target is not None:
            target.append(t)
        else:
            groups.append([t])
    out = []
    for g in groups:
        if len(g) < th.disruption_min_failures:
            continue
        cause = cause_of(g[0])
        nxt = ctx.store.next_success(ctx.version, g[-1].start, uses_cristal=cause != Cause.COPILOT)
        out.append(Disruption(cause=cause, start=g[0].start, end=nxt or g[-1].start + OPEN_END, rows=g))
    return out
