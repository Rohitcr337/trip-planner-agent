# Whole-trip evaluation

Run the deterministic rules planner with:

```powershell
.\.venv\Scripts\python.exe -m scripts.eval_trips --planner rules
```

It plans the 18 examples in `eval/trips.json`, saves per-trip data to `eval/results_rules.json`, prints the per-trip metrics and an aggregate summary. Dates in the dataset are offsets from the current UTC date, which keeps examples inside and outside the forecast window over time. The rules planner uses deterministic sample logic with candidate interest ranking; it does not spend model quota or make network requests.

The LLM planner runs the same planning graph, itinerary validation and checks. It needs explicit live mode and the configured provider and daily quota:

```powershell
.\.venv\Scripts\python.exe -m scripts.eval_trips --planner llm --live
```

Each planner writes a separate result file. When results for both planners exist, the command prints a side-by-side summary and marks a winner only when the difference exceeds a clarity threshold. LLM results can be partial when the daily cap stops a run; rerunning resumes the saved evaluation.

## Offline run

| Measure | Result |
|---|---:|
| Trips completed | 18 |
| All checks passed on first draft | 16 / 18 (88.9%) |
| All checks passed after revision | 0 / 18 (0.0%) |
| Mean revisions | 0.33 |
| Unverified stops | 0.0% |
| Unsupported stop rate | 0.0% |
| Stops from named candidates | 75.7% |
| Duplicate stops | 0 (0.00 per plan) |
| Stops without kind | 0 (0.0%) |
| Interest coverage | 83.3% |
| Mean distinct areas per day | 1.11 |
| Budget pass rate | 88.9% |
| Mean estimate / budget ratio | 0.95 |
| Empty days | 2 |
| Mean planning time | 0.08 seconds |
| Real model calls | 0 |

The two deliberately tight budgets (Jaipur and Chennai) remained over budget after the three-revision limit. The offline sample also left two days empty, which the per-trip output makes visible. This run checks the evaluation plumbing and repeatable sample path; it does not measure real model quality. The `--no-retrieval` mode is available for comparison, but was not run for this recorded result.

## Planner metrics

- **Checks passed:** Count and share of deterministic checks that passed, including budget, logistics, sources, avoid, grounding and candidate selection. These safeguards cannot judge whether a trip feels enjoyable.
- **Unsupported stops:** Count and share of stops the support check could not tie to retrieved text. A passage ID alone is not evidence; word matching can still miss valid paraphrases or accept weak matches.
- **Duplicates:** Repeated normalized stop names within one itinerary. Different places with similar names may be grouped together.
- **Stops without kind:** Stops missing the sight, activity or food label. This checks output completeness, not whether the label is culturally correct.
- **Interest coverage:** Share of requested interest categories for which at least one stop's name, kind or excerpt matches `INTEREST_LEXICON`. It is a word match and does not understand synonyms or measure traveler satisfaction.
- **Distinct areas per day:** Number of different non-empty area labels for each day. Fewer can mean less backtracking, but labels may be broad and the count does not measure road distance or conditions.
- **Estimate against budget:** Estimated trip cost divided by requested budget, shown with the budget check. These are table-based estimates, not live prices; a ratio under one does not guarantee actual spending.
- **Seconds and real calls:** Elapsed planning time and counted provider calls. Local hardware and file access affect time; rules mode should make zero model calls.

The comparison table reports aggregate values. “Clearly better” is only marked when the difference exceeds its threshold. The comparison does not choose a winner by estimate/budget ratio because a smaller estimate does not necessarily mean a better trip. The two planners are not traveler-rated; use the blind review sheet scripts for a separate preference check.

## Running other modes

Use `--no-retrieval` to run the same trips without guide passages. It writes a separate `results_<planner>_no_retrieval.json` file. LLM evaluation uses the configured model provider and global daily call cap:

```powershell
.\.venv\Scripts\python.exe -m scripts.eval_trips --planner llm --live
```

Each row records `planned`, `checks_failed`, or `no_draft`; a `no_draft` row includes the provider failure cause. Pass rates use only trips that received a draft, and the summary begins with the number of trips without one. If more than half the LLM trips have no draft, the report says `Evaluation not meaningful: the model was unavailable` and writes only `eval/results_llm_partial.json`; `eval/results_llm.json` is written only when every trip got a draft. Partial results are resumable: trips with drafts are skipped, while trips without drafts are retried.

Live evaluation will not start another trip when fewer than `CALLS_PER_TRIP_ESTIMATE` (3 by default) calls remain under the global daily cap. If the cap is hit during a trip, completed rows remain in the partial file for the next run. Live mode can spend model quota; no aggregate live-evaluation results have been recorded.

## Pacing, selection and token budget

Live runs share a free-tier allowance, so the command accepts a few controls that keep a run inside it:

- `--max-trips N` evaluates at most `N` trips from the dataset.
- `--only id1,id2` evaluates just those trip ids, in dataset order.
- `--pause-seconds S` waits `S` seconds between trips (never after the last one). Set it to spread calls across a per-minute limit.
- `--resume` (the default) skips trips that already have a draft in the saved results, so an interrupted run continues where it stopped. Pass `--no-resume` to re-run every selected trip from scratch.

```powershell
.\.venv\Scripts\python.exe -m scripts.eval_trips --planner llm --live --only jaipur-3day,goa-4day --pause-seconds 20
```

Every row records the provider-reported prompt and completion tokens for that trip (when the provider returns a usage object). The summary reports the total tokens used and the mean per drafted trip. In `--live` mode it also prints a planning estimate, `about X tokens per trip; Y trips fit in the daily token budget`, where `Y` is `DAILY_TOKEN_BUDGET` (a positive integer setting, default `200000`) divided by the mean. The estimate uses only what a run has actually measured; with few drafted trips it is rough, and a cached response reports no fresh tokens.

When both a retrieval run and a `--no-retrieval` run exist for the same planner, the command adds a paired table over the trips they share, showing each trip's checks, unsupported-stop rate and tokens with and without retrieval.

The 18-trip dataset is small. A per-trip average from a handful of trips is easily skewed by one expensive plan, the paired table only covers ids present in both files, and a cached response reports no fresh tokens. Treat the numbers as a rough planning aid, not a measurement of model quality.

## Planning estimates and their limits

`DAILY_TOKEN_BUDGET` (default `200000`) is the number the live estimate divides by; it does not itself cap spending. The global call cap (`MAX_MODEL_CALLS_PER_DAY`) and the per-user daily caps still apply. Provider-reported token counts come from the provider's own usage field, so they can differ from a local token count and are absent for cached responses and for providers that omit usage.
