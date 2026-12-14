import json
import os

import pytest

from backend.app.agent import agents, proposals as P, review, runtime, settings
from backend.app.agent.snapshot import build_snapshot


def _costs():
    return {
        "meal_budget": 200, "meal_mid": 400, "local_transport_per_day": 300,
        "typical_entry_fee_low": 100, "typical_entry_fee_high": 300,
        "stay_budget_per_night": 800, "stay_mid_per_night": 1500,
        "complete": True,
    }


def _candidate(cid, name, kind, cost_kind=None, area="Old Town", desc=""):
    return {
        "id": cid, "name": name, "kind": kind or cost_kind or "sight",
        "description": desc or f"{name} guide note", "excerpt": desc or f"{name} guide note",
        "area": area, "passage_id": 1,
        "source": {"source_name": "Guide", "source_url": "https://example.com", "section": "See"},
    }


def _stop(name, kind="sight", cost=100, candidate_id=None, area="Old Town", lat=None, lon=None):
    return {
        "name": name, "candidate_id": candidate_id, "area": area, "kind": kind,
        "time_slot": "morning", "duration_minutes": 90, "est_cost_inr": cost,
        "notes": "", "outdoor": None, "lat": lat, "lon": lon, "passage_ids": [1],
        "excerpt": f"{name} excerpt", "sources": [{"source_name": "Guide", "source_url": "https://example.com", "section": "See"}],
        "unverified": False, "reasons": [],
    }


def _state(budget=5000, with_children=False, diet="any"):
    draft = {
        "city": "Jaipur", "total_est_cost_inr": 600,
        "assumptions": [],
        "days": [{
            "day": 1, "date": None,
            "stops": [
                _stop("Amber Fort", "sight", 150, 1, lat=26.98, lon=75.85),
                _stop("City Palace", "sight", 120, 2, area="Pink City", lat=26.92, lon=75.82),
                _stop("Local Thali", "food", 200, 3, area="Johari Bazaar"),
            ],
        }],
    }
    candidates = [
        _candidate(1, "Amber Fort", "sight"),
        _candidate(2, "City Palace", "sight"),
        _candidate(3, "Local Thali", "food"),
        _candidate(4, "Nahargarh Fort", "sight", area="North"),
        _candidate(5, "Jal Mahal", "sight", area="West"),
        _candidate(6, "Vegetable Dhaba", "food", area="Johari Bazaar"),
    ]
    return {
        "request": {
            "destination": "Jaipur", "days": 1, "budget": budget, "interests": ["history"],
            "style": "relaxed", "start_date": None, "avoid": [], "with_children": with_children,
            "diet": diet,
        },
        "draft": draft,
        "live_data": {"costs": _costs(), "weather": {"available": False, "days": []}, "city": "Jaipur"},
        "candidates": candidates,
        "passages": [],
        "checks": [],
        "trace": [],
    }


def _action(tool, args=None, reason="checking"):
    return json.dumps({"action": tool, "args": args or {}, "reason": reason})


def _caller(script):
    calls = {"n": 0}
    def call(prompt):
        calls["n"] += 1
        item = script[min(calls["n"] - 1, len(script) - 1)]
        return item(prompt) if callable(item) else item
    call.calls = calls
    return call


def test_snapshot_labels_and_shared_view():
    state = _state()
    snapshot = build_snapshot(state)
    assert [stop["label"] for stop in snapshot["stops"]] == ["D1S1", "D1S2", "D1S3"]
    budget_spec, budget_ctx = agents.build_budget_agent(snapshot, state["draft"])
    logistics_spec, logistics_ctx = agents.build_logistics_agent(snapshot, state["draft"])
    assert budget_ctx.view == logistics_ctx.view
    assert "budget-1" not in budget_ctx.view and "logistics-1" not in logistics_ctx.view


def test_budget_agent_happy_path_and_cheaper_alternatives():
    state = _state()
    snapshot = build_snapshot(state)
    spec, ctx = agents.build_budget_agent(snapshot, state["draft"])
    spec.max_steps = 6
    script = [
        _action("get_cost_breakdown"),
        _action("list_cheaper_alternatives", {"stop": "D1S1", "limit": 2}),
        _action("propose_change", {"type": "swap", "stop": "D1S1", "candidate_id": 5, "reason": "lower cost"}),
        _action("finish_review", {"verdict": "revise", "summary": "one cheaper swap"}),
    ]
    result = runtime.run_agent(spec, ctx, _caller(script))
    assert result["status"] == "finished"
    assert len(ctx.proposals) == 1
    proposal = ctx.proposals[0]
    assert proposal["agent"] == "budget" and proposal["type"] == "swap"
    assert proposal["effect"]["delta_cost_inr"] is not None


def test_agent_allowlists_reject_foreign_tools():
    state = _state()
    snapshot = build_snapshot(state)
    budget_spec, budget_ctx = agents.build_budget_agent(snapshot, state["draft"])
    out = runtime.run_agent(budget_spec, budget_ctx, _caller([_action("get_day_layout", {"day": 1}), _action("finish_review")]))
    assert "not allowed" in json.dumps(out) or budget_ctx.notes == []
    # The rejected call is an observation; the agent still finishes.
    assert budget_ctx.finish is not None

    logistics_spec, logistics_ctx = agents.build_logistics_agent(snapshot, state["draft"])
    runtime.run_agent(logistics_spec, logistics_ctx, _caller([_action("get_cost_breakdown"), _action("finish_review")]))
    assert logistics_ctx.finish is not None


def test_invalid_answer_gets_one_repair_turn():
    state = _state()
    snapshot = build_snapshot(state)
    spec, ctx = agents.build_budget_agent(snapshot, state["draft"])
    result = runtime.run_agent(spec, ctx, _caller(["not json", _action("finish_review")]))
    assert result["status"] == "finished"
    assert result["calls"] == 2


def test_step_and_token_budgets_fallback():
    state = _state()
    snapshot = build_snapshot(state)
    spec, ctx = agents.build_budget_agent(snapshot, state["draft"])
    spec.max_steps = 1
    result = runtime.run_agent(spec, ctx, _caller([_action("get_cost_breakdown"), _action("finish_review")]))
    assert result["status"] == "step_limit"

    spec2, ctx2 = agents.build_budget_agent(snapshot, state["draft"])
    spec2.token_budget = 1
    result2 = runtime.run_agent(spec2, ctx2, _caller([_action("finish_review")]))
    assert result2["status"] == "budget"


def test_unknown_ids_and_proposal_cap():
    state = _state()
    snapshot = build_snapshot(state)
    spec, ctx = agents.build_budget_agent(snapshot, state["draft"])
    spec.max_steps = 6
    script = [
        _action("propose_change", {"type": "swap", "stop": "D9S9", "candidate_id": 99}),
        _action("propose_change", {"type": "swap", "stop": "D1S1", "candidate_id": 5}),
        _action("propose_change", {"type": "drop", "stop": "D1S2"}),
        _action("propose_change", {"type": "drop", "stop": "D1S3"}),
        _action("finish_review"),
    ]
    result = runtime.run_agent(spec, ctx, _caller(script))
    assert len(ctx.proposals) <= settings.multi_max_proposals_per_agent()
    assert all(p["stop"] != "D9S9" for p in ctx.proposals)


def test_review_gates_when_needed(monkeypatch):
    monkeypatch.setenv("MULTI_REVIEW_POLICY", "when_needed")
    state = _state(budget=100000)
    state["checks"] = [
        {"name": "budget", "passed": True, "reason": ""},
        {"name": "logistics", "passed": True, "reason": ""},
    ]
    snapshot = build_snapshot(state)
    gates = review.review_gates(snapshot)
    assert gates["budget"][0] is False
    assert gates["logistics"][0] is False


def test_editor_applies_two_skips_one_with_reason():
    state = _state(budget=10000)
    snapshot = build_snapshot(state)
    proposals = [
        {"id": "budget-1", "agent": "budget", "type": "swap", "stop": "D1S1", "candidate_id": 5, "reason": "cheaper", "effect": {"target": {"day": 1, "stop_label": "D1S1", "stop_name": "Amber Fort"}}},
        {"id": "budget-2", "agent": "budget", "type": "drop", "stop": "D1S3", "reason": "trim", "effect": {"target": {"day": 1, "stop_label": "D1S3", "stop_name": "Local Thali"}}},
        {"id": "logistics-1", "agent": "logistics", "type": "swap", "stop": "D1S2", "candidate_id": 4, "reason": "closer", "effect": {"target": {"day": 1, "stop_label": "D1S2", "stop_name": "City Palace"}}},
    ]
    for p in proposals:
        full = P.with_effect(P.Proposal.model_validate(p), snapshot, state["draft"])
        p.update(full.model_dump())
    ctx = agents.EditorContext(json.dumps(snapshot), state["draft"], snapshot, proposals, state.get("checks") or [])
    spec, _ = agents.build_editor_agent(ctx)
    script = [
        _action("list_proposals"),
        _action("apply_proposal", {"id": "budget-1"}),
        _action("apply_proposal", {"id": "logistics-1"}),
        _action("skip_proposal", {"id": "budget-2", "reason": "keeps food coverage"}),
        _action("finish_edit", {"summary": "merged"}),
    ]
    result = runtime.run_agent(spec, ctx, _caller(script))
    assert result["status"] == "finished"
    assert len(ctx.applied) == 2
    assert any(item["id"] == "budget-2" and item["reason"] == "keeps food coverage" for item in ctx.skipped)


def test_conflict_detection_and_budget_breaking_apply_refused():
    state = _state(budget=450)
    snapshot = build_snapshot(state)
    snapshot["checks"] = review._checks_for(state, state["draft"])
    # Make budget comfortably passing, then propose an expensive same-kind swap.
    state["request"]["budget"] = 2000
    snapshot["request"]["budget"] = 2000
    snapshot["costs"]["typical_entry_fee_low"] = 5000
    expensive = _candidate(7, "Palace Hotel", "sight")
    state["candidates"].append(expensive)
    snapshot["candidates"].append({"id": 7, "name": "Palace Hotel", "kind": "sight", "area": "North", "description": "", "excerpt": "", "est_cost_inr": 9000, "source": expensive["source"]})
    ctx = agents.EditorContext(json.dumps(snapshot), state["draft"], snapshot, [
        {"id": "x-1", "agent": "budget", "type": "swap", "stop": "D1S1", "candidate_id": 7, "reason": "test", "effect": {"target": {"day": 1, "stop_label": "D1S1", "stop_name": "Amber Fort"}}},
        {"id": "x-2", "agent": "logistics", "type": "drop", "stop": "D1S1", "reason": "test", "effect": {"target": {"day": 1, "stop_label": "D1S1", "stop_name": "Amber Fort"}}},
    ], [])
    assert ctx.conflicts
    spec, _ = agents.build_editor_agent(ctx)
    script = [_action("apply_proposal", {"id": "x-1"}), _action("finish_edit")]
    runtime.run_agent(spec, ctx, _caller(script))
    # The expensive swap may be refused by regression or conflict; it must not be applied silently.
    assert ctx.draft == state["draft"] or all(item.get("id") != "x-1" for item in ctx.applied)


def test_run_team_review_fallback_on_token_budget(monkeypatch):
    monkeypatch.setenv("MULTI_TOKEN_BUDGET", "1")
    state = _state()
    out = review.run_team_review(state, model_caller=_caller([_action("finish_review")]))
    assert out["review"]["agent_status"] == "fallback"
    assert out["draft"] == state["draft"]
    assert "budget" in out["review"]["reason"]


def test_run_team_review_completed_and_trace_strings():
    state = _state(budget=10000)
    def caller(prompt):
        if "budget reviewer" in prompt:
            return _action("propose_change", {"type": "swap", "stop": "D1S1", "candidate_id": 5, "reason": "cheaper"}) if "propose_change" not in prompt else _action("finish_review")
        if "route reviewer" in prompt:
            return _action("finish_review", {"verdict": "ok", "summary": "route fine"})
        return _action("finish_edit", {"summary": "done"})
    # Simpler deterministic script by call order is unreliable; use prompt detection below.
    def smart(prompt):
        if "budget reviewer" in prompt:
            return _next_budget()
        if "route reviewer" in prompt:
            return _next_logistics()
        return _next_editor()
    budget_steps = iter([_action("get_cost_breakdown"), _action("propose_change", {"type": "swap", "stop": "D1S1", "candidate_id": 5, "reason": "cheaper"}), _action("finish_review", {"verdict": "revise", "summary": "one swap"})])
    logistics_steps = iter([_action("finish_review", {"verdict": "ok", "summary": "route fine"})])
    editor_steps = iter([_action("list_proposals"), _action("apply_proposal", {"id": "budget-1"}), _action("finish_edit", {"summary": "merged"})])
    def _next_budget():
        try: return next(budget_steps)
        except StopIteration: return _action("finish_review")
    def _next_logistics():
        try: return next(logistics_steps)
        except StopIteration: return _action("finish_review")
    def _next_editor():
        try: return next(editor_steps)
        except StopIteration: return _action("finish_edit")
    out = review.run_team_review(state, model_caller=smart)
    assert out["review"]["agent_status"] == "completed"
    assert out["review"]["plan_changed"] is True
    names = [item["name"] for item in out["trace"]]
    assert any("Budget review" in name for name in names)
    assert any("Editor" in name for name in names)
    assert out["review"]["editor"]["applied"] == 1


def test_review_graph_nodes_and_edges():
    graph = review.build_review_graph()
    drawable = graph.get_graph()
    node_names = {node for node in drawable.nodes}
    assert {"route", "budget_agent", "logistics_agent", "editor_agent", "verify"} <= node_names
    edges = {(edge.source, edge.target) for edge in drawable.edges}
    assert ("route", "budget_agent") in edges
    assert ("route", "logistics_agent") in edges
    assert ("budget_agent", "editor_agent") in edges
    assert ("logistics_agent", "editor_agent") in edges
    assert ("editor_agent", "verify") in edges
