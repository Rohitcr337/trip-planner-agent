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

Each planner writes a separate result file. When results for both planners exist, the command prints a side-by-side summary over only the trips that both planners drafted, says how many those are, and marks a winner only when the difference exceeds a clarity threshold. LLM results can be partial when the daily cap stops a run; rerunning resumes the saved evaluation.

A run's summary, its "N of M" counts and its "evaluation not meaningful" verdict cover only the trips selected by that run (`--only`, `--max-trips`, or all trips). Rows saved for other trip ids stay in the file but are never counted, and the report says how many saved rows were left out. Every saved row records a code stamp: the short git commit hash plus a hash of the provider order, model names and retrieval flags. `--resume` reuses only saved rows with a matching stamp that got a draft; rows from older code are re-run with a notice, and `--fresh` ignores saved rows for the selected trips.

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

The two deliberately tight budgets (Jaipur and Chennai) remained over budget after the three-revision limit. The offline sample also left two days empty, which the per-trip output makes visible. This run checks the evaluation plumbing and repeatable sample path; it does not measure real model quality. The `--no-retrieval` mode is available for comparison, but was not run for this recorded offline result.

## Recorded live partial runs

Live evaluation is incomplete. `eval/results_llm_partial.json` is a partial retrieval run: it attempted the first 8 of 18 dataset trips, produced drafts for 7 and no draft for `jaipur-04` (the provider returned a draft with `assumptions` in the wrong shape), then stopped at the daily cap. The file is marked `complete: false` and `stopped_at_daily_cap: true`; `eval/results_llm.json` was not written.

`eval/results_llm_no_retrieval_partial.json` has rows for all 18 ids from the older `--no-retrieval` flag, but only 5 produced drafts. That flag skipped query-based retrieval yet still supplied baseline and index-derived candidates, so it is a no-query-ranking ablation rather than the current true no-retrieval mode. The other 13 rows are `no_draft`, almost all because the secondary provider returned HTTP 429 while the other provider was in cooldown. That file is also `complete: false`, and `eval/results_llm_no_retrieval.json` was not written. The current `--no-retrieval` flag removes all guide material and has not been run live.

The measures below use only rows that produced a draft; `no_draft` rows are excluded from pass rates.

| Measure | Live with retrieval | Live legacy no-query-ranking |
|---|---:|---:|
| Trips attempted | 8 of 18 | 18 of 18 |
| Trips with a draft | 7 | 5 |
| Trips without a draft | 1 | 13 |
| First-draft all-check pass | 6/7 (85.7%) | 5/5 (100%) |
| All-check pass after revision | 0/7 (0.0%) | 0/5 (0.0%) |
| Mean revisions | 0.43 | 0.00 |
| Unverified stop rate | 6.8% | 0.0% |
| Unsupported stop rate | 6.8% | 0.0% |
| Stops from named candidates | 0.0% | 12.5% |
| Duplicate stops | 0 | 4 |
| Stops without kind | 17 (38.6% of stops) | 0 |
| Interest coverage | 85.7% | 100% |
| Budget pass rate | 85.7% | 100% |
| Mean estimate / budget ratio | 0.94 | 0.21 |
| Empty days | 0 | 0 |
| Mean seconds per drafted trip | 15.86 | 2.13 |
| Mean real model calls per drafted trip | 1.43 | 1.00 |
| Provider-reported tokens | 21,251 total; usage on 5/7 drafted rows | 4,635 total; usage on 3/5 drafted rows |

These are partial, small-sample provider-stability results, not a measurement of model quality. The retrieval run's lower check pass and higher unsupported rate come from a handful of trips; one slow revised trip (`jaipur-05`, 4 calls, about 92.7 seconds and 11,523 tokens) dominates time and tokens. The legacy no-query-ranking run's perfect drafted-trip checks are not evidence that retrieval is unnecessary: most of its trips never reached a draft, only five trips are in the drafted set, baseline candidates still reached the model (12.5% of stops used named candidates and 0% were unverified), costs are table estimates, and unsupported-stop checks depend on retrieved text. Provider-reported token totals only include rows that returned a usage object; cached responses and rows without usage report no fresh tokens.

### Paired retrieval vs no-retrieval coverage

Both files share the eight trip ids attempted by the retrieval run. Only `jaipur-01`, `jaipur-02` and `jaipur-03` produced drafts in both runs, so the paired evidence is extremely thin. The "without" side is the legacy no-query-ranking ablation, not the current true no-retrieval mode. The paired table printed by the command now lists only trips that drafted in both runs; the recorded table below is a coverage view over the shared attempted ids, not a completed comparison, and `no draft` rows are shown for coverage and are not counted as passes.

| Trip | Retrieval result | No-retrieval result | Checks with | Checks without | Unsupported with | Unsupported without | Tokens with | Tokens without |
|---|---|---|---|---|---:|---:|---:|---:|
| jaipur-01 | drafted | drafted | 6/6 | 6/6 | 0.0% | 0.0% | not reported | 1,683 |
| jaipur-02 | drafted | drafted | 6/6 | 6/6 | 18.2% | 0.0% | not reported | not reported |
| jaipur-03 | drafted | drafted | 6/6 | 6/6 | 0.0% | 0.0% | not reported | 1,447 |
| jaipur-04 | no draft | drafted | no draft | 6/6 | - | 0.0% | 2,259 | 1,505 |
| jaipur-05 | checks failed | no draft | 5/6 | no draft | 0.0% | - | 11,523 | not reported |
| jaipur-06 | drafted | no draft | 6/6 | no draft | 0.0% | - | 2,471 | not reported |
| chennai-01 | drafted | no draft | 6/6 | no draft | 25.0% | - | 2,313 | not reported |
| chennai-02 | drafted | no draft | 6/6 | no draft | 0.0% | - | 2,685 | not reported |

## Planner metrics

- **Checks passed:** Count and share of deterministic checks that passed, including budget, logistics, sources, avoid, grounding and candidate selection. These safeguards cannot judge whether a trip feels enjoyable.
- **Unsupported stops:** Count and share of stops the support check could not tie to retrieved text. A passage ID alone is not evidence; word matching can still miss valid paraphrases or accept weak matches.
- **Duplicates:** Repeated normalized stop names within one itinerary. Different places with similar names may be grouped together.
- **Stops without kind:** Stops missing the sight, activity or food label. This checks output completeness, not whether the label is culturally correct.
- **Interest coverage:** Share of requested interest categories for which at least one stop's name, kind or excerpt matches `INTEREST_LEXICON`. It is a word match and does not understand synonyms or measure traveler satisfaction.
- **Real-area coverage:** Share of stops whose area is a real place label, not blank and not just the destination city name. It is reported before any area comparison because a planner that labels most stops with the city name would otherwise look artificially varied or compressed.
- **Distinct real areas per day:** Number of different real area labels for each day. Fewer can mean less backtracking, but labels may be broad and the count does not measure road distance or conditions. The planner comparison does not mark an area winner unless both planners have at least 80% real-area coverage.
- **Estimate against budget:** Estimated trip cost divided by requested budget, shown with the budget check. These are table-based estimates, not live prices; a ratio under one does not guarantee actual spending.
- **Seconds and real calls:** Elapsed planning time and counted provider calls. Local hardware and file access affect time; rules mode should make zero model calls.

The comparison table reports aggregate values for the trips drafted by both planners and prints that shared count. “Clearly better” is only marked when the difference exceeds its threshold. Real-area coverage is printed first, and no area winner is marked when either planner has fewer than 80% of stops with a real area. Interest coverage uses the same word list the rules planner ranks with, so that metric is biased toward rules. The comparison does not choose a winner by estimate/budget ratio because a smaller estimate does not necessarily mean a better trip. The two planners are not traveler-rated; use the blind review sheet scripts for a separate preference check.

## Running other modes

Use `--no-retrieval` to remove all guide material: no retrieved passages and no baseline or other index-derived candidates, so stops are free text and unverified without sources. It writes `results_<planner>_no_retrieval.json`. Use `--no-query-ranking` for the weaker ablation that skips query-based retrieval but keeps baseline guide candidates; it writes `results_<planner>_no_query_ranking.json`. LLM evaluation uses the configured model provider and global daily call cap:

```powershell
.\.venv\Scripts\python.exe -m scripts.eval_trips --planner llm --live
```

Each row records `planned`, `checks_failed`, or `no_draft`; a `no_draft` row includes the provider failure cause. Pass rates use only trips that received a draft, and the summary begins with the number of trips without one. If more than half the LLM trips have no draft, the report says `Evaluation not meaningful: the model was unavailable` and writes only `eval/results_llm_partial.json`; `eval/results_llm.json` is written only when every trip got a draft. Partial results are resumable: trips with drafts are skipped, while trips without drafts are retried.

Live evaluation will not start another trip when fewer than `CALLS_PER_TRIP_ESTIMATE` (3 by default) calls remain under the global daily cap. If the cap is hit during a trip, completed rows remain in the partial file for the next run. Live mode can spend model quota; only the partial live runs above have been recorded, and no complete live evaluation has been run.

## Pacing, selection and token budget

Live runs share a free-tier allowance, so the command accepts a few controls that keep a run inside it:

- `--max-trips N` evaluates at most `N` trips from the dataset.
- `--only id1,id2` evaluates just those trip ids, in dataset order.
- `--pause-seconds S` waits `S` seconds between trips (never after the last one). Set it to spread calls across a per-minute limit.
- `--resume` (the default) skips trips that already have a matching-stamp draft in the saved results, so an interrupted run continues where it stopped. Rows from older code are re-run with a notice, and `--fresh` ignores saved rows for the selected trips. Pass `--no-resume` to re-run every selected trip from scratch.

```powershell
.\.venv\Scripts\python.exe -m scripts.eval_trips --planner llm --live --only jaipur-3day,goa-4day --pause-seconds 20
```

Every row records the provider-reported prompt and completion tokens for that trip (when the provider returns a usage object). The summary reports the total tokens used and the mean per drafted trip. In `--live` mode it also prints a planning estimate, `about X tokens per trip; Y trips fit in the daily token budget`, where `Y` is `DAILY_TOKEN_BUDGET` (a positive integer setting, default `200000`) divided by the mean. The estimate uses only what a run has actually measured; with few drafted trips it is rough, and a cached response reports no fresh tokens.

When both a retrieval run and a true `--no-retrieval` run exist for the same planner, the command adds a paired table over only the trips that drafted in both runs, showing each trip's checks, unsupported-stop rate and tokens with and without guide material.

The 18-trip dataset is small. A per-trip average from a handful of trips is easily skewed by one expensive plan, the paired table only covers ids present in both files, and a cached response reports no fresh tokens. Treat the numbers as a rough planning aid, not a measurement of model quality.

## Planning estimates and their limits

`DAILY_TOKEN_BUDGET` (default `200000`) is the number the live estimate divides by; it does not itself cap spending. The global call cap (`MAX_MODEL_CALLS_PER_DAY`) and the per-user daily caps still apply. Provider-reported token counts come from the provider's own usage field, so they can differ from a local token count and are absent for cached responses and for providers that omit usage.
