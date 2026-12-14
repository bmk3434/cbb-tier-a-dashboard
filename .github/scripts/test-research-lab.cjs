// Execute the actual Research Lab renderer against committed state, not just syntax.
const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const html=fs.readFileSync('site/research.html','utf8');
const state=JSON.parse(fs.readFileSync('site/data/state.json','utf8'));
const ids=[...html.matchAll(/\bid="([^"]+)"/g)].map(x=>x[1]);
assert.equal(new Set(ids).size,ids.length,'duplicate ids');
assert.equal((html.match(/<details\b/g)||[]).length,(html.match(/<\/details>/g)||[]).length);
const elements=new Map(ids.map(id=>[id,{innerHTML:'',textContent:'',hidden:false,style:{},value:'',addEventListener(){}}]));
let current=state;
const ctx=vm.createContext({console,document:{getElementById(id){assert.ok(elements.has(id),'unknown DOM id '+id);return elements.get(id)}},fetch:async()=>({ok:true,json:async()=>current}),Date,Intl,location:{hash:''},window:{addEventListener(){}},setInterval(){}});
let js=[...html.matchAll(/<script[^>]*>([\s\S]*?)<\/script>/g)].map(x=>x[1]).join('\n');
js=js.replace(/\bnbaInit\(\);\s*\n\s*boot\(\);setInterval\(boot,300000\);window\.addEventListener\('hashchange',openResearchHash\);openResearchHash\(\);/,'');
vm.runInContext(js,ctx);
const get=id=>elements.get(id).innerHTML;
const rows=id=>(get(id).match(/<tr>/g)||[]).length;
const clean=(k,entry)=>Object.values(state[k]||{}).filter(p=>p[entry]!=null&&!p.qc_excluded);
(async()=>{
 await vm.runInContext('boot()',ctx);
 assert.equal(get('error'),'','actual state must render without errors');
 for(const [id,k,entry] of [['ats-history','plays','entry_line'],['totals-history','totals_plays','entry_total'],['totals-v2-history','totals_v2_plays','entry_total'],['totals-v3-history','totals_v3_plays','entry_total']])assert.equal(rows(id),Math.min(100,clean(k,entry).length),id+' clean row count');
 assert.match(get('lab-model-overview'),/Totals v3/);
 assert.ok(get('lab-model-overview').includes(state.totals_v3_summary.wins+'–'+state.totals_v3_summary.losses));
 assert.ok(get('combined-kpis').includes(state.combined_summary.wins+'-'+state.combined_summary.losses));
 assert.match(get('combined-kpis'),/flat 1u to win/);
 assert.match(get('phase2-validation-data'),/flat 1u to win/);
 const expected=(state.combined_summary.wins-1.1*state.combined_summary.losses).toFixed(2);
 assert.ok(get('combined-kpis').includes(expected+'u'),'combined flat-to-win profit');
 assert.equal(vm.runInContext("cbbToWinProfit('W')",ctx),1);
 assert.equal(vm.runInContext("cbbToWinProfit('L')",ctx),-1.1);
 assert.equal(vm.runInContext("cbbToWinProfit('P')",ctx),0);
 assert.equal(vm.runInContext("cbbToWinProfit(null)",ctx),null);
 assert.ok(!get('availability-data').includes('WAITING_FOR_VERIFIED_INPUTS'));
 for(const p of Object.values(state.plays).filter(p=>p.qc_excluded)){
   assert.ok(get('ats-excluded-list').includes(p.game_date),'excluded row retained for audit');
 }
 // Missing optional diagnostics cannot prevent the official record from rendering.
 current={...state,prospective_validation:undefined,challenger_promotion:undefined,paper_risk_drift:undefined,availability_shadow:undefined,clv_audit:undefined,market_coverage:undefined,market_quality:undefined};
 await vm.runInContext('boot()',ctx);
 assert.equal(get('error'),'');
 assert.equal(rows('ats-history'),Math.min(100,clean('plays','entry_line').length));
 assert.match(get('availability-data'),/Not available/);
 console.log('Research Lab runtime renders committed state, filters exclusions, shows all model histories, and tolerates missing diagnostics');
})().catch(e=>{console.error(e);process.exitCode=1});
