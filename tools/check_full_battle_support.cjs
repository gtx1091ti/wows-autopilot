const assert=require('node:assert/strict');
const {FullBattleEnvironment,scenarios}=require('../wows_autopilot/full_battle_environment.js');
const {shouldUseRepair}=require('../wows_autopilot/repair_party_model.js');
const scene=structuredClone(scenarios()[0]),prototype=scenarios()[1].enemies.find(e=>e.kind==='Cruiser');
scene.own={...scene.own,x:0,n:0,h:0,speed:0,maxHealth:10000};
scene.enemies=[{...structuredClone(prototype),id:'C',x:6,n:0,speed:0,cruiseSpeed:0,route:[{x:6,n:0}]}];
const env=new FullBattleEnvironment(scene,{incomingEnabled:true,repair:{charges:2,durationSeconds:10,cooldownSeconds:20,healPerUsage:2000}});
let commands=0;
for(let i=0;i<160&&env.battleStatus==='active';i++){
  const observed=env.observe(scene.own),use=shouldUseRepair(observed,10000);
  if(use)commands++;
  env.step(.5,scene.own,{consumables:use?[{kind:'repair',id:'repair-'+i}]:[]});
}
const report=env.stateForReport(),damage=report.events.filter(e=>e.kind==='own_damage').reduce((n,e)=>n+e.damage,0);
const recovered=report.events.filter(e=>e.kind==='own_repair_recovered').reduce((n,e)=>n+e.amount,0);
assert(commands>0&&commands<=2);assert.equal(report.repair.activations,commands);assert(recovered>0&&recovered<=4000);
assert(Math.abs(report.ownHealth-(10000-damage+recovered))<1e-6);
assert(Math.abs(recovered-report.repair.totalHealed)<1e-6);
const uses=report.events.filter(e=>e.kind==='repair_activated');if(uses.length>1)assert(uses[1].t-uses[0].t>=30);
assert(!report.events.some(e=>e.kind==='repair_request_rejected'));
console.log(JSON.stringify({passed:7,commands,recovered,battleStatus:report.battleStatus,clientInputs:0}));
