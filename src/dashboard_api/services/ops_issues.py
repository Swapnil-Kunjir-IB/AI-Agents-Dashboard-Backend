"""Operations › Issues: list counts and the lists themselves."""


# The sections are long lists of figures by design; splitting them would scatter related formulas.
# pylint: disable=too-many-locals

from datetime import date, timedelta

from dashboard_api.domain.facts import TurnFact
from dashboard_api.domain.metrics import (
    mean,
)
from dashboard_api.domain.rules import (
    CAUSE_SHORT,
    cause_of,
    error_signature,
    is_answered,
    is_denied,
    is_failed,
    missing_trace,
    question_cost,
    step_label,
    tables_of,
    time_split,
)
from dashboard_api.schemas.operations import (
    DisruptionRow,
    DisruptionSummary,
    IssueCounts,
    IssueList,
    IssueListParams,
    RecurringErrorRow,
    TurnIssueRow,
)
from dashboard_api.services.disruptions import disruptions_in
from dashboard_api.services.ops_sections import (
    StepIndex,
)
from dashboard_api.services.store import RequestContext

# ---------- issues ----------

PER_QUESTION_BOXES = ("failed", "slow", "lowScore", "thumbsDown", "expensive", "accessDenied", "missingTrace")


def _expensive_cut(ctx: RequestContext, rows: list[TurnFact]) -> float:
    """Cost at the configured percentile among Cristal questions.

    Args:
        ctx: Request context.
        rows: Questions.

    Returns:
        Cost threshold (infinite without Cristal questions).
    """
    costs = sorted(question_cost(t, ctx.cfg) for t in rows if t.uses_cristal)
    return costs[int(len(costs) * ctx.cfg.thresholds.expensive_percentile)] if costs else float("inf")


def _box_rows(ctx: RequestContext, box: str, rows: list[TurnFact]) -> list[TurnFact]:
    """Questions in one per-question list, in the list's order.

    Args:
        ctx: Request context.
        box: List name.
        rows: Questions in the window.

    Returns:
        The list's questions.
    """
    newest = sorted(rows, key=lambda t: t.start, reverse=True)
    if box == "failed":
        return [t for t in newest if is_failed(t)]
    if box == "slow":
        return sorted(
            (t for t in rows if t.wait_s > ctx.cfg.thresholds.slow_seconds), key=lambda t: t.wait_s, reverse=True
        )
    if box == "expensive":
        cut = _expensive_cut(ctx, rows)
        return sorted(
            (t for t in rows if t.uses_cristal and question_cost(t, ctx.cfg) >= cut),
            key=lambda t: question_cost(t, ctx.cfg),
            reverse=True,
        )
    if box == "accessDenied":
        return [t for t in newest if is_denied(t)]
    if box == "missingTrace":
        return [t for t in newest if missing_trace(t)]
    return []  # lowScore and thumbsDown need quality checks and feedback, not connected yet


def _turn_row(ctx: RequestContext, box: str, t: TurnFact, steps: StepIndex) -> TurnIssueRow:
    """One question as a list row, with the fields its list shows.

    Args:
        ctx: Request context.
        box: List name.
        t: Question.
        steps: Steps of the window.

    Returns:
        The row.
    """
    base = {
        "turn_id": t.turn_id,
        "conversation_id": t.conversation_id,
        "time": t.start,
        "person": t.person,
        "question": t.question,
    }
    if box == "failed":
        step, msg = steps.failed_step(t)
        return TurnIssueRow(**base, failed_step=step, error_message=msg)
    if box == "slow":
        k, s = time_split(t), steps.slowest(t)
        return TurnIssueRow(
            **base,
            wait_seconds=t.wait_s,
            copilot_seconds=k.copilot + k.other + k.handoff,
            cristal_seconds=k.cristal,
            slowest_step=step_label(s) if s else None,
            slowest_step_seconds=s.duration_ms / 1000 if s else None,
        )
    if box == "expensive":
        return TurnIssueRow(**base, model_calls=t.llm_calls, tokens=t.total_tokens, cost=question_cost(t, ctx.cfg))
    if box == "accessDenied":
        tables = tables_of(t)
        return TurnIssueRow(**base, data_asked_for=tables[0] if tables else "—")
    if box == "missingTrace":
        return TurnIssueRow(**base, has_answer=is_answered(t))
    return TurnIssueRow(**base)


def _recurring(rows: list[TurnFact], steps: StepIndex, end: date) -> list[RecurringErrorRow]:
    """Failures grouped by normalised error message, most frequent first.

    Args:
        rows: Questions in the window.
        steps: Steps of the window.
        end: Last day of the window.

    Returns:
        One row per error.
    """
    groups: dict[str, tuple[str, list[TurnFact]]] = {}
    for t in sorted((t for t in rows if is_failed(t)), key=lambda t: t.start):
        step, msg = steps.failed_step(t)
        sig = error_signature(msg)
        groups.setdefault(sig, (step, []))[1].append(t)
    out = []
    week_ago, two_weeks_ago = end - timedelta(days=7), end - timedelta(days=14)
    for sig, (step, g) in groups.items():
        first, last = g[0], g[-1]
        status = (
            "new"
            if first.start.date() > week_ago
            else "stopped"
            if last.start.date() < end - timedelta(days=3)
            else "ongoing"
        )
        out.append(
            RecurringErrorRow(
                turn_id=last.turn_id,
                conversation_id=last.conversation_id,
                signature=sig,
                step=step,
                times=len(g),
                first_seen=first.start,
                last_seen=last.start,
                this_week=sum(1 for t in g if t.start.date() > week_ago),
                last_week=sum(1 for t in g if two_weeks_ago < t.start.date() <= week_ago),
                status=status,
            )
        )
    return sorted(out, key=lambda r: r.times, reverse=True)


def _disruption_rows(ctx: RequestContext, rows: list[TurnFact], steps: StepIndex) -> list[DisruptionRow]:
    """Disruptions as list rows, newest first.

    Args:
        ctx: Request context.
        rows: Questions in the window.
        steps: Steps of the window.

    Returns:
        Rows.
    """
    out = []
    for d in sorted(disruptions_in(ctx, rows), key=lambda d: d.start, reverse=True):
        first = d.rows[0]
        out.append(
            DisruptionRow(
                turn_id=first.turn_id,
                conversation_id=first.conversation_id,
                started_at=d.start,
                next_success_at=d.end,
                minutes=round(d.minutes),
                cause=CAUSE_SHORT.get(d.cause, d.cause),
                failed_questions=len(d.rows),
                people=d.people,
                first_error=steps.failed_step(first)[1],
            )
        )
    return out


def issue_counts(ctx: RequestContext) -> IssueCounts:
    """How many items each Issues list holds.

    Args:
        ctx: Request context.

    Returns:
        Counts and disruption totals.
    """
    cur, prev = ctx.cur, ctx.prev
    steps = StepIndex(ctx, cur)
    d = disruptions_in(ctx, cur.rows)
    counts = {"disruptions": len(d), "recurringErrors": len(_recurring(cur.rows, steps, cur.end))}
    counts.update({box: len(_box_rows(ctx, box, cur.rows)) for box in PER_QUESTION_BOXES})
    return IssueCounts(
        counts=counts,
        disruptions=DisruptionSummary(
            count=len(d),
            total_minutes=round(sum(x.minutes for x in d)),
            avg_recovery_minutes=round(mean(x.minutes for x in d) or 0),
            people_affected=len({t.person for x in d for t in x.rows}),
            previous_count=len(disruptions_in(ctx, prev.rows)) if prev else None,
        ),
    )


def issue_list(ctx: RequestContext, box: str, p: IssueListParams) -> IssueList:
    """One page of one Issues list, with search and an Executive drill-down focus.

    Args:
        ctx: Request context.
        box: List name.
        p: Search, paging and focus.

    Returns:
        The page.
    """
    cur = ctx.cur
    rows = cur.rows
    steps = StepIndex(ctx, cur)
    items: list[DisruptionRow | RecurringErrorRow | TurnIssueRow]
    if box == "disruptions":
        items = list(_disruption_rows(ctx, rows, steps))
    elif box == "recurringErrors":
        items = list(_recurring(rows, steps, cur.end))
    else:
        turns = _box_rows(ctx, box, rows)
        newest = sorted(rows, key=lambda t: t.start, reverse=True)
        # A drill-down replaces the list's own rule with the rule of the bar that was selected.
        if p.focus_kind == "failureCause":
            turns = [t for t in newest if is_failed(t) and cause_of(t) == p.focus_value]
        elif p.focus_kind == "waitBand":
            lo, hi = p.focus_lo or 0.0, p.focus_hi if p.focus_hi is not None else float("inf")
            turns = sorted((t for t in rows if lo <= t.wait_s < hi), key=lambda t: t.wait_s, reverse=True)
        elif p.focus_kind == "qualityIssue":
            turns = []
        items = [_turn_row(ctx, box, t, steps) for t in turns]
    if s := p.search.strip().lower():
        items = [r for r in items if s in _search_text(r)]
    page = items[p.cursor : p.cursor + p.limit]
    nxt = p.cursor + p.limit
    return IssueList(rows=page, total=len(items), next_cursor=str(nxt) if nxt < len(items) else None)


def _search_text(r: DisruptionRow | RecurringErrorRow | TurnIssueRow) -> str:
    """Text a list search looks in.

    Args:
        r: Row.

    Returns:
        Lower-case text.
    """
    if isinstance(r, TurnIssueRow):
        return f"{r.question or ''} {r.person} {r.error_message or ''}".lower()
    if isinstance(r, RecurringErrorRow):
        return f"{r.signature} {r.step}".lower()
    return f"{r.cause} {r.first_error}".lower()
