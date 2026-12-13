/* Causal restart comparisons: the old controller sees only past/current data
   before a cut; the new controller starts from that same physical observation. */
const fs=require('node:fs');
const {run,scenarios}=require('./rehearse_spawn_engagements.cjs');
const {SustainedPlanner:Old}=require('../output/failure-baseline/sustained_tactics.js');
const {bearing,signed}=require('../output/failure-baseline/sustained_tactics.js');
const {SustainedPlanner:Current}=require('../wows_autopilot/sustained_tactics.js');
const scene=scenarios().find(s=>s.id==='dd-with-opposite-bb-32');
const baseline=JSON.parse(fs.readFileSync('output/failed-engagement-baseline.json','utf8')).case;
function measure(c){
  const events=c.events.filter(e=>e.kind==='decision'&&e.target);let changes=0;
  for(let i=1;i<events.length;i++)changes+=events[i].target!==events[i-1].target;
  return {...c.summary,targetChanges:changes,assumedMainDamage:c.events.filter(e=>e.kind==='synthetic_salvo').reduce((n,e)=>n+e.damage,0),
    firstDD:c.events.find(e=>e.kind==='first_contact'&&e.target==='A')?.t};
}
const results=[];
for(const cut of [0,19.5,44.5,84.5,102.5]){
  let current;const result=run(scene,{plannerFactory:model=>{current=new Current(model);return new Old(model);},
    onDecision:(obs,decision)=>obs.now>=cut?current.decide(obs):decision,
    salvoPolicy:t=>t<cut?'legacy':'shared',captureDecisions:true});
  results.push({id:cut===0?'corrected':'switch-'+cut,label:cut===0?'从开局使用修正决策':cut+'秒才启用修正',cut,case:result,metrics:measure(result)});
  console.log(JSON.stringify({cut,...measure(result)}));
}
let anchored=null;
const reverse=run(scene,{plannerFactory:m=>new Old(m),salvoPolicy:'legacy',onDecision:(obs,d)=>{
  if(obs.now<84.5)return d;
  if(anchored===null)anchored=obs.own.h;
  const target=obs.enemies.find(e=>e.id==='A'&&e.visible)||obs.enemies.find(e=>e.id==='B'&&e.visible);
  if(!target)return d;
  return {...d,combo:{target:target.id,side:Math.sign(signed(bearing(obs.own,target)-anchored))||1,
    mode:'heading',heading:anchored,gear:-1},strategy:{...d.strategy,mode:'explicit_reverse_comparison',withholdMainForEmergency:false}};
}});
results.push({id:'reverse-84',label:'84.5秒保持体位倒船（明确对照指令）',cut:84.5,case:reverse,metrics:measure(reverse),
  explicitCounterfactual:true,notAutonomouslySelected:true});
const report={schema:1,gameInputs:0,baselineSource:'output/failed-engagement-baseline.json',
  branches:[{id:'baseline',label:'原失败策略',case:baseline,metrics:measure(baseline)},...results],
  nodes:[{t:0,label:'出生'},{t:19.5,label:'首次看见B'},{t:44.5,label:'早期机动被撤回'},{t:84.5,label:'近BB前的大转向'},{t:102.5,label:'旧轨迹首次看见A'},{t:154,label:'旧轨迹最近距离'},{t:230,label:'后续'}],
  limits:['Branches receive only their own visible/current and remembered observations, never hidden scenario positions.',
    'Outgoing damage, visibility and spawn locations remain synthetic assumptions; no incoming torpedo hits are simulated.']};
fs.writeFileSync('output/failed-engagement-comparison.json',JSON.stringify(report,null,2));
