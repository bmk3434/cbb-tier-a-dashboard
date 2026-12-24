const assert=require('node:assert/strict');
const {test}=require('node:test');
const {SLOTS,due,decision,recoveryDecision,recoveryCommentSlot}=require('./cbb-scan-slots.cjs');
const now=new Date('2026-12-08T20:45:00Z'); // 12:45 PT
const state=stamp=>({status:'OK',last_updated_pt:stamp,runs:[{date:stamp.slice(0,10),timestamp_pt:stamp}]});
const fresh=state('2026-12-08T12:35:00-08:00'), stale=state('2026-12-08T07:20:00-08:00');
test('exact three hybrid slots and DST-safe clock',()=>{
 assert.deepEqual(SLOTS,['00:05','07:15','12:30']);
 assert.equal(due(now).id,'2026-12-08T12:30');
 assert.equal(due(new Date('2027-07-06T14:15:00Z')).id,'2027-07-06T07:15');
 assert.equal(due(new Date('2026-12-08T08:04:00Z')),null);
});
test('scheduled duplicate skipped; uncovered slot runs; after cutoff manual only',()=>{
 assert.equal(decision({state:fresh,now,event:'schedule'}).skip,true);
 assert.equal(decision({state:stale,now,event:'schedule'}).skip,false);
 const evening=new Date('2026-12-09T01:00:00Z');
 assert.equal(decision({state:stale,now:evening,event:'schedule'}).skip,true);
 assert.equal(decision({state:stale,now:evening,event:'workflow_dispatch'}).skip,false);
});
test('manual cooldown, push intent, stale recovery slot',()=>{
 assert.equal(decision({state:fresh,now,event:'workflow_dispatch'}).skip,false);
 assert.equal(decision({state:state('2026-12-08T12:43:00-08:00'),now,event:'workflow_dispatch'}).skip,true);
 assert.equal(decision({state:fresh,now,event:'push'}).skip,false);
 assert.equal(decision({state:stale,now,event:'workflow_dispatch',recoverySlot:'2026-12-08T07:15'}).skip,true);
 assert.equal(decision({state:stale,now,event:'workflow_dispatch',recoverySlot:'2026-12-08T12:30'}).skip,false);
});
test('recovery opens at 15 minutes and stops at 15:00 PT',()=>{
 assert.equal(recoveryDecision({state:stale,runs:[],now:new Date('2026-12-08T20:44:00Z')}).dispatch,false);
 assert.equal(recoveryDecision({state:stale,runs:[],now}).dispatch,true);
 assert.equal(recoveryDecision({state:stale,runs:[],now:new Date('2026-12-08T22:59:00Z')}).dispatch,true);
 assert.equal(recoveryDecision({state:stale,runs:[],now:new Date('2026-12-08T23:00:00Z')}).dispatch,false);
});
test('recovery avoids fresh, active, and already requested scans',()=>{
 assert.equal(recoveryDecision({state:fresh,runs:[],now}).dispatch,false);
 for(const status of ['queued','in_progress','waiting','pending','requested'])assert.equal(recoveryDecision({state:stale,runs:[{status}],now}).dispatch,false);
 assert.equal(recoveryDecision({state:stale,runs:[{status:'completed',display_title:'CBB recovery 2026-12-08T12:30'}],now}).dispatch,false);
 assert.equal(recoveryDecision({state:stale,runs:[],now,requestedSlot:'2026-12-08T07:15'}).dispatch,false);
});
test('only exact newly created owner recovery commands are authorized',()=>{
 const p={action:'created',issue:{number:4,pull_request:{}},comment:{user:{id:347531833,type:'User'},author_association:'OWNER',body:'CBB_RECOVERY_CHECK 2026-12-08T12:30'}};
 assert.equal(recoveryCommentSlot(p),'2026-12-08T12:30');
 for(const x of [{...p,action:'edited'},{...p,issue:{number:5,pull_request:{}}},{...p,comment:{...p.comment,user:{id:123,type:'User'}}},{...p,comment:{...p.comment,author_association:'NONE'}},{...p,comment:{...p.comment,body:p.comment.body+'\nother'}},{...p,comment:{...p.comment,body:'CBB_RECOVERY_CHECK 2026-12-08T09:00'}}])assert.equal(recoveryCommentSlot(x),'');
});
test('future and inconsistent state cannot count as coverage',()=>{
 assert.equal(decision({state:state('2026-12-08T12:46:00-08:00'),now,event:'schedule'}).skip,false);
 assert.equal(decision({state:{...fresh,runs:[{date:'2026-12-08',timestamp_pt:'2026-12-08T12:40:00-08:00'}]},now,event:'schedule'}).skip,false);
});
test('exactly one retry after completed failed recovery; unknown/success or repeated attempt blocked',()=>{
 const prior={display_title:'CBB recovery 2026-12-08T12:30',status:'completed',conclusion:'failure',run_attempt:1};
 assert.equal(recoveryDecision({state:stale,runs:[prior],now}).dispatch,true);
 for(const change of [{run_attempt:2},{run_attempt:undefined},{conclusion:'success'},{conclusion:null},{conclusion:'skipped'},{status:'in_progress'}])
   assert.equal(recoveryDecision({state:stale,runs:[{...prior,...change}],now}).dispatch,false);
 assert.equal(recoveryDecision({state:stale,runs:[prior,prior],now}).dispatch,false);
 assert.equal(recoveryDecision({state:fresh,runs:[prior],now}).dispatch,false);
 const p={action:'created',issue:{number:4,pull_request:{}},comment:{user:{id:347531833,type:'User'},author_association:'OWNER',body:'CBB_RECOVERY_CHECK 2026-12-08T12:30 RETRY'}};
 assert.equal(recoveryCommentSlot(p),'2026-12-08T12:30');
});
test('planned holiday break blocks all scanner triggers and recovery, then self-expires in Pacific time',()=>{
 for(const iso of ['2026-12-24T08:00:00Z','2026-12-25T20:45:00Z','2026-12-27T07:59:59Z']) {
  const now=new Date(iso);
  for(const event of ['schedule','workflow_dispatch','push']) assert.equal(decision({now,event}).skip,true);
  assert.equal(decision({now,event:'workflow_dispatch',recoverySlot:'2026-12-25T12:30'}).skip,true);
  assert.equal(recoveryDecision({now}).dispatch,false);
 }
 assert.equal(decision({now:new Date('2026-12-24T07:59:59Z'),event:'workflow_dispatch'}).skip,false);
 assert.equal(decision({now:new Date('2026-12-27T08:05:00Z'),event:'schedule'}).skip,false);
 assert.equal(recoveryDecision({now:new Date('2026-12-27T08:20:00Z'),runs:[]}).dispatch,true);
});
