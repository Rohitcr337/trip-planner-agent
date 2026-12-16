# Cairn frontend

Trip plans with guide notes and clear costs. React renders the trip form, streamed planning progress, plan summary, map, citations and heads-up notes.

## Install

Use Node.js 24 and npm. From `frontend/`:

```sh
npm ci
```

## Run

```sh
npm run dev
```

Vite serves the app on port 5173. Start the backend separately.

`VITE_API_URL` sets the backend base URL and defaults to `http://127.0.0.1:8000`. Set it before starting Vite or building; do not put credentials in frontend environment variables.

PowerShell example for a backend on another port:

```powershell
$env:VITE_API_URL = "http://127.0.0.1:8001"
npm run dev
```

## Local preview backend

From the repository root, with the existing Python virtual environment installed:

```powershell
$env:DEMO_MODE = "1"
$env:USE_GEOCODING = "0"
$env:USE_OSRM = "0"
.\.venv\Scripts\python.exe -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000
```

In a second terminal, run `npm run dev` from `frontend/`. The backend serves `/options` and `/plan`; the latter streams completed steps followed by the checked itinerary. Preview output carries the chip **Preview · sample data**. It is not a live generated plan, and this mode does not contact the model provider.

Leave the start date empty for an offline preview. Providing a date can trigger a weather request. Map tiles are fetched from OpenStreetMap. Once a plan exists the map card is always shown, centred on the plan's city centre (or the destination's coordinates from `/options`); pins and route lines appear only for stops that have coordinates, and the day place list sits below the map. Enabling `USE_GEOCODING=1` separately permits external place lookups.

The backend allows Vite's default local origins. If using another frontend port, set backend `CORS_ORIGINS` to the exact frontend origin before starting it.

## Test and build

From `frontend/`:

```sh
npm test
npm run build
npm run preview
```

Tests mock planning responses and map controls. The build goes into `dist/`; `npm run preview` serves that build locally. Allow its origin in backend CORS settings when testing it against the API.

From the repository root:

```powershell
.\.venv\Scripts\python.exe -m pytest
```

## Reading a plan

The plan summary uses `cost_breakdown` for the whole-trip estimate, budget and categories. Incomplete costs are labelled as missing and do not imply that the whole trip fits the budget. Costs are estimates, not live prices. A calm **Heads-up** block appears only when something needs attention, such as an over-budget estimate, stops not backed by the guides, a forecast problem, an unmet preference, unresolved issues or a server notice.

Numbered pins match stop numbers within each day. Dashed lines connect adjacent located stops in order; they are not road routes. When coordinates exist, the text place list remains available alongside the map or when tiles cannot load.

From 1120px up the planner shows three columns — trip form, itinerary and map — with draggable dividers and a **Layout** menu offering Balanced, Wide plan and Wide map presets plus **Reset layout**. Fractions are remembered on the device and re-clamped when the container resizes. Below 1120px the columns stack with no dividers.

Each stop shows its short guide quote and source links, or a not-in-our-guides note when the guides do not support it.

The destination search uses `/options`; unsupported searches offer only available destinations. Stop swapping replans with the swapped place avoided, and changing the budget in the trip form replans through the same checked flow.

## Sharing and device preferences

The plan summary has a **Share** menu. **Copy as text** copies a readable day-by-day itinerary. **Print or save as PDF** uses the browser print dialog; the print stylesheet hides controls and shows the plan, data credits and print date. **Add to calendar** downloads an `.ics` file generated in code, only when a start date exists; it creates one local event per stop at 09:00, 13:00 or 18:00 with the stop name, area and cost (`Free` for zero-cost stops) in the description.

The form has a **Remember my preferences on this device** checkbox. When enabled, it stores only form values in `localStorage` (never tokens or email) and reloads them on the next visit. **Clear** removes the stored values and resets the form.

## Accounts and saved trips

Create an account or sign in from the header. The session token stays in memory and `sessionStorage` for the current browser tab; signing out or receiving an expired-session response clears it. Account requests use the backend `/auth` endpoints.

After a plan is ready, choose **Approve and save** for a live plan or **Save plan** for a demo plan. A guest is asked to sign in or create an account, and the save continues after authentication. Sample plans are labelled in **My trips** and on their read-only detail pages. The **My trips** page lists approved trips newest first; open a trip to review its summary, itinerary and map, or delete it after confirming.
