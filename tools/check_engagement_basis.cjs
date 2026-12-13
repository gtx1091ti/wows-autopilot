/* Synthetic behavioral counterexamples. No client input or claims of game safety.
   Geometry, firing side and target form one engagement relationship. */
const fs=require('node:fs'),assert=require('node:assert/strict');
const {SustainedPlanner,seedBank,enemyForecast,comboKey}=require('../wows_autopilot/sustained_tactics.js');
const {model}=JSON.parse(fs.readFileSync('output/board-planner-input.json','utf8'));
const rad=a=>a*Math.PI/180;
function enemy(id,bearing,range,heading,speed,kind='Cruiser'){
  return {id,x:Math.sin(rad(bearing))*range,n:Math.cos(rad(bearing))*range,h:heading,speed,yaw:0,
    kind,visible:true,active:true,hp:100,profile:{main:kind==='Battleship'?2:.3,
      brawl:kind==='Destroyer'?4:.3,closeRange:7,range:26,torpedoCapable:kind==='Destroyer',
      maxSpeed:40,maxTurn:2,maxAcceleration:.5,opportunity:1,
      binding:{kind,baseHealth:kind==='Destroyer'?20000:80000}}};
}
function scenario(id,{bbBearing=null,pursuit=false,kite=false,mirror=false}={}){
  let enemies=pursuit?[enemy('D',40,6,0,30,'Destroyer')]:kite?[enemy('D',40,6.5,180,30,'Destroyer')]:
    [enemy('A',40,10,220,20),enemy('D',310,6.5,130,30,'Destroyer')];
  if(bbBearing!==null)enemies.push(enemy('BB',bbBearing,8,(bbBearing+180)%360,20,'Battleship'));
  const planner=new SustainedPlanner(model,{horizon:70,motionFactors:[1]});
  const own=planner.motion.initial({x:0,n:0,h:kite?180:0,speed:pursuit?34:26});
  const commitment={target:pursuit||kite?'D':'A',side:kite?-1:1,angle:kite?140:40,mode:'track',gear:4};
  if(mirror){for(const e of enemies){e.x=-e.x;e.h=(360-e.h)%360;}own.h=(360-own.h)%360;commitment.side*=-1;}
  const obs={now:0,own,enemies,bank:seedBank(model,commitment.side*commitment.angle),applied:{gear:4,rudder:0},
    commitment,healthFraction:.8,duelStrength:1,bounds:24,mainRangeKm:16};
  const decision=planner.decide(obs);
  return {id,planner,obs,decision};
}
const outputs=[],checks=[];
function verify(label,fn){try{fn();checks.push({label,passed:true});}catch(e){checks.push({label,passed:false,error:e.message});}}
function collect(row){
  outputs.push({id:row.id,own:row.obs.own,enemies:row.obs.enemies,commitment:row.obs.commitment,
    combo:row.decision.combo,strategy:row.decision.strategy,
    forecast:{geometryCost:row.decision.forecast.geometryCost,collision:row.decision.forecast.collision,
      initialTargetDistance:row.decision.forecast.initialTargetDistance,terminalTargetDistance:row.decision.forecast.terminalTargetDistance,
      firstUseful:row.decision.forecast.firstUseful},top:row.decision.top});
  return row;
}
const blocked=collect(scenario('approaching-dd-third-party-bb',{bbBearing:330}));
const open=collect(scenario('approaching-dd-without-bb'));
const sameSide=collect(scenario('respond-dd-without-opening-to-bb',{bbBearing:40}));
const pursue=collect(scenario('withdrawing-dd-open-pursuit',{pursuit:true}));
const trap=collect(scenario('withdrawing-dd-pursuit-with-cross-angle',{pursuit:true,bbBearing:310}));
const kite=collect(scenario('kiting-own-dd-closes-inside-seven',{kite:true}));
const mirrored=collect(scenario('mirrored-third-party-bb',{bbBearing:330,mirror:true}));

verify('all decisions expose the linked engagement and retain all threats',()=>{
  for(const row of outputs){const b=row.strategy.engagementBasis;
    assert.deepEqual(b.order,['joint_posture_firing_side_target','distance_ship_capability_processing_time','tactical_speed_and_steering']);
    assert.equal(b.target,row.combo.target);assert.equal(b.side,row.combo.side);
    assert.equal(b.allKnownThreatsRetained,true);assert.equal(b.exactSafetyProven,false);
    assert(b.geometryEligible<=b.considered);assert(b.geometryEligible>0);
  }
});
verify('a nearby approaching DD does not override the joint relationship with a third-party battleship',()=>{
  const d=blocked.decision;
  assert.equal(d.strategy.requestedThreat,'D');
  // The DD may remain a valid target from a DIFFERENT posture. The rejected
  // behavior is opening the vulnerable flank just to bring that DD to bear.
  const opening={target:'D',side:1,angle:38,mode:'track',gear:4};
  const unsafe=blocked.planner.simulate(blocked.obs,opening,
    enemyForecast(blocked.obs.enemies,blocked.planner.horizon,blocked.planner.dt,'hold',blocked.obs.own));
  assert.notEqual(comboKey(d.combo),comboKey(opening));
  assert(d.strategy.engagementBasis.selectedGeometryCost<unsafe.geometryCost);
  assert.equal(d.strategy.threatResponseDeferredByEngagementBasis,d.combo.target!=='D');
  assert(d.searchScope.targetIds.length>1);
  assert.equal(d.searchScope.threatsRetained,blocked.obs.enemies.length);
});
verify('removing the third-party battleship removes its geometry constraint while retaining the DD',()=>{
  assert.equal(open.decision.combo.target,'D');
  assert.equal(open.decision.strategy.threatResponseDeferredByEngagementBasis,false);
  // Total geometry cost now also covers the DD's approach. Removing the BB
  // removes BB exposure/crossfire, not the remaining craft's maneuver risk.
  assert.equal(open.decision.forecast.broadsideExposureSeconds,0);
  assert.equal(open.decision.forecast.crossfireSeconds,0);
});
verify('responding to DD need not force the main battery onto the opposite side',()=>{
  const d=sameSide.decision;
  assert.equal(d.combo.side,sameSide.obs.commitment.side);
  assert.notEqual(comboKey(d.combo),comboKey({target:'D',side:1,angle:38,mode:'track',gear:4}));
  const unsafe=sameSide.planner.simulate(sameSide.obs,{target:'D',side:1,angle:38,mode:'track',gear:4},
    enemyForecast(sameSide.obs.enemies,sameSide.planner.horizon,sameSide.planner.dt,'hold',sameSide.obs.own));
  assert(d.forecast.geometryCost<unsafe.geometryCost);
});
verify('a withdrawing DD without intervention can be pursued with sustained same-side fire',()=>{
  const d=pursue.decision;
  assert.equal(d.combo.target,'D');assert.equal(d.combo.side,1);assert.equal(d.combo.gear,4);
  assert(d.forecast.terminalTargetDistance<d.forecast.initialTargetDistance,
    'A pursuit label with a full-speed retreat is not pursuit.');
});
verify('adding a threatening cross angle can reject full-speed pursuit without requiring a stop',()=>{
  const d=trap.decision;
  assert(!(d.combo.target==='D'&&d.combo.mode==='track'&&d.combo.angle<90&&d.combo.gear===4));
  assert(d.strategy.engagementBasis.geometryEligible<d.strategy.engagementBasis.considered);
});
verify('a DD closing inside seven km does not alone destroy our existing kiting advantage',()=>{
  const d=kite.decision;
  assert.equal(d.combo.target,'D');assert.equal(d.combo.side,-1);
  assert(!['emergency_evade','evade_torpedo_approach'].includes(d.strategy.mode));
  assert(d.combo.mode==='escape'||d.combo.mode==='track'&&d.combo.angle>90||d.combo.mode==='heading');
});
verify('stable kiting is not declared an effective approach threat solely from radial closure',()=>{
  const threat=kite.decision.strategy.threatAssessments.find(a=>a.id==='D');
  assert(threat.closingKmPerSecond>0);
  assert.equal(threat.kitingCompatible,true,
    'This fixture must be recognized as our existing same-side kiting relation.');
  assert.equal(threat.effectiveApproachThreat,false,
    'Closing range alone must not supersede the intact kiting relationship.');
});
const report={schema:1,synthetic:true,damageParametersCalibrated:false,clientInputs:0,
  limitations:['Passing does not prove a kill, torpedo evasion or physical game safety.',
    'Retaining the DD as target does not imply that the main battery can respond before the relationship breaks.'],
  checked:checks.length,passed:checks.filter(c=>c.passed).length,checks,cases:outputs};
fs.writeFileSync('output/engagement-basis-checks.json',JSON.stringify(report,null,2));
console.log(JSON.stringify({passed:report.passed,checked:report.checked,checks},null,2));
if(report.passed!==report.checked)process.exitCode=1;
