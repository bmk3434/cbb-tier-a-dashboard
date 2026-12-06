# Player availability shadow research v1

Status: prospective hypothesis, not a fitted injury model. No automatic source or paid data subscription is configured. The daily scanner reads an optional **private** game-date input file at `availability_inputs/YYYY-MM-DD.json` in the existing cbb-research-data repository. A qualified human/data ingestion process must check the actual official source and supply the inputs before tip. The code validates provenance fields, but does not independently fetch or authenticate the source contents. Never enter guessed reports, estimated player status from box scores, or retrospective availability. No player names or detailed reports are published on the public dashboard.

Sources to investigate: official SEC (https://www.secsports.com/reports), Big 12 (https://big12sports.com/sports/2025/8/21/availability-reporting.aspx), other conference and school official reports, NCAA postseason reports. CBBD player box scores and season stats (https://api.collegebasketballdata.com/data-availability) support pregame profiles. Verify subscription and data-use rights before automated ingestion.

Input schema (synthetic illustration only; DO NOT upload these fake values as live data):

```json
{"date":"YYYY-MM-DD","games":[{"game_id":"123","tip":"YYYY-MM-DDTHH:MM:SSZ","teams":[
 {"team":"Home team","game_date":"YYYY-MM-DD","coverage":"complete","source_type":"official_team_or_conference","source_url":"https://example.com/report","observed_at":"YYYY-MM-DDTHH:MM:SSZ","baseline_rotation_reviewed":true,"changes":[{"player_id":"verified stable ID","status":"out","profile_asof":"prior-day timestamp with offset","profile_source_url":"https://example.com/stats","minutes_basis":"prior completed games and expected rotation","impact_basis":"documented pregame above-replacement estimate","baseline_minutes":30,"expected_minutes":0,"offense_points_above_replacement_per40":6,"defense_points_prevented_above_replacement_per40":3}]},
 {"team":"Away team","game_date":"YYYY-MM-DD","coverage":"complete","source_type":"official_team_or_conference","source_url":"https://example.com/report","observed_at":"YYYY-MM-DDTHH:MM:SSZ","baseline_rotation_reviewed":true,"changes":[]}
]}]}
```

Both complete reports are required. Empty changes means explicitly reviewed and no incremental change, not missing information. Questionable or uncertain changes block the game. Reports expire after six hours; baseline quotes expire after 30 minutes. Profile cutoff is before slate date. No post-tip entries. First eligible snapshot freezes paired baseline and challenger predictions, no wager recommendation. Impact terms are manual estimates, 50% shrinkage and ±3 points capped per market are hypotheses, not estimated effects. The evening settlement reuses the existing verified finals request. Evaluation is matched MAE on identical games; collect a development cohort before fitting any coefficients, then freeze and evaluate on a separate forward cohort. Do not promote without sufficient sample, stable out-of-sample improvement and independent QC. Historical availability and automated report ingestion remain outstanding.
