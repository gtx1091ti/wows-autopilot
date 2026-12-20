'use strict';
const test=require('node:test'),assert=require('node:assert/strict');
const {controlFrontier,splitApproach,opportunity,rejoinGain}=require('../wows_autopilot/salvo_cycle.js');
const {closingSalvo}=require('../wows_autopilot/engagement_line.js');
const {finishBudget}=require('../wows_autopilot/engagement_damage.js');
const {BattleDirector}=require('../wows_autopilot/battle_director.js');
const {guardedForecast,compareSameFlank}=require('../wows_autopilot/sustained_tactics.js');
const ship={id:'A',kind:'Battleship',hpAbsolute:6000,x:4,n:5,h:176,speed:20,active:true,visible:true};
const own={x:0,n:0,h:0,speed:25,yaw:0};
const opposite={...ship,id:'B',x:-5,n:7};
const decision=()=>({combo:{target:'A',mode:'heading',heading:274,side:1,gear:4},
  strategy:{mode:'emergency_evade',engagementLine:{}}});
const row=(gear,room,pass=0)=>({combo:{gear,target:'A'},maxDualBeamRun:0,closeTorpedoExposureSeconds:0,
  earlyMinTorpedoKm:Infinity,minimumBeamDistance:9,flightExposure:0,earlyBeamSeconds:0,torpedoHits:0,collision:0,
  exitSpeed:22,armedPass:pass,escapeRoom:room,responseRoom:room+.7});
const w={converging:true,cruise:30,radius:.91,rivals:['A','B'],paired:true};

test('Faroe: compare distance to the same forecast endpoint rather than a shorter turn-back estimate',()=>{
  // Straight-line separation over 27.36 s is 12.47 km. The candidate
  // ends at 32.5 s, when the comparable straight course is at 12.78 km.
  const self={x:0,n:0,h:0,speed:22.425},end={x:0,n:-10.823};
  const gain=rejoinGain(self,{x:0,n:12.61-10.823},end,32.5);
  assert.ok(gain>.16&&gain<.18);
  const short=rejoinGain(self,{x:0,n:12.61-10.823},end,27.36);
  assert.ok(short<0);
  assert.ok(Math.abs(gain-rejoinGain({...self,h:15,courseSlip:15},{x:0,n:12.61-10.823},end,32.5))<1e-10);
  const candidate={...row(4,1),combo:{gear:4,mode:'track',angle:38,target:'A',side:1},
    terminalTargetDistance:12.61,rejoinGainKm:gain};
  const stern={...row(2,2),combo:{gear:2,mode:'track',angle:148,target:'A',side:1}};
  const timing={returnDue:true,side:1,target:'A',d:10.823,closure:-22.425,turnBack:27.36};
  for(const turnBack of [10,27.36,50]){
    const plan={...timing,turnBack};
    assert.deepEqual(controlFrontier([stern,candidate],{own:self},plan),[candidate]);
    assert.equal(plan.reserved.reason,'reenter_before_secondary_exit');
  }
  // Longer replay history retains extra threats: in frame 676 the best
  // returning path crosses a 7.98 km beam, despite positive range gain.
  // Only the following frame clears that unrelated constraint.
  const before={...candidate,rejoinGainKm:.125,minimumBeamDistance:7.98044};
  const after={...candidate,rejoinGainKm:.123,minimumBeamDistance:8.05322};
  const blocked=[before,stern];
  assert.equal(controlFrontier(blocked,{own:self},{...timing}),blocked);
  assert.deepEqual(controlFrontier([after,stern],{own:self},{...timing}),[after]);

  for(const invalid of [{rejoinGainKm:0},{rejoinGainKm:short},{rejoinGainKm:undefined},
    {flightExposure:2},{minimumBeamDistance:6},{pinned:true},{deadEnd:true},{collision:1},{torpedoHits:1}]){
    const options=[stern,{...candidate,...invalid}];
    assert.equal(controlFrontier(options,{own:self},{...timing}),options);
  }
  for(const risk of [{torpedoes:[{}]},{unresolvedTorpedoCount:1}]){
    const pool=[stern,candidate];
    assert.equal(controlFrontier(pool,{own:self,...risk},{...timing}),pool);
  }
  const other={...candidate,score:3,rejoinGainKm:-.3};
  assert.equal(guardedForecast([{...candidate,score:1},other]).rejoinGainKm,-.3);
  assert.equal(guardedForecast([other,{...candidate,score:1}]).rejoinGainKm,-.3);
  assert.equal(guardedForecast([{...candidate,score:1},{...other,rejoinGainKm:undefined}]).rejoinGainKm,0);
});
test('Faroe: duplicate position samples do not toggle the stern range decision',()=>{
  const self={x:7.723085335,n:-15.611549485,h:237.514928,speed:17.835016,courseSlip:-3.944836};
  const observed={speedIsMeasured:true,eastKmPerSecond:-.0274866,northKmPerSecond:.03756785,speedBoundKnots:45,
    localDrift:{east:-.0244436,north:.03498888,span:4.051}};
  const contact={...ship,kind:'Cruiser',x:8.397683144,n:-4.809688568,h:317.05217,
    speed:17.3343,motionEstimate:observed};
  const model={motion:{propulsion:{max_forward:33.75},turning_radius_km:.91,rudder_rate_per_second:1/6.78544}};
  const run=(e,role='secondary_battleship',patch={})=>opportunity({own:self,enemies:[e],combatProfile:{role},
    engagementLine:{},lineSearch:{chosen:'A'},secondaryRangeKm:12.5,secondaryRangeKnown:true,...patch},
    model,{step:s=>({...s,speed:s.speed+.25})},{bow:38,stern:144});
  for(const role of ['secondary_battleship','secondary_cruiser']){
    for(const speed of [13.33,17.33,20.47]){
      const w=run({...contact,speed},role);
      assert.ok(w.groundTrack&&w.returnDue);
      assert.ok(w.separation>12.4&&w.separation<12.5);
    }
    for(const motionEstimate of [null,{...observed,speedIsMeasured:false},{...observed,stationaryConfirmed:true},
      {...observed,northKmPerSecond:-.04},{...observed,localDrift:{...observed.localDrift,span:.6}},
      {...observed,localDrift:{...observed.localDrift,north:2}}]){
      assert.equal(run({...contact,motionEstimate},role).groundTrack,false);
    }
    const front={...contact,x:4,n:-21,kind:'Battleship',profile:{range:20}};
    assert.deepEqual(run(front,role),run({...front,motionEstimate:null},role));
    assert.equal(run(contact,role,{torpedoes:[{}]}).returnDue,undefined);
  }
});

test('advance between live bow contacts is distinct from a single threat or the middle of a turn',()=>{
  assert.equal(splitApproach(own,[ship,opposite],12.5),true);
  assert.equal(splitApproach(own,[ship,opposite],7),false);
  assert.equal(splitApproach({...own,h:100},[ship,opposite],12.5),false);
  assert.equal(splitApproach(own,[ship,{...opposite,x:1}],12.5),false);
  assert.equal(splitApproach(own,[ship],12.5),false);
});
test('one helm recovery can preserve both banks without purchasing another radius by crossing a beam',()=>{
  const safe=row(2,.77),breaking=row(4,3.7,5),pin=row(2,-2);
  const pool=[safe,breaking,pin],obs={own};
  assert.deepEqual(controlFrontier(pool,obs,{...w}),[safe]);
  assert.deepEqual(controlFrontier(pool,obs,{...w,paired:false}),[breaking]);
  const fork={...w,fork:['A','B']},leg=[];
  assert.deepEqual(controlFrontier(pool,obs,fork,leg),[breaking]);
  assert.deepEqual(leg,[safe]);
  for(const target of ['A','B']){
    const altered=pool.map(x=>({...x,combo:{...x.combo,target},finish:{coverage:target==='A'?3:0}}));
    const covers=[];
    assert.deepEqual(controlFrontier(altered,{own,lineSearch:{chosen:target}},{...fork},covers),[altered[1]]);
    assert.deepEqual(covers,[altered[0]]);
  }
  for(const forbidden of [{maxDualBeamRun:2},{pinned:true},{torpedoHits:1},{collision:.5},{deadEnd:true},
      {minimumBeamDistance:5},{earlyBeamSeconds:2},{flightExposure:1},{exitSpeed:7},{armedPass:2}]){
    const covered=[];
    controlFrontier([{...safe,...forbidden},breaking,pin],obs,{...fork},covered);
    assert.deepEqual(covered,[],JSON.stringify(forbidden));
  }
});
test('an exhausted fast exit does not erase the last viable protected hull path',()=>{
  const stable=row(2,.7),blocked=row(2,-.3),danger={...row(4,1.3),minimumBeamDistance:4};
  const routes=[stable,blocked,danger],window={...w,paired:false};
  assert.deepEqual(controlFrontier(routes,{own},window),[stable]);
  assert.equal(window.reserved.reason,'last_protected_exit');
  for(const patch of [{torpedoes:[{}]},{unresolvedTorpedoCount:1},{lineSearch:{urgent:true}},
    {grounded:true},{engagementLine:{homeDefense:{returning:true}}}])
    assert.equal(controlFrontier(routes,{own,...patch},{...w}),routes);
});
test('arrival budget excludes groups still in flight when any hostile approach shortens the window',()=>{
  const budget=finishBudget(ship,30,{nominalScale:{secondary:1.5}});
  budget.support(6,7,2);budget.support(16,7,3);
  budget.salvo(11,5400);budget.salvo(12,3000);budget.salvo(35,5000);
  budget.restrict(11);budget.restrict(20);
  assert.deepEqual(budget.result(),{id:'A',hp:6000,deadline:11,main:5400,secondary:600,coverage:1,killGuaranteed:false});
  assert.equal(finishBudget({...ship,hpAbsolute:null},30),null);
  assert.equal(finishBudget({...ship,visible:false},30),null);
  const p={score:3,finish:budget.result(),responseRoom:1.5};
  const q={score:4,finish:{...p.finish,coverage:.6},responseRoom:.5};
  assert.equal(guardedForecast([p,q]).finish.coverage,.6);
  assert.equal(guardedForecast([p,q]).responseRoom,.5);
});
test('crossfire can leave time for the prepared salvo, never a speculative second reload or blind fire',()=>{
  const a={damage:{mainEnabled:true,mainFirstImpactSeconds:10.91},processingTime:{nominal:11.01}};
  const b={timeToDangerSeconds:56};
  assert.equal(closingSalvo(a,b,33),true);
  assert.equal(closingSalvo(a,{timeToDangerSeconds:17},33),false);
  assert.equal(closingSalvo(a,{...b,closeTorpedoThreat:true},33),false);
  for(const patch of [{damage:{mainEnabled:false}},{terrainBlocked:true},{processingTime:{nominal:20}},
      {timeToDangerSeconds:15},{secondaryTerrainUncertain:true}])assert.equal(closingSalvo({...a,...patch},b,33),false);
});
test('a briefly superior same-flank score cannot reinstate a late remote finish over a productive contact',()=>{
  const same={...row(4,2),risk:1,coverCost:1,terminalThreatRisk:0,firstUseful:3,score:1,effectiveOutput:1};
  const high={...same,combo:{gear:4,target:'B'},score:6,effectiveOutput:5};
  const ranking=[{id:'A',value:2},{id:'B',value:10,finishDeferred:{held:'A'}}];
  assert.equal(compareSameFlank([same,high],'A',{ranking}).selected,'A');
  delete ranking[1].finishDeferred;
  assert.equal(compareSameFlank([same,high],'A',{ranking}).selected,'B');
});
test('Fault Line frames 641-643: do not resume an approach before or while observed torpedoes arrive',()=>{
  const api=BattleDirector.prototype.reviewEvasionExit;
  const state={navigationRollout:(_,combo)=>({combo,collision:0,newTerrainCollision:0,minClear:2,
    torpedoRisk:0,nearTorpedo:0,maxDualRun:0,rangedExposure:0,bbExposure:combo.mode==='track'?0:1})};
  const obs={now:20,own,enemies:[ship],commitment:{target:'A',mode:'track',side:1,gear:4,angle:35}};
  for(const [i,phase,hazards] of [[0,'emergency_evade',{}],[1,'emergency_evade',{torpedoes:[{}]}],
    [2,'sustain_duel',{unresolvedTorpedoCount:1}],[3,'sustain_duel',{torpedoes:[{}]}]]){
    const d=decision();d.strategy.mode=phase;
    api.call(state,{...obs,now:20+i,...hazards},d,own);
    assert.equal(d.combo.heading,274);
  }
  const d=decision();d.strategy.mode='sustain_duel';
  api.call(state,{...obs,now:24},d,own);
  assert.equal(d.reason,'resume_approach_after_evasion');
  assert.equal(state.approachBeforeEvasion,null);
  const again=decision();again.strategy.mode='sustain_duel';
  api.call(state,{...obs,now:25},again,own);
  assert.equal(again.combo.heading,274);
});
