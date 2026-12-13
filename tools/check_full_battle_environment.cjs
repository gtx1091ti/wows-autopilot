/* Environment causality/physics contract checks, not calibrated combat proof. */
const fs=require('node:fs'),assert=require('node:assert/strict');
const {FullBattleEnvironment,scenarios,ASSUMPTIONS,K,distance,mapClearance,segmentClear,lineOfSight,constrainOwnMotion}=require('../wows_autopilot/full_battle_environment.js');
let passed=0;const cases=[];
function check(name,fn){fn();passed++;cases.push({name,passed:true});}
const own={id:'own',kind:'Battleship',x:0,n:0,h:0,speed:0,maxHealth:76100};
function enemy(id='A',changes={}){return {id,kind:'Battleship',parameterId:4276041424,x:0,n:5,h:180,speed:0,
  health:97200,maxHealth:97200,spotRange:10,behavior:'hold',cruiseSpeed:0,maxTurnDegS:2,maxAccelerationKnotsS:1.2,
  route:[],profile:{main:1,brawl:.5,closeRange:9,range:20,maxSpeed:34,maxTurn:2,maxAcceleration:1.2,
    torpedoCapable:false,binding:{kind:'Battleship',baseHealth:97200}},...changes};}
function scene(enemies=[enemy()],changes={}){return {id:'unit-synthetic',map:{id:'unit',widthKm:40,heightKm:40,obstacles:[],searchWaypoints:[{x:0,n:10}]},own,enemies,...changes};}
function advance(env,ship,seconds){for(let i=0;i<seconds*2;i++){env.observe(ship);env.step(.5,ship);}}

check('three maps retain distinct dimensions and public search routes',()=>{
  const ss=scenarios().filter(s=>!s.stressOnly);assert.deepEqual(ss.map(s=>[s.map.widthKm,s.map.heightKm]),[[32,32],[36,36],[48,36]]);
  assert(ss[1].map.obstacles.length>0);assert(ss.every(s=>s.map.searchWaypoints.length>=4));
});
check('base health and model identities match local fact catalog',()=>{
  const catalog=JSON.parse(fs.readFileSync('output/tactical-ship-catalog.json','utf8'));
  for(const s of scenarios())for(const e of s.enemies){const f=catalog.ships[e.parameterId];assert(f);assert.equal(e.maxHealth,f.base_health);assert.equal(e.kind,f.kind);}
});
check('initial roster exposes no hidden position or route',()=>{
  for(const s of scenarios()){
    const observed=new FullBattleEnvironment(s).observe(s.own);assert.equal(observed.enemies.length,0);
    assert.equal(observed.roster.length,s.enemies.length);
    for(const e of observed.roster)assert.deepEqual(Object.keys(e).sort(),['id','kind','maxHealth','parameterId']);
    assert.equal(observed.battleStatus,'active');assert.equal(observed.truthOrFutureEnemyCommandsIncluded,false);
  }
});
check('visible observation does not leak route or next fire timer',()=>{
  const env=new FullBattleEnvironment(scene());const e=env.observe(own).enemies[0];assert(e.visible);
  for(const key of ['route','routeIndex','behavior','cruiseSpeed','nextShellAt','nextTorpedoAt','lastObservedOwn'])assert(!Object.hasOwn(e,key));
});
check('never observed ship cannot be addressed for outgoing fire',()=>{
  const env=new FullBattleEnvironment(scene([enemy('hidden',{n:15,spotRange:4})]));env.observe(own);
  assert.throws(()=>env.step(.5,own,{projectiles:[{id:'x',targetId:'hidden',damage:100,arrivalAt:1}]}),/observed/);
  assert.equal(env.now,0);
});
check('no visible contacts does not count as victory',()=>{
  const env=new FullBattleEnvironment(scene([enemy('hidden',{n:15,spotRange:4})]));advance(env,own,10);
  assert.equal(env.observe(own).enemies.length,0);assert.equal(env.battleStatus,'active');
});
check('terrain blocks observation independently of detection range',()=>{
  const s=scene([enemy('A',{n:8})]);s.map.obstacles=[{id:'island',x:0,n:4,radiusKm:1}];
  const env=new FullBattleEnvironment(s);assert.equal(env.observe(own).enemies.length,0);
  assert(!lineOfSight(s.map,own,{x:0,n:8}));assert(lineOfSight(s.map,own,{x:5,n:8}));
});
check('hidden memory retains old position and health until reacquired',()=>{
  const env=new FullBattleEnvironment(scene([enemy('A',{mainGunsEnabled:false})]));const first=env.observe(own).enemies[0];
  env.step(.5,own,{projectiles:[{id:'p',targetId:'A',damage:1000,arrivalAt:1}]});
  const far={...own,x:15};env.observe(far);env.step(.5,far);
  const hidden=env.observe(far).enemies[0];assert.equal(hidden.visible,false);assert.equal(hidden.health,first.health);
  assert.equal(hidden.x,first.x);assert.equal(hidden.n,first.n);assert(hidden.uncertainty>0);
  const again=env.observe(own).enemies[0];assert.equal(again.health,96200);
});
check('main damage arrives after flight delay and duplicate releases do not repeat damage',()=>{
  const env=new FullBattleEnvironment(scene());env.observe(own);
  const shot={id:'p',targetId:'A',damage:1000,arrivalAt:1};env.step(.5,own,{projectiles:[shot]});
  assert.equal(env.observe(own).enemies[0].health,97200);
  env.step(.5,own,{projectiles:[shot]});assert.equal(env.observe(own).enemies[0].health,96200);
  env.step(.5,own,{projectiles:[shot]});assert.equal(env.observe(own).enemies[0].health,96200);
});
check('explicit aim point must match arrival position',()=>{
  const e=enemy('A',{behavior:'patrol',route:[{x:0,n:-10}],speed:20,cruiseSpeed:20});
  const env=new FullBattleEnvironment(scene([e]));env.observe(own);
  env.step(.5,own,{projectiles:[{id:'p',targetId:'A',damage:1000,arrivalAt:10,aimPoint:{x:0,n:5},hitRadiusKm:.1}]});
  advance(env,own,10);assert.equal(env.observe(own).enemies[0].health,97200);
  assert(env.events.some(e=>e.kind==='own_projectile_missed'));
});
check('outgoing obstacle-crossing aim is rejected at impact',()=>{
  const s=scene();s.map.obstacles=[{id:'rock',x:2,n:2,radiusKm:.6}];const env=new FullBattleEnvironment(s);env.observe(own);
  env.step(.5,own,{projectiles:[{id:'p',targetId:'A',damage:1000,arrivalAt:.5,origin:{x:4,n:0},aimPoint:{x:0,n:5},hitRadiusKm:1}]});
  assert.equal(env.observe(own).enemies[0].health,97200);
});
check('secondary damage is tick HP and duplicate per-tick ids are idempotent',()=>{
  const env=new FullBattleEnvironment(scene());env.observe(own);
  const hit={id:'s0',targetId:'A',damage:140};env.step(.5,own,{secondary:[hit,hit]});
  assert.equal(env.observe(own).enemies[0].health,97060);
});
check('multiple same-tick mount pulses may overkill one visible enemy without resurrecting it',()=>{
  const env=new FullBattleEnvironment(scene([enemy('A',{health:100})]));env.observe(own);
  env.step(.5,own,{secondary:[{id:'s1',targetId:'A',damage:100},{id:'s2',targetId:'A',damage:100}]});
  assert.equal(env.battleStatus,'victory');assert.equal(env.observe(own).confirmedRemovedIds.length,1);
});
check('one kill is not victory while a hidden declared opponent remains alive',()=>{
  const env=new FullBattleEnvironment(scene([enemy('A',{health:100}),enemy('B',{n:15,spotRange:4,health:100})]));env.observe(own);
  env.step(.5,own,{secondary:[{targetId:'A',damage:100}]});assert.equal(env.battleStatus,'active');
  assert.deepEqual(env.observe(own).confirmedRemovedIds,['A']);assert.equal(env.observe(own).enemies.length,0);
  const nearB={...own,n:13};env.observe(nearB);env.step(.5,nearB,{secondary:[{targetId:'B',damage:100}]});
  assert.equal(env.battleStatus,'victory');assert.equal(env.events.at(-1).kind,'battle_victory');
});
check('terminal victory does not restart time or secretly respawn the roster',()=>{
  const env=new FullBattleEnvironment(scene([enemy('A',{health:1})]));env.observe(own);env.step(.5,own,{secondary:[{targetId:'A',damage:1}]});
  const t=env.now;env.step(.5,own);assert.equal(env.now,t);assert.equal(env.stateForReport().enemies[0].active,false);
});
check('incoming is disabled unless explicitly enabled',()=>{
  const env=new FullBattleEnvironment(scene());advance(env,{...own,h:90},60);
  assert.equal(env.ownHealth,76100);assert(!env.events.some(e=>e.kind.startsWith('enemy_shell')));
});
check('incoming shells persist through flight and can damage a stationary broadside target',()=>{
  const env=new FullBattleEnvironment(scene(),{incomingEnabled:true}),pose={...own,h:90};env.observe(pose);env.step(.5,pose);
  assert.equal(env.ownHealth,76100);assert(env.events.some(e=>e.kind==='enemy_shell_launched'));
  advance(env,pose,8);assert(env.ownHealth<76100);assert(env.events.some(e=>e.kind==='own_damage'&&e.weapon==='main'));
});
check('own angle changes incoming expected shell damage without claiming armor immunity',()=>{
  const a=new FullBattleEnvironment(scene(),{incomingEnabled:true}),b=new FullBattleEnvironment(scene(),{incomingEnabled:true});
  advance(a,{...own,h:0},8);advance(b,{...own,h:90},8);
  assert(a.ownHealth>b.ownHealth);assert(a.ownHealth<76100);
});
check('incoming shells may miss a changed trajectory',()=>{
  const env=new FullBattleEnvironment(scene(),{incomingEnabled:true});let pose={...own,h:90,speed:34};env.observe(pose);env.step(.5,pose);
  for(let i=0;i<15;i++){pose={...pose,h:0,n:pose.n+34*K*.5};env.observe(pose);env.step(.5,pose);}
  assert.equal(env.ownHealth,76100);assert(env.events.some(e=>e.kind==='enemy_shell_missed'));
});
check('island prevents enemy acquisition and incoming shell release',()=>{
  const s=scene([enemy('A',{n:8})]);s.map.obstacles=[{x:0,n:4,radiusKm:1}];
  const env=new FullBattleEnvironment(s,{incomingEnabled:true});advance(env,own,60);
  assert.equal(env.ownHealth,76100);assert(!env.events.some(e=>e.kind==='enemy_shell_launched'));
});
check('incoming torpedoes launch, become observed, move continuously and can hit',()=>{
  const d=enemy('D',{kind:'Destroyer',x:-4,n:0,h:0,profile:{...enemy().profile,torpedoCapable:true,binding:{kind:'Destroyer',baseHealth:17900}}});
  const env=new FullBattleEnvironment(scene([d]),{incomingEnabled:true});let observedTorpedo=false;
  for(let i=0;i<120;i++){observedTorpedo ||= env.observe(own).torpedoes.length>0;env.step(.5,own);}
  assert(env.events.some(e=>e.kind==='enemy_torpedoes_launched'));assert(observedTorpedo);
  assert(env.events.some(e=>e.kind==='torpedo_hit'));assert(env.events.some(e=>e.kind==='own_damage'&&e.weapon==='torpedo'));
});
check('own zero HP gives defeat and never victory from mere lack of contacts',()=>{
  const env=new FullBattleEnvironment(scene(),{incomingEnabled:true,incomingDamageScale:100});advance(env,{...own,h:90},10);
  assert.equal(env.ownHealth,0);assert.equal(env.battleStatus,'defeat');assert.equal(env.events.at(-1).kind,'battle_defeat');
});
check('map geometry distinguishes width from height and stops at real obstacle contact',()=>{
  const map={widthKm:48,heightKm:36,obstacles:[{x:0,n:0,radiusKm:1}]};
  assert(mapClearance(map,{x:20,n:0})>0);assert(mapClearance(map,{x:0,n:19})<0);
  const c=constrainOwnMotion(map,{x:-3,n:0,h:90,speed:20},{x:3,n:0,h:90,speed:20,power:1});
  assert(c.collision);assert(c.pose.x< -1.17&&c.pose.x> -1.19);assert.equal(c.pose.speed,0);assert.equal(c.pose.power,0);
  assert(!segmentClear(map,{x:-3,n:0},{x:3,n:0}));
});
check('incoming uses constrained own pose, never a proposed point through an island',()=>{
  const initial={...own,x:-3,n:0},s=scene([enemy('B',{x:5,n:0,spotRange:20})],{own:initial});
  s.map.obstacles=[{id:'island',x:0,n:0,radiusKm:1}];const env=new FullBattleEnvironment(s,{incomingEnabled:true});env.observe(initial);
  const result=env.step(.5,{...initial,x:3,h:90,speed:20});assert(result.ownConstraint.collision);
  assert(!result.newEvents.some(e=>e.kind==='enemy_shell_launched'),'The nonexistent island-crossing endpoint must not grant line of sight.');
});
check('invalid step and duplicate roster identities are rejected',()=>{
  const env=new FullBattleEnvironment(scene());assert.throws(()=>env.step(2,own),/step/);assert.throws(()=>env.step(0,own),/step/);
  assert.throws(()=>new FullBattleEnvironment(scene([enemy('A'),enemy('A')])),/unique/);
  assert.throws(()=>new FullBattleEnvironment(scene([enemy('A',{health:0})])),/living/);
});
check('torpedo-run scenario rotates continuously into its assumed launcher arc then withdraws privately',()=>{
  const s=scenarios().find(s=>s.id==='torpedo-run-crossing-32');assert(s.stressOnly);
  const env=new FullBattleEnvironment(s,{incomingEnabled:true,incomingDamageScale:0});let previous=env.stateForReport().enemies,launches=0;
  for(let i=0;i<600;i++){
    const observed=env.observe(s.own);
    for(const e of observed.enemies)for(const key of ['behavior','attackPhase','route','lastTorpedoLaunchAt'])assert(!Object.hasOwn(e,key));
    const result=env.step(.5,s.own),current=env.stateForReport().enemies;
    for(let j=0;j<current.length;j++){
      assert(distance(previous[j],current[j])<.06);
      const delta=((current[j].h-previous[j].h+540)%360)-180;assert(Math.abs(delta)<=1.5+1e-8);
    }
    for(const launch of result.newEvents.filter(e=>e.kind==='enemy_torpedoes_launched')){
      const source=current.find(e=>e.id===launch.source);assert.equal(source.attackPhase,'withdraw');
      const bearing=Math.atan2(s.own.x-source.x,s.own.n-source.n)*180/Math.PI;
      const relative=Math.abs(((bearing-source.h+540)%360)-180);assert(relative>=25-1e-8&&relative<=160+1e-8);launches++;
    }
    previous=current;
  }
  assert(launches>=3);assert(env.events.some(e=>e.kind==='enemy_private_maneuver_phase'&&e.phase==='present_launcher'));
});
check('turn-and-launch enemy behavior is identical with incoming disabled or zero-damage enabled',()=>{
  const s=scenarios().find(s=>s.id==='torpedo-run-crossing-32');
  const off=new FullBattleEnvironment(s),on=new FullBattleEnvironment(s,{incomingEnabled:true,incomingDamageScale:0});
  const physical=e=>({id:e.id,x:e.x,n:e.n,h:e.h,speed:e.speed,phase:e.attackPhase,nextTorpedo:e.nextTorpedoAt});
  for(let i=0;i<600;i++){
    off.observe(s.own);on.observe(s.own);off.step(.5,s.own);on.step(.5,s.own);
    assert.deepEqual(off.stateForReport().enemies.map(physical),on.stateForReport().enemies.map(physical));
  }
  assert(off.events.some(e=>e.kind==='enemy_torpedo_dry_cycle'));assert.equal(off.ownHealth,76100);
});
check('a stationary unprotected own ship can lose the explicit torpedo pressure scenario',()=>{
  const s=scenarios().find(s=>s.id==='torpedo-run-crossing-32'),env=new FullBattleEnvironment(s,{incomingEnabled:true});
  for(let i=0;i<1200&&env.battleStatus==='active';i++){env.observe(s.own);env.step(.5,s.own);}
  assert.equal(env.battleStatus,'defeat');assert(env.events.filter(e=>e.kind==='enemy_torpedoes_launched').length>=3);
  assert(env.events.filter(e=>e.kind==='torpedo_hit').length>=1);assert.equal(env.ownHealth,0);
});

const navigation=[];
check('all three enemy environments continue for 1800 seconds without teleporting out of bounds',()=>{
  for(const s of scenarios().filter(s=>!s.stressOnly)){
    const env=new FullBattleEnvironment(s);let old=env.stateForReport().enemies,min=Infinity,maxStep=0;
    for(let i=0;i<3600;i++){
      env.observe(s.own);env.step(.5,s.own);const now=env.stateForReport().enemies;
      for(let j=0;j<now.length;j++){
        const delta=distance(old[j],now[j]);maxStep=Math.max(maxStep,delta);
        assert(delta<.08);assert(mapClearance(s.map,now[j])>=.179999);
        min=Math.min(min,mapClearance(s.map,now[j]));
      }
      old=now;
    }
    assert.equal(env.now,1800);assert.equal(env.battleStatus,'active');
    navigation.push({id:s.id,gameSeconds:env.now,minimumClearanceKm:min,maxHalfSecondTravelKm:maxStep,
      contacts:env.events.filter(e=>e.kind==='enemy_navigation_contact').length});
  }
});
const report={passed,gameInputs:0,calibrated:false,checks:cases,navigation,
  scope:'observation causality, finite environment motion, contact/flight events and complete-roster termination; not calibrated survival or victory performance'};
fs.writeFileSync('output/full-battle-environment-checks.json',JSON.stringify(report,null,2));
console.log(JSON.stringify({passed,gameInputs:0,navigation},null,2));
