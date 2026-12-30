# Archived one-off research workflows

These seven GitHub Actions workflows each ran once in late November 2026. They were finished experiments, not part of the daily college basketball pipeline.

They were moved here so GitHub no longer treats them as active workflows. GitHub only runs workflow files that stay in `.github/workflows/`.

## What was archived

- Historical schedule pilot
- Bulk historical schedules
- Fatigue market alignment
- Travel proxy audit
- Elevation proxy audit
- Situational challenger backtest
- Totals v4 robustness audit

## What stayed in the live repo

The Totals v4 shadow tracker still imports several of the research scripts, including schedule, travel, fatigue, elevation, situational features, and the situational challenger backtest helpers. Those scripts and their tests remain in the repository root so the live shadow job keeps working.

The archived workflow files are a historical record only. Do not move them back into `.github/workflows/` unless you intend to run those one-off jobs again.
