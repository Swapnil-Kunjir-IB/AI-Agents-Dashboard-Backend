"""Operations sections after Issues.

Early warnings, performance, failures, SQL health, quality checks, consumption, usage, data freshness,
telemetry and releases.
"""


# The sections are long lists of figures by design; splitting them would scatter related formulas.
# pylint: disable=too-many-locals

from collections import Counter, defaultdict
from datetime import UTC, date, datetime, timedelta

from dashboard_api.domain.facts import SpanFact, TurnFact
from dashboard_api.domain.metrics import (
    Window,
    breakdown,
    mean,
    metric,
    percentile,
    series,
    share,
    text_metric,
    unavailable,
)
from dashboard_api.domain.rules import (
    CAUSE_ORDER,
    CAUSE_SHORT,
    Cause,
    area_of_table,
    cause_of,
    copilot_cost,
    cristal_cost,
    depths_of,
    failed_step,
    fixed_on_retry,
    is_answered,
    is_denied,
    is_failed,
    is_real_step,
    missing_trace,
    question_cost,
    retry_cost,
    spend_of,
    sql_error_name,
    step_label,
    tables_of,
    time_split,
    was_throttled,
)
from dashboard_api.schemas.common import BreakdownItem, Metric, TimeSeries
from dashboard_api.schemas.operations import (
    ConsumptionSection,
    DataFreshnessSection,
    EarlyWarningsSection,
    FailuresSection,
    FreshnessTable,
    Heatmap,
    HeatmapRow,
    OpsSectionParams,
    PerformanceSection,
    QualityChecksSection,
    ReleaseRow,
    ReleasesSection,
    SqlHealthSection,
    TelemetrySection,
    UsageSection,
)
from dashboard_api.schemas.reference import Release
from dashboard_api.services.executive import NO_FEEDBACK, NO_QUALITY, answered_share
from dashboard_api.services.store import RequestContext

WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
_GB = 1024**3


def with_note(m: Metric, text: str) -> Metric:
    """Add the descriptive line Operations shows under a figure.

    Args:
        m: Figure.
        text: Line.

    Returns:
        The figure with the note.
    """
    return m.model_copy(update={"note": text})


def fmt_sec(seconds: float | None) -> str:
    """``3.4 s`` style seconds.

    Args:
        seconds: Seconds, or None.

    Returns:
        Text.
    """
    return "—" if seconds is None else f"{seconds:.1f} s"


def iso_when(d: datetime) -> str:
    """``26 Nov, 13:00`` (UTC).

    Args:
        d: Moment.

    Returns:
        Text.
    """
    d = d.astimezone(UTC)
    return f"{d.day} {d:%b, %H:%M}"  # no %-d: that format is Linux-only and fails on Windows


class StepIndex:
    """Steps of the window's questions with helpers per question."""

    def __init__(self, ctx: RequestContext, w: Window) -> None:
        """Look up the steps of the window's questions (from the store's in-memory copy).

        Args:
            ctx: Request context.
            w: Window (kept for clarity at call sites; steps are looked up by question ID).
        """
        del w
        self.by_turn = ctx.spans()
        self._depths: dict[str, dict[str, int]] = {}

    def of(self, t: TurnFact) -> list[SpanFact]:
        """Steps of one question."""
        return self.by_turn.get(t.turn_id, [])

    def depths(self, t: TurnFact) -> dict[str, int]:
        """Step depths of one question (cached)."""
        if t.turn_id not in self._depths:
            self._depths[t.turn_id] = depths_of(self.of(t))
        return self._depths[t.turn_id]

    def failed_step(self, t: TurnFact) -> tuple[str, str]:
        """Deepest failed step of one question and its message."""
        return failed_step(self.of(t), self.depths(t), cause_of(t) or "Error")

    def sql_runs(self, t: TurnFact) -> list[SpanFact]:
        """Cristal's run_sql steps, in order."""
        return [s for s in self.of(t) if s.source == "Cristal" and s.name == "run_sql"]

    def slowest(self, t: TurnFact) -> SpanFact | None:
        """Longest real step of one question."""
        real = [s for s in self.of(t) if is_real_step(s, t)]
        return max(real, key=lambda s: s.duration_ms) if real else None

    def cristal_model_calls(self, t: TurnFact) -> list[SpanFact]:
        """Cristal's model-call steps."""
        return [s for s in self.of(t) if s.source == "Cristal" and s.span_type in {"CHAT_MODEL", "LLM"}]


# ---------- early warnings ----------


def early_warnings(ctx: RequestContext, p: OpsSectionParams) -> EarlyWarningsSection:
    """Prompt size, load and throttling.

    Args:
        ctx: Request context.
        p: Section options.

    Returns:
        The section.
    """
    cur, prev = ctx.cur, ctx.prev
    steps = StepIndex(ctx, cur)

    def ok_cristal(rows: list[TurnFact]) -> list[TurnFact]:
        return [t for t in rows if t.uses_cristal and is_answered(t) and t.input_tokens is not None]

    def per_answer(rows: list[TurnFact]) -> float | None:
        return mean(t.input_tokens or 0.0 for t in ok_cristal(rows))

    def per_call(rows: list[TurnFact]) -> float | None:
        ok = ok_cristal(rows)
        return share(sum(t.input_tokens or 0.0 for t in ok), sum(t.llm_calls or 0.0 for t in ok))

    prompts = [s.input_tokens for t in ok_cristal(cur.rows) for s in steps.cristal_model_calls(t) if s.input_tokens]
    hours = Counter(t.start.replace(minute=0, second=0, microsecond=0) for t in cur.rows)
    peak_at, peak = hours.most_common(1)[0] if hours else (None, 0)

    events = sorted([(t.start, 1) for t in cur.rows] + [(t.start + timedelta(seconds=t.wait_s), -1) for t in cur.rows])
    running = concurrent = 0
    for _, delta in events:
        running += delta
        concurrent = max(concurrent, running)

    def busiest_hour(rows: list[TurnFact]) -> int:
        c = Counter(t.start.replace(minute=0, second=0, microsecond=0) for t in rows)
        return max(c.values(), default=0)

    return EarlyWarningsSection(
        metrics=[
            metric(
                "tokensPerAnswer",
                "tokens",
                "none",
                per_answer(cur.rows),
                per_answer(prev.rows) if prev and prev.rows else None,
            ),
            with_note(metric("tokensPerCall", "tokens", "none", per_call(cur.rows)), "Average single prompt"),
            text_metric("largestPrompt", f"{int(max(prompts, default=0)):,} tokens", "Watch against the model’s limit")
            if prompts
            else unavailable("largestPrompt", "text", "none", "No prompt sizes recorded in this period"),
            text_metric("busiestHourLoad", f"{peak} questions", iso_when(peak_at) if peak_at else ""),
            with_note(metric("maxConcurrent", "count", "none", concurrent), "Questions being answered at once"),
            with_note(
                metric("throttled", "count", "down", sum(1 for t in cur.rows if was_throttled(t))),
                "Model endpoint said “too many requests”",
            ),
        ],
        prompt_size=series(
            cur,
            p.granularity,
            lambda rows, _b: {
                "perAnswer": _round(per_answer(rows)),
                "perCall": _round(per_call(rows)),
            },
        ),
        peak_load=series(
            cur,
            p.granularity,
            lambda rows, _b: {
                "busiestHour": busiest_hour(rows),
                "throttled": sum(1 for t in rows if was_throttled(t)),
            },
        ),
    )


def _round(v: float | None) -> float | None:
    """Whole number, keeping None."""
    return None if v is None else round(v)


# ---------- performance ----------


def performance(ctx: RequestContext, p: OpsSectionParams) -> PerformanceSection:
    """Waiting times and where the time goes.

    Args:
        ctx: Request context.
        p: Section options.

    Returns:
        The section.
    """
    cur = ctx.cur
    rows = cur.rows
    steps = StepIndex(ctx, cur)
    splits = {t.turn_id: time_split(t) for t in rows}
    total = sum(t.wait_s for t in rows) or 1.0
    waits = [t.wait_s for t in rows]

    def avg_part(part: str, bucket: list[TurnFact]) -> float | None:
        return mean(getattr(splits[t.turn_id], part) for t in bucket)

    durations: dict[str, list[float]] = defaultdict(list)
    for t in rows:
        for s in steps.of(t):
            if is_real_step(s, t):
                durations[step_label(s)].append(s.duration_ms / 1000)

    handoffs = [splits[t.turn_id].handoff for t in rows if t.uses_cristal]
    return PerformanceSection(
        metrics=[
            with_note(metric("medianWait", "seconds", "down", percentile(waits, 0.5)), "Half of answers are faster"),
            with_note(metric("p95Wait", "seconds", "down", percentile(waits, 0.95)), "1 in 20 answers is slower"),
            with_note(
                metric("copilotTimeShare", "pct", "none", sum(s.copilot + s.other for s in splits.values()) / total),
                "Orchestration, other agents, final reply",
            ),
            with_note(
                metric("cristalTimeShare", "pct", "none", sum(s.cristal for s in splits.values()) / total),
                "AI model and data tools",
            ),
            text_metric("handoff", fmt_sec(mean(handoffs)), "Copilot to Cristal and back"),
        ],
        time_split=series(
            cur,
            p.granularity,
            lambda b, _r: {
                "copilot": avg_part("copilot", b),
                "handoff": avg_part("handoff", b),
                "cristal": avg_part("cristal", b),
                "other": avg_part("other", b),
            },
        ),
        waits=series(
            cur,
            p.granularity,
            lambda b, _r: {
                "median": percentile([t.wait_s for t in b], 0.5) if len(b) >= 3 else None,  # noqa: PLR2004
                "p95": percentile([t.wait_s for t in b], 0.95) if len(b) >= 3 else None,  # noqa: PLR2004
            },
        ),
        slowest_steps=sorted(
            (BreakdownItem(label=k, value=mean(v) or 0.0) for k, v in durations.items()),
            key=lambda b: b.value,
            reverse=True,
        ),
    )


# ---------- failures ----------


def failures(ctx: RequestContext, p: OpsSectionParams) -> FailuresSection:
    """What fails, where and why.

    Args:
        ctx: Request context.
        p: Section options.

    Returns:
        The section.
    """
    cur = ctx.cur
    rows = cur.rows
    steps = StepIndex(ctx, cur)
    failed = [t for t in rows if is_failed(t)]
    denied = sum(1 for t in rows if is_denied(t))
    where = [steps.failed_step(t)[0] for t in rows if not is_answered(t)]
    return FailuresSection(
        metrics=[
            with_note(
                metric("failureRate", "pct", "down", share(len(failed), len(rows) - denied)),
                f"{len(failed)} failed questions",
            ),
            with_note(
                metric(
                    "cristalFailuresOps",
                    "count",
                    "down",
                    sum(1 for t in failed if cause_of(t) in {Cause.CRISTAL, Cause.DOWN, Cause.TIMEOUT}),
                ),
                "Data step, service down or timed out",
            ),
            with_note(
                metric("copilotFailures", "count", "down", sum(1 for t in failed if cause_of(t) == Cause.COPILOT)),
                "Before reaching Cristal",
            ),
            with_note(metric("accessDeniedOps", "count", "down", denied), "Blocked requests for restricted data"),
            with_note(
                metric("fixedOnRetry", "count", "down", sum(1 for t in rows if fixed_on_retry(t))),
                "A step failed, then Cristal fixed it",
            ),
            with_note(
                metric("missingTraces", "count", "down", sum(1 for t in rows if missing_trace(t))),
                "Steps cannot be shown",
            ),
        ],
        cause_keys=[CAUSE_SHORT[c] for c in CAUSE_ORDER],
        by_cause=series(
            cur,
            p.granularity,
            lambda b, _r: {CAUSE_SHORT[c]: sum(1 for t in b if cause_of(t) == c) for c in CAUSE_ORDER},
        ),
        where_it_broke=breakdown("Unknown" if w == "—" else w for w in where),
    )


# ---------- SQL health ----------


def sql_health(ctx: RequestContext) -> SqlHealthSection:
    """Whether Cristal's queries run first time, fast and return data.

    Args:
        ctx: Request context.

    Returns:
        The section.
    """
    cur = ctx.cur
    steps = StepIndex(ctx, cur)
    th = ctx.cfg.thresholds
    runs = {t.turn_id: r for t in cur.rows if t.uses_cristal and (r := steps.sql_runs(t))}
    first_ok = sum(1 for r in runs.values() if r[0].status == "OK")
    still_failed = [r for r in runs.values() if r[-1].status != "OK"]
    fixed = sum(1 for r in runs.values() if r[0].status != "OK" and r[-1].status == "OK")
    all_runs = [s for r in runs.values() for s in r]
    return SqlHealthSection(
        metrics=[
            with_note(metric("rightFirstTime", "pct", "up", share(first_ok, len(runs))), "No error and no retry"),
            with_note(metric("sqlFailed", "count", "down", len(still_failed)), "Even after retrying"),
            with_note(metric("sqlFixedOnRetry", "count", "down", fixed), "Failed once, then corrected"),
            unavailable("noRows", "count", "down", "Needs row counts from the SQL tool"),
            with_note(
                metric(
                    "slowQueries",
                    "count",
                    "down",
                    sum(1 for s in all_runs if s.duration_ms > th.slow_query_seconds * 1000),
                ),
                "Average " + fmt_sec(mean(s.duration_ms / 1000 for s in all_runs)),
            ),
        ],
        why_queries_fail=breakdown(sql_error_name(s.error) for s in all_runs if s.status != "OK"),
    )


# ---------- quality checks (not connected yet) ----------


def quality_checks(_ctx: RequestContext) -> QualityChecksSection:
    """Quality checks and human review. Not connected yet, so every figure says so.

    Args:
        _ctx: Request context (unused until the checks are joined).

    Returns:
        The section with unavailable figures.
    """
    return QualityChecksSection(
        metrics=[
            unavailable("latestCheck", "text", "none", NO_QUALITY),
            unavailable("gotWorse", "count", "down", NO_QUALITY),
            unavailable("needsReview", "count", "down", NO_QUALITY),
            unavailable("reviewed", "count", "up", NO_QUALITY),
            unavailable("reviewerAgreement", "pct", "up", NO_QUALITY, badge="Needs human reviews"),
        ],
        nightly_runs=TimeSeries(granularity="day", points=[]),
        review_progress=[],
    )


# ---------- consumption ----------


def consumption(ctx: RequestContext, p: OpsSectionParams) -> ConsumptionSection:
    """What each answer consumes and what is wasted.

    Args:
        ctx: Request context.
        p: Section options.

    Returns:
        The section.
    """
    cfg, cur = ctx.cfg, ctx.cur
    rows = cur.rows
    ok_cristal = [t for t in rows if t.uses_cristal and is_answered(t)]
    spend = spend_of(rows, cur.days, cfg)
    waste_fail = sum(question_cost(t, cfg) for t in rows if is_failed(t))
    waste_retry = sum(retry_cost(t, cfg) for t in rows)
    waste = waste_fail + waste_retry
    pct = f"{round(100 * waste / spend) if spend else 0}%"
    billed = sum(copilot_cost(t, cfg) for t in rows) / cfg.cost.copilot_message if cfg.cost.copilot_message else None

    def tool_steps(t: TurnFact) -> int:
        return len([s for s in t.cristal_tools.split("→") if s.strip()])

    return ConsumptionSection(
        metrics=[
            unavailable("copilotModelCalls", "decimal", "none", "Copilot Studio doesn't report its model calls"),
            text_metric(
                "copilotToolCalls",
                f"{mean(t.copilot_tool_calls for t in rows) or 0:.2f}",
                "Cristal and other agents or tools",
            ),
            with_note(
                metric(
                    "copilotBilledMessages",
                    "count",
                    "none",
                    round(billed) if billed is not None else None,
                    badge="Needs Copilot Studio billing",
                ),
                "Estimated Copilot Studio billing units",
            ),
            with_note(
                metric("cristalModelCalls", "decimal", "none", mean(t.llm_calls or 0.0 for t in ok_cristal)),
                "Inside Cristal",
            ),
            with_note(
                metric("cristalToolCalls", "decimal", "none", mean(tool_steps(t) for t in ok_cristal)),
                "Table lookups and SQL runs",
            ),
            with_note(
                metric("cristalTokens", "tokens", "none", mean(t.total_tokens or 0.0 for t in ok_cristal)),
                "Input and output",
            ),
            with_note(
                metric("costPerQuestionOps", "usd", "down", share(spend, len(rows))), "Copilot and Cristal together"
            ),
            with_note(metric("wastedSpendOps", "usd", "down", waste), f"{pct} of all spend"),
            with_note(metric("endpointPerDay", "usd", "none", cfg.cost.host_per_day), "Fixed, whether used or not"),
        ],
        wasted_spend=[
            BreakdownItem(label="Failed questions", value=waste_fail),
            BreakdownItem(label="Retries after errors", value=waste_retry),
        ],
        wasted_note=f"${waste:.2f} in total, {pct} of all spend",
        cost_split=series(
            cur,
            p.granularity,
            lambda b, r: {
                "copilot": sum(copilot_cost(t, cfg) for t in b),
                "cristal": sum(cristal_cost(t, cfg) for t in b) + cfg.cost.host_per_day * ((r[1] - r[0]).days + 1),
            },
        ),
    )


# ---------- usage ----------


def usage(ctx: RequestContext, p: OpsSectionParams) -> UsageSection:
    """When and where people use it (UTC hours), and which data they touch.

    Args:
        ctx: Request context.
        p: Section options (``rows``: weekday or date).

    Returns:
        The section.
    """
    cfg, cur = ctx.cfg, ctx.cur
    rows = cur.rows
    if p.rows == "date":
        keys: list[date | int] = [cur.start + timedelta(days=i) for i in range(cur.days)]
        labels = [f"{d:%a} {d.day} {d:%b}" for d in keys]  # type: ignore[union-attr]
    else:
        keys = list(range(7))
        labels = WEEKDAYS
    index = {k: i for i, k in enumerate(keys)}
    grid = [[0] * 24 for _ in keys]
    for t in rows:
        k = t.start.date() if p.rows == "date" else t.start.weekday()
        if (i := index.get(k)) is not None:
            grid[i][t.start.hour] += 1
    hour_tot = [sum(r[h] for r in grid) for h in range(24)]
    day_tot = Counter(t.start.weekday() for t in rows)
    outside = sum(1 for t in rows if t.start.hour < 8 or t.start.hour >= 18)  # noqa: PLR2004
    tables = [tbl for t in rows if t.uses_cristal for tbl in tables_of(t)[:1]]
    return UsageSection(
        metrics=[
            text_metric(
                "busiestHour",
                f"{hour_tot.index(max(hour_tot)):02d}:00" if rows else "—",
                "Most questions start then (UTC)",
            ),
            text_metric(
                "busiestWeekday", WEEKDAYS[day_tot.most_common(1)[0][0]] if rows else "—", "Across the selected dates"
            ),
            with_note(metric("outsideHours", "pct", "none", share(outside, len(rows))), f"{outside} questions"),
            with_note(
                metric(
                    "teamsShare", "pct", "none", share(sum(1 for t in rows if "teams" in t.channel.lower()), len(rows))
                ),
                "The rest in other Copilot channels",
            ),
            with_note(
                metric("tablesUsed", "count", "none", len({tbl for t in rows for tbl in tables_of(t)})),
                "Different tables queried",
            ),
        ],
        heatmap=Heatmap(
            rows=p.rows,
            weeks=-(-cur.days // 7),
            max=max(1, *(max(r) for r in grid)),
            rows_data=[HeatmapRow(label=lbl, cells=grid[i]) for i, lbl in enumerate(labels)],
        ),
        data_areas=[
            BreakdownItem(label=area_of_table(tbl, cfg), value=n, detail="Table: " + tbl)
            for tbl, n in Counter(tables).most_common()
        ],
    )


# ---------- source data freshness ----------


def data_freshness(ctx: RequestContext) -> DataFreshnessSection:
    """How recently the tables Cristal answers from were refreshed.

    Args:
        ctx: Request context.

    Returns:
        The section; figures are unavailable when no schemas are configured.
    """
    cfg, cur = ctx.cfg, ctx.cur
    schemas = tuple(cfg.data_schemas.schemas)
    listed = ctx.store.catalog_tables(ctx.version, schemas) if schemas and ctx.available else None
    if listed is None:
        reason = (
            "Add Cristal's schemas to config/dashboard.json › dataSchemas"
            if not schemas
            else "Can't read the table list (needs access to system.information_schema)"
        )
        keys = ("tablesAvailable", "staleTables", "staleTablesUsed", "answersOnStale")
        return DataFreshnessSection(metrics=[unavailable(k, "count", "down", reason) for k in keys], tables=[])
    now = datetime.now(UTC)
    used = Counter(tbl for t in cur.rows if t.uses_cristal for tbl in set(tables_of(t)))

    def questions_on(name: str) -> int:
        return sum(n for tbl, n in used.items() if name == tbl or name.endswith("." + tbl))

    tables = sorted(
        (
            FreshnessTable(
                name=area_of_table(name, cfg),
                full_name=name,
                hours_since_refresh=round((now - altered).total_seconds() / 3600, 1) if altered else 1e6,
                stale=altered is None or now - altered > timedelta(hours=cfg.thresholds.stale_table_hours),
                questions=questions_on(name),
            )
            for name, altered in listed
        ),
        key=lambda t: t.hours_since_refresh,
        reverse=True,
    )
    stale_used = [t for t in tables if t.stale and t.questions]
    return DataFreshnessSection(
        metrics=[
            with_note(
                metric("tablesAvailable", "count", "none", len(tables)),
                f"{sum(1 for t in tables if t.questions)} used in this period",
            ),
            with_note(
                metric("staleTables", "count", "down", sum(1 for t in tables if t.stale)), f"Of {len(tables)} tables"
            ),
            with_note(metric("staleTablesUsed", "count", "down", len(stale_used)), "Used by at least one answer"),
            with_note(
                metric("answersOnStale", "count", "down", sum(t.questions for t in stale_used)),
                "May show out-of-date figures",
            ),
        ],
        tables=tables,
    )


# ---------- telemetry ----------


def telemetry(ctx: RequestContext, p: OpsSectionParams) -> TelemetrySection:
    """Whether traces arrive and link up.

    Args:
        ctx: Request context.
        p: Section options.

    Returns:
        The section.
    """
    cur = ctx.cur
    cristal = [t for t in cur.rows if t.uses_cristal]
    linked = sum(1 for t in cristal if t.cristal_trace_id)
    loaded = ctx.info.last_loaded_at
    age_min = round((datetime.now(UTC) - loaded).total_seconds() / 60) if loaded else None
    age = "—" if age_min is None else f"{age_min} min ago" if age_min < 120 else f"{round(age_min / 60)} h ago"  # noqa: PLR2004
    size = ctx.store.storage_bytes(ctx.version, tuple(ctx.info.store_tables)) if ctx.info.store_tables else None
    return TelemetrySection(
        metrics=[
            text_metric("lastDataReceived", age, f"Expected every {ctx.info.pipeline_minutes} minutes"),
            with_note(
                metric("tracesLinked", "pct", "up", share(linked, len(cristal))),
                f"{linked} of {len(cristal)} Copilot calls to Cristal",
            ),
            with_note(
                metric("notLinked", "count", "down", len(cristal) - linked), "Copilot called Cristal, no trace found"
            ),
            unavailable("feedbackJoined", "pct", "up", NO_FEEDBACK),
            unavailable("qualityJoined", "pct", "up", NO_QUALITY),
            text_metric("storageUsed", f"{size / _GB:.2f} GB", "Copilot and Cristal trace tables")
            if size is not None
            else unavailable("storageUsed", "text", "none", "Table sizes not available"),
            unavailable("storagePerDay", "text", "none", "Needs table size history"),
            unavailable("telemetryCost", "usd", "none", "Needs storage and App Insights prices"),
        ],
        linking=series(
            cur,
            p.granularity,
            lambda b, _r: {"linked": 100 * sum(1 for t in b if t.cristal_trace_id) / len(b) if b else None},
            rows=cristal,
        ),
        linking_target=ctx.cfg.targets.traces_linked * 100,
        storage=TimeSeries(granularity=p.granularity, points=[]),
    )


# ---------- releases ----------


def releases(ctx: RequestContext) -> ReleasesSection:
    """Every agent version with its figures while it was live.

    Args:
        ctx: Request context.

    Returns:
        Newest first.
    """
    cfg = ctx.cfg
    last_day = datetime.now(UTC).date()
    rows_out = []
    by_agent: dict[str, list[Release]] = defaultdict(list)
    for r in ctx.info.releases:
        by_agent[r.agent].append(r)
    for agent_releases in by_agent.values():
        agent_releases.sort(key=lambda r: r.live_from)
        for i, r in enumerate(agent_releases):
            nxt = agent_releases[i + 1] if i + 1 < len(agent_releases) else None
            end = nxt.live_from - timedelta(days=1) if nxt else last_day
            rows = ctx.rows(r.live_from, end)
            rows_out.append(
                ReleaseRow(
                    agent=r.agent,
                    ver=r.ver,
                    live_from=r.live_from,
                    live_to=end,
                    note=r.note,
                    questions=len(rows),
                    answered_share=answered_share(rows),
                    avg_wait=mean(t.wait_s for t in rows),
                    trust_score=None,
                    cost_per_question=share(spend_of(rows, (end - r.live_from).days + 1, cfg), len(rows)),
                )
            )
    rows_out.sort(key=lambda r: r.live_from, reverse=True)
    return ReleasesSection(rows=rows_out)
