const assert=require('node:assert/strict');
const {test}=require('node:test');
const {SLOTS,due,decision,recoveryDecision}=require('./cbb-scan-slots.cjs');
const now=new Date('2026-12-06T19:10:00Z'); // 11:10 Pacific
const state=stamp=>({status:'OK',last_updated_pt:stamp,runs:[{date:stamp.slice(0,10),timestamp_pt:stamp}]});
const fresh=state('2026-12-06T10:45:00-08:00');
const stale=state('2026-12-06T09:58:00-08:00');
test('nine approved Pacific slots and DST-safe clock',()=>{
  assert.equal(SLOTS.length,9);
  assert.equal(due(now).id,'2026-12-06T10:30');
  assert.equal(due(new Date('2026-07-06T14:15:00Z')).id,'2026-07-06T07:15');
  assert.equal(due(new Date('2026-12-06T08:04:00Z')),null);
});
test('scheduled duplicate is skipped but next slot runs',()=>{
  assert.equal(decision({state:fresh,now,event:'schedule'}).skip,true);
  assert.equal(decision({state:stale,now,event:'schedule'}).skip,false);
  assert.equal(decision({state:fresh,now:new Date('2026-12-06T20:30:00Z'),event:'schedule'}).skip,false);
});
test('manual scan and push are allowed; expired recovery cannot scan',()=>{
  for(const event of ['workflow_dispatch','push']) assert.equal(decision({state:fresh,now,event}).skip,false);
  assert.equal(decision({state:stale,now,event:'workflow_dispatch',recoverySlot:'2026-12-06T09:00'}).skip,true);
  assert.equal(decision({state:stale,now,event:'workflow_dispatch',recoverySlot:'2026-12-06T10:30'}).skip,false);
});
test('recovery starts after fifteen minutes and lasts until the next slot',()=>{
  assert.equal(recoveryDecision({state:stale,runs:[],now:new Date('2026-12-06T18:44:00Z')}).dispatch,false);
  assert.equal(recoveryDecision({state:stale,runs:[],now:new Date('2026-12-06T18:45:00Z')}).dispatch,true);
  assert.equal(recoveryDecision({state:stale,runs:[],now:new Date('2026-12-06T20:01:00Z')}).dispatch,true);
  assert.equal(recoveryDecision({state:stale,runs:[],now:new Date('2026-12-06T20:30:00Z')}).dispatch,false);
  const midnight=new Date('2026-12-07T10:30:00Z');
  assert.equal(recoveryDecision({state:stale,runs:[],now:midnight}).slot,'2026-12-07T00:05');
  assert.equal(recoveryDecision({state:stale,runs:[],now:midnight}).dispatch,true);
  assert.equal(recoveryDecision({state:stale,runs:[],now:new Date('2026-12-07T04:00:00Z')}).dispatch,false);
});
test('recovery never duplicates active, fresh or previously requested scan',()=>{
  assert.equal(recoveryDecision({state:fresh,runs:[],now}).dispatch,false);
  for(const status of ['queued','in_progress','waiting','pending','requested'])
    assert.equal(recoveryDecision({state:stale,runs:[{status}],now}).dispatch,false);
  assert.equal(recoveryDecision({state:stale,runs:[{status:'completed',display_title:'CBB recovery 2026-12-06T10:30'}],now}).dispatch,false);
});
test('future timestamp and inconsistent ledger cannot count as coverage',()=>{
  const future=state('2026-12-06T11:11:00-08:00');
  assert.equal(decision({state:future,now,event:'schedule'}).skip,false);
  const bad={...fresh,runs:[{date:'2026-12-06',timestamp_pt:'2026-12-06T10:40:00-08:00'}]};
  assert.equal(decision({state:bad,now,event:'schedule'}).skip,false);
});
