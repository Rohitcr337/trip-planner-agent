# Whole-trip evaluation

Run the deterministic evaluation with:

```powershell
.\.venv\Scripts\python.exe -m scripts.eval_trips --offline
```

It plans the 18 examples in `eval/trips.json`, saves the per-trip data to `eval/results_offline.json`, prints the same per-trip table, and reports an aggregate summary. Dates in the dataset are offsets from the current UTC date, which keeps examples inside and outside the forecast window over time. Offline mode replaces weather and geocoding with unavailable responses and uses the local sample model; it does not spend model quota or make network requests.

## Offline run

| Measure | Result |
|---|---:|
| Trips completed | 18 |
| All checks passed on first draft | 16 / 18 (88.9%) |
| All checks passed after revision | 0 / 18 (0.0%) |
| Mean revisions | 0.33 |
| Unverified stops | 0.0% |
| Unsupported stop rate | 0.0% |
| Stops from named candidates | 77.2% |
| Duplicate stops | 0 (0.00 per plan) |
| Stops without kind | 0 (0.0%) |
| Empty days | 4 |
| Mean planning time | 0.08 seconds |
| Real model calls | 0 |

The two deliberately tight budgets (Jaipur and Chennai) remained over budget after the three-revision limit. The offline sample also left four days empty, which the per-trip output makes visible. This run checks the evaluation plumbing and repeatable sample path; it does not measure real model quality. The `--no-retrieval` mode is available for comparison, but was not run for this recorded result.

The unsupported stop rate is the share of planned stops that the code could not connect to any retrieved passage supporting the stop's name. A citation by itself does not count as support: the stop name must appear in the passage or enough of its meaningful name words must match. The candidate rate shows the share selected from the numbered, parser-derived candidate list. Duplicate stops count repeated normalized names in one plan; “stops without kind” counts stops missing the code-derived sight, activity or food label. These measures appear per trip and in the overall summary.

## Running other modes

Use `--no-retrieval` to run the same trips without guide passages. It writes a separate `results_<mode>_no_retrieval.json` file. Live evaluation uses the configured model provider and global daily call cap:

```powershell
.\.venv\Scripts\python.exe -m scripts.eval_trips --live
```

Each row records `planned`, `checks_failed`, or `no_draft`; a `no_draft` row includes the provider failure cause. Pass rates use only trips that received a draft, and the summary begins with the number of trips without one. If more than half the live trips have no draft, the report says `Evaluation not meaningful: the model was unavailable` and writes only `eval/results_live_partial.json`; `eval/results_live.json` is written only when every trip got a draft. Partial results are resumable: trips with drafts are skipped, while trips without drafts are retried.

Live evaluation will not start another trip when fewer than `CALLS_PER_TRIP_ESTIMATE` (3 by default) calls remain under the global daily cap. If the cap is hit during a trip, completed rows remain in the partial file for the next run. Live mode can spend model quota; no aggregate live-evaluation results have been recorded.
