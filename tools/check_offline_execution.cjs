/* Offline execution invariants, not live mouse or damage calibration tests. */
const fs=require('node:fs'),assert=require('node:assert/strict');
const {OfflineExecutor}=require('../wows_autopilot/offline_execution.js');
const {seedBank}=require('../wows_autopilot/sustained_tactics.js');
const {model}=JSON.parse(fs.readFileSync('output/board-planner-input.json','utf8'));
const checks=[],check=(name,f)=>{try{f();checks.push({name,passed:true});}catch(e){checks.push({name,passed:false,error:e.stack});}};
const enemy=(id='A',x=6,n=0)=>({id,x,n,h:0,speed:0,kind:'Battleship',active:true,visible:true,hpAbsolute:97200});
function actor(options={}){return new OfflineExecutor(model,{battleId:'offline-exec-check',own:{x:0,n:0,h:0,speed:0},initialGunRelativeDegrees:90,...options});}
function observation(a,enemies=[enemy()],sequence=0){return {battleId:a.battleId,sequence,now:a.clock,enemies,ownAlive:true};}
function intent(a,o,patch={}){return {battleId:a.battleId,sequence:o.sequence,issuedAt:o.now,expiresAt:o.now+1.5,
  mainTargetId:o.enemies.find(e=>e.visible&&e.active)?.id||null,firingSide:1,navigation:{gear:0,rudder:0},mainAmmo:'AP',allowMain:true,...patch};}
function ticks(a,duration,{enemies=[enemy()],patch={},renew=true,dt=.5,startSequence=0}={}){
  const events=[];let seq=startSequence;const end=a.clock+duration;
  while(a.clock<end-1e-8){const o=observation(a,typeof enemies==='function'?enemies(a.clock):enemies,seq++);
    if(renew)a.setIntent(intent(a,o,typeof patch==='function'?patch(a.clock):patch),o);
    const r=a.step(o,Math.min(dt,end-a.clock));events.push(...r.events);}
  return {events,seq,snapshot:a.snapshot()};
}

check('navigation changes one step no faster than one second and retains actual reverse inertia',()=>{
  const a=actor({own:{x:0,n:0,h:0,speed:30},applied:{gear:4,rudder:0}});
  const r=ticks(a,6,{patch:{mainTargetId:null,allowMain:false,navigation:{gear:-1,rudder:2}}});
  const nav=r.events.filter(e=>e.kind==='navigation_applied');
  assert.deepEqual(nav.slice(0,5).map(e=>e.applied.gear),[3,2,1,0,-1]);
  for(let i=1;i<nav.length;i++)assert(nav[i].at-nav[i-1].at>=1-1e-7);
  assert(a.own.speed>0,'reverse command must not instantly reverse hull velocity');
  assert.equal(a.applied.gear,-1);assert.equal(a.applied.rudder,1);
});
check('expired intent cannot issue further control changes or main salvos',()=>{
  const a=actor(),o=observation(a);a.setIntent(intent(a,o,{navigation:{gear:4,rudder:2},expiresAt:.5}),o);
  const r=ticks(a,4,{renew:false});
  assert.equal(r.events.filter(e=>e.kind==='navigation_applied').length,1);
  assert.equal(r.events.filter(e=>e.kind==='main_salvo').length,0);
  assert.equal(a.applied.gear,1);assert(a.own.speed>0,'expiration keeps already applied controls, not a fake stop');
});
check('ready aligned full battery produces one event and reloads each firing mount',()=>{
  const a=actor(),e=enemy(),before=JSON.stringify(e),r=ticks(a,2,{enemies:[e]});
  const shots=r.events.filter(e=>e.kind==='main_salvo');assert.equal(shots.length,1);
  assert.equal(shots[0].barrels,8);assert.equal(shots[0].mountIndices.length,4);
  assert(shots[0].arrivalAt>shots[0].at);assert(shots[0].assumedDamage>0);
  for(const b of a.bank)assert(Math.abs(b.readyAt-shots[0].at-27)<1e-7);
  assert.equal(JSON.stringify(e),before,'executor must not mutate target health');
  assert(!r.events.some(e=>e.kind==='main_impact_due'),'only environment queues impacts');
});
check('target switches preserve reload and cannot create a second free salvo',()=>{
  const a=actor(),r=ticks(a,2),readiness=a.bank.map(b=>b.readyAt);
  ticks(a,4,{enemies:[enemy('B')],startSequence:r.seq});
  assert.deepEqual(a.bank.map(b=>b.readyAt),readiness);assert.equal(a.stats.mainSalvos,1);
});
check('a full reload cycle is required before another simulated salvo',()=>{
  const a=actor(),r=ticks(a,31),s=r.events.filter(e=>e.kind==='main_salvo');
  assert.equal(s.length,2);assert(s[1].at-s[0].at>=27-1e-6);
});
check('disabled turrets do not stall the remaining useful battery',()=>{
  const bank=seedBank(model,90);bank[0].available=false;const a=actor({bank});
  const shot=ticks(a,2).events.find(e=>e.kind==='main_salvo');assert.equal(shot.barrels,6);assert(!shot.mountIndices.includes(0));
});
check('a single operational turret may fire its remaining barrels',()=>{
  const bank=seedBank(model,90);bank.forEach((b,i)=>b.available=i===2);const a=actor({bank});
  const shot=ticks(a,2).events.find(e=>e.kind==='main_salvo');assert.equal(shot.barrels,2);assert.deepEqual(shot.mountIndices,[2]);
});
check('unreachable aft turrets do not stall the forward firing arc',()=>{
  const a=actor({initialGunRelativeDegrees:0}),shot=ticks(a,2,{enemies:[enemy('A',0,6)]}).events.find(e=>e.kind==='main_salvo');
  assert.equal(shot.barrels,4);assert.deepEqual(shot.mountIndices,[2,3]);
});
check('brief readiness difference is combined without inventing instant reload',()=>{
  const bank=seedBank(model,90);bank[0].readyAt=1.8;const a=actor({bank});
  const shots=ticks(a,3).events.filter(e=>e.kind==='main_salvo');assert.equal(shots.length,1);
  assert(shots[0].at>=1.8-1e-7);assert.equal(shots[0].barrels,8);
});
check('a long partial reload does not withhold all otherwise ready guns',()=>{
  const bank=seedBank(model,90);bank[0].readyAt=20;const a=actor({bank});
  const shots=ticks(a,2).events.filter(e=>e.kind==='main_salvo');assert.equal(shots.length,1);assert.equal(shots[0].barrels,6);
  assert.equal(a.bank[0].readyAt,20);
});
check('turret slew is continuous and target change cannot snap to the new bearing',()=>{
  const a=actor({initialGunRelativeDegrees:40});const before=a.bank.map(b=>b.yaw);
  const r=ticks(a,.5);assert(!r.events.some(e=>e.kind==='main_salvo'));
  a.bank.forEach((b,i)=>assert(Math.abs(b.yaw-before[i])<=3+1e-7));
});
check('main release respects the committed side',()=>{
  const a=actor();assert.equal(ticks(a,2,{patch:{firingSide:-1}}).events.filter(e=>e.kind==='main_salvo').length,0);
});
check('navigation input interrupts final fire but stable controls recover',()=>{
  const a=actor(),r=ticks(a,4,{patch:{navigation:{gear:1,rudder:0}}});
  const shot=r.events.find(e=>e.kind==='main_salvo'),nav=r.events.find(e=>e.kind==='navigation_applied');
  assert(shot);assert(shot.at-nav.at>=.65-1e-7);
});
check('visibility loss invalidates a prepared target before fire',()=>{
  const a=actor(),o=observation(a);a.setIntent(intent(a,o),o);a.step(o,.5);
  const next=observation(a,[{...enemy(),visible:false}],1);const r=a.step(next,.5);
  assert(!r.events.some(e=>e.kind==='main_salvo'));assert.equal(a.aim,null);
});
check('destroyed contact is not released upon even with an earlier aim',()=>{
  const a=actor();let r=ticks(a,.5);const next=observation(a,[{...enemy(),active:false}],r.seq);
  assert(!a.step(next,.5).events.some(e=>e.kind==='main_salvo'));
});
check('current obstruction is rechecked independently of the aim sample',()=>{
  let blocked=false;const a=actor({canFire:()=>!blocked});ticks(a,.8,{dt:.1});blocked=true;
  const o=observation(a,[enemy()],8);const r=a.step(o,.1);assert(!r.events.some(e=>e.kind==='main_salvo'));
});
check('stale and future observations cannot feed release',()=>{
  const a=actor(),o=observation(a,[{...enemy(),observedAt:1}]);assert.throws(()=>a.step(o,.5),/future/);
  const stale=observation(a,[{...enemy(),observedAt:-2}],0);a.setIntent(intent(a,stale),stale);
  assert(!a.step(stale,.5).events.some(e=>e.kind==='main_salvo'));assert.equal(a.aim,null);
});
check('battle and sequence identity are checked before accepting execution',()=>{
  const a=actor(),o=observation(a);assert.throws(()=>a.setIntent({...intent(a,o),battleId:'other'},o),/identity/);
  assert.throws(()=>a.setIntent({...intent(a,o),sequence:2},o),/identity/);
  a.step(o,.5);assert.throws(()=>a.step({...o,now:a.clock},.5),/advancing/);
  assert.throws(()=>a.step({...o,sequence:1,now:a.clock+1},.5),/current clock/);
});
check('unknown or friendly target cannot become an explicit owned main target',()=>{
  for(const enemies of [[],[{...enemy(),friendly:true}],[{...enemy(),active:false}],[{...enemy(),visible:false}],[{...enemy(),hpAbsolute:0}]]){
    const a=actor(),o=observation(a,enemies);assert.throws(()=>a.setIntent(intent(a,o,{mainTargetId:'A'}),o),/visible enemy/);
  }
});
check('short lease and explicit null hold remain valid and do not select another target',()=>{
  const a=actor(),r=ticks(a,3,{patch:{mainTargetId:null}});assert.equal(a.stats.mainSalvos,0);assert(!r.events.some(e=>e.kind==='main_salvo'));
});
check('ammo reload is an explicit model policy and changing target is different',()=>{
  const a=actor(),o=observation(a);assert.throws(()=>a.setIntent(intent(a,o,{mainAmmo:'HE'}),o),/ammo change/);
  const b=actor({ammoSwitchPolicy:'full_reload'}),p=observation(b);b.setIntent(intent(b,p,{mainAmmo:'HE'}),p);
  assert(b.bank.every(m=>m.readyAt===27));assert.equal(b.stats.ammoChanges,1);
});
check('own destruction permanently stops navigation and modeled weapons',()=>{
  const a=actor(),o=observation(a);a.setIntent(intent(a,o,{navigation:{gear:4,rudder:2}}),o);
  const r=a.step({...o,ownAlive:false},.5);assert.equal(r.events.length,0);assert.equal(a.alive,false);
});
check('secondary allocation uses one physical mount once and does not mutate health',()=>{
  const a=actor({secondaryResolver:()=>({allocations:[{targetId:'A',fraction:.5,mountIds:['s1','s2']},{targetId:'B',fraction:.4,mountIds:['s3']}]})});
  const e=[enemy('A'),enemy('B',-6,0)],before=JSON.stringify(e),r=ticks(a,.5,{enemies:e,patch:{mainTargetId:null}});
  const hits=r.events.filter(e=>e.kind==='secondary_damage');assert.equal(hits.length,2);assert(hits.every(e=>e.assumedDamage>0));
  assert.equal(JSON.stringify(e),before);assert.equal(a.stats.mainSalvos,0);
});
check('duplicate secondary mount budgets fail before any damage event',()=>{
  const a=actor({secondaryResolver:()=>({allocations:[{targetId:'A',fraction:1,mountIds:['s1']},{targetId:'B',fraction:1,mountIds:['s1']}]})});
  assert.throws(()=>ticks(a,.5,{enemies:[enemy('A'),enemy('B',-6,0)]}),/allocated twice/);
  assert.equal(a.stats.secondaryDamage,0);
});
check('automatic secondary fire can continue without a renewed manual priority',()=>{
  let priority='unset';const a=actor({secondaryResolver:args=>{priority=args.priorityId;return {allocations:[{targetId:'A',fraction:.5,mountIds:['s1']}]};}});
  const o=observation(a);a.setIntent(intent(a,o,{secondaryPriorityId:'A',expiresAt:.5}),o);const r=ticks(a,1,{renew:false});
  assert.equal(priority,null);assert(r.events.some(e=>e.kind==='secondary_damage'));assert.equal(a.stats.mainSalvos,0);
});
check('secondary release also rechecks current LOS and ignores unknown contacts',()=>{
  const a=actor({canFire:()=>false,secondaryResolver:()=>({allocations:[{targetId:'A',fraction:1,mountIds:['s1']},{targetId:'missing',fraction:1,mountIds:['s2']}]})});
  assert(!ticks(a,.5,{patch:{mainTargetId:null}}).events.some(e=>e.kind==='secondary_damage'));
});
check('physical constraint feedback clips the just-travelled path without touching reload',()=>{
  const a=actor({own:{x:0,n:0,h:0,speed:20}}),r=ticks(a,.5,{patch:{mainTargetId:null,navigation:{gear:3,rudder:0}}});
  const ready=a.bank.map(b=>b.readyAt),end=a.own.n;
  a.applyEnvironmentFeedback({ownConstraint:{pose:{x:0,n:end*.5,h:0,speed:0},collision:true}});
  assert.equal(a.own.speed,0);assert(Math.abs(a.own.n-end*.5)<1e-9);assert.deepEqual(a.bank.map(b=>b.readyAt),ready);
  assert.equal(a.applied.gear,3);assert.equal(a.stats.environmentConstraints,1);
});
check('physical feedback cannot teleport or add velocity',()=>{
  const a=actor();ticks(a,.5,{patch:{mainTargetId:null}});
  assert.throws(()=>a.applyEnvironmentFeedback({ownConstraint:{pose:{x:5,n:0,h:0,speed:0},collision:true}}),/teleport/);
  assert.throws(()=>a.applyEnvironmentFeedback({ownConstraint:{pose:{x:a.own.x,n:a.own.n,speed:50},collision:true}}),/add speed/);
  assert.throws(()=>a.applyEnvironmentFeedback({ownConstraint:{pose:{x:a.own.x,n:a.own.n,power:100},collision:true}}),/add power/);
  assert.throws(()=>a.applyEnvironmentFeedback({ownConstraint:{pose:{x:.001,n:0},collision:false}}),/noncollision/);
});
check('ordinary environment confirmations do not repeatedly cancel prepared fire',()=>{
  const a=actor();let seq=0;const events=[];
  while(a.clock<31-1e-8){
    const o=observation(a,[enemy()],seq++);a.setIntent(intent(a,o),o);const r=a.step(o,.5);events.push(...r.events);
    a.applyEnvironmentFeedback({ownConstraint:{pose:structuredClone(a.own),collision:false},ownAlive:true});
  }
  assert.equal(events.filter(e=>e.kind==='main_salvo').length,2);assert.equal(a.stats.environmentConstraints,0);
});
check('snapshot exposes remaining navigation wait for predictive cadence alignment',()=>{
  const a=actor();ticks(a,.5,{patch:{mainTargetId:null,navigation:{gear:4,rudder:0}}});
  assert(Math.abs(a.snapshot().applied.navigationWait-.5)<1e-8);assert.equal(a.snapshot().nextNavigationAt,1);
  assert.equal(a.snapshot().clientInputs,0);assert.equal(a.snapshot().execute,false);
});
const report={schema:1,passed:checks.every(c=>c.passed),checks,clientInputs:0,
  validationScope:'pure offline actuator state, cadence, fire-budget and lease invariants; no native input or damage calibration'};
fs.writeFileSync('output/offline-execution-checks.json',JSON.stringify(report,null,2));
console.log(JSON.stringify({passed:report.passed,checks:checks.length,failed:checks.filter(c=>!c.passed)},null,2));
if(!report.passed)process.exitCode=1;
