'use strict';
const test=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs');
const {enemyForecast,SustainedPlanner,seedBank,K}=require('../wows_autopilot/sustained_tactics.js');
const {bindProfile}=require('../wows_autopilot/decision_foundation.js');
const {loadSurfaceShipCatalog}=require('../wows_autopilot/surface_ship_catalog.js');
const catalog=loadSurfaceShipCatalog();
const {model}=JSON.parse(fs.readFileSync('output/board-planner-input.json','utf8'));
const policy={source:'navigation-test',version:1,effectiveRangeKm:20,advantageRangeKm:9,
  closePressure:.5,speedUpperKnots:45,turnRateUpperDegS:3,accelerationUpperKnotsS:2,torpedoThreatBoundDeclared:true};
const profile=bindProfile(catalog,4181669328,policy);
const unseen={id:'lost',profile,active:true,visible:false,speed:0,yaw:0,x:0,n:.25,h:0,
  lastSpeed:0,lastSeenAge:42,hp:100,kind:'Battleship'};
const own={x:0,n:0,h:0};
test('Faroe frame 1357: lost observation retains reach envelope without cruising at the rejection threshold',()=>{
  const last={...unseen,x:3.4069747924804688,n:-5.746819496154785,h:86.20381068454176,
    lastSpeed:5.74854580269699,lastSeenAge:42.41755580622703};
  const snapshot=structuredClone(last);
  const v=enemyForecast([last],21,.5,'approach',{x:3.38858916,n:-.34271895})[41][0];
  assert.equal(v.forecastSpeed,29);
  assert.equal(v.profile.maxSpeed,45);
  assert.ok(v.lastSeenRadiusKm>5);
  assert.equal(v.visible,false);
  assert.deepEqual(last,snapshot);
});
test('approach uses each catalog speed without confusing it with policy limits',()=>{
  const kinds=new Set();
  for(const ship of Object.values(catalog.ships)){
    const p=bindProfile(catalog,ship.parameter_id,policy);
    const v=enemyForecast([{...unseen,profile:p}],0,.5,'approach',own)[0][0];
    assert.equal(v.forecastSpeed,Math.min(ship.base_speed_knots,45));
    kinds.add(ship.kind);
  }
  assert.equal(kinds.size,4);
});
test('a measured speed above nominal stays valid. Hold, visible and unbound forecasts retain semantics',()=>{
  const project=(patch,branch='approach')=>enemyForecast([{...unseen,...patch}],2,.5,branch,own).at(-1)[0];
  assert.equal(project({lastSpeed:33}).forecastSpeed,33);
  assert.equal(project({lastSpeed:11},'hold').forecastSpeed,11);
  assert.equal(project({profile:{...profile,baseSpeedKnots:null}}).forecastSpeed,45);
  assert.equal(project({visible:true,speed:30}).forecastSpeed,undefined);
  assert.equal(project({lastSeenAge:0}).forecastSpeed,4);
});
function simulate(enemies,obstacles=[]){
  const planner=new SustainedPlanner(model,{horizon:2,adaptiveHorizon:false,motionFactors:[1]});
  const boat=planner.motion.initial({...own,speed:0});
  const obs={own:boat,applied:{gear:boat.gear,rudder:0},now:0,bank:seedBank(model,0),
    enemies,bounds:20,healthFraction:.8,obstacles};
  return planner.simulate(obs,{mode:'heading',heading:0,target:null,side:1,gear:0},
    enemyForecast(enemies,2,.5,'hold',boat),{horizonSeconds:2});
}
test('stale centre overlap remains uncertain risk, while recent and visible overlaps stay hard',()=>{
  const stale=simulate([unseen]);
  assert.equal(stale.collision,0);
  assert.ok(stale.uncertainContactSeconds>0&&stale.uncertainContactSeconds<2);
  assert.ok(stale.risk>=stale.uncertainContactSeconds);
  for(const patch of [{lastSeenAge:1},{visible:true}]){
    const result=simulate([{...unseen,...patch}]);
    assert.equal(result.collision,2);
    assert.equal(result.uncertainContactSeconds,0);
  }
});
test('a stale contact cannot hide land or another hull at the same time',()=>{
  const visible={...unseen,id:'live',visible:true};
  for(const list of [[visible,unseen],[unseen,visible]])assert.equal(simulate(list).collision,2);
  assert.equal(simulate([unseen],[{x:0,n:0,radiusKm:.5}]).collision,2);
  assert.equal(simulate([{...unseen,active:false}]).uncertainContactSeconds,0);
  assert.ok(simulate([{...unseen,lastSeenAge:60}]).uncertainContactSeconds<simulate([unseen]).uncertainContactSeconds);
});
