/* Exercise actual runner firing events, plus gate boundaries. No native input. */
const fs=require('node:fs'),assert=require('node:assert/strict');
const {run,scenarios,salvoGate}=require('./rehearse_spawn_engagements.cjs');
const {seedBank}=require('../wows_autopilot/sustained_tactics.js');
const {model}=JSON.parse(fs.readFileSync('output/board-planner-input.json','utf8'));
const scene=structuredClone(scenarios().find(s=>s.id==='chase-left-36'));
scene.id='salvo-policy-fixture';scene.title='Static synthetic firing-readiness fixture';scene.duration=12;
scene.own={id:'own',kind:'Battleship',x:0,n:0,h:0,speed:0};scene.destination={x:0,n:0};
Object.assign(scene.enemies[0],{x:6,n:0,h:0,speed:0,spotRange:20});
const target=scene.enemies[0].id;
const combo={target,side:1,mode:'heading',heading:0,gear:0};
function initialBank(delay=10){const b=seedBank(model,90);b[0].readyAt=delay;b[1].readyAt=delay;return b;}
function execute(policy,delay=10){return run(scene,{initialBank:initialBank(delay),salvoPolicy:policy,
  onDecision:(obs,d)=>({...d,combo, strategy:{...d.strategy,withholdMainForEmergency:false}})});}
const fired=r=>r.events.filter(e=>e.kind==='synthetic_salvo');
let checks=0;const check=f=>{f();checks++;};
check(()=>{
  const shared=salvoGate(initialBank(),90,0,combo),legacy=salvoGate(initialBank(),90,0,combo,{policy:'legacy'});
  assert.equal(shared.barrels,4);assert.equal(shared.canFire,true);assert.equal(legacy.canFire,false);
});
check(()=>{
  const gate=salvoGate(initialBank(2),90,0,combo);assert.equal(gate.canFire,false);assert.equal(gate.briefWait,true);
  assert.equal(salvoGate(initialBank(2),90,2,combo).barrels,8);assert.equal(salvoGate(initialBank(2),90,2,combo).canFire,true);
});
const shared=execute('shared'),legacy=execute('legacy'),scheduled=execute(t=>t<5?'legacy':'shared');
check(()=>{
  assert.deepEqual(fired(shared).map(e=>[e.t,e.barrels]),[[0,4],[10,4]]);
  assert.deepEqual(fired(legacy).map(e=>[e.t,e.barrels]),[[10,8]]);
  assert(fired(shared).every(e=>e.salvoPolicy==='shared'));
  assert(fired(legacy).every(e=>e.salvoPolicy==='legacy'));
});
check(()=>{
  const brief=execute('shared',2);assert.deepEqual(fired(brief).map(e=>[e.t,e.barrels]),[[2,8]]);
});
check(()=>{
  assert.deepEqual(fired(scheduled).map(e=>[e.t,e.barrels]),[[5,4],[10,4]]);
  assert.equal(scheduled.salvoPolicy,'scheduled');
});
check(()=>{
  const implicit=execute(undefined);assert.equal(implicit.salvoPolicy,'shared');
  assert.deepEqual(fired(implicit),fired(shared));
});
check(()=>{
  assert.equal(salvoGate(initialBank(),90,0,combo,{inRange:false}).canFire,false);
  assert.equal(salvoGate(initialBank(),90,0,combo,{sectorFits:false}).canFire,false);
  assert.throws(()=>execute('invalid'),/salvo policy/);
});
check(()=>{
  const b=initialBank();b[2].reloadSeconds=5;b[3].reloadSeconds=5;
  const r=run({...scene,duration:6},{initialBank:b,salvoPolicy:'shared',
    onDecision:(obs,d)=>({...d,combo,strategy:{...d.strategy,withholdMainForEmergency:false}})});
  assert.deepEqual(fired(r).map(e=>[e.t,e.barrels]),[[0,4],[5,4]]);
});
const report={passed:checks,clientInputs:0,shared:fired(shared),legacy:fired(legacy),scheduled:fired(scheduled),
  scope:'Actual spawn-runner ready/traverse/reload firing-event policy; not real client click semantics or damage validation.'};
fs.writeFileSync('output/spawn-salvo-policy-checks.json',JSON.stringify(report,null,2));
console.log(JSON.stringify({passed:checks,sharedSalvos:fired(shared).map(e=>[e.t,e.barrels]),legacySalvos:fired(legacy).map(e=>[e.t,e.barrels]),clientInputs:0}));
