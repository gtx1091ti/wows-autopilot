'use strict';
const test=require('node:test'),assert=require('node:assert/strict');
const {pacedApproach}=require('../wows_autopilot/engagement_course');
const {combatProfile}=require('../wows_autopilot/fleet_weapons');
const {BattleDirector}=require('../wows_autopilot/battle_director');
const {model}=require('../output/board-planner-input.json');
function situation(shipId=3539908432){
  const own={x:0,n:0,h:0,speed:29};
  const target={x:-3,n:11,h:180,speed:18,id:'A',visible:true,active:true,kind:'Cruiser',profile:{range:15}};
  const bb=(x,id)=>({x,n:12.9,h:180,speed:27,id,visible:true,active:true,
    kind:'Battleship',profile:{range:20},incomingReviewed:true});
  const left=bb(-5,'L'),right=bb(5,'R');
  const obs={own,enemies:[left,right,target],combatProfile:combatProfile(shipId),
    secondaryRangeKm:12.5,secondaryRangeKnown:true,mainRangeKm:20,healthFraction:.8,
    lineOfFire:{mainClear:()=>true,secondaryClear:()=>true},incomingForecast:()=>true};
  const w={rivals:['L','R'],target:target.id,front:true,match:2,restore:6,
    cruise:43,pacedClosure:37,sustainedSecondaryRangeKm:12.5,phase:'guard'};
  const base={combo:{target:'A',mode:'track',side:-1,gear:2,angle:32},
    minClear:1.4,terminalShip:{x:0,n:1,h:0,speed:22},terminalPosition:{x:0,n:1},terminalHeading:0,
    collision:0,torpedoRisk:0,bbExposure:0,rangedExposure:0,exposedSeconds:0};
  return {left,right,target,base,obs,w,check:()=>pacedApproach(obs,w,target,base)};
}
test('Neighbors 233: the secondary approach survives the later mobility pass on both ship classes',()=>{
  for(const shipId of [3539908432,3676223216,3760109296,4074714928,3319740208,4284429648]){
    const {target,base,obs,w,check}=situation(shipId);
    assert.deepEqual(check()?.closing,['L','R']);
    const d=new BattleDirector(model,{widthKm:42,heightKm:42,obstacles:[]});
    d.navigationRollout=(o,c)=>({...base,combo:c});
    const strategy={engagementWindow:w,phase:'battle',mode:'sustain_duel',
      engagementLine:{phase:'battle',engagementSubject:target.id,principalTargetId:target.id},
      incomingReview:{checks:[{reachable:true,blocked:false}]}};
    const decision={strategy,combo:base.combo};
    d.preserveMobileFire(obs,decision,{x:0,n:4});
    assert.equal(decision.strategy.mobileFireReview?.reason,'keep_moving_inside_secondary_range');
    assert.equal(decision.combo.gear,2);
    // An ordinary single-side chase still takes the higher gear.
    w.rivals=['L'];obs.enemies.splice(1,1);
    d.preserveMobileFire(obs,decision,{x:0,n:4});
    assert.equal(decision.combo.gear,4);
  }
});
test('a common heading, a fading source or an observed reload does not create a closing fork',()=>{
  for(const extra of [{x:-4.7},{visible:false},{active:false},{incomingBlocked:true},{h:0,speed:42},
    {fireCycle:{guardIn:20}},{profile:{range:10}},{profile:{range:20,binding:{mainBatteryAvailable:false}}}]){
    const {right,check}=situation();
    Object.assign(right,extra);
    assert.equal(check(),null);
  }
  const {obs,check}=situation();
  obs.incomingForecast=e=>e.id!=='R';
  assert.equal(check(),null);
});
test('the same approach is checked against both flanks whichever cruiser is under the sights',()=>{
  const {obs,target,w,base,check}=situation();
  const original=check();
  const other={...target,id:'B',x:3};obs.enemies.push(other);
  const alternate=pacedApproach(obs,{...w,target:'B'},other,{...base,combo:{...base.combo,target:'B',side:1}});
  assert.deepEqual(original.closing,alternate.closing);
  assert.equal(original.originalGear,alternate.originalGear);
});
test('no protection for a stopped, blocked or unsafe course or a different solver',()=>{
  for(const change of [
    q=>{q.base.combo.gear=0;},q=>{q.base.terminalShip.speed=5;},q=>{q.base.collision=1;},
    q=>{q.base.torpedoRisk=.1;},q=>{q.base.flightExposure=.1;},q=>{q.base.freedom='pinned';},
    q=>{q.obs.torpedoCourse={blocking:true};},q=>{q.w.match=4;},q=>{q.w.pacedClosure=-4;},
    q=>{q.w.front=false;},q=>{q.w.target='B';},q=>{q.w.sustainedSecondaryRangeKm=10;},
    q=>{q.obs.secondaryRangeKnown=false;},q=>{q.obs.lineOfFire.secondaryClear=p=>p.n===0;},
    q=>{q.target.h=0;q.target.speed=70;},q=>{q.obs.combatProfile={solver:'other'};}
  ]){
    const q=situation();change(q);assert.equal(q.check(),null);
  }
});

const {arrivalArc}=require('../wows_autopilot/engagement_course');
function crossing(){
  const {obs,left,right}=situation();
  obs.now=2;obs.bank=[{readyAt:25},{readyAt:20}];obs.executionFeedback={mainShot:{at:1,target:'A'}};
  const batteries=[left,right],hull={axis:.22,beam:.03};
  Object.assign(left,{x:0,n:11,h:90,speed:0});
  Object.assign(right,{x:8,n:7,speed:0,fireCycle:{guardIn:30}});
  obs.incomingReview={checks:batteries.map(e=>({id:e.id,km:11,flight:5,clear:true,reachable:true}))};
  const arc={incoming:()=>({clear:true})};
  const poses=Array.from({length:33},(_,i)=>[0,0,i===10?70:4]);
  return {obs,left,right,applied:()=>arrivalArc(obs,batteries,arc,hull),poses,arc};
}
test('an enemy release before cover is checked against the pose at arrival even when our aim changes',()=>{
  const {obs,applied,poses,left,arc}=crossing();
  assert.equal(applied()(poses),70);
  obs.executionFeedback.mainShot.target='another';
  assert.equal(applied()(poses),70);
  left.fireCycle={guardIn:2};
  assert.equal(applied()(poses),4);
  // A source that has to wait for reload cannot use the earlier shot.
  left.fireCycle={guardIn:30};assert.equal(applied(),null);
  left.fireCycle=null;
  arc.incoming=()=>({clear:false});
  assert.equal(applied()(poses),0);
});
test('only a real incoming ray keeps its exposure through masking and a target change',()=>{
  const {obs,applied,poses}=crossing();
  for(const q of obs.incomingReview.checks)q.clear=false;
  assert.equal(applied(),null);
  const shell={source:'L',x:0,n:0,ux:0,un:1};
  obs.impacts=new Map([[10,[shell]]]);
  assert.equal(applied()(poses),70);
  shell.x=2;
  assert.ok(applied()(poses)<.01);
  obs.impacts.clear();assert.equal(applied(),null);
});
test('a loaded partial battery, an urgent torpedo track and a single quiet flank keep their existing owners',()=>{
  for(const mutate of [
    q=>{q.obs.bank[1].readyAt=2;}, q=>{q.obs.bank[0].readyAt=null;},
    q=>{q.obs.executionFeedback.mainShot=null;},q=>{q.obs.torpedoCourse={blocking:true};},
    q=>{q.obs.secondaryRangeKnown=false;},q=>{q.obs.combatProfile={solver:'other'};},
    q=>{q.right.x=1;}, q=>{q.obs.incomingReview.checks[0].clear=false;}
  ]){
    const q=crossing();mutate(q);assert.equal(q.applied(),null);
  }
});
