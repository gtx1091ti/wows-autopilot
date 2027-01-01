'use strict';
const test=require('node:test'),assert=require('node:assert/strict');
const {fireOnCourse,poseAt,passingGap,changedContact,salvoRisk,physicalPass,betterPass,incomingResponse}=
  require('../wows_autopilot/engagement_maneuver');
const {screenedEntry}=require('../wows_autopilot/engagement_course');
const {batteryProfile,projectileProfile}=require('../wows_autopilot/gunnery');
const {batterySchedule,overlappingFire,bindSalvos}=require('../wows_autopilot/salvo_cycle');
const {destroyerPriority}=require('../wows_autopilot/sustained_tactics');
const {headingForecast}=require('../tools/director_training_worker.cjs');
const evasion=require('../wows_autopilot/torpedo_evasion');

const surface={solver:'secondary_surface',role:'secondary_cruiser'};
const self={x:0,n:0,h:0,speed:30};
const helm={gear:3,rudder:0},hull={axis:.18,beam:.03};
const round={eta:5,x:0,n:0,ux:0,un:1,ammo:4238328784,heightM:0,source:'B',
  group:1,travelKm:10,slope:.12,horizontalKmS:1.6,sourceVisible:false,profile:projectileProfile(4238328784)};
const battery=id=>({id,h:180,speed:20,x:2,n:10,active:true,visible:true,parameterId:4181669840,
  incomingReviewed:true,kind:'Battleship',profile:{range:20,binding:{mainBatteryAvailable:true}}});
const weather={helm:5,radius:.9,cruise:35,look:40};
test('bound main battery capacity uses mutually exclusive fits, individual rounds retain their own ammunition',()=>{
  const v=batteryProfile(4181669840);
  assert.equal(v.mounts,3);assert.equal(v.alpha,projectileProfile(4238328784).alpha*9);
  assert.equal(v.rate,v.alpha/25);
  assert.equal(batteryProfile(0),null);assert.equal(projectileProfile(0),null);
  const o=bindSalvos({own:self,now:1,enemies:[],salvoObservation:{state:'observed',clock:1,lag:0,
    ownBurning:false,sources:[],shells:[round,{...round,ammo:4237280208}]}});
  assert.deepEqual(o.impacts.get(10).map(s=>s.profile.type),['AP','HE']);
  assert.equal(o.salvoReview.ownBurning,false);
  assert.deepEqual(o.enemies,[]);assert.deepEqual(o.salvoReview.sources,[]);
});
test('a different firing subject does not change overlapping ready artillery or a projected island shadow',()=>{
  const a=battery('A'),b={...battery('B'),fireCycle:{guardIn:6}};
  const obs={combatProfile:surface,own:self,enemies:[a,b],incomingForecast:()=>true,secondaryRangeKnown:true,secondaryRangeKm:12};
  const s=batterySchedule(obs,weather,hull);
  const rows=obs.enemies.map(e=>({id:e.id,fireWeight:1,distance:10}));
  assert.equal(overlappingFire(s,self,rows,5),0);
  const exposed=overlappingFire(s,self,rows,8);
  assert.ok(exposed>0&&overlappingFire(s,{...self,speed:8},rows,8)>exposed);
  assert.equal(overlappingFire(s,self,[rows[0]],8),0);
  assert.equal(overlappingFire(s,self,[rows[0],{...rows[1],fireWeight:0}],8),0);
  assert.equal(overlappingFire(batterySchedule({...obs,commitment:{target:'B'}},weather,hull),self,rows,8),exposed);
  const masked={...battery('island'),parameterId:4076811984,incomingBlocked:true};
  assert.equal(overlappingFire(batterySchedule({...obs,enemies:[a,b,masked]},weather,hull),self,rows,8),exposed);
  assert.equal(batterySchedule({...obs,combatProfile:{solver:'other'}},weather,hull),null);
  assert.equal(batterySchedule({...obs,enemies:[a,{...b,visible:false}]},weather,hull),null);
});
test('late finish in battle 10 stays on the earlier reliable cruiser, close destroyers still interrupt',()=>{
  const dd={id:'S',rangeKm:11.8};
  const obs={combatProfile:surface,engagementLine:{engagementSubject:'C',finishingTarget:{id:'C'},
    targetPriority:{ranking:[{id:'C',shootable:true,rangeKm:8.57,bandLimitKm:8.31,salvosToKill:1}]}},
    lineReview:new Map([['C',{blocked:false,readySeconds:2,seconds:5.75,window:{stable:true}}],
      ['S',{blocked:false,readySeconds:2,seconds:7.18,window:{stable:false}}]])};
  assert.equal(destroyerPriority(obs,[dd]).deferred[0].reason,'earlier_confirmed_finish');
  // With different prior commands, the finishing latch can still be empty
  // and the more distant gun ready one second earlier, but later to land.
  delete obs.engagementLine.finishingTarget;
  obs.engagementLine.targetPriority.selected='C';
  obs.engagementLine.targetPriority.ranking[0].tier=0;
  Object.assign(obs.lineReview.get('S'),{readySeconds:1,seconds:6.16});
  assert.equal(destroyerPriority(obs,[dd]).selected,undefined);
  obs.lineReview.get('S').seconds=4;
  assert.equal(destroyerPriority(obs,[dd]).selected,dd.id);
  obs.lineReview.get('S').seconds=6.16;
  for(const extra of [{rangeKm:4},{closeTorpedoThreat:true},{effectiveApproachThreat:true,timeToRelationshipBreakSeconds:4}])
    assert.equal(destroyerPriority(obs,[{...dd,...extra}]).selected,dd.id);
  obs.lineReview.get('C').blocked=true;
  assert.equal(destroyerPriority(obs,[dd]).selected,dd.id);
});

function interceptFixture(){
  const a={...battery('A'),x:1,n:3},b={...battery('B'),x:1,n:-8};
  const obs={combatProfile:surface,now:10,own:self,applied:helm,enemies:[a,b],mainRangeKm:20,
    bank:[{available:true,yaw:18,readyAt:10}],trainedTarget:'A',
    lineReview:new Map([['A',{blocked:false,window:{currentClear:true}}]]),
    lineOfFire:{arc:()=>({clear:true}),flightSeconds:d=>d*.5}};
  const planner={model:{mounts:[{barrels:4,sector:[0,0],base:0,dead:[],rotationSpeedDegS:6}]},
    advance:own=>own};
  const decision={combo:{mode:'track',target:'B',side:1,angle:135,gear:2},strategy:{engagementLine:{
    sameFlankReview:{reason:'no_productive_course',nominated:'A',selected:'B'},
    allowedTargetIds:['A','B'],fireCandidates:['A','B'],targetPriority:{selected:'A'}}}};
  return {a,b,obs,planner,decision,predict:e=>({positionAt:()=>e})};
}
test('battle 6 frame 485: the sole admissible maneuver need not turn guns away from the strategic target',()=>{
  const {obs,planner,decision,predict}=interceptFixture(),before=structuredClone(decision);
  for(const role of ['secondary_cruiser','secondary_battleship']){
    const shot=fireOnCourse(planner,{...obs,combatProfile:{...surface,role}},decision,predict);
    assert.equal(shot.target,'A');assert.equal(shot.steeringReference,'B');
    assert.ok(shot.shot.arrival<2);assert.equal(shot.weaponReleaseAuthorized,false);
  }
  assert.deepEqual(decision,before);
  const water={...decision,combo:{...decision.combo,mode:'heading',heading:23},
    strategy:{...decision.strategy,terrainBreak:{due:true}}};
  assert.equal(fireOnCourse(planner,obs,water,predict).heading,23);
  assert.equal(fireOnCourse(planner,obs,{...water,combo:decision.combo},predict),null);
  for(const patch of [{combatProfile:{solver:'knife_destroyer'}},{bank:[{...obs.bank[0],available:false}]},
    {torpedoViewTarget:'A'},{lineReview:new Map([['A',{blocked:false,requiredCourse:{}}]])},
    {lineOfFire:{arc:()=>({clear:false})}},{mainRangeKm:2},{enemies:obs.enemies.map(e=>({...e,visible:false}))}])
    assert.equal(fireOnCourse(planner,{...obs,...patch},decision,predict),null);
  decision.strategy.urgentContact='B';
  assert.equal(fireOnCourse(planner,obs,decision,predict),null);
});
test('a protected same-flank route still compares the nominated gun window on that very course',()=>{
  const {a,b,obs,planner,decision,predict}=interceptFixture();
  for(const reason of ['better_protected_output','all_productive_courses_exposed']){
    decision.strategy.engagementLine.sameFlankReview.reason=reason;
    const path=structuredClone(decision.combo);
    assert.equal(fireOnCourse(planner,obs,decision,predict)?.target,a.id);
    assert.deepEqual(decision.combo,path);
    assert.equal(fireOnCourse(planner,{...obs,torpedoViewTarget:b.id},decision,predict),null);
    assert.equal(fireOnCourse(planner,{...obs,lineReview:new Map([[a.id,{blocked:true}]])},decision,predict),null);
    assert.equal(fireOnCourse(planner,{...obs,trainedTarget:b.id,
      bank:[{available:true,yaw:173,readyAt:obs.now}]},decision,predict),null);
  }
});
test('Shards 408: an independent rear group cannot claim the same time as two forward mounts',()=>{
  for(const role of ['secondary_cruiser','secondary_battleship']){
    const {obs,planner,decision,predict,a,b}=interceptFixture();
    Object.assign(a,{x:1,n:6.5});
    Object.assign(b,{x:6,n:-4});
    const az=e=>Math.atan2(e.x,e.n)*180/Math.PI;
    planner.model.mounts=Array.from({length:3},()=>({base:0,sector:[0,0],dead:[],
      barrels:4,rotationSpeedDegS:7.2,reloadSeconds:22}));
    obs.combatProfile={...surface,role};
    obs.bank=[a,a,b].map(e=>({yaw:az(e),readyAt:obs.now+(e===a?4:0),available:true,reloadSeconds:22}));
    const initial=structuredClone({obs:obs.bank,decision});
    const retained=fireOnCourse(planner,obs,decision,predict);
    assert.equal(retained.target,'A');
    assert.equal(retained.steeringReference,'B');
    assert.equal(retained.fallback.barrels,4);
    assert.equal(retained.shot.barrels,8);
    assert.ok(retained.fallback.arrival<retained.shot.arrival);
    assert.equal(retained.weaponReleaseAuthorized,false);
    assert.deepEqual({obs:obs.bank,decision},initial);
    // At an already trained alternative, a real shot can leave now.
    assert.equal(fireOnCourse(planner,{...obs,trainedTarget:'B'},decision,predict),null);
    // Given enough time use both windows. Terrain is never overridable.
    for(const g of obs.bank.slice(0,2))g.readyAt=obs.now+10;
    assert.equal(fireOnCourse(planner,obs,decision,predict),null);
    assert.equal(fireOnCourse(planner,{...obs,lineOfFire:{...obs.lineOfFire,arc:()=>({clear:false})}},decision,predict),null);
  }
});
test('actual ETA interpolates across north; no short forecast or energy trade between incoming groups',()=>{
  const p=poseAt([{x:0,n:0,h:359},{x:1,n:2,h:1}],.25);
  assert.deepEqual(p,{x:.5,n:1,h:0});
  assert.equal(salvoRisk([round],[self],hull),null);
  const shots=[round,{...round,x:.3,source:'A'}];
  const a=salvoRisk(shots,Array(33).fill(self),hull);
  assert.ok(passingGap(round,Array(33).fill(self),hull)<0);
  assert.ok(passingGap({...round,heightM:-110},Array(33).fill(self),hull)>0);
  assert.equal(passingGap({...round,slope:0},Array(33).fill(self),hull),null);
  assert.equal(changedContact({contact:[0,2]},{contact:[1,0]}),-1);
  assert.equal(changedContact({contact:[1,null]},{contact:[1,0]}),0);
  const b=salvoRisk(shots,Array(33).fill({...self,x:.25}),hull);
  assert.equal(betterPass(a,b),false);
  assert.equal(betterPass(a,salvoRisk(shots,Array(33).fill({...self,x:-.25}),hull)),true);
});

function responseFixture(){
  const obs={now:22,own:self,applied:helm,enemies:[],combatProfile:surface,
    impacts:new Map([[10,[round]]]),salvoReview:{ownBurning:false}};
  const base={mode:'heading',target:null,heading:0,gear:3,side:1};
  const planner={model:{motion:{turning_radius_km:1}},motion:{yawRateLimit:()=>3},
    command:(s,e,c)=>({rudder:Math.sign(signedHeading(c.heading)),gear:c.gear}),torpedoHull:hull};
  function signedHeading(h){return h>180?h-360:h;}
  const sample=(x=0)=>({
    points:Array.from({length:33},(_,i)=>({...self,x:x*Math.sin(i*Math.PI/32)})),
    nearTorpedo:0,minClear:2,maxDualRun:0,armedOverlap:0,peakCloseAngle:20,bbExposure:0,rangedExposure:0,
    exposedSeconds:0,overlapLoad:0,flightExposure:x?0:1,terminalPosition:{x:0,n:0},terminalSpeed:30,
    terminalHeading:0,remaining:5
  });
  const run=(override={},pose=obs,last=null)=>{
    const rollout=(c,resume,delay)=>!resume?sample():{...sample(.25),...override,...(delay?override.delayed:null)};
    return incomingResponse(planner,pose,base,rollout,.1,null,()=>false,last);
  };
  return {obs,base,planner,sample,run};
}
test('short artillery intervention during transit retains its rejoin and yields to terrain, torpedoes and changed evidence',()=>{
  const {obs,base,run}=responseFixture(),first=run();
  assert.ok(first.note.selected);
  assert.equal(first.note.unseenAP,1);
  assert.equal(first.note.trigger,'unseen_ap_while_not_burning');
  assert.equal(first.note.ownBurning,false);
  assert.ok(first.note.before>first.note.after&&first.note.delayedBefore>first.note.delayedAfter);
  const second=run({},{...obs,now:22.5},first.program);
  assert.equal(second.program.release,first.program.release);
  const end=run({},{...obs,now:second.program.release},{...second.program,at:second.program.release-.5});
  assert.equal(end.note.reason,'rejoin_original_course');assert.equal(end.action,undefined);
  for(const patch of [{collision:1},{minClear:.05},{torpedoRisk:1},{shipCollision:1},{marginConflict:true},
    {exposedSeconds:2},{flightExposure:3},{delayed:{overlapLoad:1}},{delayed:{terminalHeading:32}}])
    assert.equal(run(patch).note.selected,false);
  for(const patch of [{impacts:new Map()},{evasionCommitted:true},{torpedoViewTarget:'S'},
     {grounded:true},{combatProfile:{solver:'knife_destroyer'}},{unresolvedTorpedoCount:1}])
    assert.equal(run({},{...obs,...patch}),null);
  assert.equal(base.heading,0);
  const forecast=headingForecast({independentHelm:true},{own:self},{issuedAt:22,sourceSequence:17,
    tactical:base,strategy:{shortManeuver:first.note},execution:{intentFeedback:{feasible:true}}},first.points);
  assert.ok(forecast.points[10].x>.1);
});
test('a tactical dodge cannot reverse the strategic turn or borrow a return path outside its horizon',()=>{
  const {sample}=responseFixture();
  const a={...sample(),terminalHeading:14};
  assert.equal(physicalPass(a,{...a,terminalHeading:345},.1,1),false);
  assert.equal(physicalPass(a,{...a,terminalHeading:15},.1,1),true);
});
test('the heading preview keeps the helm reference while the secondary clocks follow the gun target',()=>{
  const {run,base}=responseFixture(),v=run();
  const packet={sequence:1,own:self,ownWeaponRanges:{secondaryKnown:true,sourceSequence:1,
    observation:{secondary_range_km:12}},visibleEnemies:[{id:'A',x:3,n:2,
    motionEstimate:{speedIsMeasured:true,eastKmPerSecond:0,northKmPerSecond:0}}]};
  const proposal={issuedAt:22,sourceSequence:1,tactical:{...base,target:'B'},
    execution:{fireTarget:'A',intentFeedback:{feasible:true}},strategy:{shortManeuver:v.note}};
  const p=headingForecast({independentHelm:true},packet,proposal,v.points);
  assert.equal(p.target,'B');
  assert.equal(p.secondaryRange.targetId,'A');
  assert.equal(p.secondaryRange.insideSeconds,15);
  proposal.execution.intentFeedback.feasible=false;
  assert.equal(headingForecast({independentHelm:true},packet,proposal,v.points),null);
});
test('pre-contact station retains direct lanes and refuses false shelter without secondary fire',()=>{
  const l={point:{x:-2,n:0},heading:0,direct:true,front:3,openings:3};
  const r={...l,point:{x:2,n:0}};
  const water=[{p:{x:6,n:3},side:0},{p:{x:5,n:6},side:1},{p:{x:-6,n:6},side:-1}];
  const router={clearance:()=>2,margin:.2};
  const full={mainClear:()=>true,secondaryClear:()=>true};
  const screened={...full,mainClear:(p,q)=>p.x!==-6||q.x<0};
  const choose=fire=>screenedEntry([l,r],water,1,13,18,fire,router);
  assert.equal(choose(full),null);assert.equal(choose(screened).point.x,2);
  assert.equal(choose({...screened,secondaryClear:p=>p.x<0}),null);
});

test('an earlier counter-rudder is only a candidate at wave planning, with the same start, horizon and gaps',()=>{
  const start={x:0,north:0,heading_deg:0,speed_knots:23};
  const model={advance:(s,c,dt)=>({...s,heading_deg:s.heading_deg+4*dt*c.rudder,north:s.north+.03*dt})};
  const current={telegraph:3,rudder:2};
  const phases=[{at:0,...current},{at:8,telegraph:3,rudder:0}];
  const points=evasion.project(model,start,current,phases,21);
  const torps=[{id:[1,3],x:1,n:0,vx:.18,vn:0,uncertainty:.05}];
  const ctx={current,age:.2,ownHull:hull,fireReview:ps=>({radius:.87,helmSeconds:4.33,nearest:6,
    peak:Math.max(...ps.map(s=>Math.abs(s.heading_deg))),
    beam:ps.filter(s=>Math.abs(s.heading_deg)>60).length*evasion.DT})};
  const ref={...evasion.pathGaps(points,torps,.2,hull),rudder:2,gear:3,release:8,delay:0,phases,points};
  const run=(o={},s={},check=()=>true)=>evasion.counterRudder({...ref,...o},model,start,{...ctx,...s},null,torps,21,check);
  const trial=run();
  assert.ok(trial&&trial.receipt.peakBefore>trial.receipt.peakAfter&&trial.receipt.beamBefore>trial.receipt.beamAfter);
  assert.deepEqual(trial.best.phases[0],phases[0]);
  assert.equal(trial.best.points.length,ref.points.length);
  assert.ok(trial.best.raw>=ref.raw&&trial.best.robust>=ref.robust);
  assert.equal(run({},{},()=>false),null);
  assert.equal(run({robust:ref.robust+1}),null);
  assert.equal(run({raw:ref.raw+1}),null);
  assert.equal(run({},{fireReview:null}),null);
  assert.equal(run({},{jammed_axes:['rudder']}),null);
  assert.deepEqual(phases,[{at:0,...current},{at:8,telegraph:3,rudder:0}]);
});
