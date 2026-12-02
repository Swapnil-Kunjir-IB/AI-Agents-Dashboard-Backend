"""Operations left column and the registry of sections the route serves."""


# The sections are long lists of figures by design; splitting them would scatter related formulas.
# pylint: disable=too-many-locals

from dashboard_api.domain.rules import (
    is_failed,
)
from dashboard_api.schemas.common import Metric
from dashboard_api.schemas.operations import (
    OpsAreaSummary,
    OpsSectionParams,
    OpsSummary,
)
from dashboard_api.services.ops_issues import issue_counts
from dashboard_api.services.ops_sections import (
    consumption,
    data_freshness,
    early_warnings,
    failures,
    performance,
    quality_checks,
    releases,
    sql_health,
    telemetry,
    usage,
)
from dashboard_api.services.store import RequestContext

# ---------- left column ----------


def _grade(v: float | None, good: float, watch: float, *, lower: bool = False) -> str:
    """On track / watch / needs attention against two limits.

    Args:
        v: Value.
        good: Limit for on track.
        watch: Limit for watch.
        lower: Lower values are better.

    Returns:
        Status key, or ``none`` without a value.
    """
    if v is None:
        return "none"
    ok, meh = (v <= good, v <= watch) if lower else (v >= good, v >= watch)
    return "on_track" if ok else "watch" if meh else "attention"


def summary(ctx: RequestContext) -> OpsSummary:
    """Figure, status and one line per area for the Operations left column.

    Args:
        ctx: Request context.

    Returns:
        The summary.
    """
    cur = ctx.cur
    rows = cur.rows
    day = OpsSectionParams()

    def val(ms: list[Metric], key: str) -> float | None:
        return next((m.value for m in ms if m.key == key), None)

    def txt(ms: list[Metric], key: str) -> str:
        return next((m.text or "—" for m in ms if m.key == key), "—")

    counts = issue_counts(ctx)
    warn = early_warnings(ctx, day).metrics
    perf = performance(ctx, day).metrics
    fail = failures(ctx, day).metrics
    sql = sql_health(ctx).metrics
    cons = consumption(ctx, day).metrics
    use = usage(ctx, OpsSectionParams(rows="weekday")).metrics
    fresh = data_freshness(ctx).metrics
    tel = telemetry(ctx, day).metrics
    failed_n = sum(1 for t in rows if is_failed(t))
    thr = val(warn, "throttled") or 0
    p95 = val(perf, "p95Wait")
    rate = val(fail, "failureRate")
    rft = val(sql, "rightFirstTime")
    cpq, waste = val(cons, "costPerQuestionOps"), val(cons, "wastedSpendOps") or 0.0
    waste_share = waste / (cpq * len(rows)) if cpq and rows else 0.0
    stale = val(fresh, "staleTablesUsed")
    linked = val(tel, "tracesLinked")
    c, dsum = counts.counts, counts.disruptions
    latest = max(ctx.info.releases, key=lambda r: r.live_from, default=None)
    tg = ctx.cfg.targets

    areas = [
        OpsAreaSummary(
            id="issues",
            value=dsum.count + c["recurringErrors"],
            unit="count",
            status="attention" if dsum.count else "watch" if c["recurringErrors"] else "on_track",
            detail=f"{dsum.count} disruptions · {c['recurringErrors']} errors",
        ),
        OpsAreaSummary(
            id="early-warnings",
            value=val(warn, "tokensPerAnswer"),
            unit="tokens",
            status="watch" if thr else "on_track",
            detail=f"tokens per answer · {int(thr)} throttled",
        ),
        OpsAreaSummary(
            id="performance",
            value=val(perf, "medianWait"),
            unit="seconds",
            status=_grade(p95, tg.avg_wait_watch_seconds, tg.avg_wait_watch_seconds * 1.5, lower=True),
            detail="median · 95th pct " + ("—" if p95 is None else f"{round(p95)} sec"),
        ),
        OpsAreaSummary(
            id="failures",
            value=rate,
            unit="pct",
            status=_grade(rate, 0.02, 0.1, lower=True),
            detail=f"failure rate · {failed_n} failed",
        ),
        OpsAreaSummary(
            id="sql-health", value=rft, unit="pct", status=_grade(rft, 0.95, 0.85), detail="right first time"
        ),
        OpsAreaSummary(
            id="quality-checks",
            value=None,
            unit="text",
            text="—",
            status="none",
            status_text="Not connected yet",
            detail="quality checks",
        ),
        OpsAreaSummary(
            id="consumption",
            value=cpq,
            unit="usd",
            status=_grade(waste_share, 0.05, 0.1, lower=True),
            detail=f"per question · {round(waste_share * 100)}% wasted",
        ),
        OpsAreaSummary(
            id="usage",
            value=None,
            unit="text",
            text=txt(use, "busiestHour"),
            status="none",
            status_text="Busiest weekday " + txt(use, "busiestWeekday"),
            detail="busiest hour (UTC)",
        ),
        OpsAreaSummary(
            id="data-freshness",
            value=stale,
            unit="count",
            status="none" if stale is None else "watch" if stale else "on_track",
            status_text="Not configured" if stale is None else None,
            detail="stale tables in use",
        ),
        OpsAreaSummary(
            id="telemetry",
            value=linked,
            unit="pct",
            status=_grade(linked, tg.traces_linked, 0.9),
            detail=f"traces linked · target {round(tg.traces_linked * 100)}%",
        ),
        OpsAreaSummary(
            id="releases",
            value=len(ctx.info.releases),
            unit="count",
            status="none",
            status_text=f"Latest: {latest.agent} {latest.ver}" if latest else "None recorded",
            detail=f"{latest.live_from.day} {latest.live_from:%b}" if latest else "add them in config/releases.json",
        ),
    ]
    return OpsSummary(questions=len(rows), failed=failed_n, waiting_review=0, areas=areas)


SECTIONS = {
    "early-warnings": early_warnings,
    "performance": performance,
    "failures": failures,
    "consumption": consumption,
    "usage": usage,
    "telemetry": telemetry,
}
SECTIONS_NO_PARAMS = {
    "sql-health": sql_health,
    "quality-checks": quality_checks,
    "data-freshness": data_freshness,
    "releases": releases,
}
