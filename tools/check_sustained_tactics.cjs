const assert=require('node:assert/strict'),fs=require('node:fs');
const {scenarios,run,publicEnemies,model}=require('./rehearse_sustained.cjs');
const {SustainedPlanner,seedBank,bearing,pressure,destination,enemyForecast}=require('../wows_autopilot/sustained_tactics.js');
const all=scenarios(),base=all.find(s=>s.id==='stable');let checks=0;
function check(fn){fn();checks++;}
check(()=>{const m={base:180,sector:[-147,147]};assert.equal(destination(m,-40,-140),140);});
check(()=>{const m={base:180,sector:[0,0]};assert.equal(destination(m,-40,-140),-220);});
check(()=>{
  const p=new SustainedPlanner(model),own=p.motion.initial(base.own),bank=seedBank(model,bearing(own,base.enemies[1])-own.h);
  const obs={now:0,own,bank,enemies:publicEnemies(base.enemies),applied:{gear:3,rudder:0},commitment:base.initial,
    healthFraction:.8,duelStrength:1,bounds:24};const before=JSON.stringify(obs);
  const d=p.decide(obs);assert.equal(JSON.stringify(obs),before);assert.equal(d.combo.target,'B');assert.equal(d.combo.side,1);assert.equal(d.execute,false);
});
check(()=>{
  const a=structuredClone(base),b=structuredClone(base);a.events=[{at:60,id:'C',heading:214}];b.events=[{at:90,id:'B',heading:100}];
  const ra=run(a,'adaptive',{duration:25}),rb=run(b,'adaptive',{duration:25});assert.deepEqual(ra.rows,rb.rows);assert.deepEqual(ra.decisions,rb.decisions);
});
check(()=>{
  const memory=new Map(),truth=structuredClone(base.enemies);
  publicEnemies(truth,memory,0);const old=memory.get('B');truth[1].visible=false;truth[1].x+=100;truth[1].h=90;
  const hidden=publicEnemies(truth,memory,10).find(e=>e.id==='B');assert.equal(hidden.x,old.x);assert.equal(hidden.h,old.h);assert(hidden.uncertainty>0);
  const before=JSON.stringify(hidden),predicted=enemyForecast([hidden],20,.5,'hold').at(-1)[0];
  assert.equal(JSON.stringify(hidden),before);assert.equal(predicted.visible,false);assert(predicted.hypothesis);
  assert(predicted.reachableRadius>hidden.uncertainty);
});
check(()=>{const truth=structuredClone(base.enemies);truth[2].revealed=false;assert.equal(publicEnemies(truth,new Map(),0).length,2);});
check(()=>{
  const own={x:0,n:0,h:0},enemy=structuredClone(base.enemies[0]);Object.assign(enemy,{x:8,n:0,kind:'Cruiser'});
  assert(pressure(own,[enemy]).total>0);enemy.profile.main*=3;assert(pressure(own,[enemy]).total>2);
});
check(()=>{
  const m=structuredClone(base.enemies[1]);m.hp=1;
  assert(enemyForecast([m],100,.5,'hold').every(row=>row[0].active));
});
const report=JSON.parse(fs.readFileSync('output/sustained-rehearsal.json','utf8'));
const get=id=>report.results.find(c=>c.scene.id===id);
check(()=>{const r=get('stable').policies[0];assert.equal(r.summary.combinationChanges,0);assert.equal(r.summary.fullCount,7);});
check(()=>{const r=get('turn-far').policies;assert(r[0].summary.pressureIntegral<r[1].summary.pressureIntegral);assert.equal(r[0].summary.sideSwitches,0);});
check(()=>{const r=get('turn-near').policies;assert(r[0].summary.pressureIntegral<r[1].summary.pressureIntegral*.7);assert(r[0].events.some(e=>e.kind==='strategy'&&e.label==='prevent_intervention'));});
check(()=>{const a=get('turn-far').policies[0].summary,b=get('mirror').policies[0].summary;assert(Math.abs(a.pressureIntegral-b.pressureIntegral)<1e-7);assert(Math.abs(a.position.x+b.position.x)<1e-7);});
check(()=>{
  const a=get('weak-confirmed').policies[0],b=get('weak-missed').policies[0];assert.deepEqual(a.summary.confirmedRemoved,['B']);assert.deepEqual(b.summary.confirmedRemoved,[]);
  const at=a.events.find(e=>e.kind==='confirmed_removed').t;
  assert(a.decisions.filter(d=>d.t<at).every(d=>d.combo.target==='B'));
});
check(()=>{
  const r=get('target-lost').policies[0];assert(!r.events.some(e=>e.kind==='salvo'&&e.target==='B'&&e.t>=50&&e.t<90));
  const rows=r.rows.filter(x=>x.t>=50&&x.t<90).map(x=>x.enemies.find(e=>e.id==='B'));
  assert(rows.every(x=>x.x===rows[0].x&&x.n===rows[0].n&&x.visible===false));
});
check(()=>{const r=get('reinforcement').policies[0];assert(r.rows.filter(x=>x.t<70).every(x=>!x.enemies.some(e=>e.id==='D')));assert(r.rows.some(x=>x.t>=70&&x.enemies.some(e=>e.id==='D')));});
check(()=>{for(const id of ['one-opponent','two-opponents','five-opponents','eight-opponents','eight-active']){const c=get(id);assert(c.policies[0].summary.shotCount>0);assert(c.policies[0].decisions.every(d=>c.scene.enemies.some(e=>e.id===d.combo.target)));}});
check(()=>{
  const p=new SustainedPlanner(model),own=p.motion.initial(base.own);
  const d=p.decide({now:0,own,enemies:[],bank:seedBank(model,40),applied:{gear:3,rudder:0},commitment:base.initial,healthFraction:1,bounds:24});
  assert.equal(d.combo.target,null);assert.equal(d.strategy.mode,'no_contact');assert.equal(d.execute,false);
});
check(()=>{for(const c of report.results)for(const p of c.policies){assert.equal(p.summary.gameInputs,0);assert(p.rows.every(r=>[r.own.x,r.own.n,r.own.h,r.pressure].every(Number.isFinite)));}});
check(()=>{
  const r=get('target-lost').policies[0];assert(r.summary.fullCount>=6);assert(r.summary.pressureIntegral<78.7);
  assert(r.decisions.some(d=>d.strategy.mode==='hold_engagement_relation'));
});
check(()=>{
  const ordinary=get('target-lost').policies[0],rush=get('hidden-rush').policies[0];
  for(const r of ordinary.rows.filter(r=>r.t<90)){
    const q=rush.rows.find(q=>q.t===r.t);assert.deepEqual(r.own,q.own);assert.deepEqual(r.combo,q.combo);
  }
  assert(rush.decisions.some(d=>d.t>=90&&d.strategy.mode!=='hold_engagement_relation'));
});
check(()=>{
  const strong=get('hidden-strong').policies[0];assert(strong.decisions.some(d=>d.t>=5&&d.t<55&&d.strategy.mode!=='hold_engagement_relation'));
  assert(!strong.events.some(e=>e.kind==='salvo'&&e.target==='B'&&e.t>=5&&e.t<55));
});
check(()=>{
  const r=get('mount-damaged').policies[0];assert(r.events.some(e=>e.kind==='salvo'&&e.t>60&&e.barrels===6));
  assert(!r.events.some(e=>e.kind==='salvo'&&e.t>=60&&e.barrels>6));
});
check(()=>{
  const r=get('reentry').policies[0];assert(r.decisions.some(d=>d.strategy.mode==='find_productive_engagement'));
  assert(r.summary.shotCount>0);assert.equal(r.summary.termination,null);
  assert.equal(get('reentry').policies[1].summary.termination.reason,'map_boundary');
});
check(()=>{
  for(const c of report.results)for(const d of c.policies[0].decisions){
    if(d.strategy.predictionHorizon)assert(d.strategy.predictionHorizon>=Math.min(150,d.strategy.reorganizationReserve+27));
  }
});
check(()=>{
  const r=get('one-opponent').policies[0];assert.equal(r.summary.combinationChanges,0);assert.equal(r.summary.fullCount,7);
});
check(()=>{
  const p=new SustainedPlanner(model),own=p.motion.initial(base.own),enemies=publicEnemies(base.enemies);
  for(let i=0;i<13;i++)enemies.push({...structuredClone(enemies[0]),id:'extra-'+i,x:18+i*.1,n:18});
  const d=p.decide({now:0,own,enemies,bank:seedBank(model,40),applied:{gear:3,rudder:0},commitment:null,healthFraction:.8,duelStrength:1,bounds:24});
  assert(d.searchScope.pruningApplied||d.searchScope.targetIds.length<=1);assert(d.searchScope.targetIds.length<=4);assert.equal(d.searchScope.threatsRetained,16);
  // Four bounded target choices, two sides and two attack postures, all six
  // telegraphs; plus two heading-target choices and at most five headings.
  // Three existing-commitment variants may be added before deduplication.
  const candidateLimit=4*2*2*6+2*5*6+3;
  assert(d.alternativeCount<=candidateLimit);
});
fs.writeFileSync('output/sustained-checks.json',JSON.stringify({passed:checks,scenarioCount:report.results.length,policiesPerScenario:3,clientInputs:0},null,2));
console.log(JSON.stringify({passed:checks,scenarios:report.results.length}));
