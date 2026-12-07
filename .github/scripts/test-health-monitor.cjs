const test=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs');
const {ptParts,scheduleRows,relevantRuns,freshness,outcome,settlement,diagnostics,aggregateUsage}=require('../../site/health.js');
test('Pacific time handles PST and PDT',()=>{
 assert.equal(ptParts('2026-12-03T08:05:00Z').time,'00:05');
 assert.equal(ptParts('2027-03-15T07:05:00Z').time,'00:05');
});
test('schedule uses separate windows, not trigger attribution',()=>{
 const runs=[{timestamp_pt:'2026-12-03T00:19:05-08:00'},{timestamp_pt:'2026-12-03T02:08:18-08:00'},{timestamp_pt:'2026-12-03T09:18:57-08:00'},{timestamp_pt:'2026-12-03T11:49:31-08:00'},{timestamp_pt:'2026-12-02T07:15:10-08:00'}];
 const x=scheduleRows(runs,'2026-12-03T12:12:00-08:00');
 assert.equal(x[0].delay,14);assert.equal(x[1].status,'Window missed');assert.equal(x[2].delay,18);assert.equal(x[3].delay,79);assert.equal(x[4].status,'Upcoming');
 assert.equal(scheduleRows([],'2026-12-03T00:15:00-08:00')[0].status,'Grace period');
});
test('settlement cannot make stale scan fresh',()=>{
 const s={last_updated_pt:'2026-12-02T21:00:00-08:00',last_settlement_pt:'2026-12-03T00:15:00-08:00',status:'OK'};
 assert.equal(freshness(s,'2026-12-03T00:16:00-08:00').label,'Stale');
 assert.equal(freshness({...s,last_updated_pt:'2026-12-03T00:05:00-08:00'},'2026-12-03T00:16:00-08:00').label,'Fresh');
 assert.equal(freshness({status:'OK'},'2026-12-03T00:16:00-08:00').label,'Unknown');
});
test('workflow filtering keeps exact CBB types and excludes PR/NBA',()=>{
 const run={id:1,head_branch:'main',event:'schedule',path:'.github/workflows/update-dashboard.yml',updated_at:'2026-12-03T08:05:00Z',status:'completed',conclusion:'success'};
 const result=relevantRuns([run,{...run,id:2,event:'pull_request'},{...run,id:3,path:'.github/workflows/nba.yml'},{...run,id:4,path:'.github/workflows/cbb-evening-settlement.yml'}]);
 assert.equal(result.length,2);assert.equal(result[0].label,'Prediction + publish');assert.equal(outcome({...run,status:'queued'}).label,'queued');assert.equal(outcome({...run,conclusion:'failure'}).tone,'red');
});
test('official settlement excludes shadow and QC exceptions',()=>{
 const p={entry_line:4,start_utc:'2026-11-28T01:00:00Z'};
 const s={plays:{a:{...p,result:'W'},b:{...p,qc_excluded:true},c:p},totals_plays:{d:{entry_total:150,result:'P'}},totals_v3_plays:{e:{entry_total:150}}};
 assert.deepEqual(settlement(s,'2026-12-03T12:00:00Z'),{done:2,total:3,pending:1,stale:1,overdue:1});
});
test('all pages link to health and all script IDs exist',()=>{
 const html=fs.readFileSync('site/health.html','utf8'),script=fs.readFileSync('site/health.js','utf8');
 for(const path of ['site/index.html','site/research.html'])assert.match(fs.readFileSync(path,'utf8'),/href="health\.html"/);
 assert.match(html,/href="index\.html"/);assert.match(html,/href="research\.html"/);
 for(const m of script.matchAll(/(?:text|empty|rows|\$)\('([^']+)'/g))assert.ok(html.includes('id="'+m[1]+'"'),m[1]);
});

test('healthy zero qualified is not a failure, stale provenance is not green',()=>{
 const now='2026-12-06T15:55:00-08:00',id={workflow_run_id:'12',workflow_run_attempt:'1'};
 const s={runs:[{...id,date:'2026-12-06'}],plays:{},totals_plays:{},
  model_integrity:{...id,status:'PASS'},qualification_funnel:{...id,status:'OK',line_games:3,scored:3,unaccounted_rows:0,models:{ats_v4:{flag_disagreements:0,actionable_or_trackable:0},totals_v1:{flag_disagreements:0,actionable_or_trackable:0}}},
  prediction_api_usage:{...id,status:'OK',providers:{CBBD:{attempts:2,responses:2,rate_limits:0,budget_blocks:0,cache_hits:1,cache_misses:0}},caps_configured:{}}};
 assert.equal(diagnostics(s,now).funnel.tone,'green');
 assert.equal(diagnostics(s,now).api.label,'Caps pending');
 assert.equal(diagnostics(s,now).integrity.label,'Passed');
 s.qualification_funnel.unaccounted_rows=1;assert.equal(diagnostics(s,now).funnel.tone,'red');
 s.qualification_funnel.workflow_run_attempt='2';assert.equal(diagnostics(s,now).funnel.tone,'gold');
});
test('committed usage deduplicates attempts and excludes other days',()=>{
 const a={status:'OK',workflow_run_id:'1',workflow_run_attempt:'1',providers:{CBBD:{attempts:3,cache_hits:1}}};
 const r={date:'2026-12-06',api_usage:a};
 assert.equal(aggregateUsage([r,r,{...r,date:'2026-12-05'}],'2026-12-06').providers.CBBD.attempts,3);
});
test('recovery provenance requires matching run ID, fifteen minute grace',()=>{
 const runs=[{timestamp_pt:'2026-12-06T09:42:00-08:00',workflow_run_id:'55',workflow_trigger:'workflow_dispatch'}];
 const rows=scheduleRows(runs,'2026-12-06T09:50:00-08:00',undefined,[{id:55,display_title:'CBB recovery 2026-12-06T09:00'}]);
 assert.equal(rows[2].provenance,'Automatic recovery');assert.equal(rows[2].status,'Observed late');
 assert.equal(scheduleRows([],'2026-12-06T09:14:00-08:00')[2].status,'Grace period');
 assert.equal(scheduleRows([],'2026-12-06T09:15:00-08:00')[2].status,'No observation yet');
});
