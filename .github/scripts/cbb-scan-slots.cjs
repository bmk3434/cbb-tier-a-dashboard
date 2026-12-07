// One daily Pacific-time slot policy, shared by the scanner and recovery workflow.
const fs = require('node:fs');
const SLOTS = ['00:05','07:15','09:00','10:30','12:30','14:00','15:30','17:00','18:30'];
const GRACE_MINUTES = 15;
const LAST_RECOVERY_CLOCK = '20:00';
const formatter = new Intl.DateTimeFormat('en-CA', {
  timeZone: 'America/Los_Angeles', year:'numeric', month:'2-digit', day:'2-digit',
  hour:'2-digit', minute:'2-digit', hourCycle:'h23'
});
function local(date) {
  if (!Number.isFinite(date.getTime())) throw new Error('Invalid scan timestamp');
  const p = Object.fromEntries(formatter.formatToParts(date).map(x=>[x.type,x.value]));
  return {day:`${p.year}-${p.month}-${p.day}`, clock:`${p.hour}:${p.minute}`};
}
function minutes(clock) { const [h,m]=clock.split(':').map(Number); return h*60+m; }
function due(now) {
  const {day,clock}=local(now);
  const time=SLOTS.filter(s=>s<=clock).at(-1);
  return time ? {id:day+'T'+time,day,time,age:minutes(clock)-minutes(time)} : null;
}
function covered(state, slot, now) {
  if (!state || state.status!=='OK' || !Array.isArray(state.runs) || !state.runs.length) return false;
  const last=state.runs.at(-1);
  if (last.date!==slot.day || last.timestamp_pt!==state.last_updated_pt) return false;
  const stamp=new Date(last.timestamp_pt);
  if (!Number.isFinite(stamp.getTime()) || stamp>now) return false;
  const actual=local(stamp);
  return actual.day===slot.day && actual.clock>=slot.time;
}
function decision({state,now=new Date(),event,recoverySlot=''}) {
  // Manual runs and code-change validation are intentional, not recovery.
  if(event!=='schedule' && !recoverySlot) return {skip:false,slot:'',reason:'intentional run'};
  const slot=due(now);
  if(!slot) return {skip:true,slot:'',reason:'no current-day scan slot'};
  if(recoverySlot && recoverySlot!==slot.id)
    return {skip:true,slot:slot.id,reason:'recovery request no longer matches current slot'};
  if(covered(state,slot,now)) return {skip:true,slot:slot.id,reason:'slot already covered by committed scan'};
  return {skip:false,slot:slot.id,reason:'current slot requires scan'};
}
function recoveryDecision({state,runs,now=new Date()}) {
  const slot=due(now);
  if(!slot || slot.age<GRACE_MINUTES || local(now).clock>=LAST_RECOVERY_CLOCK)
    return {dispatch:false,reason:'outside recovery window'};
  if(covered(state,slot,now)) return {dispatch:false,slot:slot.id,reason:'fresh committed scan'};
  if(!Array.isArray(runs)) throw new Error('Invalid workflow-run listing');
  if(runs.some(r=>['queued','in_progress','waiting','pending','requested'].includes(r.status)))
    return {dispatch:false,slot:slot.id,reason:'scanner already active'};
  if(runs.some(r=>r.display_title==='CBB recovery '+slot.id))
    return {dispatch:false,slot:slot.id,reason:'recovery already requested for slot'};
  return {dispatch:true,slot:slot.id,reason:'missing committed scan after grace period'};
}
function stateFromDisk() {
  const a=JSON.parse(fs.readFileSync('data/state.json','utf8'));
  const b=JSON.parse(fs.readFileSync('site/data/state.json','utf8'));
  // Compare serialized parsed state: divergent copies must not justify a skip.
  if(JSON.stringify(a)!==JSON.stringify(b)) throw new Error('Committed state copies disagree');
  return a;
}
if(require.main===module) {
  const result=decision({state:stateFromDisk(),event:process.env.GITHUB_EVENT_NAME,
                         recoverySlot:process.env.CBB_RECOVERY_SLOT||''});
  console.log('CBB_SLOT '+JSON.stringify(result));
  fs.appendFileSync(process.env.GITHUB_OUTPUT,`skip=${result.skip}\nslot=${result.slot}\n`);
  fs.appendFileSync(process.env.GITHUB_ENV,`CBB_SCAN_SLOT=${result.slot}\n`);
}
module.exports={SLOTS,local,due,covered,decision,recoveryDecision,stateFromDisk};
