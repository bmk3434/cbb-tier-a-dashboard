# CBB Tier A dashboard

This is a paper-tracking system for college basketball. It does not place bets. GitHub runs the jobs on a schedule, saves the paper record, and publishes the results to a website.

The frozen 2026-27 models are ATS v4 and Totals v1. Their files and thresholds should not be changed during the forward test.

## What the system does

1. Pulls that day's college basketball betting lines.
2. Pulls KenPom game locations and the previous day's KenPom ratings.
3. Scores the frozen models.
4. Records a paper play when a game passes the frozen rules.
5. Grades finished games from official final scores.
6. Publishes the dashboard.

NBA research and the darts tracker are no longer part of the live system. See the retired sections below.

## Data sources

- CollegeBasketballData: today's lines, earlier box scores, and final scores. Needs the `CBBD_API_KEY` secret.
- KenPom: FanMatch for game location, and the ratings archive from the day before the slate. Needs the `KENPOM_API_KEY` secret.
- Private repo `bmk3434/cbb-research-data`: private research snapshots. Needs the `CBB_RESEARCH_TOKEN` secret.

The scanner uses the previous day's KenPom archive on purpose, so a game is not scored with ratings that could include that same day's results.

## Scan schedule

Automatic scans run at **12:05 AM, 7:15 AM, and 12:30 PM Pacific Time**.

GitHub often starts scheduled jobs late. A separate recovery job checks about 15 minutes after each slot, and again a little later, and starts a scan if that slot was missed. Recovery stops at 3:00 PM PT. A manual scan can be started from Actions at any time.

Evening settlement grades finished games at **7:30 PM, 9:30 PM, and 11:30 PM PT** without running a new prediction scan.

There is also a planned holiday pause from December 24 through December 26 Pacific Time. Scans resume automatically on December 27.

## Frozen paper rules

ATS v4:
- The model edge must be at least 1.75 points.
- The model's side must be an underdog of +4 or more.
- Game location comes only from KenPom FanMatch.
- Neutral, semi-home, and unverified locations are held for review.

Totals v1:
- The absolute model edge must be at least 2.00 points.

The paper record uses the first qualifying line seen before tip. Dashboard profit and loss is flat 1 unit to win at an assumed -110 price. HIGH, MEDIUM, and LOW test sizes on the dashboard are all 1.00 unit to win.

Line-shopped paper plays are recorded by hand in `data/manual_plays.json`. Scans and settlement do not rewrite that file. Each entry must be saved before tip, with the scanner line and edge, the shopped line, book, price, and the shopped edge. The shopped edge is the scanner edge moved one-for-one with the line, and it still has to clear the frozen threshold. Settlement grades these plays at the shopped line, using the same final scores and overtime handling as official totals. They count in the Totals v1 and combined season records and are labeled line-shopped on the dashboard. The scanner-line record stays visible on its own.

Totals v2 and Totals v3 are shadow records only. They do not count in the official combined record. Totals v4 is a separate paper shadow.

## Where results show up

The public site is the GitHub Pages dashboard:

- Plays & Records: `index.html`
- Research Lab: `research.html`
- Health Monitor: `health.html`
- Totals v4 shadow: `totals-v4-shadow.html`

The site reads the published copies of the ledger files. The saved ledger itself lives in `data/`.

Scan-completion notices are posted to draft pull request #4. Leave that pull request open. It is a message feed, not a code change.

## GitHub secrets still needed

- `CBBD_API_KEY`
- `KENPOM_API_KEY`
- `CBB_RESEARCH_TOKEN`

These secrets are no longer used by the live system and can be deleted after the NBA and darts retirement is merged:

- `NBA_ODDS_API_KEY`
- `DARTS_ODDSPAPI_API_KEY`

Never put a secret value in a repository file.

## Remaining workflows

| Workflow | What it does | When it runs | What it writes |
|---|---|---|---|
| Update CBB Tier A dashboard | Main scan, ledger update, publish, PR #4 notice | 12:05 AM, 7:15 AM, 12:30 PM PT; manual; recovery; some code pushes | `data/state.json`, scan history, scan status, optional-step report; publishes the site |
| CBB scan slot recovery | Starts a scan if a slot was missed | About 15 minutes after each slot, plus later checks; owner recovery comments on PR #4 | Nothing directly; it starts the main scan |
| CBB evening final-score settlement | Grades finished games | 7:30, 9:30, 11:30 PM PT | Ledger files and Totals v4 shadow summary; publishes if something changed |
| CBB private research settlement | Grades captured games in the private research store | 5:45 AM PT | Private repo only |
| CBB Totals v4 paper shadow | Records situational Totals v4 paper entries | After each successful main scan | `site/data/totals-v4-shadow.json` |
| Check basketball dashboard pages | Checks the pages and republishes after page edits | Page or guard changes | Publishes the site |
| CBB Health Monitor checks | Tests the Health page script | Pull requests that touch those pages | Nothing |
| CBB Venue QC regression | Venue-check tests | Pull requests; optional manual live KenPom check | Nothing |
| CBB research offline checks | Research module tests | Pull requests | Nothing |
| CBB frozen model dependency parity | Checks that pinned library versions give the same predictions | Pull requests; manual | Nothing |

The seven late-November research workflows are archived in `archive/research/` and are no longer active.

## Key scripts and files

- `cbb_tierA_scanner.py`: pulls data, scores the frozen models, applies the rules.
- `dashboard_sync.py`: updates the paper ledger, stores line snapshots, and settles finished games during a scan.
- `cbb_evening_settlement.py`: evening grading without a new scan.
- `cbb_ledger_integrity.py`: checks the ledger and refuses to drop or rewrite a frozen entry.
- `data/state.json`: the official paper ledger.
- `data/manual_plays.json`: hand-maintained line-shopped paper plays.
- `data/scan-runs.json`: the saved scan history.
- `data/scan-status.json`: the small file used by the PR #4 freshness check.
- `data/optional-steps.json`: whether optional side steps failed.
- `cbb_spread_model_v4.joblib` and `cbb_totals_model_v1.b64`: the frozen models.
- `neutral_overrides.csv`: verified spread orientation for neutral-site games held for review.

Do not edit the frozen model files or the ATS / Totals v1 thresholds during the 2026-27 test.

## Game location

KenPom FanMatch is the only source used for game location:

- `Home`: ordinary home venue. If the home/away orientation conflicts, the game is held for review.
- `Neutral`: held for review until the team-specific spread is verified.
- `Semi-Home`: held for review.
- Missing or unknown location: no actionable wager.

To approve a neutral-site candidate:

1. Open `neutral_overrides.csv`.
2. Add the verified home-team spread and source URL.
3. Commit the change.
4. Run the dashboard workflow, or wait for the next scan.

## One-time setup, if this repo is being rebuilt

1. Add `CBBD_API_KEY`, `KENPOM_API_KEY`, and `CBB_RESEARCH_TOKEN` as Actions secrets.
2. Set GitHub Pages to deploy from GitHub Actions.
3. Run **Actions -> Update CBB Tier A dashboard -> Run workflow**.
4. Open the Pages URL GitHub shows after deployment.

## Retired NBA research

The NBA paper-tracking system is no longer live. Its code, frozen models, tests, and final data snapshot are in `archive/nba/`. Nothing in the scheduled pipeline runs those files or writes to them.

## Retired darts tracker

The darts paper tracker was removed after it captured none of its fixtures.

## Ledger storage

The ledger is stored once, in `data/`. When the website is published, those files are copied into `site/data/` so the dashboard can read them. Plays, results, and profit/loss stay in `data/state.json`.
