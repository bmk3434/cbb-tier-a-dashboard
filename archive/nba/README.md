# Retired NBA research archive

This folder holds the NBA research system after it was retired from the live dashboard.

The files here are frozen. Nothing in the live GitHub Actions pipeline runs them, publishes them, or writes to them. The frozen v2 challenger model in `nba_model_v2_challenger.json` must not be overwritten.

## What is stored here

- NBA scanner and model code (`nba_*.py`)
- Frozen model files (`nba_model_v1.json`, `nba_model_v2_challenger.json`)
- The NBA unit tests that belonged to that code
- A final snapshot of the published NBA data files

## What this is not

These files are a historical record only. They are not part of the college basketball paper-tracking system, and they are not shown on the public dashboard.

Do not add a workflow that writes into this folder.
