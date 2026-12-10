# Cairn

[![CI](https://github.com/Rohitcr337/trip-planner-agent/actions/workflows/ci.yml/badge.svg)](https://github.com/Rohitcr337/trip-planner-agent/actions/workflows/ci.yml)

Cairn builds source-traced trip itineraries for Jaipur, Chennai and Goa. It combines local guide retrieval, weather and cost estimates, a checked itinerary draft, and a frontend that streams progress and displays sources.

## How it works

```text
trip form -> intake -> retrieve guide passages -> fetch weather/costs
          -> draft itinerary -> locate stops -> check/revise -> streamed result
```

## Features

- Structured trip intake with destination, days, budget, interests, pace, start date and places to avoid.
- Optional “Describe your trip” form filling parses a short description, marks missing details, and waits for the user to review before planning.
- “Ask the guide” panel (`POST /ask`) answers destination questions from retrieved passages with source citations, or falls back to a guide excerpt or “Not covered in the guides”.
- TF-IDF guide retrieval with source citations and rejection of unsupported questions.
- Demo mode with deterministic sample plans and no model-provider call.
- Weather and estimated cost data when configured and available.
- Itinerary checks, revision feedback, unresolved warnings and stop coordinates.
- Passage support checking: citations are verified against retrieved text, and unsupported stops can be marked for revision.
- Email and password accounts with hashed passwords and bearer-token sessions.
- Saved trips with a draft-to-approved flow: save a plan, approve it, list, reopen and delete trips private to their owner.
- Live planning requires login and has a per-user daily allowance; demo mode stays open.
- React UI with progress streaming, cost summary, map, citations, checks and stop swapping.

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

Accounts, sessions and saved trips live in SQLite at `var/cairn.db`; set `DATABASE_PATH` to use another file. Live planning requires a bearer token from `POST /auth/register` or `POST /auth/login`. Each user gets 5 live plans per UTC day by default (`PER_USER_DAILY_CALLS`), in addition to the global cap of 15 model calls per day.
The signed-in live form can also use the model to fill missing destination, duration or budget fields from a description, up to 10 model-assisted parses per user per UTC day (`PARSE_CALLS_PER_USER_PER_DAY`). Guests and demo mode use the deterministic parser only. “Fill the form” never starts planning. Signed-in users can also ask destination questions via `POST /ask` up to 10 model-assisted answers per UTC day (`ASK_CALLS_PER_USER_PER_DAY`), sharing the global daily model-call cap; questions below the retrieval score threshold return `"not_covered"`, while guests, demo mode, capped requests, and failed support checks fall back to a cleaned guide excerpt (`"extractive"`).

### Optional secondary model provider

The optional secondary model provider uses an OpenAI-compatible chat completions endpoint. Set all three variables `SECONDARY_LLM_BASE_URL`, `SECONDARY_LLM_API_KEY` and `SECONDARY_LLM_MODEL` to enable it. After the primary provider exhausts its retries on a timeout or server error, or returns HTTP 429, `ask()` tries the secondary once. `LLM_TIMEOUT_SECONDS` and `SECONDARY_LLM_TIMEOUT_SECONDS` set the provider timeouts (5–180 seconds, default 60). Draft and revision requests ask both providers for JSON; if a provider rejects JSON mode, that request is retried once without it. Secondary calls count toward the global daily cap.

Optional secondary tuning uses `SECONDARY_LLM_REASONING_EFFORT` (`low`, `medium` or `high`) and `SECONDARY_LLM_MAX_TOKENS` (a positive integer). Leave either blank to omit it. `LLM_CACHE_DISABLED=1` disables response caching, and `MAX_MODEL_CALLS_PER_DAY` sets the positive global daily call cap (default 15). These values are read when each model call is made.

`LLM_PROVIDER_ORDER` selects `primary,secondary` (default), `secondary,primary`, `primary` alone, or `secondary` alone. `LLM_TOTAL_BUDGET_SECONDS` sets the overall attempt-start budget (10–600 seconds, default 120); once spent, no new provider attempt begins. When another selected provider is available, two consecutive timeouts or 5xx failures put that provider in an in-memory cooldown for `PROVIDER_COOLDOWN_SECONDS` (default 300); set it to `0` to disable cooldowns. A successful call clears that provider's failure streak and cooldown.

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

Set `DEMO_MODE=1` for deterministic offline sample plans. Demo planning needs no login. It does not call the model provider; map tiles and any explicitly enabled external weather or place services can still make network requests. Costs in demo and live plans are estimates.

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

## Evaluation results

The easy set puts 20 of 20 answerable questions in the top 4, with 18 of 20 first and MRR 0.950. The hard set puts 8 of 15 answerable questions in the top 4, with 7 of 15 first and MRR 0.483; 3 of 5 unanswerable questions are rejected. TF-IDF is word-based, so wording and morphology can affect retrieval. See [docs/retrieval_results.md](docs/retrieval_results.md) for experiments that were tried and reverted.

## Limitations

- Only three destinations are supported.
- Costs are estimates, not live prices.
- Retrieval is word-based rather than neural.
- The model provider has a small daily free-tier quota; live planning is capped per user and globally.
- Hosted deployment remains on the roadmap.

## Roadmap

Neural embeddings and hosted deployment are planned.

## Data note

`scripts/fetch_guides.py` fetches guide text from Wikivoyage through its public API. The fetched guide files are local data and are not committed.
