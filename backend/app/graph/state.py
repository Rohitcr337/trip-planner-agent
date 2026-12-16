"""
graph/state.py — shared state that every node reads from and writes to.

TripState is a TypedDict so LangGraph can pass it between nodes as a plain
dict while still giving us type-checker support.
"""
from typing import Any, TypedDict


class TripState(TypedDict):
    """Shared state threaded through every graph node."""

    # Raw form data submitted by the user (arbitrary key/value pairs).
    user_input: dict

    # Validated and structured trip request; None until the intake node succeeds.
    request: dict | None

    # Passages retrieved from the vector store (populated by the retrieve node).
    passages: list

    # Parsed and ranked guide place candidates used by model draft prompts.
    candidates: list[dict]

    # Duplicate candidate selections removed and fed back for replacement.
    candidate_issues: list[str]

    # Candidate problems request at most one replacement revision.
    candidate_issue_revision_done: bool

    # Candidate passage prefix size used to assemble the full candidate pool.
    interest_passage_count: int

    # Live weather and distance data (populated by the fetch node).
    live_data: dict

    # Draft itinerary produced by the draft node; None until first draft.
    draft: dict | None

    # Provider and model name that produced the current draft (never credentials).
    provider_info: dict[str, str] | None

    # Reasons why the current draft failed checks; cleared on each revision.
    feedback: list[str]

    # Number of revision cycles completed (capped at 3 by the graph).
    revisions: int

    # Results from budget, logistics, and source checks for the current draft.
    checks: list[dict]

    # True when a completed draft still has days below the pace target.
    short_days: bool

    # Problems that remain after the revision limit is reached.
    unresolved: list[str]

    # Optional request-local deterministic responder used by offline runs.
    fake_model: Any | None

    # Optional critic round: setting, verdict, issues and swap outcome.
    critic_review: dict | None

    # Critic setting for this run (off, rules or llm); falls back to PLANNER_CRITIC.
    critic_setting: str | None

    # Signed-in user id used to keep critic calls inside the per-user daily limit.
    user_id: int | None

    # One safe entry per step or agent: name, kind, outcome, seconds, model calls.
    trace: list[dict]

    # Safe, provider-only explanation when model output cannot produce a draft.
    draft_error: str | None
    draft_failure_type: str | None

    # Fixed-cost infeasibility details when the budget cannot cover the minimum.
    budget_infeasible: dict[str, Any] | None

    # CLI-only switch and captured response for explicit failed-parse debugging.
    debug_save: bool
    debug_raw_response: str | None

    # Disable model response caching for the current command-line run.
    no_cache: bool
