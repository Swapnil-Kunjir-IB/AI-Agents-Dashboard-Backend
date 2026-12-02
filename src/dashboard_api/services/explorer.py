"""Conversation explorer: conversation list, one conversation's questions, one question's steps."""

from datetime import datetime

from dashboard_api.domain.facts import SpanFact, TurnFact
from dashboard_api.domain.rules import (
    area_of,
    cristal_model_cost,
    depths_of,
    has_problem,
    is_answered,
    is_denied,
    is_failed,
    is_slow,
    missing_trace,
    step_label,
    tool_of,
)
from dashboard_api.repositories.traces import TurnFilter
from dashboard_api.schemas.explorer import (
    ConversationDetail,
    ConversationList,
    ConversationListParams,
    ConversationSummary,
    FlowSpan,
    TimeSplitMs,
    TurnFlow,
    TurnSummary,
)
from dashboard_api.services.store import RequestContext

#: How trace matches are worded, from copilot_databricks_link.match_method.
MATCH_LABELS = {"session": "Session ID", "text": "Question text", "time": "Time window"}


def _outcome(ctx: RequestContext, t: TurnFact) -> str:
    """Outcome shown for one question.

    Args:
        ctx: Request context.
        t: Question.

    Returns:
        ``Answered``, ``Slow``, ``Failed`` or ``Access denied``.
    """
    if is_answered(t):
        return "Slow" if is_slow(t, ctx.cfg) else "Answered"
    return "Access denied" if is_denied(t) else "Failed"


def _answer(t: TurnFact) -> str:
    """The answer text; null is reserved for "hidden for your role", so a missing answer gets a sentence.

    Args:
        t: Question.

    Returns:
        The answer, or a note that none came back.
    """
    if t.answer:
        return t.answer
    return "" if is_answered(t) else "No answer was returned."


def _match_label(method: str | None) -> str | None:
    """Readable trace match method ("session+text" → "Session ID").

    Args:
        method: Raw match method.

    Returns:
        The label of the strongest signal, or the raw value, or None.
    """
    if not method:
        return None
    for key, label in MATCH_LABELS.items():
        if key in method.lower():
            return label
    return method


def _keep(ctx: RequestContext, t: TurnFact, p: ConversationListParams) -> bool:
    """Whether a question passes the explorer's own filters and drill-down focus.

    Args:
        ctx: Request context.
        t: Question.
        p: Explorer filters.

    Returns:
        True to keep.
    """
    cfg = ctx.cfg
    outcome_ok = {
        "all": True,
        "ok": is_answered(t),
        "fail": is_failed(t),
        "denied": is_denied(t),
        "slow": is_slow(t, cfg),
    }[p.outcome]
    focus_ok = (
        p.focus_kind is None
        or (p.focus_kind == "tool" and tool_of(t, cfg) == p.focus_value)
        or (p.focus_kind == "dataArea" and area_of(t, cfg) == p.focus_value)
        or (p.focus_kind == "conversation" and t.conversation_id == p.focus_value)
    )
    return (
        outcome_ok
        and focus_ok
        and p.user in {"all", t.person}
        and p.channel in {"all", t.channel}
        and (p.tool == "all" or tool_of(t, ctx.cfg) == p.tool)
    )


def conversations(ctx: RequestContext, p: ConversationListParams) -> ConversationList:
    """Conversations with at least one matching question, newest first, one page at a time.

    Args:
        ctx: Request context.
        p: Explorer filters, focus and paging.

    Returns:
        The page and totals.
    """
    if p.focus_kind == "conversation" and p.focus_value:
        # A drill-down to one conversation ignores the window so it is always found.
        pool = ctx.store.turns(ctx.version, TurnFilter(conversation_ids=(p.focus_value,))) if ctx.available else []
    else:
        pool = ctx.cur.rows
    by_conv: dict[str, list[TurnFact]] = {}
    for t in pool:
        by_conv.setdefault(t.conversation_id, []).append(t)
    hits = {t.conversation_id for t in pool if _keep(ctx, t, p)}
    s = p.search.strip().lower()

    def matches(turns: list[TurnFact]) -> bool:
        first = turns[0]
        text = " ".join(
            [first.conversation_id, first.person, first.email]
            + [f"{t.question or ''} {t.turn_id} {t.cristal_trace_id or ''}" for t in turns]
        ).lower()
        return s in text

    convs = [by_conv[c] for c in hits if not s or matches(by_conv[c])]
    convs.sort(key=lambda turns: turns[0].start, reverse=True)
    page = convs[p.cursor : p.cursor + p.limit]
    nxt = p.cursor + p.limit
    return ConversationList(
        total=len(convs),
        with_problem_total=sum(1 for turns in convs if any(has_problem(t, ctx.cfg) for t in turns)),
        next_cursor=str(nxt) if nxt < len(convs) else None,
        rows=[
            ConversationSummary(
                id=turns[0].conversation_id,
                person=turns[0].person,
                email=turns[0].email,
                channel=turns[0].channel,
                started_at=turns[0].start,
                questions=len(turns),
                with_problem=sum(1 for t in turns if has_problem(t, ctx.cfg)),
            )
            for turns in page
        ],
    )


def conversation(ctx: RequestContext, conversation_id: str) -> ConversationDetail | None:
    """Every question in one conversation, regardless of the window.

    Args:
        ctx: Request context.
        conversation_id: Conversation ID.

    Returns:
        The conversation, or None when it doesn't exist.
    """
    turns = ctx.store.turns(ctx.version, TurnFilter(conversation_ids=(conversation_id,))) if ctx.available else []
    if not turns:
        return None
    first = turns[0]
    return ConversationDetail(
        id=conversation_id,
        person=first.person,
        email=first.email,
        channel=first.channel,
        started_at=first.start,
        turns=[
            TurnSummary(
                turn_id=t.turn_id,
                cristal_trace="not-called" if not t.uses_cristal else "missing" if missing_trace(t) else "linked",
                cristal_trace_id=t.cristal_trace_id if t.uses_cristal else None,
                time=t.start,
                question=t.question,
                answer=_answer(t),
                outcome=_outcome(ctx, t),
                wait_seconds=t.wait_s,
                tool=tool_of(t, ctx.cfg),
                feedback=None,
                trace_match=_match_label(t.match_method) if t.uses_cristal else None,
                trust_score=None,
            )
            for t in turns
        ],
    )


_KIND = {
    "CHAT_MODEL": "LLM",
    "LLM": "LLM",
    "CHAT": "LLM",
    "OUTPUT_MESSAGES": "LLM",
    "TOOL": "Tool",
    "RETRIEVER": "Tool",
    "EXECUTE_TOOL": "Tool",
    "AGENT": "Agent",
    "INVOKE_AGENT": "Agent",
}


def turn_flow(ctx: RequestContext, turn_id: str) -> TurnFlow | None:
    """Every step of one question, Copilot and Cristal, in start order with depths.

    Args:
        ctx: Request context.
        turn_id: Copilot operation ID.

    Returns:
        The flow, or None when the question doesn't exist.
    """
    if not ctx.available:
        return None
    flt = TurnFilter(turn_ids=(turn_id,))
    turns = ctx.store.turns(ctx.version, flt)
    if not turns:
        return None
    t = turns[0]
    spans = ctx.store.spans_with_content(ctx.version, turn_id)
    depths = depths_of(spans)
    t0 = min((s.start for s in spans), default=t.start)
    total_ms = max(
        t.wait_s * 1000, max((((s.start - t0).total_seconds() * 1000) + s.duration_ms for s in spans), default=0)
    )
    calls = [s for s in spans if s.source == "Cristal" and s.span_type in {"CHAT_MODEL", "LLM"}]
    tokens = sum(s.input_tokens + s.output_tokens for s in calls) or 1.0
    model_cost = cristal_model_cost(t, ctx.cfg)

    def flow_span(s: SpanFact) -> FlowSpan:
        is_call = s in calls
        return FlowSpan(
            name=step_label(s),
            depth=depths.get(s.span_id, 0),
            source=s.source,  # type: ignore[arg-type]
            kind=_KIND.get(s.span_type, "Tool" if s.name == "execute_tool" else "Chain"),  # type: ignore[arg-type]
            start_ms=(s.start - t0).total_seconds() * 1000,
            duration_ms=s.duration_ms,
            status=s.status,  # type: ignore[arg-type]
            error=s.error,
            model=s.model,
            tokens_in=s.input_tokens,
            tokens_out=s.output_tokens,
            cost=model_cost * (s.input_tokens + s.output_tokens) / tokens if is_call else 0.0,
            input=s.input,
            output=s.output,
            span_id=s.span_id,
            trace_id=s.trace_id,
        )

    out = [flow_span(s) for s in spans]
    if missing_trace(t):
        out.append(_missing_trace_span(t, spans, depths, t0))
        out.sort(key=lambda f: f.start_ms)
    cristal_ms = t.cristal_ms if t.cristal_trace_id and t.cristal_ms else None
    return TurnFlow(
        turn_id=turn_id,
        cristal_trace_id=t.cristal_trace_id,
        total_ms=total_ms,
        split=TimeSplitMs(copilot_ms=max(0.0, total_ms - cristal_ms), cristal_ms=cristal_ms) if cristal_ms else None,
        spans=out,
    )


def _missing_trace_span(t: TurnFact, spans: list[SpanFact], depths: dict[str, int], t0: datetime) -> FlowSpan:
    """A placeholder step under the Copilot call to Cristal, for when Cristal's trace wasn't found.

    Args:
        t: The question.
        spans: Its steps.
        depths: Step depths.
        t0: Start of the first step.

    Returns:
        The placeholder, timed like the Copilot call that wrapped Cristal.
    """
    tool = next((s for s in spans if s.span_id == t.cristal_tool_span_id), None)
    return FlowSpan(
        name="Cristal trace not found",
        depth=depths.get(tool.span_id, 0) + 1 if tool else 1,
        source="Cristal",
        kind="Missing",
        start_ms=(tool.start - t0).total_seconds() * 1000 if tool else 0.0,
        duration_ms=tool.duration_ms if tool else 0.0,
        status="UNKNOWN",
        error="No matching Cristal trace for this question (session, text and time signals did not match)",
        model="",
        tokens_in=0,
        tokens_out=0,
        cost=0,
        input="",
        output="",
        span_id="missing",
        trace_id="",
    )
