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

## Retrieval

Retrieval is measured on two local sets: an easy set of answerable questions and a harder set that mixes answerable and unanswerable questions. Saved query expansion keeps the original top results in rank and uses saved terms only to fill unused top-4 slots; the committed expansion vocabulary was generated from mocked responses, so it measures the plumbing and that seed vocabulary rather than live-generated expansions.

| Corpus | Setting | Top-4 | Top-1 | MRR | Rejection |
|---|---|---:|---:|---:|---:|
| Easy | saved query expansion | 20/20 (100%) | 18/20 (90%) | 0.950 | n/a |
| Hard | baseline | 8/15 (53.3%) | 7/15 (46.7%) | 0.483 | 3/5 |
| Hard | saved query expansion | 9/15 (60.0%) | 7/15 (46.7%) | 0.500 | 3/5 |

The expansion improved hard-set top-4 by one case and MRR by 0.017 while leaving top-1 unchanged. TF-IDF is word-based, so wording and morphology still affect retrieval, and the hard set has only 15 answerable cases, so one-or-two-case differences are noise. See [retrieval_results.md](retrieval_results.md) for the baseline and rejected experiments.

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

## Recorded live runs

The final saved live runs are `eval/results_llm.json` and `eval/results_llm_no_retrieval.json`; the raw result files are not committed. The first is the complete 18-trip run with guide material. The second is the complete 6-trip true `--no-retrieval` ablation: it removes retrieved passages and index-derived candidates, so stops are free text without sources.

| Measure | Live with guide material (18 selected) | Live no-retrieval (6 selected) |
|---|---:|---:|
| Trips drafted | 16 | 5 |
| Infeasible budgets | 2 | 1 |
| Trips without a draft | 0 | 0 |
| All checks passed on first draft | 8/16 (50.0%) | 5/5 (100%) |
| All checks passed after revision | 8/16 (50.0%) | 0/5 (0.0%) |
| All checks passed at end | 16/16 (100%) | 5/5 (100%) |
| Mean revisions | 0.50 | 0.00 |
| Unverified stop rate | 0.0% (0/106 stops) | 100% (33/33 stops) |
| Unsupported stop rate | 0.0% (0/106 stops) | 100% (33/33 stops) |
| Stops from named candidates | 100% (106/106) | 0% (0/33) |
| Duplicate stops | 0 | 0 |
| Stops without kind | 0 (0.0%) | 4 (12.1%) |
| Interest coverage | 81.3% | 40.0% |
| Real-area stop coverage | 7.5% (8/106 stops) | 100% (33/33 stops)* |
| Mean distinct real areas/day | 0.17 | 2.46* |
| Empty days | 0 | 6 |
| Budget pass rate | 100% | 100% |
| Mean estimate / budget | 0.24 | 0.22 |
| Provider-reported tokens | 0 recorded | 0 recorded |
| Mean recorded seconds | 0.10 | 0.05 |

*The no-retrieval area numbers cover only the 33 free-text stops. Three of the five ablation drafts had only empty days, and every listed stop was unverified, so treat those area labels as unsourced model text rather than guide-backed areas.

These are small samples: 18 trips with guide material and only 6 for the ablation. Many model answers came from the cache, so the saved rows report zero provider tokens and zero counted real model calls; seconds and token figures are missing or partial rather than full usage. Interest coverage is biased toward the rules planner because it uses the same ranking word list, and the rules and llm planners did not differ clearly on most checks. The raw result files are not committed. Do not read this as the llm planner beating the rules planner: the clearest differences are mechanical, such as candidate use, verification and empty days, not proven trip quality.

### Paired guide-material comparison

Only trips drafted in both runs are listed: `jaipur-01`, `jaipur-02`, `jaipur-03`, `jaipur-04` and `jaipur-06`; `jaipur-05` was an infeasible budget in both runs. Checks are deterministic safeguards, not a quality score, and token figures are not reported because the saved rows came from cache.

| Trip | Checks with | Checks without | Unsupported with | Unsupported without | Unverified stops with | Unverified stops without |
|---|---|---:|---:|---:|---:|---:|
| jaipur-01 | 6/6 | 6/6 | 0.0% | 0.0%* | 0 | 0* |
| jaipur-02 | 6/6 | 6/6 | 0.0% | 100% | 0 | 15 |
| jaipur-03 | 6/6 | 6/6 | 0.0% | 0.0%* | 0 | 0* |
| jaipur-04 | 6/6 | 6/6 | 0.0% | 100% | 0 | 18 |
| jaipur-06 | 6/6 | 6/6 | 0.0% | 0.0%* | 0 | 0* |

*For `jaipur-01`, `jaipur-03` and `jaipur-06`, the no-retrieval draft had empty days, so 0% unsupported/unverified means there were no stops to check, not that the stops were supported.

## Guide question answering

`scripts/eval_ask.py` measures the Ask-the-guide answer modes without calling a model. It reads `backend/tests/ask_cases.json` (24 made-up questions with fixture passages) and can also run the same questions against the real index when `index/` is present. Precision is the share of all cases whose answered/closest text contained an expected keyword; wrong-answer is an answered/closest result with no expected keyword; not-covered is the share of cases that returned `not_covered`.

| Corpus | Lexicon | Precision | Wrong-answer | Not-covered | Answerable hit |
|---|---|---:|---:|---:|---:|
| Fixture passages | on | 66.7% | 0.0% | 33.3% | 100% (16/16) |
| Fixture passages | off | 58.3% | 0.0% | 41.7% | 87.5% (14/16) |
| Real index | on | 25.0% | 16.7% | 58.3% | 37.5% (6/16) |
| Real index | off | 25.0% | 16.7% | 58.3% | 37.5% (6/16) |

The lexicon was kept because it improved fixture answerable hits from 14/16 to 16/16 without increasing the wrong-answer rate; the real-index wrong-answer rate was unchanged. The limits are large: the cases are written against made-up fixture passages, so the real-index column mostly shows that those fixture questions are not real guide questions; keyword containment is a crude proxy for correctness; closest answers count as answered for precision even though they may not fully answer; and no model-generated answers were measured.

## Team review versus the standard pipeline

Team review is evaluated with the same whole-trip script in live mode only:

```powershell
.\.venv\Scripts\python.exe -m scripts.eval_trips --planner multi_agent --live
```

It writes `eval/results_multi_agent.json` (not committed). Each row records the agents that ran or were skipped, proposals per agent, editor applied/skipped decisions, detected conflicts, whether the plan changed, checks/estimate/travel before and after, tokens and calls per agent, seconds and whether the run fell back to the standard draft. When workflow results exist for the same trips, the report prints a "Single pipeline vs team review" table over only the trips drafted by both, marks a winner only where the difference is clear, and reports fallback rate and cost per plan.

The saved stress-trip run used `eval/trips_stress.json` and produced `eval/results_llm_trips_stress.json` for the standard workflow and `eval/results_multi_agent_trips_stress.json` for team review. Only 4 trips drafted under both planners, below the 12-shared-trip threshold, so the table reports "not enough trips" instead of naming a winner.

| Trip | Workflow checks at end | Workflow first draft | Workflow estimate/budget | Workflow tokens | Workflow seconds | Team checks at end | Team first draft | Team estimate/budget | Team tokens | Team seconds | Team proposals made/applied/skipped |
|---|---|---:|---:|---:|---:|---|---:|---:|---:|---:|---:|
| stress-budget-chennai | fail (6/7) | no | 1.18 | 12,090 | 62.2 | fail (6/7) | no | 1.17 | 45,272 | 331.3 | 0 / 0 / 0 |
| stress-budget-goa | pass (7/7) | no | 0.99 | 8,520 | 32.0 | pass (7/7) | no | 0.97 | 27,742 | 181.4 | 0 / 0 / 0 |
| stress-budget-jaipur | pass (7/7) | no | 1.00 | 9,098 | 61.8 | pass (7/7) | no | 1.00 | 24,669 | 241.1 | 0 / 0 / 0 |
| stress-outdoor-jaipur | pass (7/7) | yes | 0.18 | 2,115 | 2.9 | pass (7/7) | no | 0.18 | 0 | 120.9 | 0 / 0 / 0 |

Aggregate over those 4 shared trips: both planners passed every check at the end on 3/4 trips; the workflow passed first-draft checks on 1/4 and team review on 0/4. Mean estimate/budget was 0.84 for the workflow and 0.83 for team review; mean tokens per drafted trip were 7,956 versus 24,421; mean seconds per trip were 39.7 versus 218.6. The budget and logistics reviewers proposed nothing on the trips that finished, so there were no proposals to apply or skip.

Two limits matter for reading this table. In the saved stress runs, stop costs were still flat per kind, so cheaper same-kind alternatives rarely existed for the budget reviewer to propose. The stops also lacked coordinates, so travel legs could not be measured and logistics travel checks reported "travel times not checked" rather than finding route problems. Team review is three model-driven agents with separate tools, a deterministic router, budgets and a fallback; it is not autonomous.

## Planner metrics

- **Checks passed:** Count and share of deterministic checks that passed, including budget, logistics, sources, avoid, grounding and candidate selection. These safeguards cannot judge whether a trip feels enjoyable.
- **Unsupported stops:** Count and share of stops the support check could not tie to retrieved text. A passage ID alone is not evidence; word matching can still miss valid paraphrases or accept weak matches.
- **Duplicates:** Repeated normalized stop names within one itinerary. Different places with similar names may be grouped together.
- **Stops without kind:** Stops missing the sight, activity or food label. This checks output completeness, not whether the label is culturally correct.
- **Interest coverage:** Share of requested interest categories for which at least one stop's name, kind or excerpt matches `INTEREST_LEXICON`. It is a word match and does not understand synonyms or measure traveler satisfaction.
- **Real-area coverage:** Share of stops whose area is a real place label, not blank and not just the destination city name. It is reported before any area comparison because a planner that labels most stops with the city name would otherwise look artificially varied or compressed.
- **Distinct real areas per day:** Number of different real area labels for each day. Fewer can mean less backtracking, but labels may be broad and the count does not measure road distance or conditions. The planner comparison does not mark an area winner unless both planners have at least 80% real-area coverage.
- **Estimate against budget:** Estimated trip cost divided by requested budget, shown with the budget check. Stop costs now use price tiers (free/low/mid/high) from the city cost table when a guide amount or place-name keyword does not apply; they are still estimates, not live prices. A ratio under one does not guarantee actual spending, and the recorded live evaluation numbers above were measured before tiered stop costs.
- **Seconds and real calls:** Elapsed planning time and counted provider calls. Local hardware and file access affect time; rules mode should make zero model calls.

The comparison table reports aggregate values for the trips drafted by both planners and prints that shared count. “Clearly better” is only marked when the difference exceeds its threshold. Real-area coverage is printed first, and no area winner is marked when either planner has fewer than 80% of stops with a real area. Interest coverage uses the same word list the rules planner ranks with, so that metric is biased toward rules. The comparison does not choose a winner by estimate/budget ratio because a smaller estimate does not necessarily mean a better trip. The two planners are not traveler-rated; use the blind review sheet scripts for a separate preference check.

## Running other modes

Use `--no-retrieval` to remove all guide material: no retrieved passages and no baseline or other index-derived candidates, so stops are free text and unverified without sources. It writes `results_<planner>_no_retrieval.json`. Use `--no-query-ranking` for the weaker ablation that skips query-based retrieval but keeps baseline guide candidates; it writes `results_<planner>_no_query_ranking.json`. LLM evaluation uses the configured model provider and global daily call cap:

```powershell
.\.venv\Scripts\python.exe -m scripts.eval_trips --planner llm --live
```

Each row records `planned`, `checks_failed`, `infeasible_budget`, or `no_draft`; a `no_draft` row includes the provider failure cause. Pass rates use only trips that received a draft, and the summary begins with the number of trips without one. If more than half the LLM trips have no draft, the report says `Evaluation not meaningful: the model was unavailable` and writes only `eval/results_llm_partial.json`; `eval/results_llm.json` is written when every selected trip reaches a terminal state, including `infeasible_budget` rows. Partial results are resumable: trips with drafts are skipped, while trips without drafts are retried.

Live evaluation will not start another trip when fewer than `CALLS_PER_TRIP_ESTIMATE` (3 by default) calls remain under the global daily cap. If the cap is hit during a trip, completed rows remain in the partial file for the next run. Live mode can spend model quota; the recorded live runs above are complete for their selected trips, but many answers came from cache so provider token and call figures are partial.

## Comparing critic settings

`--critic off|rules|llm` (default `off`) selects the optional critic round that runs after a draft passes the hard checks. `off` leaves the draft unchanged. `rules` is deterministic and makes no model call: it looks for requested interests no stop covers and the lowest-ranked stop of the most crowded area, then proposes swaps using the best uncovered candidates. `llm` asks the model for a small, strict-JSON verdict and swap list, under the same provider order, time budget, cooldown and daily quota as the rest of the plan. The editor then applies at most `MAX_CRITIC_SWAPS` swaps and keeps the edited plan only when every previously-passing check still passes and no stop or excerpt is duplicated; otherwise it keeps the original draft and records why. There is at most one critic round per plan.

`scripts/run_trip.py` takes the same `--critic` flag. `scripts/eval_trips.py` writes one file per setting: the default writes `eval/results_<planner>.json`, and each other setting writes `eval/results_<planner>_critic_<setting>.json`, so settings are compared without overwriting one another. When results for two or more settings exist, the command prints a "Critic comparison" table over only the trips drafted under every setting, and marks a winner for a metric only when the best setting beats the runner-up by a clarity threshold (0.05 for shares, 0.5 for areas per day, 0.1 for duplicates, 0.25 for calls, 100 for tokens). `scripts/make_review_sheet.py` can add a critic variant to the blind sheet with `--variant LABEL=PATH`, and `scripts/score_review.py` scores the extra labels.

Each row records these critic metrics:

- **Interest coverage:** the share used elsewhere in this report; see the bias note below.
- **Stops with a real area and distinct real areas per day:** area labels as defined above.
- **Duplicate stops per plan:** repeated normalized stop names within one itinerary.
- **Stop kind variety:** the share of distinct stop kinds (sight, activity, food) among a trip's stops. A higher share means less repetition, not necessarily a better mix.
- **Swaps applied and rejected:** how many critic swaps the editor accepted or turned down. These are printed but not scored, because more swaps is not better or worse on its own.
- **Real calls and tokens:** counted model calls and provider-reported tokens per drafted trip.

Interest coverage is biased toward the `rules` setting because it reads the same word list the rules critic uses. The sample is small, and cached answers hide timing and token use.

### Recorded offline comparison

Both settings were run offline on the 18-trip dataset; 16 trips drafted under both, and the numbers cover those shared trips. This is a plumbing and repeatability check, not a measure of real model quality; the `llm` critic was not run live for this record.

| Metric | off | rules | Clearly better |
|---|---:|---:|---|
| Interest coverage | 87.5% | 93.8% | rules |
| Stops with a real area | 8.2% | 8.2% | unclear |
| Distinct real areas per day | 0.20 | 0.20 | unclear |
| Duplicate stops per plan | 0.00 | 0.00 | unclear |
| Stop kind variety | 38.3% | 40.2% | unclear |
| Real calls per trip | 0.00 | 0.00 | unclear |
| Tokens per drafted trip | 0 | 0 | unclear |
| Swaps applied per plan | 0.00 | 0.13 | not scored |
| Swaps rejected per plan | 0.00 | 0.00 | not scored |

The rules critic applied 2 swaps across the 16 plans and rejected none; every edited plan kept all checks passing. It clearly raised interest coverage over `off`, while the other metrics did not separate clearly at this sample size.

## Blind review

`scripts/make_review_sheet.py` builds a blind sheet and `scripts/score_review.py` scores the filled choices without printing the key. The saved sheet covered 10 trips with one reviewer; the scorer reported Rules preferred 1, LLM preferred 4, Tie 5 and Unscored trips 0.

Limits: the sample is small, ties are common, there was only one reviewer, the sheet came from earlier runs rather than the latest code, and the result cannot show whether the two planners could be told apart reliably.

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
