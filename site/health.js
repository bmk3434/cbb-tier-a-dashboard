'use strict';
const SLOTS=['00:05','07:15','12:30'];
const WORKFLOWS={
 'update-dashboard.yml':'Prediction + publish',
 'cbb-scan-recovery.yml':'Scan recovery check',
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
function scheduleRows(runs,now,slots=SLOTS,github=[]){
 const current=ptParts(now);
 if(!current)throw new Error('Invalid current time');
 const observed=(runs||[]).map(r=>({r,p:r.timestamp_pt?ptParts(r.timestamp_pt):null})).filter(x=>x.p&&x.p.day===current.day&&Date.parse(x.r.timestamp_pt)<=Number(new Date(now))).sort((a,b)=>Date.parse(a.r.timestamp_pt)-Date.parse(b.r.timestamp_pt));
 return slots.map((slot,i)=>{
  const start=minutes(slot),end=i+1<slots.length?minutes(slots[i+1]):900;
  const hit=observed.find(x=>x.p.minute>=start&&x.p.minute<end);
  if(hit){const delay=hit.p.minute-start;const run=github.find(g=>String(g.id)===String(hit.r.workflow_run_id));const provenance=run?.display_title?.startsWith('CBB recovery ')?'Automatic recovery':run?.event||hit.r.workflow_trigger||'Unknown / legacy';return {slot,stamp:hit.r.timestamp_pt,delay,status:delay<=15?'Observed':'Observed late',tone:delay<=15?'green':'gold',provenance};}
  if(current.minute<start)return {slot,status:'Upcoming',tone:''};
  if(current.minute<Math.min(start+15,end))return {slot,status:'Grace period',tone:'gold'};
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
 return [...Object.values(state?.plays||{}).filter(p=>p.entry_line!=null&&!p.qc_excluded),...Object.values(state?.totals_plays||{}).filter(p=>p.entry_total!=null&&!p.qc_excluded),...Object.values(state?.line_shopped_plays||{}).filter(p=>!p.qc_excluded&&(p.entry_total!=null||p.entry_line!=null))];
}
function settlement(state,now){
 const entries=officialEntries(state);
 const done=entries.filter(p=>['W','L','P'].includes(p.result));
 const pending=entries.filter(p=>!['W','L','P'].includes(p.result));
 const stale=pending.filter(p=>Number(new Date(now))-Date.parse(p.start_utc)>3*86400000).length;
 const overdue=pending.filter(p=>Number(new Date(now))-Date.parse(p.start_utc)>4*3600000).length;
 return {done:done.length,total:entries.length,pending:pending.length,stale,overdue};
}
function diagnostics(s,now){
 const result={};
 const last=s?.runs?.at(-1),match=x=>!!(x&&last?.workflow_run_id&&String(x.workflow_run_id)===String(last.workflow_run_id)&&String(x.workflow_run_attempt)===String(last.workflow_run_attempt));
 const day=ptParts(now)?.day;
 const f=s?.qualification_funnel,integrity=s?.model_integrity,usage=s?.prediction_api_usage;
 const current=last?.date===day;
 const item=(label,tone,detail)=>({label,tone,detail});
 result.integrity=match(integrity)&&integrity.status==='PASS'&&current?item('Passed','green','Locked runtime and frozen-model preflight · run '+integrity.workflow_run_id):item('Unverified','gold','No matching current-day successful preflight');
 if(!current||!match(f)||f.status!=='OK')result.funnel=item('Unavailable','gold','No matching current-day reconciled audit · '+(f?.status||'missing'));
 else{
  const mismatch=f.unaccounted_rows!==0||Object.values(f.models||{}).some(m=>m.flag_disagreements!==0);
  const a=f.models?.ats_v4,t=f.models?.totals_v1;
  const valid=!!(a&&t&&Number.isFinite(f.line_games)&&Number.isFinite(f.scored));
  result.funnel=!valid?item('Unverified','gold','Incomplete qualification fields'):item(mismatch?'Mismatch':'Reconciled',mismatch?'red':'green',f.line_games+' returned · '+f.scored+' scored · '+a.actionable_or_trackable+' ATS / '+t.actionable_or_trackable+' totals qualified');
 }
 if(!current||!match(usage)||usage.status!=='OK')result.api=item('Unavailable','gold','No matching current-day committed request counts');
 else{
  const p=usage.providers||{},v=Object.values(p),bad=v.some(g=>g.rate_limits>0||g.budget_blocks>0||g.responses!==g.attempts);
  const capped=usage.caps_configured?.CBBD&&usage.caps_configured?.KENPOM;
  result.api=item(bad?'Review':capped?'Recorded':'Caps pending',bad?'red':capped?'green':'gold',Object.entries(p).map(([k,g])=>k+' '+g.attempts+' calls · '+g.cache_hits+' hits / '+g.cache_misses+' misses · '+g.rate_limits+' HTTP 429').join(' | ')||'No instrumented requests');
 }
 const entries=officialEntries(s),graded=entries.filter(p=>['W','L','P'].includes(p.result));
 const verified=graded.filter(p=>p.settlement_source==='CBBD /games explicit final').length;
 const pending=settlement(s,now),legacy=s?.settlement_status?.legacy_unverified_entries;
 result.final=item(pending.stale?'Overdue':verified<graded.length||legacy>0?'Audit pending':graded.length?'Verified':'No grades',pending.stale?'red':verified<graded.length||legacy>0||!graded.length?'gold':'green',verified+' / '+graded.length+' official grades explicit-final verified · '+(legacy??'unknown')+' legacy grades across all four ledgers · '+pending.stale+' official pending >3 days');
 const c=s?.clv_audit,models=[c?.models?.plays,c?.models?.totals_plays];
 if(c?.status!=='OK'||models.some(m=>!m))result.clv=item('Unavailable','gold','No strict CLV audit');
 else{
  const n=models.reduce((sum,m)=>sum+m.entries,0),later=models.reduce((sum,m)=>sum+(m.coverage?.later_same_book||0),0),near=models.reduce((sum,m)=>sum+(m.coverage?.response_observation||0),0);
  result.clv=item(near?'Tracking':'Insufficient data',near?'green':'gold',later+' / '+n+' later same-book · '+near+' response-timed near-tip samples; no true close');
 }
 const m=s?.market_coverage;
 if(!current||m?.date!==day||m?.status!=='OK')result.market=item('Unavailable','gold','No current-day market capture');
 else result.market=item(m.games&&m.provider_count>1?'Observed':'Limited',m.games&&m.provider_count>1?'green':'gold',m.provider_count+' books · '+m.games+' games · '+m.multi_book_games+' multi-book · '+m.total_disagreement_games+' differing totals');
 return result;
}
function aggregateUsage(runs,day){
 const unique=new Map();
 for(const r of runs||[]){
  const a=r.api_usage;
  if(r.date!==day||a?.status!=='OK'||!a.workflow_run_id||!a.workflow_run_attempt)continue;
  unique.set(a.workflow_run_id+':'+a.workflow_run_attempt,a);
 }
 const providers={};
 for(const a of unique.values())for(const [p,g] of Object.entries(a.providers||{})){
  const v=providers[p]??={attempts:0,cache_hits:0,cache_misses:0,rate_limits:0};
  for(const k of Object.keys(v))v[k]+=Number(g[k]||0);
 }
 return {attempts:unique.size,providers};
}
if(typeof module!=='undefined')module.exports={ptParts,scheduleRows,relevantRuns,freshness,outcome,settlement,diagnostics,aggregateUsage};
if(typeof document!=='undefined'){
 const $=id=>document.getElementById(id);
 const text=(id,value,tone='')=>{const e=$(id);e.textContent=String(value??'—');if(e.classList.contains('metric')){e.classList.remove('green','red','gold');if(tone)e.classList.add(tone);}};
 const cell=(tr,value,tone='')=>{const td=document.createElement('td');td.textContent=String(value??'—');if(tone)td.className=tone;tr.append(td);return td;};
 function empty(id,msg,n){const tr=document.createElement('tr'),td=cell(tr,msg);td.colSpan=n;$(id).replaceChildren(tr);}
 function rows(id,items,build,n,msg){if(!items.length){empty(id,msg,n);return;}const frag=document.createDocumentFragment();for(const item of items){const tr=document.createElement('tr');build(tr,item);frag.append(tr);}$(id).replaceChildren(frag);}
 let latestState=null;
 function renderState(s,now){
  latestState=s;
  const checks=diagnostics(s,now);
  for(const [key,id] of Object.entries({integrity:'integrity',funnel:'funnel',api:'api',final:'final-integrity',clv:'clv-health',market:'market-health'})){const c=checks[key];text(id,c.label,c.tone);text(key==='clv'?'clv-detail':key==='market'?'market-detail':id+'-detail',c.detail);}
  const mq=s.market_quality,mc=mq?.counts||{};
  const mqValid=mq&&mq.date===ptParts(now).day&&freshness(s,now).label==='Fresh';
  text('market-quality',mqValid?mq.status==='OBSERVED_NOT_VENDOR_VERIFIED'?'Quote time unknown':mq.status==='REVIEW'?'Review':mq.status:'Unavailable','gold');
  text('market-quality-detail',mqValid?'Scored '+(mc.scored??0)+' · multi-total '+(mc.multi_total_games??0)+' · missing/conflict '+((mc.missing_capture??0)+(mc.selected_book_missing_or_conflict??0))+' · max response age '+(mq.max_response_age_minutes??'—')+'m · '+(mq.independent_feed_count??'—')+' upstream feed':'No current response audit');
  const hist=s.history_integrity;
  const histValid=hist&&hist.date===ptParts(now).day&&String(hist.run)===String(s.runs.at(-1)?.workflow_run_id)&&String(hist.attempt)===String(s.runs.at(-1)?.workflow_run_attempt);
  text('history-integrity',histValid?(hist.status==='STRUCTURE_OK'?'Structure OK':'Review'):'Unavailable',histValid&&hist.status==='STRUCTURE_OK'?'green':'gold');
  const sens=hist?.input_sensitivity;
  text('input-sensitivity',histValid&&sens?`${sens.affected_teams} affected teams · ${sens.affected_last5_teams} last-five teams · ${sens.scored_affected_games} scored games · ATS / totals qualification flips ${sens.ats?.qualification_flips??'—'} / ${sens.totals?.qualification_flips??'—'}`:'No current matched sensitivity audit');
  text('history-integrity-detail',histValid?hist.played_rows+' played rows · '+hist.one_sided_games+' one-sided games · '+hist.rows_with_missing_or_invalid_fields+' rows with missing fields':'No matching current-day audit');
  const fAudit=s.qualification_funnel;
  text('funnel-reasons',fAudit?.status==='OK'&&fAudit.scan_date===ptParts(now).day?['Early: '+Object.entries(fAudit.early_exclusions||{}).filter(([k,v])=>v).map(([k,v])=>k+' '+v).join(', '),...['ats_v4','totals_v1'].map(k=>k+': '+Object.entries(fAudit.models?.[k]?.primary_reason||{}).map(([reason,v])=>reason+' '+v).join(', '))].join(' · '):'No current audit');
  const usage=aggregateUsage(s.runs,ptParts(now).day),ev=s.evening_api_usage;
  text('api-history',usage.attempts+' committed instrumented scan attempts today: '+Object.entries(usage.providers).map(([k,v])=>k+' '+v.attempts+' calls; cache '+v.cache_hits+'/'+(v.cache_hits+v.cache_misses)).join(' · ')+(ev?.status==='OK'?' | Latest evening commit: '+pt(ev.observed_at_utc)+' · '+Object.entries(ev.providers||{}).map(([k,v])=>k+' '+v.attempts+' calls').join(', '):''));
  const f=freshness(s,now);text('fresh',f.label,f.tone);text('scan-age',f.detail);text('scan-time',pt(s.last_updated_pt));text('schedule-holds',String(Object.keys(s.schedule_quarantine||{}).length),Object.keys(s.schedule_quarantine||{}).length?'gold':'green');
  const settled=settlement(s,now);text('settled',settled.done+'/'+settled.total,settled.overdue?'gold':'green');
  text('settled-detail',settled.pending+' pending · '+settled.overdue+' pending >4h after tip');text('settled-time',pt(s.last_settlement_pt));
  text('settlement-source',s.settlement_status?.source||'Not recorded');text('settlement-window',s.settlement_status?.window?.join(' · ')||'Not recorded');
  text('settlement-counts',s.settlement_status?.counts?Object.entries(s.settlement_status.counts).map(([k,v])=>k.replaceAll('_',' ')+': '+v).join(' · ')||'No changes':'Not recorded');text('stale-pending',settled.stale);
  renderSchedule(s,now,[]);
  rows('scan-rows',[...(s.runs||[])].reverse().slice(0,20),(tr,x)=>{cell(tr,pt(x.timestamp_pt));cell(tr,x.date);cell(tr,x.new_candidates??'—');cell(tr,x.new_totals_candidates??'—');cell(tr,(x.near_miss_ats??'—')+' / '+(x.near_miss_totals??'—'));cell(tr,(x.newly_settled??0)+(x.newly_settled_totals??0));},6,'No saved scans');
 }
 function renderSchedule(s,now,github){rows('schedule-rows',scheduleRows(s.runs,now,SLOTS,github),(tr,x)=>{cell(tr,x.slot+' PT');cell(tr,x.stamp?pt(x.stamp):'—');cell(tr,x.status,x.tone);cell(tr,x.delay!=null?x.delay+' min':'—');cell(tr,x.provenance||'—');},5,'No schedule data');}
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
  text('recovery-runs',pred.filter(r=>String(r.display_title||'').startsWith('CBB recovery ')).length+' recovery requests in fetched history');
  if(latestState)renderSchedule(latestState,new Date(),list);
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
  const result=await Promise.allSettled([getJSON('data/state.json'),getJSON('data/scan-runs.json'),getJSON('data/totals-v4-shadow.json'),requestGithub?getJSON(ACTIONS):Promise.resolve(cachedGithub),getJSON('data/optional-steps.json')]);
  const errors=[];
  try{if(result[0].status!=='fulfilled')throw result[0].reason;if(result[1].status!=='fulfilled')throw result[1].reason;const s=result[0].value;if(!Array.isArray(result[1].value?.runs))throw new Error('Invalid scan history');s.runs=result[1].value.runs;if(!Array.isArray(s.runs)||!s.plays||!s.totals_plays)throw new Error('Invalid state');renderState(s,now);}catch(e){latestState=null;for(const id of ['integrity','funnel','api','final-integrity','clv-health','market-health','history-integrity','market-quality'])text(id,'Unavailable','gold');for(const id of ['integrity-detail','funnel-detail','funnel-reasons','api-detail','api-history','final-integrity-detail','clv-detail','market-detail','history-integrity-detail','market-quality-detail','input-sensitivity'])text(id,'State unavailable');errors.push('Committed state unavailable: '+e.message);text('fresh','Unavailable','red');text('scan-age','No current verification');text('scan-time','—');text('settled','Unknown','gold');text('settled-detail','State unavailable');for(const id of ['settled-time','settlement-source','settlement-window','settlement-counts','stale-pending','schedule-holds'])text(id,'—');empty('schedule-rows','State unavailable — cannot assess schedule',5);empty('scan-rows','State unavailable',6);}
  try{if(result[2].status!=='fulfilled')throw result[2].reason;renderShadow(result[2].value);}catch(e){errors.push('Shadow feed unavailable: '+e.message);text('coverage','Unavailable','gold');text('coverage-detail','No current coverage verification');text('scored','—');}
  try{if(result[3].status!=='fulfilled')throw result[3].reason;if(!result[3].value)throw new Error('No cached workflow metadata; next request after cooldown');renderGithub(result[3].value);cachedGithub=result[3].value;if(!requestGithub)text('github-meta','Cached GitHub metadata · checked '+pt(lastGithubRequest));}catch(e){cachedGithub=null;errors.push('GitHub workflow metadata unavailable: '+e.message);text('workflow','Unknown','gold');text('workflow-detail','GitHub metadata unavailable');text('attempt','—');text('reruns','Unknown');text('recovery-runs','Unknown');empty('history-rows','Metadata unavailable. Open GitHub Actions to verify.',6);text('github-meta','Metadata unavailable');}
  try{if(result[4].status!=='fulfilled')throw result[4].reason;const opt=result[4].value||{},failed=Array.isArray(opt.failed)?opt.failed:[];if(!opt.source||opt.source==='none'){text('optional-steps','Not recorded yet','gold');text('optional-steps-detail','No optional-step report yet');}else{text('optional-steps',failed.length?'Failed':'OK',failed.length?'red':'green');text('optional-steps-detail',failed.length?failed.join(' · '):'No optional step failed on the latest '+opt.source.replaceAll('_',' '));}}catch(e){text('optional-steps','Unavailable','gold');text('optional-steps-detail','Optional-step report unavailable');}
  $('errors').replaceChildren();for(const error of errors){const div=document.createElement('div');div.className='error';div.textContent=error;$('errors').append(div);}
  text('feed-status',errors.length?'Partial health data — review notices':'Health feeds connected (not a guarantee of healthy scans)');
  text('checked','Checked '+pt(now));running=false;$('refresh').disabled=false;
 }
 $('refresh').addEventListener('click',refresh);refresh();setInterval(refresh,300000);
}
