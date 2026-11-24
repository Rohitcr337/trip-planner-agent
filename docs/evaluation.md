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
| Empty days | 5 |
| Mean planning time | 0.07 seconds |
| Real model calls | 0 |

The two deliberately tight budgets (Jaipur and Chennai) remained over budget after the three-revision limit. The offline sample also left five days empty, which the per-trip output makes visible. This run checks the evaluation plumbing and repeatable sample path; it does not measure real model quality. The `--no-retrieval` mode is available for comparison, but was not run for this recorded result.

## Running other modes

Use `--no-retrieval` to run the same trips without guide passages. It writes a separate `results_<mode>_no_retrieval.json` file. Live evaluation uses the configured model provider and global daily call cap:

```powershell
.\.venv\Scripts\python.exe -m scripts.eval_trips --live
```

Completed trips are saved as they finish. If the cap is reached, the run stops and a later run skips trips already present in the results file. Live mode can spend model quota; no live run was used for the figures above.
