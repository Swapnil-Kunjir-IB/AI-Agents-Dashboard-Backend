"""Executive summary figures: overview counts, the five areas, and each area's detail."""

import calendar
from collections import defaultdict
from datetime import date, timedelta

from dashboard_api.domain.config import DashboardConfig
from dashboard_api.domain.facts import TurnFact
from dashboard_api.domain.metrics import (
    Window,
    both,
    breakdown,
    mean,
    metric,
    people,
    round_to,
    series,
    share,
    unavailable,
)
from dashboard_api.domain.rules import (
    Cause,
    area_of,
    cause_of,
    copilot_cost,
    cristal_cost,
    cristal_model_cost,
    is_answered,
    is_denied,
    is_failed,
    question_cost,
    retry_cost,
    spend_of,
    tool_of,
)
from dashboard_api.schemas.common import BreakdownItem, Overview, OverviewCounts, TimeSeries
from dashboard_api.schemas.executive import (
    AdoptionParams,
    AdoptionSection,
    ByGranularity,
    CostSection,
    ExecSummary,
    ExperienceParams,
    ExperienceSection,
    GlanceTile,
    Headline,
    MonthSpend,
    QualitySection,
    QualityTargets,
    ReliabilitySection,
)
from dashboard_api.services.disruptions import disruptions_in
from dashboard_api.services.store import RequestContext

#: Shown wherever a figure needs the automatic quality checks (MLflow assessments), not joined yet.
NO_QUALITY = "Quality checks aren't connected yet"
#: Shown wherever a figure needs Copilot thumbs up/down, not in e2e_turns yet.
NO_FEEDBACK = "User feedback isn't connected yet"
WAIT_BANDS: list[tuple[str, float, float]] = [
    ("Under 15 sec", 0, 15),
    ("15–30 sec", 15, 30),
    ("30–60 sec", 30, 60),
    ("1–1.5 min", 60, 90),
    ("Over 1.5 min", 90, 1e9),
]
CRISTAL_CAUSES = {Cause.CRISTAL, Cause.DOWN, Cause.TIMEOUT}
DAYS_PER_WEEK = 7


# ---------- shared measures ----------


def answered_share(rows: list[TurnFact]) -> float | None:
    """Answered questions as a share of all questions except blocked access.

    Args:
        rows: Questions.

    Returns:
        The share, or None without questions.
    """
    denied = sum(1 for t in rows if is_denied(t))
    failed = sum(1 for t in rows if is_failed(t))
    return share(len(rows) - denied - failed, len(rows) - denied)


def counts_of(rows: list[TurnFact]) -> OverviewCounts:
    """Header counts for a set of questions.

    Args:
        rows: Questions.

    Returns:
        Questions, conversations, people and failures.
    """
    return OverviewCounts(
        questions=len(rows),
        conversations=len({t.conversation_id for t in rows}),
        active_users=len(people(rows)),
        failed=sum(1 for t in rows if is_failed(t)),
    )


def regular_users(w: Window, cfg: DashboardConfig) -> int | None:
    """People who used it on at least N days a week on average (needs a week of data).

    Args:
        w: Window.
        cfg: Business rules.

    Returns:
        The count, or None for windows under 7 days.
    """
    if w.days < DAYS_PER_WEEK:
        return None
    days: dict[str, set[date]] = defaultdict(set)
    for t in w.rows:
        days[t.person].add(t.start.date())
    weeks = max(1.0, w.days / DAYS_PER_WEEK)
    return sum(1 for d in days.values() if len(d) / weeks >= cfg.thresholds.regular_days_per_week)


def ended_after_problem(rows: list[TurnFact], cfg: DashboardConfig) -> int:
    """Conversations whose last question in the window failed or was very slow.

    Args:
        rows: Questions, oldest first.
        cfg: Business rules.

    Returns:
        Number of conversations.
    """
    last: dict[str, TurnFact] = {}
    for t in rows:
        last[t.conversation_id] = t
    return sum(1 for t in last.values() if is_failed(t) or t.wait_s > cfg.thresholds.ended_after_problem_seconds)


def status(good: bool, watch: bool) -> str:
    """On track / watch / needs attention.

    Args:
        good: Meets the target.
        watch: Within the watch band.

    Returns:
        The status key.
    """
    return "on_track" if good else "watch" if watch else "attention"


class MonthTotals:
    """This calendar month's spend per day and the forecast, for the month containing the window's last day."""

    def __init__(self, ctx: RequestContext) -> None:
        """Compute the month.

        Args:
            ctx: Request context.
        """
        through = ctx.query.date_to
        self.first = through.replace(day=1)
        self.through = through
        self.days_in_month = calendar.monthrange(through.year, through.month)[1]
        rows = ctx.rows(self.first, through)
        by_day: dict[date, list[TurnFact]] = defaultdict(list)
        for t in rows:
            by_day[t.start.date()].append(t)
        self.daily = [
            spend_of(by_day.get(self.first + timedelta(days=i), []), 1, ctx.cfg)
            for i in range((through - self.first).days + 1)
        ]
        self.forecast_daily = mean(self.daily[-7:]) or 0.0
        self.spent = sum(self.daily)
        self.forecast = self.spent + self.forecast_daily * (self.days_in_month - through.day)


# ---------- endpoints ----------


def overview(ctx: RequestContext) -> Overview:
    """Header counts for the current and comparison windows.

    Args:
        ctx: Request context.

    Returns:
        The overview.
    """
    prev = ctx.prev
    return Overview(current=counts_of(ctx.cur.rows), previous=counts_of(prev.rows) if prev else None)


def summary(ctx: RequestContext) -> ExecSummary:
    """The five Executive areas and the summary sentence.

    Args:
        ctx: Request context.

    Returns:
        Tiles and headline.
    """
    cfg, cur, prev = ctx.cfg, ctx.cur, ctx.prev
    tg = cfg.targets
    rows = cur.rows
    users, prev_users = len(people(rows)), (len(people(prev.rows)) if prev and prev.rows else None)
    wait = mean(t.wait_s for t in rows)
    prev_wait = mean(t.wait_s for t in prev.rows) if prev else None
    succ = answered_share(rows)
    month = MonthTotals(ctx)
    tiles = [
        GlanceTile(
            section="adoption",
            unit="count",
            value=users,
            previous=prev_users,
            target=None,
            status="growing" if prev_users is None or users >= prev_users else "slowing",
        ),
        GlanceTile(
            section="quality", unit="pct", value=None, previous=None, target=tg.trust_score, status="unavailable"
        ),
        GlanceTile(
            section="experience",
            unit="seconds",
            value=wait,
            previous=prev_wait,
            target=tg.avg_wait_seconds,
            status=status((wait or 0) <= tg.avg_wait_seconds, (wait or 0) <= tg.avg_wait_watch_seconds),
        ),
        GlanceTile(
            section="reliability",
            unit="pct",
            value=succ,
            previous=answered_share(prev.rows) if prev else None,
            target=tg.answered_share,
            status=status((succ or 0) >= tg.answered_share, (succ or 0) >= tg.answered_share_watch),
        ),
        GlanceTile(
            section="cost",
            unit="usd",
            value=month.forecast,
            previous=None,
            target=cfg.cost.monthly_budget,
            spent_so_far=month.spent,
            status=status(month.forecast <= cfg.cost.monthly_budget, month.forecast <= cfg.cost.monthly_budget * 1.1),
        ),
    ]
    headline = Headline(
        answered=sum(1 for t in rows if is_answered(t)),
        questions=len(rows),
        people=users,
        used_company_data=sum(1 for t in rows if t.uses_cristal),
        spend=spend_of(rows, cur.days, cfg),
    )
    return ExecSummary(tiles=tiles, headline=headline)


def adoption(ctx: RequestContext, p: AdoptionParams) -> AdoptionSection:
    """Who uses it and how much.

    Args:
        ctx: Request context.
        p: Chart options.

    Returns:
        The section.
    """
    cfg, cur, prev = ctx.cfg, ctx.cur, ctx.prev
    first = ctx.store.first_seen(ctx.version) if ctx.available else {}

    def new_users(w: Window) -> int:
        return sum(1 for x in people(w.rows) if (f := first.get(x)) is not None and w.start <= f.date() <= w.end)

    def returning(w: Window) -> float | None:
        days: dict[str, set[date]] = defaultdict(set)
        for t in w.rows:
            days[t.person].add(t.start.date())
        return share(sum(1 for d in days.values() if len(d) > 1), len(days))

    def regular_share(w: Window) -> float | None:
        r = regular_users(w, cfg)
        return None if r is None else share(r, len(people(w.rows)))

    short = {"unavailable_reason": "Needs at least 7 days of data"} if cur.days < DAYS_PER_WEEK else {}

    def count(rows: list[TurnFact]) -> int:
        if p.count == "users":
            return len(people(rows))
        return len(rows) if p.count == "questions" else len({t.conversation_id for t in rows})

    return AdoptionSection(
        metrics=[
            metric("activeUsers", "count", "up", *both(cur, prev, lambda w: len(people(w.rows)))),
            metric(
                "regularUsers", "count", "up", *both(cur, prev, lambda w: regular_users(w, cfg)), scalable=True, **short
            ),
            metric("regularShare", "pct", "up", *both(cur, prev, regular_share), **short),
            metric("returningShare", "pct", "up", *both(cur, prev, returning)),
            metric("newUsers", "count", "up", *both(cur, prev, new_users)),
            metric(
                "conversations",
                "count",
                "up",
                *both(cur, prev, lambda w: len({t.conversation_id for t in w.rows})),
                scalable=True,
            ),
            metric("questions", "count", "up", *both(cur, prev, lambda w: len(w.rows)), scalable=True),
            metric(
                "companyDataShare",
                "pct",
                "none",
                *both(cur, prev, lambda w: share(sum(1 for t in w.rows if t.uses_cristal), len(w.rows))),
            ),
        ],
        use_over_time=series(cur, p.granularity, lambda rows, _b: {"count": count(rows)}),
        tools=breakdown(tool_of(t, cfg) for t in cur.rows),
        data_areas=breakdown(area_of(t, cfg) for t in cur.rows if t.uses_cristal and t.sql),
    )


def quality(ctx: RequestContext) -> QualitySection:
    """Answer quality. The automatic checks and feedback aren't joined yet, so every figure says so.

    Args:
        ctx: Request context.

    Returns:
        The section with unavailable figures and empty charts.
    """
    tg = ctx.cfg.targets
    return QualitySection(
        metrics=[
            unavailable("trustScore", "pct", "up", NO_QUALITY),
            unavailable("accuracy", "pct", "up", NO_QUALITY),
            unavailable("groundedness", "pct", "up", NO_QUALITY),
            unavailable("completeness", "pct", "up", NO_QUALITY),
            unavailable("checkedShare", "pct", "up", NO_QUALITY),
            unavailable("thumbsDownRate", "pct", "down", NO_FEEDBACK),
        ],
        trend=TimeSeries(granularity="day", points=[]),
        issues=[],
        targets=QualityTargets(trust=tg.trust_score, watch_below=tg.trust_watch_below, issue_threshold=0.7),
        latest_check=None,
    )


def experience(ctx: RequestContext, p: ExperienceParams) -> ExperienceSection:
    """How long people wait.

    Args:
        ctx: Request context.
        p: Chart options.

    Returns:
        The section (feedback figures marked unavailable).
    """
    cfg, cur, prev = ctx.cfg, ctx.cur, ctx.prev
    slow = cfg.thresholds.slow_seconds
    typed = (
        cur.rows if p.question_type == "all" else [t for t in cur.rows if t.uses_cristal == (p.question_type == "C")]
    )
    return ExperienceSection(
        metrics=[
            metric("avgWait", "seconds", "down", *both(cur, prev, lambda w: mean(t.wait_s for t in w.rows))),
            metric(
                "slowShare",
                "pct",
                "down",
                *both(cur, prev, lambda w: share(sum(1 for t in w.rows if t.wait_s > slow), len(w.rows))),
            ),
            unavailable("positiveFeedback", "pct", "up", NO_FEEDBACK),
            unavailable("feedbackShare", "pct", "up", NO_FEEDBACK),
        ],
        wait_trend=series(
            cur,
            p.granularity,
            lambda rows, _b: {"avgWait": round_to(mean(t.wait_s for t in rows), 1) if len(rows) >= 3 else None},  # noqa: PLR2004
            rows=typed,
        ),
        wait_bands=[
            BreakdownItem(label=label, lo=lo, hi=hi, value=sum(1 for t in cur.rows if lo <= t.wait_s < hi))
            for label, lo, hi in WAIT_BANDS
        ],
        slow_seconds=slow,
    )


def reliability(ctx: RequestContext, p: ByGranularity) -> ReliabilitySection:
    """Whether questions get answered without technical failures.

    Args:
        ctx: Request context.
        p: Chart options.

    Returns:
        The section.
    """
    cfg, cur, prev = ctx.cfg, ctx.cur, ctx.prev

    def failed(w: Window) -> list[TurnFact]:
        return [t for t in w.rows if is_failed(t)]

    disrupt = disruptions_in(ctx, cur.rows)
    prev_disrupt = len(disruptions_in(ctx, prev.rows)) if prev and prev.rows else None
    recovery = mean(d.minutes for d in disrupt)
    return ReliabilitySection(
        metrics=[
            metric("answeredShare", "pct", "up", *both(cur, prev, lambda w: answered_share(w.rows))),
            metric("failed", "count", "down", *both(cur, prev, lambda w: len(failed(w))), scalable=True),
            metric(
                "endedAfterProblem",
                "count",
                "down",
                *both(cur, prev, lambda w: ended_after_problem(w.rows, cfg)),
                scalable=True,
            ),
            metric("peopleAffected", "count", "down", *both(cur, prev, lambda w: len(people(failed(w))))),
            metric(
                "outageDays",
                "count",
                "down",
                *both(cur, prev, lambda w: len({t.start.date() for t in failed(w) if cause_of(t) == Cause.DOWN})),
                scalable=True,
            ),
            metric(
                "accessDenied",
                "count",
                "down",
                *both(cur, prev, lambda w: sum(1 for t in w.rows if is_denied(t))),
                scalable=True,
            ),
            metric(
                "disruptions",
                "count",
                "down",
                len(disrupt),
                prev_disrupt,
                note=f"Average recovery up to {round(recovery)} min" if recovery is not None else "None in this period",
            ),
            metric(
                "cristalFailures",
                "count",
                "down",
                *both(cur, prev, lambda w: sum(1 for t in failed(w) if cause_of(t) in CRISTAL_CAUSES)),
                scalable=True,
            ),
        ],
        answered_vs_failed=series(
            cur,
            p.granularity,
            lambda rows, _b: {
                "answered": sum(1 for t in rows if not is_failed(t)),
                "failed": sum(1 for t in rows if is_failed(t)),
            },
        ),
        causes=breakdown(cause_of(t) for t in failed(cur)),
    )


def cost(ctx: RequestContext, p: ByGranularity) -> CostSection:
    """Estimated spend, cost per question and the month's forecast.

    Args:
        ctx: Request context.
        p: Chart options.

    Returns:
        The section.
    """
    cfg, cur, prev = ctx.cfg, ctx.cur, ctx.prev

    def spend(w: Window) -> float:
        return spend_of(w.rows, w.days, cfg)

    def cristal_total(w: Window) -> float:
        return sum(cristal_cost(t, cfg) for t in w.rows) + cfg.cost.host_per_day * w.days

    def wasted(w: Window) -> float:
        return sum(question_cost(t, cfg) for t in w.rows if is_failed(t)) + sum(retry_cost(t, cfg) for t in w.rows)

    month = MonthTotals(ctx)
    rows = cur.rows
    copilot = sum(copilot_cost(t, cfg) for t in rows)
    model = sum(cristal_model_cost(t, cfg) for t in rows)
    sql = sum(1 for t in rows if t.uses_cristal) * cfg.cost.sql_per_query
    host = cfg.cost.host_per_day * cur.days

    def money(v: float) -> str:
        return f"${v:.3f}" if v < 0.1 else f"${v:.2f}"  # noqa: PLR2004

    return CostSection(
        metrics=[
            metric("costPerQuestion", "usd", "down", *both(cur, prev, lambda w: share(spend(w), len(w.rows)))),
            metric("costPerUser", "usd", "none", *both(cur, prev, lambda w: share(spend(w), len(people(w.rows))))),
            metric("cristalShare", "pct", "none", *both(cur, prev, lambda w: share(cristal_total(w), spend(w)))),
            metric("wastedSpend", "usd", "down", *both(cur, prev, wasted), note="Failed questions and retries"),
            metric("periodSpend", "usd", "none", *both(cur, prev, spend), scalable=True),
        ],
        month=MonthSpend(
            month=month.first,
            days_in_month=month.days_in_month,
            through_day=month.through.day,
            daily=[round(v, 4) for v in month.daily],
            forecast_daily=month.forecast_daily,
            budget=cfg.cost.monthly_budget,
        ),
        by_service=[
            BreakdownItem(label="Copilot (Copilot Studio)", value=copilot),
            BreakdownItem(
                label="Cristal (Databricks)",
                value=model + sql + host,
                detail=f"AI model {money(model)} · hosted endpoint {money(host)} · data queries {money(sql)}",
            ),
        ],
        cost_per_question=series(
            cur,
            p.granularity,
            lambda rows, b: {"costPerQuestion": share(spend_of(rows, (b[1] - b[0]).days + 1, cfg), len(rows))},
        ),
    )
