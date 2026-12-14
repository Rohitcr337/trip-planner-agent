# Planning graphs

The standard planner is a deterministic pipeline with one optional critic round. Team review is an optional second phase that runs only after the standard draft exists.

## Standard workflow

```mermaid
flowchart LR
    intake["intake"] --> retrieve["retrieve"]
    retrieve --> fetch["fetch"]
    fetch --> draft["draft_itinerary"]
    draft --> locate["locate"]
    locate --> check{"check"}
    check -->|fail, revisions left| revise["revise"]
    revise --> locate
    check -->|pass or limit| critic{"critic"}
    critic --> editor["editor"]
    editor --> end(["result"])
```

The workflow stays the default and is also the fallback when team review cannot finish.

## Team review

```mermaid
flowchart LR
    route["route"] --> budget["budget_agent"]
    route --> logistics["logistics_agent"]
    budget --> editor["editor_agent"]
    logistics --> editor
    editor --> verify["verify"]
    verify --> end(["kept draft or fallback"])
```

`route` is deterministic: it applies the review policy and budgets, then fans out to the two reviewers. `budget_agent` reviews costs and cheaper same-kind swaps; `logistics_agent` reviews day layout, travel legs, nearby alternatives and reorder/move/swap proposals. Both read the same read-only snapshot with stable stop labels and never see each other's output. `editor_agent` lists proposals, applies or skips them with reasons, and re-checks the plan as it edits. `verify` is code, not a model: the edited plan is kept only when no previously passing check fails and the failing-check count does not increase; otherwise the original draft is restored and `agent_status` is `fallback`.

Team review is three model-driven agents with separate tools, a deterministic router, token/time/per-user budgets and a fallback. It is not autonomous: it cannot start a plan, choose destinations, or bypass the standard checks.
