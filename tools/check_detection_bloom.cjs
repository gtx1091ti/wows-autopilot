/* Surface main-gun detection contracts. Damage and map fixtures stay synthetic. */
const fs=require('node:fs'),assert=require('node:assert/strict');
const {FullBattleEnvironment,ASSUMPTIONS}=require('../wows_autopilot/full_battle_environment.js');
const own={id:'own',kind:'Battleship',x:0,n:0,h:0,speed:0,maxHealth:76100};
function enemy(changes={}){return {id:'D',kind:'Destroyer',parameterId:4282267344,x:0,n:8,h:180,speed:0,
  health:17900,maxHealth:17900,spotRange:7,behavior:'hold',route:[],cruiseSpeed:0,maxTurnDegS:3,maxAccelerationKnotsS:1.2,
  profile:{main:.3,brawl:4,closeRange:8,range:12,maxSpeed:42,maxTurn:3,maxAcceleration:1.2,torpedoCapable:false,
    binding:{kind:'Destroyer',baseHealth:17900}},...changes};}
function scene(enemies=[enemy()],obstacles=[]){return {id:'bloom-unit-synthetic',own,
  map:{id:'bloom-unit',widthKm:40,heightKm:40,obstacles,searchWaypoints:[]},enemies};}
function advance(env,pose,seconds){for(let i=0;i<seconds*2;i++){env.observe(pose);env.step(.5,pose);}}
function visible(env,pose,id='D'){return env.observe(pose).enemies.find(e=>e.id===id)?.visible===true;}
function truth(env,id='D'){return env.stateForReport().enemies.find(e=>e.id===id);}
let passed=0;const checks=[],examples={};
function check(name,fn){fn();passed++;checks.push({name,passed:true});}

check('a silent destroyer remains concealed at eight kilometers without lowering its base concealment',()=>{
  const env=new FullBattleEnvironment(scene([enemy({mainGunsEnabled:false})]));advance(env,own,30);
  assert.equal(visible(env,own),false);assert.equal(truth(env).spotRange,7);
  assert.equal(truth(env).mainGunBloom.lastFiredAt,null);
});
check('a destroyer firing its modeled main battery blooms to twelve kilometers',()=>{
  const env=new FullBattleEnvironment(scene([enemy({mainSalvoLimit:1})]));assert.equal(visible(env,own),false);
  env.step(.5,own);assert(visible(env,own));const e=truth(env);
  assert.equal(e.spotRange,7);assert.equal(e.mainGunBloom.rangeKm,ASSUMPTIONS.incomingShells.Destroyer.rangeKm);
  assert.equal(e.mainGunBloom.expiresAt,20.5);assert.equal(e.mainSalvosFired,1);
  examples.destroyerAfterShot={baseKm:e.spotRange,bloomKm:e.mainGunBloom.rangeKm,expiresAt:e.mainGunBloom.expiresAt};
});
check('one detected salvo expires at twenty seconds if firing ceases',()=>{
  const env=new FullBattleEnvironment(scene([enemy({mainSalvoLimit:1})]));env.observe(own);env.step(.5,own);
  advance(env,own,19.5);assert.equal(env.now,20);assert(visible(env,own));
  env.step(.5,own);assert.equal(env.now,20.5);assert.equal(visible(env,own),false);
  assert.equal(env.observe(own).enemies[0].visible,false,'The old observation remains memory, not current truth.');
});
check('successive main salvos renew the firing bloom',()=>{
  const env=new FullBattleEnvironment(scene());advance(env,own,40);
  assert(visible(env,own));assert(truth(env).mainSalvosFired>=5);assert(truth(env).mainGunBloom.expiresAt>env.now);
});
check('incoming-disabled and zero-damage incoming-enabled run the same main cycle and visibility',()=>{
  const a=new FullBattleEnvironment(scene()),b=new FullBattleEnvironment(scene(),{incomingEnabled:true,incomingDamageScale:0});
  for(let i=0;i<100;i++){
    assert.deepEqual(a.observe(own).enemies,b.observe(own).enemies);
    a.step(.5,own);b.step(.5,own);
    const x=truth(a),y=truth(b);assert.equal(x.nextShellAt,y.nextShellAt);assert.deepEqual(x.mainGunBloom,y.mainGunBloom);
  }
  assert(a.events.some(e=>e.kind==='enemy_main_dry_cycle'));assert(!a.events.some(e=>e.kind==='enemy_shell_launched'));
  assert(b.events.some(e=>e.kind==='enemy_shell_launched'));
});
check('an unobserved firing bloom resets immediately when no observer can acquire the firing ship',()=>{
  const env=new FullBattleEnvironment(scene([enemy({mainSalvoLimit:1})]),{ownSpottingRangeKm:6});
  env.observe(own);env.step(.5,own);assert.equal(visible(env,own),false);
  assert.equal(truth(env).mainGunBloom.expiresAt,env.now);
  assert(env.events.some(e=>e.kind==='main_gun_bloom'&&e.source==='D'&&e.resetImmediately));
});
check('an island blocks a firing ship without granting hidden position updates',()=>{
  const obstacles=[{id:'island',x:0,n:4,radiusKm:1}],env=new FullBattleEnvironment(scene([enemy()],obstacles));
  advance(env,own,10);assert.equal(visible(env,own),false);
  assert.equal(env.observe(own).enemies.length,0);assert.equal(truth(env).mainSalvosFired,0);
});
check('reopening LOS before two seconds retains the existing bloom',()=>{
  const env=new FullBattleEnvironment(scene([enemy({mainSalvoLimit:1})],[{id:'rock',x:2,n:4,radiusKm:1}]));
  env.observe(own);env.step(.5,own);assert(visible(env,own));
  const behind={...own,x:4};assert.equal(visible(env,behind),false);advance(env,behind,1);
  assert(visible(env,own));assert.equal(truth(env).mainGunBloom.expiresAt,20.5);
});
check('two seconds without opposing LOS resets bloom instead of exposing the ship on return',()=>{
  const env=new FullBattleEnvironment(scene([enemy({mainSalvoLimit:1})],[{id:'rock',x:2,n:4,radiusKm:1}]));
  env.observe(own);env.step(.5,own);assert(visible(env,own));
  const behind={...own,x:4};env.observe(behind);advance(env,behind,2);
  assert.equal(visible(env,own),false);assert.equal(truth(env).mainGunBloom.expiresAt,2.5);
  assert(env.events.some(e=>e.kind==='main_gun_bloom_reset'&&e.source==='D'));
});
check('hidden health remains stale through bloom loss until reacquisition',()=>{
  const env=new FullBattleEnvironment(scene([enemy({mainSalvoLimit:1})],[{id:'rock',x:2,n:4,radiusKm:1}]));
  env.observe(own);env.step(.5,own);assert(visible(env,own));
  env.step(.5,own,{projectiles:[{id:'p',targetId:'D',damage:1000,arrivalAt:2}]});
  const behind={...own,x:4};env.observe(behind);advance(env,behind,2.5);
  const memory=env.observe(behind).enemies.find(e=>e.id==='D');assert.equal(memory.visible,false);assert.equal(memory.health,17900);
  assert.equal(truth(env).health,16900);
  const close={...own,n:2};const acquired=env.observe(close).enemies.find(e=>e.id==='D');assert(acquired.visible);assert.equal(acquired.health,16900);
});
check('own main-gun release symmetrically exposes own ship beyond base detectability',()=>{
  const b=enemy({id:'B',kind:'Battleship',x:0,n:15,spotRange:20,mainSalvoLimit:1});
  const env=new FullBattleEnvironment(scene([b]));env.observe(own);env.step(.5,own);
  assert.equal(env.observe(own).ownDetected,false);assert.equal(truth(env,'B').lastObservedOwn,null);
  env.step(.5,own,{projectiles:[{id:'p',targetId:'B',damage:0,arrivalAt:2}]});
  const observed=env.observe(own);assert(observed.ownDetected);assert(observed.ownDetection.mainGunBloomActive);
  assert.equal(observed.ownDetection.seaDetectabilityKm,16);assert(truth(env,'B').lastObservedOwn);
  assert.equal(truth(env,'B').mainSalvosFired,1);
  advance(env,own,20);assert.equal(env.observe(own).ownDetected,false);assert.equal(env.observe(own).ownDetection.seaDetectabilityKm,13.5);
});
check('own bloom uses configured main range rather than a hard-coded detection boost',()=>{
  const b=enemy({id:'B',kind:'Battleship',x:0,n:17,spotRange:20,mainGunsEnabled:false});
  const env=new FullBattleEnvironment(scene([b]),{ownMainRangeKm:18});env.observe(own);
  env.step(.5,own,{projectiles:[{id:'p',targetId:'B',damage:0,arrivalAt:2}]});
  assert.equal(env.observe(own).ownDetection.seaDetectabilityKm,18);assert(env.observe(own).ownDetected);
});
check('own untargeted main firing does not create lasting bloom with no potential observer',()=>{
  const b=enemy({id:'B',kind:'Battleship',x:0,n:18,spotRange:20,mainGunsEnabled:false});
  const env=new FullBattleEnvironment(scene([b]));env.observe(own);env.step(.5,own,{mainGunFired:true});
  assert.equal(env.observe(own).ownDetected,false);assert.equal(env.observe(own).ownDetection.mainGunBloomActive,false);
  assert(env.events.some(e=>e.kind==='main_gun_bloom'&&e.source==='own'&&e.resetImmediately));
});
check('secondary pulses and torpedo launches do not create main-gun bloom',()=>{
  const a=enemy({x:0,n:6,mainGunsEnabled:false}),env=new FullBattleEnvironment(scene([a]),{ownBaseDetectabilityKm:3});
  env.observe(own);env.step(.5,own,{secondary:[{targetId:'D',damage:1}]});
  assert.equal(env.observe(own).ownDetection.mainGunBloomActive,false);assert.equal(env.stateForReport().ownGunBloom.lastFiredAt,null);
  const torpedo=enemy({x:-7.8,n:0,h:0,mainGunsEnabled:false});torpedo.profile={...torpedo.profile,torpedoCapable:true};
  const t=new FullBattleEnvironment(scene([torpedo]),{incomingEnabled:true});advance(t,own,31);
  assert(t.events.some(e=>e.kind==='enemy_torpedoes_launched'));assert.equal(visible(t,own),false);
  assert.equal(truth(t).mainGunBloom.lastFiredAt,null);
});
check('own bloom also resets after island LOS is broken for two seconds',()=>{
  const b=enemy({id:'B',kind:'Battleship',x:0,n:15,spotRange:20,mainGunsEnabled:false});
  const env=new FullBattleEnvironment(scene([b],[{id:'rock',x:2,n:7.5,radiusKm:1}]));
  env.observe(own);env.step(.5,own,{projectiles:[{id:'p',targetId:'B',damage:0,arrivalAt:2}]});
  assert(env.observe(own).ownDetection.mainGunBloomActive);
  const behind={...own,x:4};env.observe(behind);advance(env,behind,2);
  assert.equal(env.observe(own).ownDetection.mainGunBloomActive,false);assert.equal(env.observe(own).ownDetected,false);
});
const report={schema:1,passed,checks,examples,gameInputs:0,
  source:'https://wiki.worldofwarships.com/Ship:Detection',checkedDate:'2026-12-05',
  implementationScope:'Surface main-gun sea-detectability bloom; no smoke, aircraft, proximity or separate acquisition-render grace.',
  previousSimulationReportsRequireRerun:true};
fs.writeFileSync('output/detection-bloom-checks.json',JSON.stringify(report,null,2));
console.log(JSON.stringify({passed,examples,gameInputs:0},null,2));
