'use strict';
// Structured replay 20261215T142312180921Z. Rounded observations, no game input.
// Damage profiles and timing deliberately remain independent of ship names.
const test=require('node:test'),assert=require('node:assert/strict');
const {EngagementLine}=require('../wows_autopilot/engagement_line.js');
const {coverCourses,compareSameFlank,SustainedPlanner,seedBank}=require('../wows_autopilot/sustained_tactics.js');
const {DirectorFoundation}=require('../tools/director_training_worker.cjs');
const {loadSurfaceShipCatalog}=require('../wows_autopilot/surface_ship_catalog.js');
const {create}=require('../wows_autopilot/board_planner.js');
const {model}=require('../output/board-planner-input.json');
const catalog=loadSurfaceShipCatalog();
const own=create(model).initial({x:0,n:0,h:0,speed:32});
const map={widthKm:42,heightKm:42};
const point=(r,b)=>({x:r*Math.sin(b*Math.PI/180),n:r*Math.cos(b*Math.PI/180)});
const enemy=(id,r,b,hp)=>({id,visible:true,active:true,kind:'Battleship',...point(r,b),
  h:210,speed:15,hpAbsolute:hp,hp:100*hp/80000,
  profile:{main:1,brawl:.5,range:20,closeRange:8,binding:{kind:'Battleship',baseHealth:80000}}});
const card=(e,main=1600,impact=26)=>({id:e.id,rangeKm:Math.hypot(e.x,e.n),
  damage:{targetHealth:e.hpAbsolute,mainFirstImpactSeconds:impact,nominalMainSalvoDamage:main,
    nominalSecondaryDps:0},processingTime:{nominal:90}});
function trace(){
  const line=new EngagementLine({spawn:own,teamOrigin:own,objectives:[],enemyRoster:['near','far']},map);
  return (now,hp,near=false,damage=1600,impact=26)=>{
    const far=enemy('far',14.6,35,hp),close=enemy('near',8.5,50,21547);
    const obs={own,now,enemies:near?[far,close]:[far],bank:[{reloadSeconds:27}],mainRangeKm:19.8,
      secondaryRangeKm:11.95,commitment:{target:'far',side:1,gear:4,mode:'track',angle:35},
      contactAssessments:[card(far,damage,impact),card(close,11000,9)]};
    return line.review(obs,new Set());
  };
}
test('a drop caused by the whole team cannot bind a 47k target to a 1.6k opportunity',()=>{
  const review=trace();review(410,68973);review(416,53000);
  const r=review(422,47827);
  assert.ok(r.estimatedTargetYields[0].observedHealthFinishSeconds<r.yieldWindowSeconds);
  assert.equal(r.finishingTarget,null);
  assert.equal(review(435,46474,true).engagementSubject,'near');
});
test('do not count partial reloads; reassess healed ships and fading output',()=>{
  const review=trace();
  assert.equal(review(0,12500,false,10000,20).finishingTarget,null);
  assert.equal(review(1,9000,false,10000,20).finishingTarget.id,'far');
  assert.equal(review(2,14500,false,10000,20).finishingTarget,null);
  assert.equal(review(10,9000,false,10000,20).finishingTarget.id,'far');
  assert.equal(review(11,9000,false,4000,20).finishingTarget,null);
});
test('a secondary threat suggests courses for both subjects with multiple speeds',()=>{
  const near=enemy('near',8.5,50,21547),far=enemy('far',12.3,38,51534);
  const obs={own,enemies:[far,near],engagementLine:{},applied:{gear:4},bank:seedBank(model,38)};
  const cover=coverCourses(obs),heading=cover.find(c=>c.id==='near').heading;
  assert.ok(Math.abs(heading-15)<1e-6);
  const planner=new SustainedPlanner(model);
  const paths=planner.candidates({...obs,lineSearch:{chosen:'far',sameFlank:[near],cover}},{});
  for(const target of ['near','far'])for(const gear of [2,4])
    assert.ok(paths.some(v=>v.target===target&&v.heading===heading&&v.gear===gear));
  assert.deepEqual(coverCourses({...obs,enemies:[far]}),[]);
  assert.deepEqual(coverCourses({...obs,lineOfFire:{mainClear:()=>false}}),[]);
});
test('a short forward leg checks an actual exit and is never a countdown on a torpedo alarm',()=>{
  const {approachReserve,opensFiringLine}=require('../wows_autopilot/sustained_tactics.js');
  const dd={...enemy('d',10,-35,17100),kind:'Destroyer'};
  const obs={own,enemies:[dd],engagementLine:{},lineSearch:{},applied:{gear:4}};
  const contact={id:'d',kind:'Destroyer',torpedoCapable:true,rangeKm:10,closestApproachKm:4,
    ownApproachKmPerSecond:.09,enemyApproachKmPerSecond:.1,ownRelativeBearingDeg:-35};
  const plan=(patch={},ships=[contact],rate=.2)=>approachReserve({...obs,...patch},ships,{stern:135},rate);
  assert.deepEqual(plan(),{after:5,angle:135,threat:'d',side:-1});
  assert.equal(plan({},[contact],.125).after,8);
  for(const risk of [{torpedoes:[{}]},{lineSearch:{urgent:true}},{crossfireCourse:{ids:['a','b']}},
      {unresolvedTorpedoCount:1},{applied:{gear:2}},{grounded:true},{enemies:[{...dd,visible:false}]}])
    assert.equal(plan(risk),null);
  for(const patch of [{rangeKm:6.9},{enemyApproachKmPerSecond:-.03},{ownRelativeBearingDeg:135}])
    assert.equal(plan({},[{...contact,...patch}]),null);
  assert.equal(plan({},[contact,{...contact,id:'e'}]),null);
  const requiredCourse={target:'b',mode:'track',angle:35,gear:0,side:1};
  const review=new Map([['b',{requiredCourse}]]);
  assert.ok(opensFiringLine(review,requiredCourse));
  assert.ok(!opensFiringLine(review,{...requiredCourse,gear:4}));
  assert.ok(!opensFiringLine(review,{...requiredCourse,side:-1}));
  assert.ok(opensFiringLine(review,{...requiredCourse,target:'other'}));
});
test('both output and protection must improve; never trade into a collision or torpedo',()=>{
  const far={combo:{target:'far'},firstUseful:1,earlyBeamSeconds:0,maxDualBeamRun:0,
    closeTorpedoExposureSeconds:0,torpedoHits:0,collision:0,terminalThreatRisk:10,
    effectiveOutput:1.4,risk:18,coverCost:.6,score:3};
  const near={...far,combo:{target:'near'},effectiveOutput:2.2,risk:10,coverCost:.3,score:4};
  const select=c=>compareSameFlank([far,{...near,...c}],'far').selected;
  assert.equal(select({}),'near');
  for(const worse of [{coverCost:.9},{risk:21},{collision:1},{torpedoHits:1},{effectiveOutput:1.39}])
    assert.equal(select(worse),'far');
});
test('an identical hull path sees the same danger with either fire target',()=>{
  const {enemyForecast}=require('../wows_autopilot/sustained_tactics.js');
  const {ownModel}=require('../wows_autopilot/fleet_weapons.js');
  for(const id of [4074714928,4284429648,3760109296,3539908432]){
    const ship=ownModel(model,null,id),planner=new SustainedPlanner(ship);
    const enemies=[enemy('near',7.2,74,26000),enemy('other',11.7,-12,55100)];
    const obs={now:80,own,enemies,bank:seedBank(ship,40,80),applied:{gear:4,rudder:0},
      lineSearch:{assessCover:true},healthFraction:.8,mainRangeKm:19.8,secondaryRangeKm:12.5,
      crossfireCourse:{ids:['near','other']}};
    const f=enemyForecast(enemies,32,planner.dt,'hold',own);
    const paths=enemies.map(e=>planner.simulateOnce(obs,
      {target:e.id,side:1,mode:'heading',heading:18,gear:3},f,{horizonSeconds:32}));
    assert.ok(paths[0].risk>0&&paths[0].earlyBeamSeconds>0);
    for(const key of ['risk','peak','outsideRisk','firstDanger','firstIntervention','interventionTarget',
        'earlyPeakAspect','earlyBeamSeconds','maxDualBeamRun','geometryCost','collision','torpedoHits',
        'coverCost','terminalThreatRisk','closeTorpedoExposureSeconds'])
      assert.equal(paths[0][key],paths[1][key],key);
  }
});
test('the least profitable branch cannot hide another branch’s worse defensive outcome',()=>{
  const {guardedForecast}=require('../wows_autopilot/sustained_tactics.js');
  const a={score:-3,peak:1,risk:12,earlyBeamSeconds:0,firstDanger:null,earlyMinTorpedoKm:6,
    firstIntervention:12,interventionTarget:'b',terminalThreatRisk:9,torpedoHits:0};
  const b={...a,score:7,peak:2,risk:22,earlyBeamSeconds:6,firstDanger:8,earlyMinTorpedoKm:4,
    firstIntervention:2,interventionTarget:'a',terminalThreatRisk:12,torpedoHits:1};
  for(const group of [[a,b],[{...a,score:1},{...b,score:-3}]]){
    const result=guardedForecast(group);
    for(const k of ['peak','risk','earlyBeamSeconds','firstDanger','earlyMinTorpedoKm','interventionTarget',
                     'firstIntervention','terminalThreatRisk','torpedoHits'])assert.equal(result[k],b[k],k);
    assert.equal(result.score,-3);
  }
});
test('terminal pressure is invariant to forecast enumeration order and never crosses enemy branches',()=>{
  const {enemyForecast}=require('../wows_autopilot/sustained_tactics.js');
  const p=new SustainedPlanner(model);
  const ship={...enemy('e',8,90,70000),h:0,speed:0};
  const setup=()=>({now:60,own,enemies:[ship],bank:seedBank(model,10,60),
    applied:{gear:4,rudder:0},engagementLine:{},healthFraction:1});
  const c={target:'e',side:1,mode:'heading',gear:4,heading:0};
  const run=(obs,x)=>p.simulateOnce(obs,c,
    enemyForecast([{...ship,x}],20,p.dt,'hold',own),{horizonSeconds:20}).terminalThreatRisk;
  const far=run(setup(),17),near=run(setup(),5);
  assert.ok(near>far*5);
  const obs1=setup(),obs2=setup();
  assert.deepEqual([run(obs1,17),run(obs1,5)],[far,near]);
  assert.deepEqual([run(obs2,5),run(obs2,17)],[near,far]);
});
test('Latouche 459 and 506: higher raw output on the BB does not cancel a productive cruiser finish',()=>{
  const held={combo:{target:'39178'},earlyBeamSeconds:0,maxDualBeamRun:0,collision:0,torpedoHits:0,
    firstUseful:3,closeTorpedoExposureSeconds:0,risk:18,terminalThreatRisk:10,coverCost:.6,
    effectiveOutput:1.5,score:3};
  const other={...held,combo:{target:'39176'},risk:12,effectiveOutput:2.2,coverCost:.4,score:4};
  const ranking=[{id:'39178',value:1.0424},{id:'39176',value:.4687}];
  assert.equal(compareSameFlank([held,other],'39178',{ranking}).selected,'39178');
  assert.equal(compareSameFlank([held,other],'39178',{finishing:'39178'}).selected,'39178');
  for(const adverse of [{earlyBeamSeconds:8},{firstUseful:null}]){
    assert.equal(compareSameFlank([{...held,...adverse},other],'39178',{ranking,finishing:'39178'}).selected,'39176');
  }
});
test('far right and near right at frame 922, and its port mirror, return the near ship',()=>{
  for(const sign of [1,-1]){
    const visibleEnemies=[['near',4281284304,8.48,50,21547,69800,162,12],
      ['far',4181669328,12.28,38,51534,79450,122,15]].map(([id,parameterId,r,b,hpAbsolute,maxHpObserved,h,speed])=>({
      id,parameterId,...point(r,b*sign),h:(sign*h+360)%360,speed,hpAbsolute,maxHpObserved,
      healthFraction:hpAbsolute/maxHpObserved,yaw:0,observedAt:470,
      policy:{source:'offline',version:1,effectiveRangeKm:20,advantageRangeKm:9,closePressure:.5,
        speedUpperKnots:45,turnRateUpperDegS:3,accelerationUpperKnotsS:1,torpedoThreatBoundDeclared:false}}));
    const layout={...map,frame:'centered_east_north_km',calibrationId:'test'};
    const input={schema:1,build:catalog.build,ownParameterId:4074714928,units:'km_degrees_knots_game_seconds',
      battleId:'test',sequence:922,gameClock:470,map:layout,own,healthFraction:.56,mainRangeKm:19.8,
      secondaryRangeKm:11.95,mainAmmo:'AP',bank:seedBank(model,38*sign,470),bankObservedAt:470,
      applied:{gear:own.gear,rudder:0},visibleEnemies,confirmedRemovedIds:[],
      commitment:{battleId:'test',gear:4,side:sign,angle:35,mode:'track',target:'far'},
      mountBindingVerified:true,navigationClearanceKnown:true,modelScopeValidated:true,
      lineLayout:{spawn:own,teamOrigin:own,objectives:[],enemyRoster:['near','far']},
      publicMap:{...layout,mapName:'test',source:'synthetic',obstacles:[],searchWaypoints:[{x:0,n:5}]}};
    const r=new DirectorFoundation(model,catalog).prepare(input,470);
    assert.equal(r.execution.fireTarget,'near');
    assert.equal(r.tactical.side,sign);
    assert.equal(r.strategy.engagementLine.sameFlankReview.alternatives.length,2);
  }
});

const {sternContact}=require('../wows_autopilot/sustained_tactics.js');
const {BattleDirector}=require('../wows_autopilot/battle_director.js');
function chase(range=12.9,pursuit=20,speed=27){
  const e={...enemy('trailing',range,140,40000),h:320,speed:pursuit};
  const obs={own:{...own,speed},now:600,mainRangeKm:19.8,secondaryRangeKm:12.5,enemies:[e],
    bank:seedBank(model,140,600),applied:{gear:4,rudder:0},engagementLine:{},healthFraction:.45};
  return {e,obs};
}
test('range reserve accounts for pursuit, heading, range and own response time',()=>{
  const {e,obs}=chase();
  const window=sternContact(obs,e,21);
  assert.ok(window&&window.projected>12.5);
  assert.equal(sternContact({...obs,secondaryRangeKnown:false},e,21),null);
  assert.equal(sternContact(obs,{...e,h:140},21),null);
  assert.equal(sternContact(obs,{...e,visible:false},21),null);
  assert.equal(sternContact(obs,{...e,...point(7,140)},21),null);
  const fast=chase(11.9,34,18);
  assert.equal(sternContact(fast.obs,fast.e,21),null);
  assert.ok(sternContact({...obs,secondaryRangeKm:10},e,21).inside<window.inside);
});
test('shore geometry does not discard stern pursuit speeds, even during a separate evasion',()=>{
  const {e,obs}=chase(),p=new SustainedPlanner(model);
  obs.lineSearch={chosen:e.id,stern:sternContact(obs,e,21)};
  obs.terrainGap=s=>.7+s.n*.7;
  assert.equal(p.openWaterGearFloor(obs),2);
  const gears=p.candidates(obs,{}).filter(c=>c.angle===140&&c.side===1).map(c=>c.gear);
  for(const gear of [2,3,4])assert.ok(gears.includes(gear));
  assert.equal(p.openWaterGearFloor({...obs,terrainGap:()=>.7}),2);
  assert.equal(p.openWaterGearFloor({...obs,torpedoes:[{}]}),2);
  assert.equal(p.openWaterGearFloor({...obs,lineSearch:null}),2);
  const fixed={...obs,terrainGap:()=>.7};
  const choices=p.candidates(fixed,{}).filter(c=>c.angle===140&&c.side===1);
  assert.deepEqual([...new Set(choices.map(c=>Math.max(c.gear,p.openWaterGearFloor(fixed))))].sort(),[2,3,4]);
});
test('a receding target already beyond secondary range reopens speed search',()=>{
  const lineLayout={spawn:own,teamOrigin:own,objectives:[],enemyRoster:['trailing']};
  const d=new DirectorFoundation(model,catalog),geo={...map,calibrationId:'test',frame:'centered_east_north_km'};
  const {e,obs}=chase();
  const p={schema:1,build:catalog.build,ownParameterId:4074714928,units:'km_degrees_knots_game_seconds',
    battleId:'kite',sequence:1,gameClock:600,map:geo,own:obs.own,healthFraction:.45,mainRangeKm:19.8,
    secondaryRangeKm:12.5,mainAmmo:'AP',bank:obs.bank,bankObservedAt:600,applied:obs.applied,confirmedRemovedIds:[],
    visibleEnemies:[{id:e.id,parameterId:4076811984,x:e.x,n:e.n,h:e.h,speed:e.speed,yaw:0,healthFraction:.7,
      observedAt:600,policy:{source:'offline',version:1,effectiveRangeKm:20,advantageRangeKm:9,
      closePressure:.5,speedUpperKnots:45,turnRateUpperDegS:3,accelerationUpperKnotsS:1,torpedoThreatBoundDeclared:false}}],
    commitment:{battleId:'kite',gear:4,side:1,angle:140,mode:'track',target:e.id},
    mountBindingVerified:true,navigationClearanceKnown:true,modelScopeValidated:true,lineLayout,
    publicMap:{...geo,mapName:'test',source:'synthetic',obstacles:[],searchWaypoints:[{x:0,n:5}]}};
  const r=d.prepare(p,600);
  assert.equal(r.execution.fireTarget,e.id);
  assert.ok(r.strategy.engagementLine.sternContact);
  assert.ok([2,3].includes(r.tactical.gear));
  assert.equal(r.tactical.side,1);
  assert.ok(r.tactical.angle>90);
});
test('forward balance can keep a partial arc without losing the near threat',()=>{
  const near=enemy('near',8.5,50,21500),far=enemy('far',12.3,38,51000);
  const d=new BattleDirector(model,{...map,obstacles:[],searchWaypoints:[{x:0,n:1}]});
  const obs={own,now:470,enemies:[near,far],bank:seedBank(model,38),applied:{gear:4,rudder:0},
    healthFraction:.56};
  const decision={combo:{target:'far',side:1,mode:'track',angle:35,gear:4},strategy:{engagementLine:{}}};
  d.balanceForwardCourse(obs,decision,{x:0,n:8});
  const check=decision.strategy.forwardCourseReview;
  assert.ok(check&&check.selectedExposure<check.priorExposure);
  assert.equal(decision.combo.target,'far');
  assert.ok(decision.combo.heading>0);
});

test('search surviving contacts across empty lanes until each fix is visited',()=>{
  const line=new EngagementLine({spawn:own,teamOrigin:own,objectives:[],enemyRoster:['gone','a','b']},map);
  const a={...enemy('a',9,90,8000),visible:false,lastSeenAge:60};
  const b={...enemy('b',15,270,17000),visible:false,lastSeenAge:70};
  line.seen.add('a');line.seen.add('b');
  const review=(now,seen,enemies=[a,b])=>line.review({own,now,enemies,confirmedRemovedIds:['gone'],
    mainRangeKm:19.8,secondaryRangeKm:12.5,bank:[]},new Set(seen));
  const first=review(500,[]);
  assert.equal(first.destination.sourceTarget,'a');
  assert.equal(first.goal,'search_current_line');
  assert.deepEqual(first.fireCandidates,[]);
  assert.equal(review(502,[],[b,a]).searchContact,'a');
  assert.equal(review(510,['a']).destination.sourceTarget,'b');
  assert.equal(review(515,[],[{...a,visible:true},b]).searchContact,null);
});
