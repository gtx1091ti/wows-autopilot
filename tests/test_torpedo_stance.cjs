// Torpedo stance on predicted target motion (user rules 2026-12-13).
const assert=require('node:assert');
const {targetPredictor,interceptFrom,torpedoAttackCandidates,oceanTrainingTorpedoField}=require('../wows_autopilot/battle_director.js');
const {K}=require('../wows_autopilot/sustained_tactics.js');
const enemy=(motion,extra={})=>({id:'7',x:0,n:4,h:90,active:true,visible:true,kind:'Battleship',hpAbsolute:60000,
  policy:{speedUpperKnots:33,accelerationUpperKnotsS:2},motionEstimate:{speedIsMeasured:true,...motion},...extra});

// Stopped hull: no drift, heading is the observed hull heading (not atan2(0,0)=0).
let p=targetPredictor(enemy({eastKmPerSecond:0,northKmPerSecond:0,headingDeg:90}));
assert.deepStrictEqual(p.positionAt(30),{x:0,n:4});
assert.strictEqual(p.headingAt(10),90);

// Constant turn: the predicted track bends; straight-line lead is wrong by several degrees.
const v=25*K;
const turning=enemy({eastKmPerSecond:v,northKmPerSecond:0,headingDeg:90,turnRateDegS:.6,turnRateSpanSeconds:8,turnRateResidualDeg:1});
const straight=enemy({eastKmPerSecond:v,northKmPerSecond:0,headingDeg:90});
const a=interceptFrom({x:0,n:0},targetPredictor(turning)),b=interceptFrom({x:0,n:0},targetPredictor(straight));
assert.ok(Math.hypot(a.point.x-b.point.x,a.point.n-b.point.n)>.2,'turn moves the intercept');

// Acceleration is bounded by the hull envelope and the speed cap.
p=targetPredictor(enemy({eastKmPerSecond:5*K,northKmPerSecond:0,headingDeg:90,accelerationKmS2:50*K,accelerationSpanSeconds:5}));
const moved=p.positionAt(60).x;
assert.ok(moved<=33*K*60+1e-9&&moved>5*K*60,'accelerates, but never beyond the speed cap');

// A later launch solves against the later target position.
const later=interceptFrom({x:0,n:0},targetPredictor(straight),10);
assert.ok(later.point.x>b.point.x);

// Nearly sunk hulls are not torpedo candidates.
const field=oceanTrainingTorpedoField({mapName:'IDS_SPACES/00_CO_OCEAN',widthKm:36,heightKm:36,
  calibrationId:'13699633/Ocean/36km/static-grid-and-recorded-scale'});
const own={x:0,n:0,h:0};
// Neighbors: long and recent courses diverge BEFORE the observed reversal.
// No future positions are provided to the planner.
{
  const measured={eastKmPerSecond:.01883,northKmPerSecond:.03792,headingDeg:20.47,
    turnRateDegS:-2.74,turnRateSpanSeconds:9.7,turnRateResidualDeg:1.35,
    course:{spanSeconds:19.8,turnRateDegS:-3.175},accelerationKmS2:.00241,accelerationSpanSeconds:5.6};
  function decide(m) {
    return torpedoAttackCandidates(own,[enemy(m,{x:.54,n:-3.85})],field,[1,3],4251337520,{1:own,3:own});
  }
  const uncertain=decide(measured);
  assert.strictEqual(uncertain.reviewed[0].turnUncertain,true);
  assert.deepStrictEqual(uncertain.candidates,[]);
  const sparse=decide({...measured,turnRateDegS:-2.879,course:{spanSeconds:18.3,turnRateDegS:-3.165}});
  assert.strictEqual(sparse.reviewed[0].turnUncertain,true);
  assert.deepStrictEqual(sparse.candidates,[]);
  assert.deepStrictEqual(decide({...measured,turnRateDegS:-3.16}).candidates,['7']);
  assert.deepStrictEqual(decide({...measured,turnRateDegS:-3.175}).candidates,['7']);
  assert.deepStrictEqual(decide({...measured,turnRateDegS:0,course:{turnRateDegS:0}}).candidates,['7']);
}
const low=torpedoAttackCandidates(own,[enemy({eastKmPerSecond:0,northKmPerSecond:0,headingDeg:90},{hpAbsolute:9000,x:3,n:0})],field,[1,3],4251337520,{1:{x:0,n:0},3:{x:0,n:0}});
assert.strictEqual(low.reviewed.length,0);
console.log('torpedo stance ok');

// Stance iteration: hull rolled forward, both launchers re-solved against the moving target.
{
  const {BattleDirector,torpedoPosture}=require('../wows_autopilot/battle_director.js');
  const wrap=a=>((a%360)+360)%360,signed=a=>((a+540)%360)-180;
  const fake={planner:{motion:null,advance:(own,applied,enemies,combo,dt)=>{
    const step=Math.max(-3*dt,Math.min(3*dt,signed(combo.heading-own.h))),h=wrap(own.h+step),v=20*K;
    return {...own,h,x:own.x+v*dt*Math.sin(h*Math.PI/180),n:own.n+v*dt*Math.cos(h*Math.PI/180)};}}};
  fake.torpedoFutureStance=BattleDirector.prototype.torpedoFutureStance;
  const target=enemy({eastKmPerSecond:-20*K,northKmPerSecond:0,headingDeg:270,turnRateDegS:.5,turnRateSpanSeconds:8,turnRateResidualDeg:1},{x:3.5,n:.5});
  const pred=targetPredictor(target);
  const own={x:0,n:0,h:60,speed:20};
  const origins={1:{x:.02,n:.03},3:{x:.025,n:-.04}};
  const paths=[1,3].map(index=>{const hit=interceptFrom(origins[index],pred);return {index,origin:origins[index],
    track:{mapBearingDeg:hit.mapBearingDeg,point:hit.point,seconds:hit.seconds},spread:{clearCount:4}};});
  const review={id:'7',side:'starboard',launcherPaths:paths};
  review.posture=torpedoPosture(own,review);
  assert.ok(Math.abs(review.posture.hullTurnDeg)>1,'bow too close to the line: a turn is needed');
  const obs={own,applied:{gear:4,rudder:0},enemies:[target],now:0};
  const now=fake.torpedoFutureStance(obs,{mode:'heading',heading:own.h,gear:4},review,pred,field,8);
  assert.strictEqual(now.feasible,false,'holding course never gives both launchers');
  const result=BattleDirector.prototype.torpedoStanceHeading.call(fake,obs,review,pred,field,{mode:'heading',heading:own.h,gear:4});
  const after=fake.torpedoFutureStance(obs,{mode:'heading',heading:result.heading,gear:4},review,pred,field,10);
  assert.ok(after.firstFeasibleSeconds!==null,'the iterated stance becomes fireable');
  const hold=after.samples.filter(v=>v.t>=after.firstFeasibleSeconds);
  assert.ok(hold.slice(0,5).every(v=>v.ok),'and stays fireable for the firing window');
  console.log('stance iteration ok',result.heading.toFixed(1),'first',after.firstFeasibleSeconds);
}

// Second salvo only after every running torpedo can no longer reach the target (user 2026-12-13).
{
  const {ownTorpedoMayHit}=require('../wows_autopilot/battle_director.js');
  const target={x:0,n:4,baseSpeedKnots:27,policy:{speedUpperKnots:45}};
  const v=.13427;
  assert.ok(ownTorpedoMayHit({x:0,n:0,vx:null,vn:null},target),'unknown velocity counts as running');
  assert.ok(ownTorpedoMayHit({x:0,n:1,vx:0,vn:v},target),'heading at the target');
  assert.ok(ownTorpedoMayHit({x:.5,n:3,vx:0,vn:v},target),'a near miss the target could still steer into');
  assert.ok(!ownTorpedoMayHit({x:0,n:5,vx:0,vn:v},target),'already passed the target: it cannot catch up');
  assert.ok(!ownTorpedoMayHit({x:6,n:0,vx:0,vn:v},target),'running far wide');
  const low=torpedoAttackCandidates({x:0,n:0,h:90},[enemy({eastKmPerSecond:0,northKmPerSecond:0,headingDeg:90},{x:3,n:0})],field,[1,3],4251337520,{1:{x:0,n:0},3:{x:0,n:0}},
    [{x:1,n:0,vx:v,vn:0}]);
  assert.deepStrictEqual(low.salvoInFlight,[{id:'7',runningTorpedoes:1}]);
  assert.strictEqual(low.candidates.length,0,'no new entry');
  assert.strictEqual(low.reviewed[0]?.runningTorpedoes,1,'the running salvo keeps its review');
  console.log('salvo in flight ok');
}

// Cross-side stance (user 2026-12-13): facing side reloading, opposite side ready.
{
  const {torpedoPosture}=require('../wows_autopilot/battle_director.js');
  const path=(index,b)=>({index,track:{mapBearingDeg:b},spread:{clearCount:4}});
  // Target 60 deg to starboard; port launchers must bear: the bow swings through the line (92 deg right)
  let p=torpedoPosture({h:0},{id:'7',side:'port',launcherPaths:[path(0,60),path(2,60)]});
  assert.ok(Math.abs(p.hullTurnDeg-92)<1e-9,`bow swing ${p.hullTurnDeg}`);
  // Target 130 deg to starboard: the stern swing is shorter (left 93... vs right 162)
  p=torpedoPosture({h:0},{id:'7',side:'port',launcherPaths:[path(0,130),path(2,130)]});
  assert.ok(p.hullTurnDeg<0&&Math.abs(p.hullTurnDeg+(360-130-143))<1e-9,`stern swing ${p.hullTurnDeg}`);
  // Same-side behaviour unchanged
  p=torpedoPosture({h:0},{id:'7',side:'starboard',launcherPaths:[path(1,20),path(3,20)]});
  assert.ok(Math.abs(p.hullTurnDeg+12)<1e-9);
  p=torpedoPosture({h:0},{id:'7',side:'starboard',launcherPaths:[path(1,90),path(3,90)]});
  assert.strictEqual(p.hullTurnDeg,0);
  const c=torpedoAttackCandidates({x:0,n:0,h:0},[enemy({eastKmPerSecond:0,northKmPerSecond:0,headingDeg:90},{x:3,n:0})],field,[0,2],4251337520,{0:{x:0,n:0},2:{x:0,n:0}});
  assert.strictEqual(c.reviewed[0].side,'port');assert.strictEqual(c.reviewed[0].crossSide,true);
  assert.deepStrictEqual(c.reviewed[0].sideLaunchers,[0,2]);
  const busy=torpedoAttackCandidates({x:0,n:0,h:0},[enemy({eastKmPerSecond:0,northKmPerSecond:0,headingDeg:90},{x:3,n:0})],field,[0,2],4251337520,{0:{x:0,n:0},2:{x:0,n:0}},[{x:1,n:0,vx:.13427,vn:0}]);
  assert.strictEqual(busy.reviewed[0].crossSide,false,'no turn while a running torpedo may hit');
  console.log('cross side ok');
}
{
  const {torpedoPosture}=require('../wows_autopilot/battle_director.js');
  const path=(index,b)=>({index,track:{mapBearingDeg:b},spread:{clearCount:4}});
  // Tie region: target 125 deg to starboard, port side: right 157 vs left 88 -> left; a right turn under way stays right
  // only when it is no more than 45 deg longer.
  const r=torpedoPosture({h:0},{id:'7',side:'port',launcherPaths:[path(0,100),path(2,100)]});
  const kept=torpedoPosture({h:0},{id:'7',side:'port',launcherPaths:[path(0,100),path(2,100)]},1);
  assert.ok(r.hullTurnDeg<0&&kept.hullTurnDeg>0&&Math.abs(kept.hullTurnDeg)<=Math.abs(r.hullTurnDeg)+45,`${r.hullTurnDeg} ${kept.hullTurnDeg}`);
  const far=torpedoPosture({h:0},{id:'7',side:'port',launcherPaths:[path(0,140),path(2,140)]},1);
  assert.ok(far.hullTurnDeg<0,'a much shorter other way still wins');
  console.log('turn direction kept ok');
}
