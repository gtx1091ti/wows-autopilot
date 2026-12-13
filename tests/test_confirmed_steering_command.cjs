const test=require('node:test'),assert=require('node:assert/strict');
const {model}=require('../output/board-planner-input.json');
const catalog=require('../output/tactical-ship-catalog.json');
const {create}=require('../wows_autopilot/board_planner.js');
const {seedBank}=require('../wows_autopilot/sustained_tactics.js');
const {DecisionFoundation}=require('../wows_autopilot/decision_foundation.js');
const {BattleDirector}=require('../wows_autopilot/battle_director.js');

test('execution uses the confirmed helm notch while the physical rudder is still travelling',()=>{
  const foundation=new DecisionFoundation(model,catalog);
  const own=create(model).initial({x:0,n:0,h:0,speed:25});
  const packet={schema:1,build:'13699633',ownParameterId:4074714928,units:'km_degrees_knots_game_seconds',
    battleId:'offline',sequence:1,gameClock:100,map:{frame:'centered_east_north_km',calibrationId:'fixture',widthKm:36,heightKm:48},
    own,healthFraction:1,mainRangeKm:16,bank:seedBank(model,40,100),bankObservedAt:100,applied:{gear:own.gear,rudder:2},
    visibleEnemies:[],confirmedRemovedIds:[],commitment:null,mountBindingVerified:true,navigationClearanceKnown:true,modelScopeValidated:true};
  foundation.prepare(packet,100);
  let received;
  const director={shoreRelease:{active:[]},planner:{command:(_own,_enemies,combo,_now,applied)=>{
    received=applied;
    return {gear:combo.gear,rudder:applied?.rudder??0};
  }}};
  foundation.planner.command=BattleDirector.prototype.command.bind(director);
  const order=foundation.prepare({...packet,sequence:2,gameClock:100.5,bankObservedAt:100.5},100.5);
  assert.deepEqual(received,packet.applied);
  assert.equal(order.execution.steeringProposal.rudder,2);
});
