# Cairn

Cairn builds guide-backed trip itineraries for Jaipur, Chennai and Goa. It combines local guide retrieval, weather and estimate-table costs, a checked itinerary draft, and a React frontend that streams progress and displays sources.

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
  draft --> fill["fill_short_days node<br/>unused guide candidates"]
  fill --> locate["locate node<br/>optional coordinates"]
  locate --> check["check node<br/>budget, logistics, sources, avoid"]
  check -->|"checks fail and revisions < 3"| revise["revise node"]
  revise --> locate
  check -->|"checks pass"| reflect["reflection stage<br/>off / rules / llm critic, then editor"]
  check -->|"team review requested"| team["team review<br/>budget + logistics agents, deterministic router, editor"]
  reflect --> verify["verified workflow<br/>keeps edits only if checks still hold"]
  team --> verify
  check -->|"checks fail at revision cap"| unresolved["mark_unresolved node"]
  unresolved --> stream["SSE step/result events"]
  verify --> stream
  stream --> frontend
```

`/plan/intake` uses the same intake, retrieve and fetch prefix but stops before drafting. `/plan` streams each completed graph node as an SSE `step` event and ends with a `result` or `error` event.

The critic and editor are a reflection stage inside the verified workflow, not agents. Team review is the optional multi-agent mode: three model-driven agents (budget, logistics, editor) with separate tools and a deterministic router. There is no separate single-agent planner mode; the standard path is the verified workflow above.

## Built features

- Structured trip intake with destination, days, budget, interests, pace, start date, diet, children and places to avoid.
- Optional “Describe your trip” form filling parses a short description, marks missing details, and waits for the user to review before planning.
- “Ask the guide” panel (`POST /ask`) answers destination questions from retrieved passages with source citations, or falls back to a guide excerpt or “Not covered in the guides”. It is on by default; set `ASK_GUIDE_ENABLED=0` or `false` to hide the panel and make `POST /ask` return a friendly 404.
- TF-IDF guide retrieval with source citations, saved query expansion and rejection of unsupported questions.
- Deterministic sample plans in demo mode with no model-provider call.
- Weather and estimate-table cost data when configured and available; stop costs use guide amounts or price tiers and are labelled estimates, with `Free` shown for zero-cost stops.
- Short days are filled from unused guide candidates before checks, honouring diet, children, avoided places and budget.
- Itinerary checks, bounded revision feedback, unresolved warnings and optional stop coordinates.
- Passage support checking: citations are verified against retrieved text, and unsupported stops can be marked for revision.
- Optional reflection stage: `PLANNER_CRITIC=off|rules|llm` plus an editor that keeps changes only when checks still pass.
- Optional team review for signed-in users: budget and logistics reviewers propose changes, a deterministic router and editor combine them, and the plan falls back safely.
- Email and password accounts with hashed passwords and bearer-token sessions.
- Saved trips with a draft-to-approved flow: save a plan, approve it, list, reopen and delete trips private to their owner. In demo mode, signed-in visitors can save sample plans, which are labelled as samples.
- Live planning requires login and has per-user daily allowances; demo mode stays open.
- React UI with progress streaming, plan summary, map, citations, heads-up notes, stop swapping, share/copy/print/calendar export, remembered form preferences and a three-column planner with draggable column dividers and layout presets.
- The timeline lists every day under sticky, wrapping day chips with stop counts and total time; stop cards always show their guide quote, source link and swap action.

The planning result identifies the provider used for its final draft, and the whole-trip evaluation reports the share of stop names that could not be supported by retrieved passages. Offline figures verify the sample planning path and reporting; they do not measure live model quality.

## Tech stack

| Area | Technology |
| --- | --- |
| Backend | Python 3.12, FastAPI, Pydantic |
| Workflow | LangGraph |
| Retrieval | scikit-learn TF-IDF, NumPy cosine similarity, joblib |
| Storage | SQLite by default, behind a small DB layer |
| Live data | Open-Meteo weather, OpenStreetMap/Nominatim geocoding and optional OSRM routing |
| Frontend | React, Vite, Tailwind CSS |
| Map | Leaflet and React Leaflet with OpenStreetMap tiles |
| Model integration | Google GenAI SDK plus optional OpenAI-compatible secondary provider |

## Project structure

- `backend/app/` contains the API, accounts and sessions, saved trips, graph nodes, retrieval, checks, tools, cost tiers, review agents and sample model.
- `backend/tests/` contains backend unit and integration tests plus retrieval cases.
- `frontend/src/` contains the React application and component tests.
- `data/guides/` contains fetched guide files used to build the local index; they are not committed.
- `scripts/` contains guide-fetching and evaluation utilities.
- `docs/` contains retrieval and evaluation notes.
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

### Environment variables

Backend variables are read by the API and workers. Frontend variables are build-time Vite settings; never put credentials in frontend variables.

| Variable | Default | Purpose |
| --- | --- | --- |
| `DEMO_MODE` | auto | `1`/`true` forces sample plans, `0`/`false` forces live planning, unset auto-detects from model keys |
| `LLM_API_KEY` | blank | Primary model key; required for live primary calls |
| `LLM_MODEL` | `gemini-1.5-flash` | Primary model name |
| `LLM_TIMEOUT_SECONDS` | `60` | Primary request timeout, 5–180 seconds |
| `SECONDARY_LLM_BASE_URL` | blank | Optional OpenAI-compatible secondary endpoint; set with key and model |
| `SECONDARY_LLM_API_KEY` | blank | Optional secondary key |
| `SECONDARY_LLM_MODEL` | blank | Optional secondary model name |
| `SECONDARY_LLM_TIMEOUT_SECONDS` | `60` | Secondary request timeout, 5–180 seconds |
| `SECONDARY_LLM_REASONING_EFFORT` | blank | Optional `low`, `medium` or `high` |
| `SECONDARY_LLM_MAX_TOKENS` | blank | Optional positive token cap for secondary calls |
| `SECONDARY_LLM_MIN_INTERVAL_SECONDS` | `0` | Minimum gap between secondary calls, 0–300 seconds |
| `LLM_CACHE_DISABLED` | `0` | `1` disables disk response caching |
| `MAX_MODEL_CALLS_PER_DAY` | `15` | Global daily outbound model-call cap |
| `DAILY_TOKEN_BUDGET` | `200000` | Provider-reported token budget used for live planning estimates |
| `LLM_PROVIDER_ORDER` | `primary,secondary` | Provider order: `primary,secondary`, `secondary,primary`, `primary` or `secondary` |
| `LLM_TOTAL_BUDGET_SECONDS` | `120` | Overall attempt-start budget, 10–600 seconds |
| `PROVIDER_COOLDOWN_SECONDS` | `300` | Cooldown after repeated timeout/5xx failures; `0` disables |
| `MAX_RATE_LIMIT_WAIT_SECONDS` | `30` | Longest 429 wait, 0–120 seconds; `0` disables waiting |
| `CORS_ORIGINS` | `http://localhost:5173,http://127.0.0.1:5173` | Comma-separated allowed frontend origins |
| `DATABASE_PATH` | `var/cairn.db` | SQLite file for accounts, sessions and saved trips |
| `MAX_SAVED_TRIPS_PER_USER_DEMO` | `10` | Saved sample-trip cap per user in demo mode, 1–100 |
| `PER_USER_DAILY_CALLS` | `5` | Live planning calls per user per UTC day |
| `PARSE_CALLS_PER_USER_PER_DAY` | `10` | Model-assisted form parses per user per UTC day |
| `ASK_CALLS_PER_USER_PER_DAY` | `10` | Model-assisted guide answers per user per UTC day |
| `ASK_GUIDE_ENABLED` | on | `0` or `false` hides Ask the guide and disables `POST /ask` |
| `PLANNER_CRITIC` | `off` | Reflection stage: `off`, deterministic `rules`, or `llm` |
| `MAX_CRITIC_SWAPS` | `2` | Maximum critic swaps the editor may apply |
| `REVIEW_AGENT_MAX_STEPS` | `3` | Team-review agent step cap, 2–6 |
| `MULTI_MAX_PROPOSALS_PER_AGENT` | `3` | Team-review proposals per agent, 1–6 |
| `MULTI_REVIEW_POLICY` | `always` | Team-review router policy: `always` or `when_needed` |
| `EDITOR_MAX_STEPS` | `6` | Team-review editor step cap, 3–10 |
| `MULTI_TOKEN_BUDGET` | `40000` | Team-review token budget |
| `MULTI_TIME_BUDGET_SECONDS` | `360` | Team-review time budget, 1–3600 seconds |
| `MULTI_RUNS_PER_USER_PER_DAY` | `2` | Team-review runs per user per UTC day, 1–100 |
| `TRUST_PROXY` | `0` | `1` trusts `X-Forwarded-For` for client rate limits |
| `RATE_LIMIT_REGISTER_PER_HOUR` | `5` | Signup attempts per client per hour |
| `RATE_LIMIT_LOGIN_PER_HOUR` | `20` | Login attempts per client per hour |
| `RATE_LIMIT_PLAN_PER_HOUR` | `30` | Plan/intake requests per client per hour |
| `RATE_LIMIT_TEXT_PER_HOUR` | `60` | Parse/ask text requests per client per hour |
| `USE_GEOCODING` | `0` | `1` enables Nominatim place lookup within the configured city bounds |
| `USE_OSRM` | `0` | `1` enables OSRM routing; failures fall back to estimates |
| `VITE_API_URL` | dev `http://127.0.0.1:8000`, prod same origin | Frontend API base URL |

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

Retrieval uses the local TF-IDF index plus saved query expansion. On the easy set, 20 of 20 answerable questions appear in the top 4, with 18 of 20 first and MRR 0.950. On the hard set, 9 of 15 answerable questions appear in the top 4, with 7 of 15 first and MRR 0.500; 3 of 5 unanswerable questions are rejected. TF-IDF is word-based, so wording and morphology can still affect retrieval. See [docs/retrieval_results.md](docs/retrieval_results.md) and [docs/evaluation.md](docs/evaluation.md).

The recorded offline evaluation is a plumbing check, not a measure of real model quality: across 18 trips, 16 of 18 first drafts passed every check (88.9%); after the bounded revision loop, 0 of 18 passed every check. The run averaged 0.33 revisions per trip, marked 0% of stops unverified, used guide candidates for 75.7% of stops, produced 2 empty days, took about 0.08 seconds per trip and made 0 real model calls. See [docs/evaluation.md](docs/evaluation.md).

Live LLM evaluation is recorded for 18 trips with guide material and a 6-trip true no-retrieval ablation. With guide material, 16 trips drafted and 2 were infeasible budgets; drafted trips passed all checks on the first draft 8/16 and after revision 8/16, averaged 0.50 revisions, had 0% unsupported/unverified stops, used named candidates for all stops and had 7.5% real-area coverage. In the ablation, 5 trips drafted and 1 was infeasible; stops were 100% unverified/unsupported, candidate use was 0%, three drafts had only empty days and 4 stops lacked a kind. Saved rows report zero provider tokens and counted calls because many answers came from cache, so seconds and token figures are partial. Paired trips drafted in both runs mostly matched on checks, but the ablation's unsupported rates are only meaningful for its two non-empty drafts. These are small samples; interest coverage is biased toward the rules planner, rules and llm did not differ clearly on most checks, the raw result files are not committed, and this is not proof the llm planner beats rules. See [docs/evaluation.md](docs/evaluation.md) for the paired table and limits.

## Single pipeline vs team review

The standard planner remains the default: one verified workflow drafts the plan, runs the bounded checks/revision loop, and keeps the optional critic reflection stage. Team review is an optional live-only mode for signed-in users. After the standard draft exists, a deterministic router can run a budget reviewer and a route reviewer over the same read-only snapshot, then an editor combines their proposals while code re-checks the plan. The edited draft is kept only if no previously passing check fails and the failing-check count does not increase; otherwise the original draft is restored and the result says team review fell back.

Run the comparison with:

```powershell
.\.venv\Scripts\python.exe -m scripts.eval_trips --planner multi_agent --live
```

It writes `eval/results_multi_agent.json` (not committed) and, when workflow results exist for the same trips, prints a shared-trip comparison with fallback rate and cost per plan. The saved stress-trip comparison has only 4 shared drafted trips, below the 12-trip threshold, so no winner is marked:

| Metric | workflow | team review | Clearly better |
|---|---:|---:|---|
| Shared drafted trips | 4 | 4 | not enough trips |
| Trips passing every check at end | 3/4 | 3/4 | not enough trips |
| First-draft all-check pass | 1/4 | 0/4 | not enough trips |
| Mean estimate / budget | 0.84 | 0.83 | not enough trips |
| Mean tokens per drafted trip | 7,956 | 24,421 | not enough trips |
| Mean seconds per trip | 39.7 | 218.6 | not enough trips |
| Proposals made / applied / skipped | 0 / 0 / 0 | 0 / 0 / 0 | not enough trips |

In those saved stress runs the reviewers proposed nothing on the trips that finished, stop costs were flat per kind so cheaper same-kind alternatives rarely existed, and stops lacked coordinates so travel could not be measured. Team review is three model-driven agents with separate tools, a deterministic router, token/time/per-user budgets and a fallback; it is not autonomous. See [docs/evaluation.md](docs/evaluation.md) and [docs/agent-graph.md](docs/agent-graph.md) for the command, row fields, limits and graph shape.

## Limitations

- Only three destinations are supported.
- Costs are estimates, not live prices; stop costs use guide amounts or price tiers from the city cost table, and the recorded live evaluation numbers predate tiered stop costs.
- Retrieval is word-based rather than neural; the hard retrieval set still misses some answerable questions.
- The model provider has a small daily free-tier quota; live planning is capped per user and globally.
- Public-link rate limits and body limits are in-memory and per instance, so they reset when the service restarts or scales.
- A Render blueprint is included, but no hosted deployment has been created or verified.
- Live evaluation is limited to 18 guide-material trips and a 6-trip no-retrieval ablation; many answers came from cache, so token/time figures are partial and model quality is still not proven.
- Team review has only a 4-trip saved stress comparison, below the threshold for naming a winner, and its reviewers proposed no changes on those trips.

## Roadmap

Neural embeddings, a verified hosted deployment with a hosted database, better guide-answer matching, and more granular price tiers or live price checks are planned.

## Data and licences

`scripts/fetch_guides.py` fetches guide text from Wikivoyage through its public API. Wikivoyage content is available under CC BY-SA 4.0; Cairn stores only short excerpts with source links and does not commit the fetched guide files. Map tiles and optional place lookup use OpenStreetMap data and Nominatim under the Open Database Licence (ODbL); the map keeps the OpenStreetMap contributors attribution visible. Weather data comes from Open-Meteo. See `NOTICE.md` for the third-party attributions.
