/* Offline behavior tests for strategic lifecycle and input separation. */
const fs=require('node:fs'),assert=require('node:assert/strict');
const {DecisionFoundation}=require('../wows_autopilot/decision_foundation.js');
const {create}=require('../wows_autopilot/board_planner.js');
const {seedBank}=require('../wows_autopilot/sustained_tactics.js');
const {model}=JSON.parse(fs.readFileSync('output/board-planner-input.json','utf8'));
const catalog=JSON.parse(fs.readFileSync('output/tactical-ship-catalog.json','utf8'));
function packet(clock=100,sequence=1){
  const own=create(model).initial({x:0,n:0,h:0,speed:20});
  return {schema:1,build:'13699633',ownParameterId:4074714928,units:'km_degrees_knots_game_seconds',battleId:'strategic-test',sequence,gameClock:clock,
    map:{frame:'centered_east_north_km',calibrationId:'synthetic-open-water',widthKm:48,heightKm:48},own,healthFraction:.8,mainRangeKm:16,
    bank:seedBank(model,40,clock),bankObservedAt:clock,applied:{gear:own.gear,rudder:0},
    visibleEnemies:[],confirmedRemovedIds:[],commitment:null,
    mountBindingVerified:false,navigationClearanceKnown:false,modelScopeValidated:false};
}
function enemy(id,x,n,clock=100,parameterId=4276041424){
  return {id,parameterId,x,n,h:225,speed:20,yaw:0,healthFraction:.8,observedAt:clock,
    policy:{source:'explicit test assumptions',version:1,effectiveRangeKm:30,advantageRangeKm:7,closePressure:.5,
      mainMultiplier:.1,speedUpperKnots:45,turnRateUpperDegS:3,accelerationUpperKnotsS:2,torpedoThreatBoundDeclared:true}};
}
let checks=0;const check=f=>{f();checks++;};
check(()=>{
  const a=new DecisionFoundation(model,catalog),p=packet();p.navigationObjective={x:-8,n:6};
  const r=a.prepare(p,100);assert.equal(r.strategy.goal,'travel_to_contact_line');assert.equal(r.strategy.phase,'transit');
  assert.equal(r.execution.fireTarget,null);assert.equal(r.execution.steeringProposal.gear,4);
  assert.equal(r.execute,false);assert.equal(r.weaponReleaseAuthorized,false);
});
check(()=>{
  const a=new DecisionFoundation(model,catalog);
  for(const [i,d,expected] of [[0,20,'transit'],[1,13,'combat'],[2,16,'combat'],[3,19,'transit']]){
    const p=packet(100+i,i+1);p.visibleEnemies=[enemy('A',0,d,100+i)];
    const r=a.prepare(p,100+i);assert.equal(r.strategy.phase,expected);
    if(expected==='transit'){assert.equal(r.strategy.lockSide,false);assert.equal(r.strategy.lockTarget,false);}
  }
});
check(()=>{
  const a=new DecisionFoundation(model,catalog),p=packet();p.visibleEnemies=[enemy('A',5,9)];
  const r=a.prepare(p,100),next=packet(101,2);
  next.confirmedRemovedIds=['A'];next.commitment={...r.tactical,battleId:p.battleId};next.visibleEnemies=[enemy('B',6,9,101)];
  const r2=a.prepare(next,101);assert.equal(r2.tactical.target,'B');
  assert([null,'B'].includes(r2.execution.fireTarget));
  assert.equal(a.memory.has('A'),false);assert.notEqual(r2.strategy.focus,'A');
});
check(()=>{
  const a=new DecisionFoundation(model,catalog),p=packet();p.visibleEnemies=[enemy('A',5,9)];
  const r=a.prepare(p,100),next=packet(101,2);next.commitment={...r.tactical,battleId:p.battleId};
  const r2=a.prepare(next,101);assert.equal(r2.execution.fireTarget,null);assert.deepEqual(r2.diagnostics.missingContacts,['A']);
  assert(a.memory.has('A'));assert.equal(r2.weaponReleaseAuthorized,false);
});
check(()=>{
  const a=new DecisionFoundation(model,catalog),p=packet();p.bank=seedBank(model,45,100);
  p.visibleEnemies=[enemy('D',1.8/Math.sqrt(2),1.8/Math.sqrt(2),100,4282267344)];
  p.commitment={target:'D',side:1,mode:'track',angle:40,gear:3,battleId:p.battleId};
  const r=a.prepare(p,100);assert.equal(r.execution.fireTarget,'D');assert.equal(r.strategy.urgentContact,'D');
  assert.equal(r.strategy.mainResponseFeasible,true);assert.equal(r.strategy.killBeforeThreatGuaranteed,false);
  if(r.diagnostics.observedTargetInCommittedSector===false){
    assert.equal(r.diagnostics.emergencySectorException,true);
    assert.equal(r.diagnostics.mainHoldReason,null);
  }
});
check(()=>{
  const a=new DecisionFoundation(model,catalog),p=packet();p.bank=seedBank(model,45,100).map(b=>({...b,readyAt:190}));
  p.visibleEnemies=[enemy('D',1.8/Math.sqrt(2),1.8/Math.sqrt(2),100,4282267344)];
  p.commitment={target:'D',side:1,mode:'track',angle:40,gear:3,battleId:p.battleId};
  const r=a.prepare(p,100);assert.equal(r.execution.fireTarget,null);assert.equal(r.strategy.urgentContact,'D');
  assert.equal(r.strategy.withholdMainForEmergency,true);assert.equal(r.strategy.killBeforeThreatGuaranteed,false);
});
check(()=>{
  const a=new DecisionFoundation(model,catalog),p=packet();p.bank=seedBank(model,45,100);
  p.visibleEnemies=[enemy('D',1.8/Math.sqrt(2),1.8/Math.sqrt(2),100,4282267344),enemy('A',6,8)];
  p.commitment={target:'A',side:1,mode:'track',angle:40,gear:3,battleId:p.battleId};
  const r=a.prepare(p,100);
  // A ready battery already bears on the closing destroyer at 1.8 km.
  assert.equal(r.strategy.mainResponseFeasible,true);assert.equal(r.strategy.urgentContact,'D');
  assert.equal(r.execution.fireTarget,'D');assert.equal(r.strategy.forcedTarget,'D');
  assert.equal(r.strategy.withholdMainForEmergency,false);
});
check(()=>{
  const a=new DecisionFoundation(model,catalog),p=packet();p.bank=seedBank(model,45,100);
  const dd=enemy('D',-1.8/Math.sqrt(2),-1.8/Math.sqrt(2),100,4282267344);dd.h=45;
  p.visibleEnemies=[dd,enemy('A',6,8)];
  p.commitment={target:'A',side:1,mode:'track',angle:40,gear:3,battleId:p.battleId};
  const r=a.prepare(p,100);
  assert.equal(r.strategy.mainResponseFeasible,false);
  // Here the same destroyer approaches from astern; an unreachable main response
  // cannot authorize a shot at it. Steering is still required for the new threat.
  assert.equal(r.strategy.urgentContact,'D');assert.equal(r.strategy.mode,'evade_torpedo_approach');
  assert.equal(r.execution.fireTarget,null);assert.equal(r.strategy.forcedTarget,null);
});
fs.writeFileSync('output/foundation-strategic-mode-checks.json',JSON.stringify({passed:checks,clientInputs:0,physicalOutcomeVerified:false},null,2));
console.log(JSON.stringify({passed:checks,clientInputs:0}));
