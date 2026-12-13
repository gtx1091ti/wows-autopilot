/* Recorded opening proposals plus explicit synthetic urgent exceptions. No IO. */
const fs=require('node:fs'),assert=require('node:assert/strict'),crypto=require('node:crypto');
const {DirectorFoundation}=require('./director_training_worker.cjs');
const {BattleDirector}=require('../wows_autopilot/battle_director.js');
const {loadSurfaceShipCatalog}=require('../wows_autopilot/surface_ship_catalog.js');
const {seedBank}=require('../wows_autopilot/sustained_tactics.js');
const {model}=JSON.parse(fs.readFileSync('output/board-planner-input.json','utf8'));
const recorded=JSON.parse(fs.readFileSync('output/opening-departure/recorded-packets.json','utf8'));
const catalog=loadSurfaceShipCatalog(),checks=[],evidence=[];
const check=(name,fn)=>{fn();checks.push({name,passed:true});};
const clone=x=>structuredClone(x);
function compact(p,result){return {sequence:p.sequence,recordedGear:p.own.gear,recordedSpeed:p.own.speed,
  visible:p.visibleEnemies.map(e=>e.id),mode:result.strategy.mode,target:result.tactical.target,
  side:result.tactical.side,angle:result.tactical.angle,control:result.execution.steeringProposal,
  departure:result.strategy.openingDeparture,reloadReason:result.strategy.reloadHullCycle?.reason};}
function replay(packets){
  const adapter=new DirectorFoundation(model,catalog);let previous=null;const rows=[];
  for(const raw of packets){const p=clone(raw);if(previous)p.commitment=previous;
    const result=adapter.prepare(p,p.gameClock);previous={...result.tactical,battleId:p.battleId};rows.push(compact(p,result));}
  return rows;
}
const map={widthKm:36,heightKm:36,obstacles:[],searchWaypoints:[{x:0,n:0}]};
function fixture(){
  const director=new BattleDirector(model,map,{navigationIntervalSeconds:1});
  const own=director.planner.motion.initial({x:0,n:-10,h:0,speed:0});
  const obs={now:100,own,bank:seedBank(model,38,127),applied:{gear:0,rudder:0,navigationWait:1},
    enemies:[],commitment:null,healthFraction:1,duelStrength:1,mainRangeKm:16};return {director,obs};
}
function enemy(id,kind,b,d,speed=0){return {id,kind,x:Math.sin(b*Math.PI/180)*d,n:-10+Math.cos(b*Math.PI/180)*d,
  h:180+b,speed,yaw:0,active:true,visible:true,hp:100,
  profile:{main:kind==='Battleship'?1.2:.35,brawl:kind==='Destroyer'?4:.5,closeRange:kind==='Destroyer'?8:9,
    range:25,maxSpeed:45,maxTurn:3,maxAcceleration:2,torpedoCapable:kind==='Destroyer',opportunity:1,
    binding:{kind,baseHealth:kind==='Destroyer'?17900:97200}}};}

check('recorded first accepted proposals42 and44 request propulsion not parked rudder-only control',()=>{
  const rows=replay(recorded.from_actual_handoff.slice(0,2));evidence.push({case:'actual_handoff42_44',rows});
  for(const row of rows){
    assert.equal(row.control.gear,4);assert.equal(row.recordedGear,0);assert.equal(row.recordedSpeed,0);
    assert.equal(row.side,1);assert.equal(row.target,'38658');assert.equal(row.mode,'opening_engagement');
    assert.equal(row.reloadReason,'departure_must_establish_motion_before_reload_posture_cycle');
    assert(row.departure.selected.path.expectedTravelKm>.2);assert(row.departure.selected.path.expectedSpeedKnots>8.5);
  }
});
check('journal sequence1 can depart before an enemy or camera target exists',()=>{
  const rows=replay(recorded.from_battle_start.slice(0,1));evidence.push({case:'recorded_no_enemy_start',rows});
  assert.equal(rows[0].sequence,1);assert.equal(rows[0].control.gear,4);assert.equal(rows[0].target,null);
});
check('the first actually visible Yamato alone does not create a stopping commitment',()=>{
  const raw=recorded.from_battle_start.find(p=>p.visibleEnemies.length===1);
  const rows=replay([raw]);evidence.push({case:'first_visible_yamato',rows});
  assert.equal(rows[0].control.gear,4);assert.equal(rows[0].mode,'opening_engagement');
  assert.equal(rows[0].target,'38659');assert(rows[0].departure.selected.path.expectedTravelKm>.2);
});
check('real acceleration and turning follow the requested departure controls in the model',()=>{
  const {director,obs}=fixture();obs.enemies=[enemy('A','Battleship',38,13)];
  obs.commitment={target:'A',side:1,mode:'track',angle:38,gear:0};const first=director.decide(obs);
  assert.equal(first.combo.gear,4);let own=clone(obs.own),applied=clone(obs.applied);
  for(let t=0;t<16;t+=.5)own=director.planner.advance(own,applied,obs.enemies,first.combo,.5,director.planner.motion,obs.now+t);
  const travel=Math.hypot(own.x-obs.own.x,own.n-obs.own.n);
  assert(travel>.2);assert(own.speed>8.5);assert.equal(applied.gear,4);
  evidence.push({case:'synthetic_command_rollout',target:first.combo.target,side:first.combo.side,initialSpeed:0,
    finalSpeed:own.speed,travelKm:travel,finalControls:applied,notAnObservedCounterfactual:true});
});
check('actual nearby fast torpedo approach may override departure, without manufacturing a launch',()=>{
  const {director,obs}=fixture();obs.enemies=[enemy('D','Destroyer',10,1.5,42)];
  obs.commitment={target:'D',side:1,mode:'track',angle:38,gear:0};const result=director.decide(obs);
  assert.notEqual(result.strategy.mode,'opening_engagement');
  assert.equal(result.strategy.openingDeparture.status,'tactical_or_path_exception');
  assert(result.strategy.urgentContact);evidence.push({case:'close_torpedo_exception',combo:result.combo,strategy:result.strategy.mode,departure:result.strategy.openingDeparture});
});
check('two nearby crossing battleship lanes do not get a blanket full-ahead opening override',()=>{
  const {director,obs}=fixture();obs.enemies=[enemy('A','Battleship',0,7),enemy('B','Battleship',90,7)];
  obs.commitment={target:'A',side:1,mode:'track',angle:38,gear:0};const result=director.decide(obs);
  assert.notEqual(result.strategy.mode,'opening_engagement');assert.equal(result.strategy.openingDeparture.feasibleFullSpeedRelationships,0);
  evidence.push({case:'crossfire_exception',combo:result.combo,departure:result.strategy.openingDeparture});
});
check('an imminent obstacle rejects a direct engagement launch and leaves the route guard in charge',()=>{
  const {director,obs}=fixture();director.map.obstacles=[{x:.3,n:-9.2,radiusKm:.55}];
  obs.enemies=[enemy('A','Battleship',38,13)];obs.commitment={target:'A',side:1,mode:'track',angle:38,gear:0};
  const result=director.decide(obs);assert.equal(result.strategy.openingDeparture.feasibleFullSpeedRelationships,0);
  assert.notEqual(result.strategy.mode,'opening_engagement');
  evidence.push({case:'obstacle_exception',combo:result.combo,navigationGuard:result.strategy.navigationGuard,departure:result.strategy.openingDeparture});
});
check('later deliberate tactical stopping does not reset the completed departure lifecycle',()=>{
  const {director,obs}=fixture();obs.own=director.planner.motion.initial({x:0,n:-10,h:0,speed:20});obs.applied.gear=3;
  director.decide(obs);assert.equal(director.departureEstablished,true);
  obs.own=director.planner.motion.initial({x:0,n:-8,h:0,speed:0});obs.applied.gear=0;obs.now++;
  obs.enemies=[enemy('A','Battleship',38,9)];obs.commitment={target:'A',side:1,mode:'track',angle:38,gear:0};
  const result=director.decide(obs);assert.equal(result.strategy.openingDeparture.active,false);
  assert.equal(result.strategy.openingDeparture.established,true);
});

const fullReplay=replay(recorded.from_battle_start);evidence.push({case:'immutable_full_journal_intent_replay',rows:fullReplay,
  limitation:'Only proposals are counterfactual. Recorded own positions and controls stay stopped; later reactions are not a claimed alternative battle trajectory.'});
const files=['wows_autopilot/battle_director.js','wows_autopilot/sustained_tactics.js','tools/director_training_worker.cjs',
  'tools/check_opening_departure.cjs','tools/export_opening_departure_replay.py','output/opening-departure/recorded-packets.json'];
const report={passed:true,checks,gameInputs:0,evidence,
  sourceHashes:Object.fromEntries(files.map(p=>[p,crypto.createHash('sha256').update(fs.readFileSync(p)).digest('hex')]))};
fs.writeFileSync('output/opening-departure/checks.json',JSON.stringify(report,null,2));
console.log(JSON.stringify({passed:true,checks:checks.length,fullJournalProposals:fullReplay.length,gameInputs:0}));
