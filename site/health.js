'use strict';
const SLOTS=['00:05','07:15','09:00','10:30','12:30','14:00','15:30','17:00','18:30'];
const WORKFLOWS={
 'update-dashboard.yml':'Prediction + publish',
 'cbb-evening-settlement.yml':'Evening settlement',
 'cbb-research-settlement.yml':'Private research settlement',
 'cbb-totals-v4-shadow.yml':'Totals v4 shadow'
};
const REPO='https://github.com/bmk3434/cbb-tier-a-dashboard';
const ACTIONS='https://api.github.com/repos/bmk3434/cbb-tier-a-dashboard/actions/runs?branch=main&per_page=100';
function ptParts(value){
 const d=new Date(value);
 if(!Number.isFinite(d.getTime()))return null;
 const parts=new Intl.DateTimeFormat('en-CA',{timeZone:'America/Los_Angeles',year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',second:'2-digit',hourCycle:'h23'}).formatToParts(d);
 const p=Object.fromEntries(parts.map(x=>[x.type,x.value]));
 return {day:p.year+'-'+p.month+'-'+p.day,time:p.hour+':'+p.minute,minute:Number(p.hour)*60+Number(p.minute),second:Number(p.second)};
}
function pt(value){
 if(!value)return '—';
 const p=ptParts(value);return p?p.day+' '+p.time+' PT':'—';
}
function minutes(s){const [h,m]=s.split(':').map(Number);return h*60+m;}
function scheduleRows(runs,now,slots=SLOTS){
 const current=ptParts(now);
 if(!current)throw new Error('Invalid current time');
 const observed=(runs||[]).map(r=>({r,p:r.timestamp_pt?ptParts(r.timestamp_pt):null})).filter(x=>x.p&&x.p.day===current.day&&Date.parse(x.r.timestamp_pt)<=Number(new Date(now))).sort((a,b)=>Date.parse(a.r.timestamp_pt)-Date.parse(b.r.timestamp_pt));
 return slots.map((slot,i)=>{
  const start=minutes(slot),end=i+1<slots.length?minutes(slots[i+1]):1440;
  const hit=observed.find(x=>x.p.minute>=start&&x.p.minute<end);
  if(hit){const delay=hit.p.minute-start;return {slot,stamp:hit.r.timestamp_pt,delay,status:delay<=20?'Observed':'Observed late',tone:delay<=20?'green':'gold'};}
  if(current.minute<start)return {slot,status:'Upcoming',tone:''};
  if(current.minute<Math.min(start+20,end))return {slot,status:'Grace period',tone:'gold'};
  return {slot,status:current.minute<end?'No observation yet':'Window missed',tone:'red'};
 });
}
function relevantRuns(raw){
 if(!Array.isArray(raw))throw new Error('Invalid GitHub run list');
 return raw.filter(r=>r.head_branch==='main'&&r.event!=='pull_request'&&r.event!=='pull_request_target'&&Object.hasOwn(WORKFLOWS,String(r.path||'').split('/').pop())&&/^\d+$/.test(String(r.id))).map(r=>({...r,label:WORKFLOWS[String(r.path).split('/').pop()]})).sort((a,b)=>Date.parse(b.updated_at)-Date.parse(a.updated_at));
}
function freshness(state,now){
 const stamp=state?.last_updated_pt;
 if(!stamp||!Number.isFinite(Date.parse(stamp)))return {label:'Unknown',tone:'gold',detail:'No valid committed scan timestamp'};
 const age=(Number(new Date(now))-Date.parse(stamp))/60000;
 if(age<0)return {label:'Clock mismatch',tone:'red',detail:'Scan timestamp is in the future'};
 const same=ptParts(stamp).day===ptParts(now).day;
 const detail=Math.floor(age/60)+'h '+Math.floor(age%60)+'m since committed scan';
 if(state.status!=='OK')return {label:'Review',tone:'red',detail:'Committed state is not OK · '+detail};
 if(!same||age>180)return {label:'Stale',tone:'gold',detail};
 return {label:'Fresh',tone:'green',detail};
}
function outcome(r){
 if(r.status!=='completed')return {label:r.status||'unknown',tone:'gold'};
 const label=r.conclusion||'unknown';return {label,tone:label==='success'?'green':label==='skipped'||label==='neutral'?'gold':'red'};
}
function officialEntries(state){
 return [...Object.values(state?.plays||{}).filter(p=>p.entry_line!=null&&!p.qc_excluded),...Object.values(state?.totals_plays||{}).filter(p=>p.entry_total!=null&&!p.qc_excluded)];
}
function settlement(state,now){
 const entries=officialEntries(state);
 const done=entries.filter(p=>['W','L','P'].includes(p.result));
 const pending=entries.filter(p=>!['W','L','P'].includes(p.result));
 const stale=pending.filter(p=>Number(new Date(now))-Date.parse(p.start_utc)>3*86400000).length;
 const overdue=pending.filter(p=>Number(new Date(now))-Date.parse(p.start_utc)>4*3600000).length;
 return {done:done.length,total:entries.length,pending:pending.length,stale,overdue};
}
if(typeof module!=='undefined')module.exports={ptParts,scheduleRows,relevantRuns,freshness,outcome,settlement};
if(typeof document!=='undefined'){
 const $=id=>document.getElementById(id);
 const text=(id,value,tone='')=>{const e=$(id);e.textContent=String(value??'—');if(e.classList.contains('metric')){e.classList.remove('green','red','gold');if(tone)e.classList.add(tone);}};
 const cell=(tr,value,tone='')=>{const td=document.createElement('td');td.textContent=String(value??'—');if(tone)td.className=tone;tr.append(td);return td;};
 function empty(id,msg,n){const tr=document.createElement('tr'),td=cell(tr,msg);td.colSpan=n;$(id).replaceChildren(tr);}
 function rows(id,items,build,n,msg){if(!items.length){empty(id,msg,n);return;}const frag=document.createDocumentFragment();for(const item of items){const tr=document.createElement('tr');build(tr,item);frag.append(tr);}$(id).replaceChildren(frag);}
 function renderState(s,now){
  const f=freshness(s,now);text('fresh',f.label,f.tone);text('scan-age',f.detail);text('scan-time',pt(s.last_updated_pt));
  const settled=settlement(s,now);text('settled',settled.done+'/'+settled.total,settled.overdue?'gold':'green');
  text('settled-detail',settled.pending+' pending · '+settled.overdue+' pending >4h after tip');text('settled-time',pt(s.last_settlement_pt));
  text('settlement-source',s.settlement_status?.source||'Not recorded');text('settlement-window',s.settlement_status?.window?.join(' · ')||'Not recorded');
  text('settlement-counts',s.settlement_status?.counts?Object.entries(s.settlement_status.counts).map(([k,v])=>k.replaceAll('_',' ')+': '+v).join(' · ')||'No changes':'Not recorded');text('stale-pending',settled.stale);
  rows('schedule-rows',scheduleRows(s.runs,now),(tr,x)=>{cell(tr,x.slot+' PT');cell(tr,x.stamp?pt(x.stamp):'—');cell(tr,x.status,x.tone);cell(tr,x.delay!=null?x.delay+' min':'—');},4,'No schedule data');
  rows('scan-rows',[...(s.runs||[])].reverse().slice(0,20),(tr,x)=>{cell(tr,pt(x.timestamp_pt));cell(tr,x.date);cell(tr,x.new_candidates??'—');cell(tr,x.new_totals_candidates??'—');cell(tr,(x.near_miss_ats??'—')+' / '+(x.near_miss_totals??'—'));cell(tr,(x.newly_settled??0)+(x.newly_settled_totals??0));},6,'No saved scans');
 }
 function renderShadow(s){
  const a=s.last_scan||{},n=Number(a.scored_rows),e=Number(a.coverage?.eligible??0);
  const valid=Number.isFinite(n)&&n>0&&Number.isFinite(e)&&e>=0&&e<=n;
  text('coverage',valid?Math.round(100*e/n)+'%':'—',valid&&e<n?'gold':valid?'green':'');
  text('coverage-detail',valid?e+' / '+n+' eligible · '+(n-e)+' excluded · '+(a.day||'date unknown'):'No usable coverage count');
  text('scored',valid?n:'—');
 }
 function renderGithub(data){
  const list=relevantRuns(data.workflow_runs),pred=list.filter(r=>r.label==='Prediction + publish'),latest=pred[0];
  if(latest){const o=outcome(latest);text('workflow',o.label,o.tone);text('workflow-detail','Run '+latest.id+' · '+pt(latest.updated_at));text('attempt',latest.run_attempt??'—');}
  else{text('workflow','Unknown','gold');text('workflow-detail','No prediction workflow in fetched history');text('attempt','—');}
  text('reruns',pred.filter(r=>Number(r.run_attempt)>1).length+' / '+pred.length+' recent prediction run IDs');
  text('github-meta',list.length+' relevant runs in returned history');
  rows('history-rows',list.slice(0,30),(tr,r)=>{
   const td=cell(tr,''),link=document.createElement('a');link.href=REPO+'/actions/runs/'+r.id;link.target='_blank';link.rel='noopener noreferrer';link.textContent=r.label+' #'+r.id;td.append(link);
   cell(tr,r.event);cell(tr,pt(r.created_at));cell(tr,pt(r.updated_at));cell(tr,r.run_attempt??'—');const o=outcome(r);cell(tr,o.label,o.tone);
  },6,'No relevant runs returned');
 }
 async function getJSON(url){const res=await fetch(url,{cache:'no-store',signal:AbortSignal.timeout(15000)});if(!res.ok)throw new Error('HTTP '+res.status);return res.json();}
 let running=false,lastGithubRequest=0,cachedGithub=null;
 async function refresh(){
  if(running)return;running=true;$('refresh').disabled=true;
  const now=new Date();text('today',ptParts(now).day+' · Pacific time');text('feed-status','Checking health feeds…');
  const requestGithub=Date.now()-lastGithubRequest>=300000||!lastGithubRequest;
  if(requestGithub)lastGithubRequest=Date.now();
  const result=await Promise.allSettled([getJSON('data/state.json'),getJSON('data/totals-v4-shadow.json'),requestGithub?getJSON(ACTIONS):Promise.resolve(cachedGithub)]);
  const errors=[];
  try{if(result[0].status!=='fulfilled')throw result[0].reason;const s=result[0].value;if(!Array.isArray(s.runs)||!s.plays||!s.totals_plays)throw new Error('Invalid state');renderState(s,now);}catch(e){errors.push('Committed state unavailable: '+e.message);text('fresh','Unavailable','red');text('scan-age','No current verification');text('scan-time','—');text('settled','Unknown','gold');text('settled-detail','State unavailable');for(const id of ['settled-time','settlement-source','settlement-window','settlement-counts','stale-pending'])text(id,'—');empty('schedule-rows','State unavailable — cannot assess schedule',4);empty('scan-rows','State unavailable',6);}
  try{if(result[1].status!=='fulfilled')throw result[1].reason;renderShadow(result[1].value);}catch(e){errors.push('Shadow feed unavailable: '+e.message);text('coverage','Unavailable','gold');text('coverage-detail','No current coverage verification');text('scored','—');}
  try{if(result[2].status!=='fulfilled')throw result[2].reason;if(!result[2].value)throw new Error('No cached workflow metadata; next request after cooldown');renderGithub(result[2].value);cachedGithub=result[2].value;if(!requestGithub)text('github-meta','Cached GitHub metadata · checked '+pt(lastGithubRequest));}catch(e){cachedGithub=null;errors.push('GitHub workflow metadata unavailable: '+e.message);text('workflow','Unknown','gold');text('workflow-detail','GitHub metadata unavailable');text('attempt','—');text('reruns','Unknown');empty('history-rows','Metadata unavailable. Open GitHub Actions to verify.',6);text('github-meta','Metadata unavailable');}
  $('errors').replaceChildren();for(const error of errors){const div=document.createElement('div');div.className='error';div.textContent=error;$('errors').append(div);}
  text('feed-status',errors.length?'Partial health data — review notices':'Health feeds connected (not a guarantee of healthy scans)');
  text('checked','Checked '+pt(now));running=false;$('refresh').disabled=false;
 }
 $('refresh').addEventListener('click',refresh);refresh();setInterval(refresh,300000);
}
