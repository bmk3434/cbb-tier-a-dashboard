# Private research final-score settlement

This workflow is independent of the frozen ATS v4 / Totals v1 paper ledger and does not rerun the betting scanner. Runs at 5:45 AM Pacific daily, with a manual prior-date backfill option. Only main schedule/dispatch runs receive credentials. PR runs are offline tests.

The settlement reads existing private `snapshots/YYYY-MM-DD/*.csv` files, deduplicates game IDs per slate, and fetches CBBD `/games` once for the previous three Pacific dates that contain snapshots. It requires an explicit final status, valid unequal integer scores, matching game ID and matching home/away names. Nonfinal, postponed, cancelled, missing and orientation-review rows are recorded without scores. Regulation scores are derived from the first two periods only when the period totals reconcile exactly to final scores and overtime is internally consistent. Missing or inconsistent periods remain unavailable, not guessed. Existing verified finals are preserved if a later response is missing or nonfinal. Valid final-score corrections update the row, with Git history preserving prior versions.

Private output: `results/YYYY-MM-DD.csv`, one row per captured game, including passes. The columns match the local SQLite `cbb_research.py results` import requirements. No raw KenPom data or credentials are stored. Public workflow logs report only aggregate coverage counts. The normal run uses at most one additional sports-data API request, no KenPom calls, and no provider calls if no snapshots exist. No per-game play-by-play calls. The previous three dates are rechecked for late results/corrections; older pending games or postponed games moved beyond the query range require a manual backfill and possibly further identity verification. No production model, dashboard record or wager decision is modified.

First deployment gate: confirm offline tests, then verify actual private result file, coverage, explicit final statuses, and period reconciliation. Do not interpret missing results as losses or assume a complete slate until coverage is checked.

Provider schema: https://api.collegebasketballdata.com/api/games
