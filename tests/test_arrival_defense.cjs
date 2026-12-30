'use strict';
const test=require('node:test'),assert=require('node:assert/strict');
const {receivingPose,batteryArrivals,preservesReception,projectedCourse,retainsPower,forecast}=require('../wows_autopilot/arrival_defense.js');
const {waveComparison,paceOffers}=require('../wows_autopilot/exchange_program.js');
const {prepareExchange}=require('../wows_autopilot/exchange_clock.js');
const {revisePassage,DT}=require('../wows_autopilot/torpedo_evasion.js');
const {bindSalvos}=require('../wows_autopilot/salvo_cycle.js');
const {projectileProfile}=require('../wows_autopilot/gunnery.js');

const map={widthKm:48,heightKm:42};
const bow={axis:.224,beam:.031};
function encounter(role='secondary_cruiser'){
  return bindSalvos({now:50,battleId:'exchange',combatProfile:{solver:'secondary_surface',role},
    own:{x:0,n:0,speed:8,h:75},torpedoes:[{}],incomingForecast:()=>true,incomingAtImpact:()=>true,
    enemies:[{id:'A',parameterId:4282333168,active:true,kind:'Battleship',visible:true,x:0,n:7,
      speed:0,h:180,incomingReviewed:true,profile:{range:21,binding:{mainBatteryAvailable:true}}}],
    salvoObservation:{state:'observed',clock:50,lag:.2,sources:[],shells:[]}});
}
const poses=(h,kn=8)=>Array.from({length:33},(_,i)=>({x:0,n:0,h:typeof h==='number'?h:h(i*.5),speed:kn}));
const corners=h=>Array.from({length:65},(_,i)=>({x:24,north:21,heading_deg:typeof h==='number'?h:h(i*.25),speed_knots:8}));
test('a broadside must be tested on the possible arrival course of each gun, independently of target',()=>{
  for(const role of ['secondary_cruiser','secondary_battleship']){
    const obs=encounter(role),plan=prepareExchange(obs,bow);
    const scan=p=>batteryArrivals(plan,p,.87);
    const open=scan(poses(76)),turn=scan(poses(t=>Math.max(28,76-t*13)));
    assert.ok(open.open>0&&open.stranded>0);
    assert.equal(turn.open,0);
    assert.equal(preservesReception(open,turn),true);
    assert.equal(preservesReception(turn,open),false);
    obs.trainedTarget='other';
    assert.deepEqual(open,scan(poses(76)));
    obs.incomingAtImpact=()=>false;
    assert.equal(scan(poses(76)).open,0);
    obs.incomingAtImpact=()=>true;
    plan.sources[0].c.until=20;
    assert.equal(scan(poses(76)).open,0);
    plan.sources[0].c.until=0;
    assert.equal(scan(poses(76).slice(1)),null);
    const other={...plan.sources[0],e:{...plan.sources[0].e,id:'B',n:0,x:7}};
    plan.sources.push(other);
    const a=scan(poses(89)),b=scan(poses(1));
    assert.equal(preservesReception(a,b),false);
  }
});
test('only realized displacement and incidence, not speed, receive geometric credit',()=>{
  const line={x:0,n:0,ux:0,un:-1},ap=projectileProfile(4283417584);
  const judge=(x,h,speed=0)=>receivingPose(line,{x,n:0,h,speed},5,ap,bow,.06);
  assert.deepEqual(judge(0,90,44),judge(0,90));
  assert.ok(judge(0,90).open);
  assert.equal(judge(.4,90).open,false);
  assert.ok(judge(.12,90).exposed<judge(0,90).exposed);
  assert.equal(judge(0,30).open,false);
  assert.ok(Math.abs(judge(0,60).normal-judge(0,120).normal)<1e-9);
});
test('a confirmed reload can cover easing and rebuilding power on the same bearing',()=>{
  const program={readyIn:7,rangeLimit:12.5,secondaryBand:7.8,coverHeading:28,firing:false};
  const w={radius:.9,helm:4};
  const base={gear:2,angle:36,side:1,mode:'track',target:'A'};
  const flow={radial:.13,coast:6.2,arrival:{stranded:0}};
  const offers=(p=program,x=flow,t=100,prior=null)=>paceOffers(p,w,base,x,12,prior,t);
  const staged=offers().filter(v=>v.shift);
  assert.ok(staged.length);
  for(const {shift,action} of staged){
    assert.equal(action.gear,1);
    assert.equal(shift.combo.gear,4);
    assert.ok(shift.at>0&&shift.at<program.readyIn);
    assert.equal(shift.combo.heading,28);
    assert.equal(shift.combo.target,base.target);
    assert.equal(shift.combo.side,base.side);
  }
  assert.equal(offers({...program,readyIn:0}).some(v=>v.shift),false);
  assert.equal(paceOffers(program,w,base,flow,12,null,100,true).some(v=>v.shift),false);
  assert.equal(offers(program,{...flow,radial:-.1,coast:8.5}).length,0);
  const {action,shift}=staged[0],prior={action,shiftAt:100+shift.at,next:shift.combo};
  const renewed=offers(program,flow,100.5,prior);
  assert.equal(renewed.filter(v=>v.shift).length,1);
  assert.equal(renewed[0].shift.at,shift.at-.5);
  const due=offers(program,flow,prior.shiftAt,prior)[0];
  assert.equal(due.action.gear,4);
  assert.equal(due.rebuilding,true);
  assert.equal(due.shift,null);
  assert.equal(offers({...program,readyIn:0},flow,prior.shiftAt,prior).some(q=>q.rebuilding),false);
});
test('a held-out shot is evaluated on its own deadline, with no credit for late recovery',()=>{
  const p=prepareExchange(encounter(),bow);
  const ref=poses(65,26),exit=poses(65,26);
  p.sources[0].c.until=6;
  exit[12].speed=9;
  assert.equal(retainsPower(p,ref,exit),false);
  exit[12].speed=26;
  exit[3].speed=9;
  assert.equal(retainsPower(p,ref,exit),true);
  p.sources[0].c.until=15;
  assert.equal(forecast({points:exit},p.sources[0],15),null);
});
test('on a covered approach the engine must already be responding, even with full ahead selected',()=>{
  const p=prepareExchange(encounter(),bow),b=poses(18,28),c=poses(18,15);
  p.sources[0].c.until=5;
  c[10].gear=4;
  assert.equal(retainsPower(p,b,c),false);
  c[9].speed=14;
  assert.equal(retainsPower(p,b,c),true);
  // No additional privilege against a second loaded battery at the beam.
  p.sources.push({...p.sources[0],e:{...p.sources[0].e,id:'B',x:7,n:0}});
  assert.equal(retainsPower(p,b,c),false);
});
test('wave review projects the same time and coordinates and cannot grant a missing observation',()=>{
  const obs=encounter(),m={motion:{turning_radius_km:.9},ownParameterId:3539908432};
  const ab=waveComparison(obs,map,m,bow);
  const prior=corners(75),next=corners(t=>Math.max(25,75-14*t));
  assert.equal(projectedCourse(prior,.25,map)[5].n,0);
  assert.equal(projectedCourse(prior.slice(1),.25,map),null);
  assert.ok(ab(prior,next,.25,.1).openBefore>0);
  assert.equal(ab(next,prior,.25,.1),null);
  for(const patch of [{unresolvedTorpedoCount:1},{torpedoes:[]},{incomingAtImpact:null},
    {salvoReview:null},{combatProfile:{solver:'knife_destroyer'}},
    {impacts:new Map([[1,[{eta:.3}]]])}])
    assert.equal(waveComparison({...obs,...patch},map,m,bow),null);
});
test('a committed exit must keep every torpedo clear through the passage, even with a delayed input',()=>{
  const start={x:0,north:0,heading_deg:0,speed_knots:12};
  const track={id:[1,2],x:0,n:-.6,vx:0,vn:.2,uncertainty:.05};
  const side={...track,id:[2,2],x:.32,n:-1.1};
  const obs=[side],now={telegraph:0,rudder:2},wish={telegraph:2,rudder:-2};
  const sim={advance:(p,c,dt)=>({...p,heading_deg:Math.max(-20,Math.min(20,p.heading_deg+c.rudder*dt))})};
  const testCase=(extra={},check=()=>true,all=obs,known=obs,prior={})=>revisePassage(sim,{
    age:.2,ownHull:bow,initial:start,independent_helm:true,current:now,
    waveComparison:()=>({unrecoverableAfter:0,loadAfter:0}),...extra},
    {horizon:14,...prior},[{at:0,...now}],wish,all,known,['id'],2,check);
  assert.ok(testCase()?.review.delayedGapKm>0);
  assert.equal(testCase({jammed_axes:['rudder']}),null);
  assert.equal(testCase({waveComparison:null}),null);
  assert.equal(testCase({waveComparison:(_,__,dt,age)=>age>.5?null:{}}),null);
  assert.equal(testCase({},(_,__,age)=>age<.5),null);
  assert.equal(testCase({},undefined,[side,track]),null);
  assert.equal(testCase({},undefined,obs,[]),null);
  assert.equal(testCase({},undefined,obs,obs,{exitReviewed:true}),null);
  assert.equal(DT,.25);
});
test('the wave keeps control when staging an earlier helm change and a later power change',()=>{
  const {TorpedoEvasion}=require('../wows_autopilot/torpedo_evasion.js');
  const model={advance:(p,c,dt)=>({...p,speed_knots:p.speed_knots+c.telegraph*dt,
    heading_deg:p.heading_deg+c.rudder*dt})};
  const ev=new TorpedoEvasion(),track={id:[9,7],x:.4,n:-1,vx:0,vn:.2,uncertainty:.05};
  const ctx={initial:{x:0,north:0,heading_deg:0,speed_knots:5},age:0,
    current:{telegraph:0,rudder:2},independent_helm:true,ownHull:bow,tracks:[track],
    waveComparison:(a,b)=>b[7].speed_knots===5&&b.at(-1).heading_deg>-12?
      {loadAfter:1,unrecoverableAfter:0}:null};
  const wish={telegraph:2,rudder:-2};
  ev.fixed='';
  ev.active={startedAt:90,phases:[{at:0,...ctx.current}],horizon:17,
    wave:new Set([JSON.stringify(track.id)]),lastTracks:new Map(),checks:0,planned:{}};
  const first=ev.update(model,ctx,wish,100,{terrainCheck:()=>true});
  assert.equal(first.report.state,'committed');
  assert.equal(first.report.planned.protectedRelease.reason,'recover_while_covering_wave');
  assert.deepEqual(first.order,{telegraph:0,rudder:-2});
  assert.equal(first.report.startedAtGameClock,90);
  assert.equal(first.report.wave.length,1);
  const next=ev.update(model,ctx,{telegraph:4,rudder:2},102.2,{terrainCheck:()=>true});
  assert.deepEqual(next.order,wish);
  assert.equal(next.report.planned.protectedRelease.atSeconds,10);
});

test('a matching first order still permits a delayed counter-turn within an observed wave',()=>{
  const held={telegraph:2,rudder:-2};
  const track={id:[812,15],x:.8,n:-1.2,vx:0,vn:.21,uncertainty:.04};
  const sim={advance:(p,c,dt)=>({...p,heading_deg:p.heading_deg+c.rudder*dt})};
  const start={x:0,north:0,heading_deg:0,speed_knots:23};
  const phases=[{at:0,...held},{at:2.35,telegraph:3,rudder:-2},{at:6.35,telegraph:3,rudder:0}];
  const live=[track],late=[...live,{...track,id:[813,16],x:0,n:-.2}];
  const changes=(extra={},clear=()=>true,all=live,time=20)=>{
    const ctx={age:.1,ownHull:bow,initial:start,current:held,independent_helm:true,
      fireReview:()=>({pressure:2,helmSeconds:4.331}),
      waveComparison:(a,b)=>b[9].heading_deg===a[9].heading_deg&&b[54].heading_deg>a[54].heading_deg?
        {loadAfter:0,unrecoverableAfter:0}:null,...extra};
    return revisePassage(sim,ctx,{horizon:time},phases,held,all,live,['known'],2,clear);
  };
  const trigger=(points,p)=>p[1]?.at===3&&p[1].telegraph===3&&p[1].rudder===1;
  const pick=changes({},trigger);
  assert.ok(pick?.review.coveringExit);
  assert.deepEqual(pick.phases,[{at:0,...held},{at:3,telegraph:3,rudder:1},{at:11,telegraph:3,rudder:0}]);
  assert.equal(changes({fireReview:null}),null);
  assert.equal(changes({fireReview:()=>({pressure:0,helmSeconds:4})}),null);
  assert.equal(changes({waveComparison:null}),null);
  assert.equal(changes({},(_,p,age)=>age<.5),null);
  assert.equal(changes({},trigger,late),null);
  assert.equal(changes({},trigger,live,4),null);
});
