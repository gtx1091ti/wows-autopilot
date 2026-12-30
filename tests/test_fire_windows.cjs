'use strict';
const test=require('node:test'),assert=require('node:assert/strict');
const {bindSalvos}=require('../wows_autopilot/salvo_cycle.js');
const {prepareExchange}=require('../wows_autopilot/exchange_clock.js');
const {firingWindows,improvesWindows}=require('../wows_autopilot/arrival_defense.js');
const {measuredRelief,fitsCourse}=require('../wows_autopilot/engagement_maneuver.js');
const {safeStation,coverPulses}=require('../wows_autopilot/battery_cover.js');
const {shapeApproach}=require('../wows_autopilot/engagement_course.js');
const {K}=require('../wows_autopilot/sustained_tactics.js');
const {batteryProfile,projectileProfile}=require('../wows_autopilot/gunnery.js');
const {setupBattery}=require('../wows_autopilot/exchange_clock.js');
const {impactHull}=require('../wows_autopilot/impact_hull.js');
const {exposure}=require('../wows_autopilot/battery_cover.js');
test('Sleeping Giant 650: equal-rated SAP is not the AP angle trial and observed ammunition stays unchanged',()=>{
  const w={axis:.22398,beam:.03052},armor=impactHull(3539908432,w).armor;
  for(const role of ['secondary_battleship','secondary_cruiser']){
    const {obs,v}=setup(role,7,52,22);
    for(const parameterId of [4181669616,4182718192,4181669328]){
      const e={...obs.enemies[0],parameterId},gun=batteryProfile(parameterId);
      const id=gun.ammo,clock=setupBattery(obs,e,null,gun);
      assert.equal(projectileProfile(clock.ammo).type,'AP');
      assert.equal(gun.ammo,id);
      if(parameterId!==4181669328)assert.equal(projectileProfile(id).type,'CS');
      const source={e,c:clock,vx:0,vn:0,limit:16};
      const result=exposure({obs},{source,ready:0,effort:6},{points:v.slice(0,33)},armor);
      assert.ok(result.cost>0);
    }
  }
});
function setup(role,km=7,h=65,speed=12){
  const from=(id,x,n)=>({id,x,n,h:180,speed:0,parameterId:4282333168,active:true,visible:true,
    kind:'Battleship',incomingReviewed:true,profile:{range:20,binding:{mainBatteryAvailable:true}}});
  const obs=bindSalvos({battleId:'armour',now:174,own:{x:0,n:0,h,speed},combatProfile:{solver:'secondary_surface',role},
    enemies:[from('near',0,km),from('flank',km,0)],incomingForecast:()=>true,incomingAtImpact:()=>true,
    salvoObservation:{clock:174,state:'observed',lag:.25,sources:[],shells:[]}});
  const p=prepareExchange(obs,{axis:.224,beam:.031},32);
  const v=Array.from({length:65},(_,i)=>({x:Math.sin(h*Math.PI/180)*K*speed*i*.5,
    n:Math.cos(h*Math.PI/180)*K*speed*i*.5,h,speed}));
  return {p,v,obs};
}
for(const role of ['secondary_cruiser','secondary_battleship']){
 test(role+': armour and closure use the actual arrival, target switches grant no shelter',()=>{
  const {p,v,obs}=setup(role,7,74,8);
  const a=firingWindows(p,v,.8,4);
  assert.ok(a.trapped>0&&a.lines[0].critical>0);
  obs.focus='flank';obs.trainedTarget='near';
  assert.deepEqual(a,firingWindows(p,v,.8,4));
  p.sources[0].c.until=40;
  const uncovered=firingWindows(p,v,.8,4);
  assert.equal(uncovered.trapped,0);
  assert.equal(uncovered.lines[0].peak,0);
  assert.deepEqual(uncovered.lines[1],a.lines[1]);
  p.sources[0].c.until=0;
  obs.incomingAtImpact=e=>e.id!=='flank';
  assert.equal(firingWindows(p,v,.8,4).trapped,0);
 });
 test(role+': usable flight time and actual way change whether both batteries pin a crossing',()=>{
  const slow=setup(role,7,50,4),fast=setup(role,15,50,35);
  const a=firingWindows(slow.p,slow.v,.87,4.5),b=firingWindows(fast.p,fast.v,.87,4.5);
  assert.ok(a.trapped>b.trapped&&a.squeeze>b.squeeze);
  assert.equal(firingWindows(slow.p,slow.v.slice(0,31),.87,4.5),null);
  const same=setup(role,7,30,10);
  same.p.sources[1].e.x=0;same.p.sources[1].e.n=-7;
  assert.equal(firingWindows(same.p,same.v,.87,4.5).trapped,0);
 });
}
test('an aimed gun which waits past the first six seconds can still meet an open hull',()=>{
 const {p,v}=setup('secondary_cruiser',8,10,8);
 p.sources.splice(1);p.sources[0].c.aim={plausible:true};
 const a=firingWindows(p,v,.9,5);
 for(let i=24;i<65;i++)v[i].h=80;
 const b=firingWindows(p,v,.9,5);
 assert.ok(b.peak>a.peak&&b.lines[0].peakAt.launch>=6&&b.lines[0].stalled>0);
 assert.equal(improvesWindows(a,b,'near'),false);
});
test('a newly stranded side always vetoes the local defence even if combined risk is smaller',()=>{
 const a={value:8,total:4,high:4,peak:6,dual:2,squeeze:13,
  lines:['a','b'].map(id=>({id,aimed:true,peak:4,average:2,open:3,first:4,critical:2,stalled:0}))};
 const b=structuredClone(a);
 b.high=3;b.peak=5;b.total=3;b.lines[0].average=1;b.lines[0].peak=3;
 assert.equal(improvesWindows(a,b,'a'),true);
 for(const extra of [{critical:3},{stalled:1},{open:4},{id:'c'}]){
  const q=structuredClone(b);Object.assign(q.lines[1],extra);assert.equal(improvesWindows(a,q,'a'),false);
 }
});
test('the same target must have an earlier equivalent shot before charging any secondary loss',()=>{
 const ref={guns:{first:12,count:8,best:8,at:12},secondary:.625,min:5,end:5,close:Infinity,angle:0};
 const candidate={...ref,guns:{first:4.5,count:8,best:8,at:4.5},secondary:.475};
 assert.equal(safeStation(ref,candidate,12.5,.87,true),true);
 assert.equal(safeStation(ref,{...candidate,guns:ref.guns},12.5,.87,true),false);
 assert.equal(safeStation(ref,{...candidate,secondary:0},12.5,.87,true),false);
 assert.equal(safeStation(ref,{...candidate,guns:{...candidate.guns,count:4}},12.5,.87,true),false);
});
test('simultaneous measured fire prioritises AP but never adds contact, a higher peak or another BB loss',()=>{
 const rounds=[0,1,2].map(i=>({shotId:i+1,source:i===2?'other':'bb',group:0,light:i===2,
  descending:[[0,0,1]],profile:{alpha:i===2?9400:11800,type:'AP',caliber:i===2?.305:.406}}));
 const a={hits:[2,1,.4],peak:2,total:3.4,contact:[1,1,1],aspects:[48,48,38]};
 const b={hits:[1.4,.8,.53],peak:1.4,total:2.73,contact:[1,1,1],aspects:[41,41,42]};
 assert.ok(measuredRelief(rounds,a,b)?.weightedPass);
 for(const q of [{peak:2.1},{contact:[1,1,2]},{hits:[1.4,.8,.8],total:3}]){
   assert.equal(measuredRelief(rounds,a,{...b,...q}),null);
 }
 assert.equal(measuredRelief(rounds,{...a,contact:[1,1,0]},b),null);
 assert.equal(measuredRelief(rounds.map(x=>({...x,light:false})),a,b),null);
 assert.equal(measuredRelief(rounds.map(x=>({...x,shotId:null})),a,b),null);
});
test('helm pulse remains on the original side with a finite deadline, no change of lane or input ownership',()=>{
 const m={releaseSwing:()=>({turned:-12,seconds:5})};
 const obs={own:{h:102},applied:{gear:3,rudder:-2},now:11};
 const near={held:true,remaining:8,source:{c:{flight:4.3}}};
 const prior={pulse:true,action:{heading:90,gear:3},release:13.5};
 const c={gear:2,side:-1,target:'ca'};
 const choices=coverPulses(m,obs,c,near,{points:Array(33).fill({h:84})},prior);
 assert.ok(choices.length&&choices.every(x=>x.until<=2.5&&x.action.side===-1&&x.action.target==='ca'));
 assert.equal(coverPulses(m,{...obs,now:13.4},c,near,{},prior).length,0);
 assert.equal(shapeApproach({combatProfile:{solver:'knife_destroyer'}},{},{},null,null),null);
 const p={points:[{h:22}],terminalHeading:60,terminalPosition:{x:1,n:1},remaining:1,terminalSpeed:20,minClear:.8};
 for(const bad of [{marginConflict:true},{minClear:.03},{torpedoRisk:.1},{freedom:'pinned'},{terminalHeading:355}]){
  assert.equal(fitsCourse(p,{...p,...bad},.15,.9),false);
 }
});
