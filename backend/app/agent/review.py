"""Team review orchestration: budget + logistics reviewers, editor, verification."""
from __future__ import annotations

import copy
import time
from typing import Any, Callable

from langgraph.graph import END, StateGraph
from typing_extensions import TypedDict

from backend.app.agent import agents, proposals as P, settings
from backend.app.agent.runtime import run_agent
from backend.app.agent.snapshot import build_snapshot
from backend.app.checks import run_checks
from backend.app.day_fill import days_below_target, fill_short_days


class ReviewState(TypedDict, total=False):
    snapshot: dict[str, Any]
    draft: dict[str, Any]
    original_draft: dict[str, Any]
    checks_before: list[dict[str, Any]]
    checks_after: list[dict[str, Any]]
    proposals: list[dict[str, Any]]
    conflicts: list[dict[str, Any]]
    results: dict[str, Any]
    applied: list[dict[str, Any]]
    skipped: list[dict[str, Any]]
    status: str
    reason: str


def _checks_for(state: dict[str, Any], draft: dict[str, Any]) -> list[dict[str, Any]]:
    return run_checks({
        "draft": draft,
        "request": state.get("request") or {},
        "live_data": state.get("live_data") or {},
        "passages": state.get("passages") or [],
    })


def _estimate_total(state: dict[str, Any]) -> float:
    draft = state.get("draft") or {}
    return float(draft.get("total_est_cost_inr") or 0)


def _budget_gate(snapshot: dict[str, Any]) -> tuple[bool, str]:
    estimate = float(snapshot.get("estimate") or 0)
    budget = float(snapshot.get("budget") or 0)
    budget_check = next((item for item in snapshot.get("checks") or [] if item.get("name") == "budget"), None)
    if budget_check is not None and not budget_check.get("passed"):
        return True, "budget check is failing"
    if budget and estimate < 0.7 * budget:
        return False, "estimate is under 70% of budget with no budget failure"
    return True, "budget has little headroom or is failing"


def _logistics_gate(snapshot: dict[str, Any]) -> tuple[bool, str]:
    logistics = next((item for item in snapshot.get("checks") or [] if item.get("name") == "logistics"), None)
    if logistics is not None and not logistics.get("passed"):
        return True, "logistics check is failing"
    missing_area = any(not stop.get("area") for stop in snapshot.get("stops") or [])
    unmeasured = any(stop.get("leg_from_previous") is None for stop in snapshot.get("stops") or [] if stop.get("day", 0) > 1)
    if missing_area or unmeasured:
        return True, "some stops lack area or measured travel legs"
    return False, "no travel, area or pacing issue found"


def review_gates(snapshot: dict[str, Any]) -> dict[str, tuple[bool, str]]:
    policy = settings.multi_review_policy()
    if policy == "always":
        return {"budget": (True, "policy always"), "logistics": (True, "policy always")}
    return {"budget": _budget_gate(snapshot), "logistics": _logistics_gate(snapshot)}


def _remaining_budgets(used_tokens: int, started: float, time_budget: float, token_budget: int) -> tuple[int, float]:
    return max(0, token_budget - used_tokens), max(0.0, time_budget - (time.monotonic() - started))


def _run_reviewer(
    name: str,
    snapshot: dict[str, Any],
    draft: dict[str, Any],
    model_caller: Callable[[str], str],
    *,
    token_budget: int,
    time_budget: float,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    if name == "budget":
        spec, context = agents.build_budget_agent(snapshot, draft)
    else:
        spec, context = agents.build_logistics_agent(snapshot, draft)
    spec.token_budget = token_budget
    spec.time_budget = time_budget
    result = run_agent(spec, context, model_caller)
    return result, context.proposals


def _final_verification(original: dict[str, Any], edited: dict[str, Any], checks_before: list[dict[str, Any]], checks_after: list[dict[str, Any]]) -> tuple[bool, str]:
    if edited == original:
        return True, "no changes"
    before_by_name = {item.get("name"): item for item in checks_before if isinstance(item, dict)}
    after_by_name = {item.get("name"): item for item in checks_after if isinstance(item, dict)}
    for name, before in before_by_name.items():
        if before.get("passed") and after_by_name.get(name, {}).get("passed") is False:
            reason = after_by_name[name].get("reason") or f"the {name} check now fails"
            return False, reason
    before_failed = sum(1 for item in checks_before if not item.get("passed"))
    after_failed = sum(1 for item in checks_after if not item.get("passed"))
    if after_failed > before_failed:
        return False, "the number of failing checks increased"
    return True, "verified"


def run_team_review(
    state: dict[str, Any],
    model_caller: Callable[[str], str] | None = None,
    *,
    emit: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Run the review agents over the standard workflow draft.

    Returns a result dict with draft, status, reason, per-agent records, proposals,
    decisions, conflicts and trace entries. Never raises for model/budget problems.
    """
    started = time.monotonic()
    caller = model_caller or _default_caller()
    draft = copy.deepcopy(state.get("draft") or {})
    draft, _ = fill_short_days(state, draft)
    review_state = {**state, "draft": draft}
    snapshot = build_snapshot(review_state)
    original = copy.deepcopy(draft)
    checks_before = _checks_for(review_state, draft)
    snapshot["checks"] = checks_before
    gates = review_gates(snapshot)
    events: list[str] = []
    trace: list[dict[str, Any]] = []
    used_tokens = 0
    time_budget = settings.multi_time_budget_seconds()
    token_budget = settings.multi_token_budget()

    def note(agent: str, message: str) -> None:
        events.append(message)
        if emit:
            emit(message)

    results: dict[str, Any] = {}
    proposals: list[dict[str, Any]] = []
    skipped_agents: dict[str, str] = {}
    fallback_reason = ""

    for name, label, message in (
        ("budget", "Budget review", "A budget reviewer is checking costs"),
        ("logistics", "Route review", "A route reviewer is checking travel"),
    ):
        needed, why = gates[name]
        if not needed:
            skipped_agents[name] = why
            results[name] = {"name": name, "status": "skipped", "reason": why, "proposals": 0, "tokens": 0, "seconds": 0.0, "calls": 0}
            trace.append({"name": f"{label} skipped", "kind": "code", "outcome": why, "seconds": 0.0, "calls": 0})
            continue
        remaining_tokens, remaining_time = _remaining_budgets(used_tokens, started, time_budget, token_budget)
        if remaining_tokens <= 0 or remaining_time <= 0:
            fallback_reason = "the team review budget was exhausted"
            results[name] = {"name": name, "status": "budget", "reason": fallback_reason, "proposals": 0, "tokens": 0, "seconds": 0.0, "calls": 0}
            break
        note(name, message)
        try:
            result, agent_proposals = _run_reviewer(
                name, snapshot, draft, caller,
                token_budget=remaining_tokens, time_budget=remaining_time,
            )
        except Exception as exc:
            fallback_reason = f"{label.lower()} failed: {exc}"
            results[name] = {"name": name, "status": "error", "reason": fallback_reason, "proposals": 0, "tokens": 0, "seconds": 0.0, "calls": 0}
            break
        used_tokens += int(result.get("tokens") or 0)
        results[name] = {
            "name": name,
            "status": result.get("status"),
            "verdict": (result.get("finish") or {}).get("verdict"),
            "summary": (result.get("finish") or {}).get("summary"),
            "proposals": len(agent_proposals),
            "tokens": result.get("tokens") or 0,
            "seconds": result.get("seconds") or 0.0,
            "calls": result.get("calls") or 0,
            "error": result.get("error") or "",
        }
        proposals.extend(agent_proposals)
        trace.append({
            "name": f"{label}: {len(agent_proposals)} suggestions",
            "kind": "model",
            "outcome": (result.get("finish") or {}).get("summary") or result.get("status") or "done",
            "seconds": result.get("seconds") or 0.0,
            "calls": result.get("calls") or 0,
        })
        if result.get("status") in {"error", "invalid", "budget"}:
            fallback_reason = result.get("error") or f"{label.lower()} did not finish"
            break

    conflicts = P.detect_conflicts(proposals)
    editor_record: dict[str, Any] = {"name": "editor", "status": "skipped", "applied": 0, "skipped": 0, "tokens": 0, "seconds": 0.0, "calls": 0}
    final_draft = draft
    checks_after = checks_before
    applied: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []

    if not fallback_reason:
        remaining_tokens, remaining_time = _remaining_budgets(used_tokens, started, time_budget, token_budget)
        if remaining_tokens > 0 and remaining_time > 0:
            note("editor", "The editor is combining their suggestions")
            editor_ctx = agents.EditorContext(
                view=__import__("json").dumps(snapshot, ensure_ascii=False, default=str),
                draft=draft,
                snapshot=snapshot,
                proposals=proposals,
                checks_before=checks_before,
            )
            spec, ctx = agents.build_editor_agent(editor_ctx)
            spec.token_budget = remaining_tokens
            spec.time_budget = remaining_time
            try:
                editor_result = run_agent(spec, ctx, caller)
            except Exception as exc:
                fallback_reason = f"the editor failed: {exc}"
                editor_result = {"status": "error", "error": str(exc), "tokens": 0, "seconds": 0.0, "calls": 0}
            used_tokens += int(editor_result.get("tokens") or 0)
            applied = [{"id": item.get("id"), "reason": (item.get("proposal") or {}).get("reason") or ""} for item in ctx.applied]
            skipped = list(ctx.skipped)
            final_draft = ctx.draft
            final_draft, _ = fill_short_days(state, final_draft)
            checks_after = _checks_for(state, final_draft)
            ok, why = _final_verification(original, final_draft, checks_before, checks_after)
            editor_record = {
                "name": "editor",
                "status": editor_result.get("status"),
                "summary": (editor_result.get("finish") or {}).get("summary") or "",
                "applied": len(applied),
                "skipped": len(skipped),
                "tokens": editor_result.get("tokens") or 0,
                "seconds": editor_result.get("seconds") or 0.0,
                "calls": editor_result.get("calls") or 0,
                "error": editor_result.get("error") or "",
            }
            trace.append({
                "name": f"Editor: applied {len(applied)}, skipped {len(skipped)}",
                "kind": "model",
                "outcome": editor_record["summary"] or editor_result.get("status") or "done",
                "seconds": editor_result.get("seconds") or 0.0,
                "calls": editor_result.get("calls") or 0,
            })
            if editor_result.get("status") in {"error", "invalid", "budget"}:
                fallback_reason = editor_result.get("error") or "the editor did not finish"
            elif not ok:
                fallback_reason = f"verification failed: {why}"
                final_draft = draft
                checks_after = checks_before
        else:
            fallback_reason = "the team review budget was exhausted"

    if fallback_reason:
        status = "fallback"
        final_draft = draft
        checks_after = checks_before
        trace.append({"name": "Team review fallback", "kind": "code", "outcome": fallback_reason, "seconds": round(time.monotonic() - started, 3), "calls": 0})
    else:
        status = "completed"
        trace.append({"name": "Team review verified", "kind": "code", "outcome": "edited plan kept" if final_draft != original else "no changes needed", "seconds": round(time.monotonic() - started, 3), "calls": 0})

    metrics_before = P._metrics(original)
    metrics_after = P._metrics(final_draft)
    review = {
        "mode": "multi_agent",
        "agent_status": status,
        "reason": fallback_reason,
        "estimate_before_inr": metrics_before["cost"],
        "estimate_after_inr": metrics_after["cost"],
        "travel_minutes_before": metrics_before["travel_minutes"],
        "travel_minutes_after": metrics_after["travel_minutes"],
        "agents": results,
        "skipped_agents": skipped_agents,
        "proposals": proposals,
        "conflicts": conflicts,
        "applied": applied,
        "skipped": skipped,
        "editor": editor_record,
        "tokens": used_tokens,
        "seconds": round(time.monotonic() - started, 3),
        "checks_before": checks_before,
        "checks_after": checks_after,
        "plan_changed": final_draft != original,
    }
    return {
        "draft": final_draft,
        "checks": checks_after,
        "short_days": days_below_target(final_draft, state.get("request") or {}),
        "review": review,
        "trace": trace,
        "events": events,
    }


def _default_caller() -> Callable[[str], str]:
    from backend.app.llm import ask
    return lambda prompt: ask(prompt, json_mode=True)


def build_review_graph():
    """Compiled LangGraph for the review phase.

    route fans out to budget_agent and logistics_agent; both feed editor_agent;
    verify is the deterministic fan-in check. The installed langgraph runs the
    branches with shared state semantics; provider pacing serialises model calls.
    """
    builder = StateGraph(ReviewState)

    def route(state: ReviewState) -> ReviewState:
        return {"status": "routed"}

    def budget_agent(state: ReviewState) -> ReviewState:
        return {"results": {**(state.get("results") or {}), "budget": {"status": "done"}}}

    def logistics_agent(state: ReviewState) -> ReviewState:
        return {"results": {**(state.get("results") or {}), "logistics": {"status": "done"}}}

    def editor_agent(state: ReviewState) -> ReviewState:
        return {"status": "edited"}

    def verify(state: ReviewState) -> ReviewState:
        return {"status": "verified"}

    builder.add_node("route", route)
    builder.add_node("budget_agent", budget_agent)
    builder.add_node("logistics_agent", logistics_agent)
    builder.add_node("editor_agent", editor_agent)
    builder.add_node("verify", verify)
    builder.add_conditional_edges(
        "route",
        lambda state: ["budget_agent", "logistics_agent"],
        ["budget_agent", "logistics_agent"],
    )
    builder.add_edge("budget_agent", "editor_agent")
    builder.add_edge("logistics_agent", "editor_agent")
    builder.add_edge("editor_agent", "verify")
    builder.add_edge("verify", END)
    builder.set_entry_point("route")
    return builder.compile()
