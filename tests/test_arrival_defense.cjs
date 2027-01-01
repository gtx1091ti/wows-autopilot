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
test('Sea of Hope 491: return into the same measured sector when neither course is exposed',()=>{
  for(const role of ['secondary_cruiser','secondary_battleship']){
    const base=encounter(role);
    const h={...base,incomingAtImpact:()=>false};
    const test=waveComparison(h,map,{ownParameterId:3539908432,motion:{turning_radius_km:.87}},bow);
    const ref=corners(38),early=corners(t=>38+Math.min(22,t*2));
    const line={id:'A',heading:66,left:12};
    assert.equal(test(ref,early,DT,.1),null);
    assert.equal(test(ref,early,DT,.1,{...line,heading:10}),null);
    assert.equal(test(ref,early,DT,.1,{...line,id:'lost'}),null);
    assert.equal(test(early,ref,DT,.1,line),null);
    assert.equal(test(ref,early.map(p=>({...p,speed_knots:4})),DT,.1,line),null);
    assert.equal(test(ref,early,DT,.1,line)?.turnAlongCourse,true);
  }
});

test('a late wave review cannot borrow time from the 16 s hazard test or extend the actual wave',()=>{
  const current={telegraph:2,rudder:0},wish={telegraph:2,rudder:2};
  const track={id:[9,7],x:.7,n:-.8,vx:0,vn:.2,linear:true,uncertainty:.04};
  const initial={x:0,north:0,heading_deg:25,speed_knots:19};
  const model={advance:(s,c,dt)=>({...s,heading_deg:s.heading_deg+dt*c.rudder})};
  const wave={horizon:34},first=[{at:0,...current}];
  const check=(patch={},elapsed=25,torpedo=track)=>{
    const ctx={current,initial,age:0,independent_helm:true,torpedo_snapshot_complete:true,ownHull:bow,
      rejoin:{id:'A',heading:65,left:7},waveComparison:(a,b,dt,age,rejoin)=>
        a.length===65&&b.length===65&&rejoin&&b.at(-1).heading_deg>initial.heading_deg?{turnAlongCourse:true}:null,...patch};
    return revisePassage(model,ctx,wave,first,wish,[torpedo],[torpedo],['[9,7]'],elapsed,()=>true);
  };
  assert.ok(check()?.review.turnAlongCourse);
  assert.equal(wave.horizon,34);
  assert.equal(check({torpedo_snapshot_complete:false}),null);
  assert.equal(check({rejoin:null}),null);
  assert.equal(check({},32),null);
  assert.equal(check({},25,{...track,n:-3.4}),null);
  assert.equal(check({},25,{...track,linear:false}),null);
  assert.equal(check({},25,{...track,extrapolatedSeconds:1}),null);
  assert.equal(check({waveComparison:(_a,_b,_dt,age)=>age>.1?null:{}}),null);
});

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
test('only the trajectory within the actual gun dispersion can contribute arrival pressure',()=>{
  const {arrivalFootprint}=require('../wows_autopilot/arrival_defense');
  const line={x:0,n:0,ux:0,un:1},gun={e:{parameterId:4282333168},c:{ammo:4283417584}};
  function weight(x,n,h,source=gun){
    const pose={x,n,h},angle=receivingPose(line,pose,15,projectileProfile(4283417584),bow,.083);
    return arrivalFootprint({line,pose,km:11},source,bow,15,angle);
  }
  assert.equal(weight(0,0,90),1);
  // A broadside still entirely outside the ellipse carries no pressure.
  assert.equal(weight(.6,0,90),0);
  assert.equal(weight(0,1,90),0);
  assert.equal(weight(0,-1,90),1);
  assert.equal(weight(.6,0,90,{e:{},c:{}}),1);
  assert.ok(weight(.14,0,0)>0&&weight(.14,0,0)<weight(.14,0,90));
});
test('slot value is continuous through nominal angle limits and falls with simultaneous residual pressure',()=>{
  const {stationValue}=require('../wows_autopilot/engagement_space');
  const guns={chance:1.4,light:0,overrun:.1,idle:0,separation:0,concentration:0,speed:.8};
  const risk={cost:.1,aimedPeak:0,burst:.02},o={obs:{healthFraction:1}};
  const a=stationValue(o,guns,risk);
  assert.ok(a.score>stationValue(o,guns,{...risk,burst:.8}).score);
  assert.ok(a.score>stationValue(o,{...guns,concentration:.9},risk).score);
  assert.ok(a.score>stationValue({obs:{healthFraction:.23}},guns,risk).score);
  assert.equal(a.score,stationValue(o,guns,{...risk,angle:90}).score);
});
test('the same separation does not decide a return across a ready or a discharged battery',()=>{
  const {movingReturn}=require('../wows_autopilot/engagement_course');
  const {returnAssessment}=require('../wows_autopilot/exchange_clock');
  for(const role of ['secondary_cruiser','secondary_battleship']){
    const o=encounter(role),intent={radius:.87,helm:4,sustained:12.5,maneuver:returnAssessment(o,bow)};
    const ref={gap:1,margin:.12,minShip:6,score:1,dist:17.6,gain:-4.8,finalRangeGain:-1.4,
      sec:0,lateSide:0,gun:.6,lateGun:.5,output:0,lateOutput:0,states:poses(12)};
    const exit={...ref,dist:14.6,gain:-1.8,finalRangeGain:.56,end:{speed:38.6},closing:true,
      gun:.67,lateGun:.6,states:poses(84,38.6)};
    assert.equal(movingReturn(intent,{...ref},exit),null);
    intent.maneuver.sources[0].c.until=25;
    const released=movingReturn(intent,{...ref},exit);
    assert.ok(released.advantage>0&&released.next.load===0);
    for(const delta of [{finalRangeGain:0},{end:{speed:-3}},{lateGun:.1},{dead:true},
       {unknown:true},{gap:.02},{minShip:.1},{closing:false},{dist:19,gain:-6.2}]){
      assert.equal(movingReturn(intent,{...ref},{...exit,...delta}),null);
    }
  }
});
test('a missing ship can add exposure but never create free fire, a counted reload or a new position',()=>{
  const {returnAssessment,additionalPressure}=require('../wows_autopilot/exchange_clock');
  const o=encounter(),visible=o.enemies[0];
  const masked={...visible,id:'B',visible:false,uncertainty:.65,lastSeenAge:4,
    profile:{...visible.profile,maxSpeed:35},exchangeClock:{...visible.exchangeClock,until:99}};
  o.enemies.push(masked);
  const plan=returnAssessment(o,bow);
  assert.deepEqual(plan.sources.map(v=>v.e.id),['A']);
  assert.deepEqual(plan.bounds.map(v=>v.e.id),['B']);
  assert.equal(plan.bounds[0].c,undefined);
  assert.equal(masked.visible,false);
  const sheltered=poses(0),exposed=poses(89);
  assert.ok(additionalPressure(plan,sheltered,exposed)>0);
  assert.equal(additionalPressure(plan,exposed,sheltered),0);
  assert.equal(additionalPressure(plan,sheltered,sheltered),0);
  assert.equal(returnAssessment({...o,enemies:[masked]},bow),null);
  assert.equal(returnAssessment({...o,lastSeenBattleships:[{id:'C'}]},bow),null);
  assert.equal(returnAssessment({...o,enemies:[visible,{...masked,lastSeenAge:NaN}]},bow),null);
  assert.equal(returnAssessment({...o,combatProfile:{solver:'open_water_gunnery'}},bow),null);
});
test('a closing turn is compared with holding in the same fire windows, even when a gun has just fired',()=>{
  const {exchangeReturn}=require('../wows_autopilot/engagement_course');
  for(const role of ['secondary_cruiser','secondary_battleship']){
    const o=encounter(role),plan=prepareExchange(o,bow),intent={exchange:plan,radius:.87,helm:4,sustained:12};
    const base={dead:false,unknown:false,minShip:5,margin:.1,gap:.9,score:0,gun:1,sec:.7,output:.8,lateGun:1,
      lateSide:.25,lateOutput:.2,dist:13,gain:-1,finalRangeGain:-.2,states:poses(5)};
    const turn={...base,states:poses(80),gain:.1,finalRangeGain:.4,dist:11.9,lateSide:.35,lateOutput:.3};
    assert.equal(exchangeReturn(intent,{...base},turn),null);
    plan.sources[0].c.until=25;
    const clear=exchangeReturn(intent,{...base},turn);
    assert.ok(clear?.advantage>0);
    assert.equal(clear.next.load,0);
    assert.equal(exchangeReturn(intent,{...base},{...turn,dead:true}),null);
    assert.equal(exchangeReturn(intent,{...base},{...turn,gap:0}),null);
    assert.equal(exchangeReturn(intent,{...base},{...turn,unknown:true}),null);
    assert.equal(exchangeReturn({...intent,exchange:null},{...base},turn),null);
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

test('missing straight torpedoes constrain an exit from their last fix without refreshing the wave',()=>{
  const {corridorTracks,TorpedoEvasion}=require('../wows_autopilot/torpedo_evasion');
  const last={id:[8,7],x:.6,n:-1.2,vx:0,vn:.2,uncertainty:.05,linear:true,clock:99};
  const key=JSON.stringify(last.id),wave=[key],book=new Map([[key,last]]);
  const env=corridorTracks([],wave,book,100);
  assert.equal(env.projected.length,1);
  assert.equal(env.wave[0].n,-1);assert.equal(env.wave[0].extrapolatedSeconds,1);
  assert.ok(Math.abs(env.wave[0].uncertainty-.06)<1e-8);
  assert.equal(last.n,-1.2);assert.equal(last.clock,99);
  const fresh={...last,n:-.9,clock:100};
  assert.equal(corridorTracks([fresh],wave,book,100).wave[0],fresh);
  for(const bad of [{linear:false},{id:[11,7]},{x:NaN},{clock:40},{clock:101},{vn:0}])
    assert.equal(corridorTracks([],wave,new Map([[key,{...last,...bad}]]),100),null);
  const model={advance:(p,c,dt)=>({...p,speed_knots:p.speed_knots+c.telegraph*dt,
    heading_deg:p.heading_deg+c.rudder*dt})};
  const ctx={initial:{x:0,north:0,heading_deg:0,speed_knots:5},age:0,current:{telegraph:0,rudder:2},
    independent_helm:true,ownHull:bow,tracks:[],torpedo_snapshot_complete:true,waveComparison:(a,b)=>b[7].speed_knots===5&&
      b.at(-1).heading_deg>-12?{loadAfter:1,unrecoverableAfter:0}:null};
  const run=(previous=last,extra={},terrainCheck=()=>true)=>{
    const ev=new TorpedoEvasion();ev.fixed='';
    ev.active={startedAt:90,phases:[{at:0,...ctx.current}],horizon:17,
      wave:new Set(wave),lastTracks:new Map([[key,previous]]),checks:0,planned:{}};
    const ret=ev.update(model,{...ctx,...extra},{telegraph:2,rudder:-2},100,{terrainCheck});
    assert.equal(ev.active.startedAt,90);assert.equal(ev.active.lastTracks.get(key).clock,99);
    return ret.report.planned.protectedRelease;
  };
  assert.equal(run().coasted,1);
  assert.equal(run().maxAgeSeconds,1);
  assert.equal(run({...last,linear:false}),undefined);
  assert.equal(run({...last,x:0}),undefined);
  assert.equal(run({...last,uncertainty:.75}),undefined);
  assert.equal(run(last,{waveComparison:null}),undefined);
  assert.equal(run(last,{torpedo_snapshot_complete:false}),undefined);
  assert.equal(run(last,{},(_,p,age=0)=>age<.5),undefined);
  const obs=encounter(),m={motion:{turning_radius_km:.9},ownParameterId:3539908432};
  assert.equal(typeof waveComparison({...obs,torpedoes:[],evasionCommitted:true},map,m,bow),'function');
  assert.equal(waveComparison({...obs,torpedoes:[],evasionCommitted:true,unresolvedTorpedoCount:1},map,m,bow),null);
});
test('Faroe: an uncertain cut can be revised only if it improves both torpedo margins and the incoming volley',()=>{
  // A torpedo fix admits no positive lower bound. The actual measured
  // trajectory remains separated from the hull, with less than the
  // tracking allowance. Do not label either route clear.
  const model={advance:(s,c,dt)=>({...s,x:s.x+c.rudder*dt*.009})};
  const start={x:0,north:0,speed_knots:25,heading_deg:0};
  const current={telegraph:4,rudder:0},wish={telegraph:4,rudder:-2};
  const t={id:[7,1],x:.15,n:-1.6,vx:0,vn:.2,uncertainty:.115,linear:true};
  const use=(extra={},tracks=[t])=>revisePassage(model,{
    initial:start,current,age:.1,ownHull:bow,independent_helm:true,torpedo_snapshot_complete:true,
    waveComparison:(a,b,dt,age)=>b[45].x<a[45].x?{unrecoverableAfter:2,loadAfter:3}:null,...extra
  },{horizon:18},[{...current,at:0}],wish,tracks,[tracks[0]],['[7,1]'],2,()=>true);
  const outcome=use()?.review;
  assert.ok(outcome?.insideTrackMargin&&outcome.robustBefore<0);
  assert.ok(outcome.robustAfter>outcome.robustBefore&&outcome.rawAfter>outcome.rawBefore);
  assert.equal(use({waveComparison:null}),null);
  assert.equal(use({waveComparison:(a,b,dt,age)=>age<.5?{}:null}),null);
  assert.equal(use({torpedo_snapshot_complete:false}),null);
  assert.equal(use({},[{...t,extrapolatedSeconds:.2}]),null);
  assert.equal(use({},[{...t,linear:false}]),null);
  assert.equal(use({},[t,{...t,id:[7,2],x:-.30}]),null);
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
