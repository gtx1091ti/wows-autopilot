'use strict';
const assert=require('node:assert/strict');
const test=require('node:test');
const {engagementTrim,BattleDirector}=require('../wows_autopilot/battle_director.js');
const {model}=require('../output/board-planner-input.json');
const enemy=(id,a,km)=>({id,active:true,visible:true,kind:'Battleship',profile:{range:18},
  x:Math.sin(a*Math.PI/180)*km,n:Math.cos(a*Math.PI/180)*km});
function fixture(speed=17,gear=2,ready=26){
  const combo={mode:'track',side:-1,target:'A',angle:38,gear};
  const obs={own:{h:0,x:0,n:0,speed},now:100,enemies:[enemy('A',-37,5.4),enemy('B',-18,4.7)],
    bank:model.mounts.map(()=>({available:true,readyAt:100+ready}))};
  return {combo,obs};
}

test('slow posture reduces the worst same-side exposure without changing gear or target',()=>{
  for(const gear of [0,1,2]){
    const {combo,obs}=fixture(gear===0?0:17,gear,0);
    const a=engagementTrim(obs,combo,model);
    assert.equal(a.gear,gear);assert.equal(a.target,'A');assert.equal(a.side,-1);
    assert.ok(a.activeAngle<37&&a.activeAngle>=31);
    assert.ok(a.projectedExposure<a.initialExposure);
    assert.equal(combo.angle,38);
    obs.own.h=355;
    assert.equal(engagementTrim(obs,combo,model).reason,'slow_hold');
  }
});
test('balanced threats hold; the same rules mirror to starboard',()=>{
  const {combo,obs}=fixture();
  obs.enemies[1]=enemy('B',37,5);
  assert.equal(engagementTrim(obs,combo,model).heading,0);
  combo.side=1;obs.enemies=[enemy('A',37,5)];
  assert.equal(engagementTrim(obs,combo,model).heading,4);
  obs.enemies=[enemy('A',37,17)];
  assert.equal(engagementTrim(obs,combo,model),null);
});
test('fast pursuit tucks between reloads, respects validated cycles and returns only as far as needed',()=>{
  const {combo,obs}=fixture(34,4);
  obs.enemies.length=1;
  const tuck=engagementTrim(obs,combo,model);
  assert.equal(tuck.reason,'pursuit_tuck');assert.equal(tuck.activeAngle,34);
  obs.bank[0].readyAt=obs.now;
  const ready=engagementTrim(obs,combo,model);
  assert.equal(ready.reason,'pursuit_ready');
  assert.ok(ready.activeAngle>=tuck.activeAngle&&ready.activeAngle<combo.angle);
  assert.equal(engagementTrim(obs,{...combo,reloadHull:{kind:'cycle'}},model),null);
  assert.equal(engagementTrim(obs,{...combo,mode:'route'},model),null);
});
test('slot follows the existing stance under a changing arc, only on a checked trajectory',()=>{
  const {obs,combo}=fixture();obs.torpedoViewTarget='A';
  const review={id:'A',side:'port',posture:{hullTurnDeg:0}};
  const d={combo,strategy:{}};
  const director={clearTrim:()=>true,torpedoFutureStance:()=>({samples:[
    {arcMargin:2,restore:0},{arcMargin:-1,restore:-6}]})};
  const update=()=>BattleDirector.prototype.adjustTorpedoStance.call(director,obs,d,review,{},null);
  update();assert.equal(d.steeringCombo.heading,5);assert.equal(d.steeringCombo.gear,2);
  assert.equal(d.strategy.torpedoPostureHull.tracking,true);assert.equal(combo.mode,'track');
  delete d.steeringCombo;director.clearTrim=()=>false;update();assert.equal(d.steeringCombo,undefined);
  director.clearTrim=()=>true;review.posture.evasiveNavigation=true;update();assert.equal(d.steeringCombo,undefined);
});
