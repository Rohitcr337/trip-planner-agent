# Cairn

[![CI](https://github.com/Rohitcr337/trip-planner-agent/actions/workflows/ci.yml/badge.svg)](https://github.com/Rohitcr337/trip-planner-agent/actions/workflows/ci.yml)

Cairn builds guide-backed trip itineraries for Jaipur, Chennai and Goa. It combines local guide retrieval, weather and cost estimates, a checked itinerary draft, and a frontend that streams progress and displays sources.

## How it works

```mermaid
flowchart LR
  traveler["Traveler"] --> frontend["React frontend"]
  frontend -->|"POST /plan"| guard["Request guard<br/>rate limit + 256 KB body cap"]
  guard --> validate["TripRequest validation"]
  validate --> intake["intake node"]
  intake --> retrieve["retrieve node<br/>TF-IDF passages + saved query expansion"]
  retrieve --> fetch["fetch node<br/>weather + cost estimates"]
  fetch --> draft["draft node<br/>typed itinerary + source grounding"]
  draft --> locate["locate node<br/>optional coordinates"]
  locate --> check["check node<br/>budget, logistics, sources, avoid"]
  check -->|"checks fail and revisions < 3"| revise["revise node"]
  revise --> locate
  check -->|"end: checks pass or draft missing"| stream["SSE step/result events"]
  check -->|"checks fail at revision cap"| unresolved["mark_unresolved node"]
  unresolved --> stream
  stream --> frontend
```

`/plan/intake` uses the same intake, retrieve and fetch prefix but stops before drafting. `/plan` streams each completed graph node as an SSE `step` event and ends with a `result` or `error` event.

## Features

- Structured trip intake with destination, days, budget, interests, pace, start date and places to avoid.
- Optional “Describe your trip” form filling parses a short description, marks missing details, and waits for the user to review before planning.
- “Ask the guide” panel (`POST /ask`) answers destination questions from retrieved passages with source citations, or falls back to a guide excerpt or “Not covered in the guides”. It is on by default; set `ASK_GUIDE_ENABLED=0` or `false` to hide the panel and make `POST /ask` return a friendly 404.
- TF-IDF guide retrieval with source citations and rejection of unsupported questions.
- Demo mode with deterministic sample plans and no model-provider call.
- Weather and estimated cost data when configured and available.
- Itinerary checks, revision feedback, unresolved warnings and stop coordinates.
- Passage support checking: citations are verified against retrieved text, and unsupported stops can be marked for revision.
- Email and password accounts with hashed passwords and bearer-token sessions.
- Saved trips with a draft-to-approved flow: save a plan, approve it, list, reopen and delete trips private to their owner. In demo mode, signed-in visitors can save sample plans, which are labelled as samples.
- Live planning requires login and has a per-user daily allowance; demo mode stays open.
- React UI with progress streaming, plan summary, map, citations, heads-up notes and stop swapping.
- Plans can be copied as text, printed or saved as PDF, and exported to a calendar when a start date exists; the form can remember preferences on the device.

The planning result identifies the provider used for its final draft, and the whole-trip evaluation reports the share of stop names that could not be supported by retrieved passages. Offline figures verify the sample planning path and reporting; they do not measure live model quality.

## Tech stack

| Area | Technology |
| --- | --- |
| Backend | Python 3.12, FastAPI, Pydantic |
| Workflow | LangGraph |
| Retrieval | scikit-learn TF-IDF, NumPy cosine similarity, joblib |
| Frontend | React, Vite, Tailwind CSS |
| Map | Leaflet and React Leaflet |
| Model integration | Google GenAI SDK |

## Project structure

- `backend/app/` contains the API, accounts and sessions, saved trips, graph nodes, retrieval, checks, tools and sample model.
- `backend/tests/` contains backend unit and integration tests plus retrieval cases.
- `frontend/src/` contains the React application and component tests.
- `data/guides/` contains fetched guide files used to build the local index.
- `scripts/` contains guide-fetching and retrieval-evaluation utilities.
- `docs/` contains retrieval experiment notes.
- `index/` is the generated local retrieval index and is not committed.

## Getting started

### Backend

From the repository root, create and activate a Python 3.12 virtual environment, then install the requirements:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt -c constraints.txt
```

Copy `.env.example` to `.env` and set the model and optional service settings. Fetch the guides and build the local index:

```powershell
.\.venv\Scripts\python.exe scripts\fetch_guides.py
.\.venv\Scripts\python.exe ingest.py
```

For a local deterministic preview, run:

```powershell
$env:DEMO_MODE = "1"
.\.venv\Scripts\python.exe -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000
```

Accounts, sessions and saved trips live in SQLite at `var/cairn.db`; set `DATABASE_PATH` to use another file. Live planning requires a bearer token from `POST /auth/register` or `POST /auth/login`. Signed-in users can also save sample plans in demo mode: the server stores the trip's demo flag only when the submitted plan's flag matches the server mode and returns a friendly 422 when they disagree. Demo mode allows 10 saved sample trips per user by default (`MAX_SAVED_TRIPS_PER_USER_DEMO`, 1–100, read when each trip is saved); live mode keeps the 50-trip limit, and reaching either limit returns a friendly 409. The `/options` response includes `trips_can_be_saved` and `ask_guide_enabled`. Each user gets 5 live plans per UTC day by default (`PER_USER_DAILY_CALLS`), in addition to the global cap of 15 model calls per day.
The signed-in live form can also use the model to fill missing destination, duration or budget fields from a description, up to 10 model-assisted parses per user per UTC day (`PARSE_CALLS_PER_USER_PER_DAY`). Guests and demo mode use the deterministic parser only. “Fill the form” never starts planning. Signed-in users can also ask destination questions via `POST /ask` up to 10 model-assisted answers per UTC day (`ASK_CALLS_PER_USER_PER_DAY`), sharing the global daily model-call cap; questions below the retrieval score threshold return `"not_covered"`, while guests, demo mode, capped requests, and failed support checks fall back to a cleaned guide excerpt (`"extractive"`).

### Optional secondary model provider

The optional secondary model provider uses an OpenAI-compatible chat completions endpoint. Set all three variables `SECONDARY_LLM_BASE_URL`, `SECONDARY_LLM_API_KEY` and `SECONDARY_LLM_MODEL` to enable it. After the primary provider exhausts its retries on a timeout or server error, or returns HTTP 429, `ask()` tries the secondary once. `LLM_TIMEOUT_SECONDS` and `SECONDARY_LLM_TIMEOUT_SECONDS` set the provider timeouts (5–180 seconds, default 60). Draft and revision requests ask both providers for JSON; if a provider rejects JSON mode, that request is retried once without it. Secondary calls count toward the global daily cap.

Optional secondary tuning uses `SECONDARY_LLM_REASONING_EFFORT` (`low`, `medium` or `high`) and `SECONDARY_LLM_MAX_TOKENS` (a positive integer). Leave either blank to omit it. `LLM_CACHE_DISABLED=1` disables response caching, and `MAX_MODEL_CALLS_PER_DAY` sets the positive global daily call cap (default 15). These values are read when each model call is made.

`LLM_PROVIDER_ORDER` selects `primary,secondary` (default), `secondary,primary`, `primary` alone, or `secondary` alone. `LLM_TOTAL_BUDGET_SECONDS` sets the overall attempt-start budget (10–600 seconds, default 120); once spent, no new provider attempt begins. When another selected provider is available, two consecutive timeouts or 5xx failures put that provider in an in-memory cooldown for `PROVIDER_COOLDOWN_SECONDS` (default 300); set it to `0` to disable cooldowns. A successful call clears that provider's failure streak and cooldown.

On an HTTP 429 the retry delay is read from the `Retry-After` header or the response text. `MAX_RATE_LIMIT_WAIT_SECONDS` (0–120 seconds, default 30; `0` disables waiting) is the longest delay `ask()` will wait out: when the reported delay is within it, `ask()` waits that long plus one second and retries the same provider once, provided the overall budget allows. A 429 never counts toward the provider cooldown (only timeouts and 5xx do). `SECONDARY_LLM_MIN_INTERVAL_SECONDS` (0–300 seconds, default 0) sets the minimum in-memory gap between secondary calls. Each call records provider-reported prompt and completion token counts (when the response carries them) in the call diagnostics; prompts and keys are never recorded.

### Frontend

In a second terminal:

```powershell
Set-Location frontend
npm install
npm run dev
```

Open the Vite URL shown in the terminal.

## Run with Docker

From the repository root, build and start the app with Docker Compose:

```sh
docker compose up --build
```

Open `http://localhost:8000`. The built React app and API are served by the same container. The image fetches the guide files and builds the retrieval index during its build. Compose defaults `DEMO_MODE` to `1`, so sample planning works without model credentials. For live planning, set `DEMO_MODE=0` and provide `LLM_API_KEY` through the optional `.env` file. SQLite data and response caches persist in the `app_var` and `app_cache` named volumes.

## Deploy to Render

`render.yaml` describes a single free Docker web service named `cairn` with `/health` as its health check and `DEMO_MODE=1`. The repository is not deployed by this file; creating the service is a manual dashboard step.

1. In the Render Dashboard, choose **New → Blueprint**.
2. Connect the Git repository and choose the branch that contains `render.yaml`.
3. Review the plan: one web service, Docker runtime, free plan, health check `/health`, and `DEMO_MODE=1`.
4. Leave the optional `sync: false` environment placeholders empty for the public demo, then apply the Blueprint.
5. Open the service URL Render assigns after the first deploy.

A free Render instance can take about a minute to wake from sleep, so the first request after idle time may be slow. The free instance has an ephemeral filesystem: SQLite accounts, saved trips and response caches can reset when the service sleeps, restarts or redeploys. The public demo intentionally runs in demo mode with sample plans; set `DEMO_MODE=0` and configure model credentials only if you want live planning on a paid or persistent setup.

## Demo mode

Demo mode is the safe default when no model keys are configured. `DEMO_MODE=1` or `true` forces deterministic offline sample plans; `0` or `false` forces live planning. If `DEMO_MODE` is unset, the app auto-detects: demo when neither `LLM_API_KEY` nor `SECONDARY_LLM_API_KEY` is configured, live otherwise. `/options` reports the effective `demo_mode` plus `mode_source` (`env`, `auto: no model keys`, or `auto: model keys`). Demo planning needs no login; saving a sample plan still needs an account, and saved samples stay private to their owner. It does not call the model provider; map tiles and any explicitly enabled external weather or place services can still make network requests. Costs in demo and live plans are estimates.

## Tests

Backend tests run from the repository root:

```powershell
.\.venv\Scripts\python.exe -m pytest
```

Frontend tests and the production build run from `frontend/`:

```powershell
npm test
npm run build
```

## What I measured

Retrieval uses the local TF-IDF index plus saved query expansion. On the easy set, 20 of 20 answerable questions appear in the top 4, with 18 of 20 first and MRR 0.950. On the hard set, 9 of 15 answerable questions appear in the top 4, with 7 of 15 first and MRR 0.500; 3 of 5 unanswerable questions are rejected. TF-IDF is word-based, so wording and morphology can still affect retrieval. See [docs/retrieval_results.md](docs/retrieval_results.md) for the baseline, expansion, phrasing and rejected experiments.

The offline evaluation is a plumbing check, not a measure of real model quality: it runs the deterministic rules planner through the same graph. Across 18 trips, 16 of 18 first drafts passed every check (88.9%); after the bounded revision loop, 0 of 18 passed every check. The run averaged 0.33 revisions per trip, marked 0% of stops unverified, used guide candidates for 75.7% of stops, produced 2 empty days, took about 0.08 seconds per trip and made 0 real model calls. See [docs/evaluation.md](docs/evaluation.md) and `eval/results_rules.json`.

Live LLM evaluation is recorded for 18 trips with guide material and a 6-trip true no-retrieval ablation. With guide material, 16 trips drafted and 2 were infeasible budgets; drafted trips passed all checks on the first draft 8/16 and after revision 8/16, averaged 0.50 revisions, had 0% unsupported/unverified stops, used named candidates for all stops and had 7.5% real-area coverage. In the ablation, 5 trips drafted and 1 was infeasible; stops were 100% unverified/unsupported, candidate use was 0%, three drafts had only empty days and 4 stops lacked a kind. Saved rows report zero provider tokens and counted calls because many answers came from cache, so seconds and token figures are partial. Paired trips drafted in both runs mostly matched on checks, but the ablation's unsupported rates are only meaningful for its two non-empty drafts. These are small samples; interest coverage is biased toward the rules planner, rules and llm did not differ clearly on most checks, the raw result files are not committed, and this is not proof the llm planner beats rules. See [docs/evaluation.md](docs/evaluation.md) for the paired table and limits.

## Single pipeline vs multi-agent

The standard planner remains the default: one workflow drafts the plan, runs the bounded checks/revision loop, and keeps the optional critic setting. Team review is an optional live-only mode for signed-in users. After the standard draft exists, a deterministic router can run a budget reviewer and a route reviewer over the same read-only snapshot, then an editor combines their proposals while code re-checks the plan. The edited draft is kept only if no previously passing check fails and the failing-check count does not increase; otherwise the original draft is restored and the result says team review fell back.

Run the comparison with:

```powershell
.\.venv\Scripts\python.exe -m scripts.eval_trips --planner multi_agent --live
```

It writes `eval/results_multi_agent.json` (not committed) and, when workflow results exist for the same trips, prints a shared-trip comparison with fallback rate and cost per plan. Team review is three model-driven agents with separate tools, a deterministic router, token/time/per-user budgets and a fallback; it is not autonomous. The live comparison has not been run yet:

| Metric | workflow | team review | Clearly better |
|---|---:|---:|---|
| not yet run live | - | - | - |

See [docs/evaluation.md](docs/evaluation.md) and [docs/agent-graph.md](docs/agent-graph.md) for the command, row fields, limits and graph shape.

## Limitations

- Only three destinations are supported.
- Costs are estimates, not live prices; stop costs use price tiers from the city cost table, and the recorded live evaluation numbers predate tiered stop costs.
- Retrieval is word-based rather than neural; the hard retrieval set still misses some answerable questions.
- The model provider has a small daily free-tier quota; live planning is capped per user and globally.
- Public-link rate limits and body limits are in-memory and per instance, so they reset when the service restarts or scales.
- A Render blueprint is included, but no hosted deployment has been created or verified.
- Live evaluation is limited to 18 guide-material trips and a 6-trip no-retrieval ablation; many answers came from cache, so token/time figures are partial and model quality is still not proven.

## Roadmap

Neural embeddings, a verified hosted deployment and persistent public storage are planned.

## Data note

`scripts/fetch_guides.py` fetches guide text from Wikivoyage through its public API. The fetched guide files are local data and are not committed.
