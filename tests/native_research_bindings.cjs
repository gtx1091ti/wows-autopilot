// Evaluate the shipped research, plan and pace bindings against cases taken from the service's own rules.
'use strict';
const assert=require('node:assert/strict'),fs=require('node:fs');
const {bindings,cases,moves}=JSON.parse(fs.readFileSync(0,'utf8'));
const split=s=>{const out=[];let depth=0,quote='',part='';for(const c of s){if(quote){part+=c;if(c===quote)quote='';continue}
  if(c==="'")quote=c;if('([{'.includes(c))depth++;if(')]}'.includes(c))depth--;if(c===';'&&!depth){out.push(part.trim());part=''}else part+=c}out.push(part.trim());return out};
const run=s=>Function('v','with(v){return ('+s+')}');
const vars=[],watches=[],catches=[],actions=[];
for(const [name,src] of bindings){const p=split(src);
  if(name==='var')vars.push(run(src));
  if(name==='watch'&&p[0]!=="'apSection'")watches.push([p[0].slice(1,-1),run(p[1])]);
  if(name==='catch'&&p.length===2&&!p[0].includes('varChanged'))catches.push([p[0].slice(1,-1),run(p[1])]);
  if(name==='action')actions.push([p[0].slice(1,-1),run(p[1]),run(p[2])]);}
function panel(section,data,facts){
  const owns=new Proxy({},{has:(_,k)=>/^ap(Has|Own|Mine|Crew)/.test(String(k)),get:()=>true});
  const v=Object.assign(Object.create(owns),{apSection:{...section},apData:data,apFacts:facts,apRunning:!!(data&&data.running),apOnline:true,stageWidth:1920,stageHeight:1080});
  for(const f of vars)Object.assign(v,f(v));
  const settle=()=>{for(const [k,f] of watches)v[k]=f(v)};settle();
  const writes={};
  const act=(...names)=>{for(const n of names){if(typeof n!=='string')Object.assign(v,n);else{let known=false;
      for(const [e,op,value] of actions)if(e===n){known=true;if(op(v)==='setUserPref'){const p=value(v);writes[p.subName]=p.value}}
      for(const [e,f] of catches)if(e===n){known=true;Object.assign(v,f(v))}assert(known,n)}settle()}Object.assign(v.apSection,writes);settle();return v};
  return {v,act,writes};
}
for(const c of cases){
  const {v,act,writes}=panel(c.section,c.data,c.facts);
  const label=JSON.stringify(c.label);
  assert.equal(v.rsAhead,c.ahead,label+' resets');
  assert.equal(Math.round(v.rsSail),c.battles,label+' battles');
  assert.equal(v.rsPay,c.pay,label+' price');
  assert.equal(v.rsReady,c.ready,label+' complete: '+v.rsGaps);
  assert.equal(v.rsGapAgree,c.consent,label+' consent');
  if(c.ready)assert.equal(v.rsSame,!c.data.research.done,label+' nothing to save');
  act('rsSave');
  assert.equal(Object.keys(writes).length,c.ready?c.keys:0,label+' writes');
  if(c.ready){assert.equal(v.rsSame,!(c.data.research&&c.data.research.done),label+' saved');assert.equal(writes.gtxap_rs_agree,c.ahead?1:0);
    assert.equal(writes.gtxap_rs_stamp,c.stamp,label+' stamp')}
}
for(const [order,at,first,from,to,want] of moves){
  const {v,act,writes}=panel({gtxap_plan_order:order,gtxap_rs_at:at,gtxap_plan_first:first},null,null);
  const place=()=>[1,2,3].sort((a,b)=>v['dyPos'+a]-v['dyPos'+b]).join('');
  act('dyMove'+from+'To'+to,'dyKeep');
  assert.equal(place(),want,JSON.stringify([order,at,from,to]));
  assert.deepEqual([writes.gtxap_rs_at,writes.gtxap_plan_order],[v.rsAt,v.pvOrder]);
}
{
  const c=cases.find(c=>c.ready&&c.ahead&&!c.data.research.done),{v,act}=panel(c.section,c.data,c.facts);
  act('rsRemove');assert.deepEqual([v.rvLine,v.rsLine>0,v.rsAgree,v.rsReady],[0,true,false,false],'removal ends the consent');
}
// Ships that left the port: marked in the plan, passed over by the service, never counted as played.
{
  const section={gtxap_plan_first:1,gtxap_plan_c11:1006,gtxap_plan_c110:2004,gtxap_plan_c21:1002};
  const duty=o=>({running:false,duty:{today:0,cap:0,play:0,log:[],done:0,finished:false,skips:{},...o}});
  const row=v=>[v.dyState1,v.dyAt1_1,v.dyAt1_2,v.dyMode1-v.dyPast1,v.dyState2,v.dyAt2_1];
  const gone={apMine1:false,apHas1:false};
  let p=panel(section,duty({}),null);p.act(gone);
  assert.deepEqual(row(p.v),['1 艘不可用',0,0,0,'1 艘不可用',0]);assert.equal(p.v.dyIntact,true,'the saved plan is untouched');
  p=panel(section,duty({done:8,skips:{m1:4,m1s1:4}}),null);p.act(gone);
  assert.deepEqual(row(p.v),['1 艘不可用',2,2,4,'1 艘不可用',0],'two battles before it was lost');
  p=panel(section,{running:true,duty:duty({done:6,skips:{m1:6,m1s1:6}}).duty},null);p.act(gone,{apRunning:true});
  assert.deepEqual(row(p.v),['进行中',0,0,0,'1 艘不可用',0]);assert.equal(p.v.dyLive,1);
  p=panel(section,duty({done:12,finished:true,skips:{m1:6,m1s1:6,m2:2,m2s1:2}}),null);p.act(gone);
  assert.deepEqual([p.v.dyState1,p.v.dyAt1_1,p.v.dyAt1_2,p.v.dyState2,p.v.dyAt2_1],['已完成',0,4,'已完成',0]);
  // After the last plan was finished another ship is chosen: nothing of it counts for the new card.
  p=panel({gtxap_plan_first:1,gtxap_plan_c11:1001},duty({done:1,finished:true}),null);
  assert.deepEqual([p.v.dyState1,p.v.dyAt1_1],['已完成',1]);
  p.act('pvOpen1','pvModify11','pvClear','pvPick10');
  assert.deepEqual([p.v.dyIntact,p.v.dyState1,p.v.dyAt1_1,p.v.dyMore],[false,'等待',0,false]);
}
// Choices keep the draft consistent.
{
  const facts={line1:-3,line2:0,xp2:0,full2:0,men:{5:{id:5,spec:1}}};
  const {v,act}=panel({},{minute:9},facts);
  act('rsLine1','rsAdvise','rsFlag6','rsFlag1');
  assert.deepEqual([v.rsFlags,v.rsFlagN,v.rsModN,v.rsRounds],[66,2,6,1]);
  act('rsLine3','rsMod35','rsMod41');assert.deepEqual([v.rsFlags,v.rsM5,v.rsM2],[66,35,41]);
  act('rsLine1');assert.deepEqual([v.rsM5,v.rsM2,v.rsModN],[0,41,5],'an upgrade leaves with the line it fits');
  act('rsMod27','rsLine2');assert.equal(v.rsFlags,2,'useless flag leaves with the line');assert.deepEqual([v.rsM5,v.rsM2],[27,0]);
  for(let i=0;i<14;i++)if(!v['rsF'+i])act('rsFlag'+i);assert.equal(v.rsFlagN,8);
  act('rsNoFlags');assert.deepEqual([v.rsFlags,v.rsNoflags],[0,true]);act('rsFlag0');assert.equal(v.rsNoflags,false);
  act('rsNoBoost');assert.equal(v.rsBoostN,4);act('rsNoBoost');assert.equal(v.rsBoostN,0);
  act('rsKind3','rsLevel4');assert.deepEqual([v.rsB3,v.rsB1],[4,0]);
  act('rsBerth2',{rsPicked:5},'rsAssign');assert.deepEqual([v.rsC1,v.rsC2],[0,5]);
  act('rsEveryone');assert.deepEqual([v.rsC1,v.rsC2,v.rsC3],[5,5,0]);assert.equal(v.rsGapTrain,true);
  act('rsRetrain1');assert.equal(v.rsGapTrain,false);
}
{
  const {v,act,writes}=panel({},null,null);
  assert.deepEqual([v.paCapped,v.paTimed,v.paCap,v.paPlay,v.paRest],[false,false,20,120,30]);
  act('apPage4','paTglCapped','paLessPlay','paMoreRest','apSave');
  assert.deepEqual([writes.gtxap_pace_capped,writes.gtxap_pace_cap,writes.gtxap_pace_timed,writes.gtxap_pace_play,writes.gtxap_pace_rest],[1,20,0,110,35]);
}
