/* Behavioral checks of a hypothetical ammo policy, without live ammo inputs. */
const fs=require('node:fs'),assert=require('node:assert/strict');
const {AmmunitionPolicy,chooseAmmo}=require('../wows_autopilot/ammunition_policy.js');
const {OfflineExecutor}=require('../wows_autopilot/offline_execution.js');
const {seedBank}=require('../wows_autopilot/sustained_tactics.js');
const {model}=JSON.parse(fs.readFileSync('output/board-planner-input.json','utf8'));
const checks=[],cases={};
function check(name,fn){try{fn();checks.push({name,passed:true});}catch(e){checks.push({name,passed:false,error:e.stack});}}
function target(kind='Destroyer',hp=18000,extra={}){return {id:'T',kind,x:7,n:0,h:0,speed:0,visible:true,active:true,hpAbsolute:hp,...extra};}
function input({kind='Destroyer',hp=18000,wait=27,ammo='AP',now=0,enemy=null,bank=null,...extra}={}){
  return {battleId:'ammo-check',now,own:{x:0,n:0,h:0,speed:0},target:enemy||target(kind,hp),currentAmmo:ammo,
    bank:bank||seedBank(model,90,now).map(b=>({...b,readyAt:now+wait})),...extra};
}
check('a loaded AP volley is preserved before switching to HE for DD',()=>{
  const r=new AmmunitionPolicy(model).chooseAmmo(input({wait:0}));
  assert.equal(r.ammo,'AP');assert.equal(r.shouldSwitch,false);assert.equal(r.reason,'fire_loaded_current_ammo_before_full_reload_change');
});
check('briefly staggering ready turrets still preserves the imminent loaded volley',()=>{
  const bank=seedBank(model,90);bank[0].readyAt=1;
  const r=new AmmunitionPolicy(model).chooseAmmo(input({bank}));assert.equal(r.ammo,'AP');assert.equal(r.shouldSwitch,false);
});
check('after AP fires the HE benefit can repay a full reload',()=>{
  const r=new AmmunitionPolicy(model).chooseAmmo(input({lastShot:{at:0,arrivalAt:4.9,ammo:'AP',targetId:'T',assumedDamage:2000}}));
  cases.ddReload=r;assert.equal(r.ammo,'HE');assert.equal(r.shouldSwitch,true);
  assert.equal(r.comparison.addedFirstImpactWaitSeconds,0);assert(r.comparison.nominalGain.seconds>=5);
});
check('late-cycle switching includes restarting the whole reload',()=>{
  const r=new AmmunitionPolicy(model).chooseAmmo(input({wait:5,hp:1000}));cases.lowHealth=r;
  assert.equal(r.ammo,'AP');assert.equal(r.shouldSwitch,false);
  assert(r.comparison.change.firstImpactSeconds-r.comparison.keep.firstImpactSeconds>=22-1e-7);
});
check('a target likely finished by an already fired salvo does not invite another reload',()=>{
  const r=new AmmunitionPolicy(model).chooseAmmo(input({hp:1000,lastShot:{at:0,arrivalAt:4.9,targetId:'T',assumedDamage:2000}}));
  assert.equal(r.ammo,'AP');assert.equal(r.reason,'pending_current_salvo_may_finish_target');
});
check('a pending shot at another target does not erase the current ammo comparison',()=>{
  const r=new AmmunitionPolicy(model).chooseAmmo(input({lastShot:{at:0,arrivalAt:4.9,targetId:'OTHER',assumedDamage:30000}}));
  assert.equal(r.ammo,'HE');assert.equal(r.shouldSwitch,true);
});
check('long turret traversal can overlap the full ammo reload',()=>{
  const r=new AmmunitionPolicy(model).chooseAmmo(input({wait:0,enemy:target('Destroyer',18000,{x:-7,n:0}),bank:seedBank(model,90)}));
  cases.longTurn=r;assert.equal(r.ammo,'HE');assert(r.comparison.keep.firstReleaseSeconds>=30-1e-6);
  assert(Math.abs(r.comparison.addedFirstImpactWaitSeconds)<1e-5);
});
check('secondary clear-before-main does not spend a full reload on HE',()=>{
  const r=new AmmunitionPolicy(model).chooseAmmo(input({hp:2000,wait:20,secondaryFraction:1}));cases.secondaryFinish=r;
  assert.equal(r.ammo,'AP');assert.equal(r.reason,'secondary_expected_to_clear_before_next_main_impact');
});
check('a caller-provided short secondary-clear estimate can preserve current AP',()=>{
  const r=new AmmunitionPolicy(model).chooseAmmo(input({hp:4000,wait:20,secondaryFraction:.8,secondaryClearTimeSeconds:15}));
  assert.equal(r.ammo,'AP');assert.equal(r.shouldSwitch,false);
});
check('secondary allocation defaults to zero rather than a free complete side',()=>{
  const r=new AmmunitionPolicy(model).chooseAmmo(input());assert.equal(r.comparison.keep.nominalSecondaryDps,0);
  assert.equal(r.comparison.keep.secondaryFraction,0);
});
check('unknown or explicit zero health never falls back to a fictitious finishing estimate',()=>{
  for(const hp of [null,0,undefined]){
    const e=target();e.hpAbsolute=hp;e.hp=100;e.profile={binding:{baseHealth:18000}};
    const r=new AmmunitionPolicy(model).chooseAmmo(input({enemy:e}));assert.equal(r.shouldSwitch,false);assert.equal(r.ammo,'AP');assert.equal(r.comparison,null);
  }
});
check('hidden destroyed or friendly targets do not trigger ammo changes',()=>{
  for(const extra of [{visible:false},{active:false},{friendly:true}]){
    const r=new AmmunitionPolicy(model).chooseAmmo(input({enemy:target('Destroyer',18000,extra)}));assert.equal(r.shouldSwitch,false);
  }
});
check('unknown readiness or a missing mount keeps observed ammo',()=>{
  const bank=seedBank(model,90);delete bank[0].readyAt;
  assert.equal(new AmmunitionPolicy(model).chooseAmmo(input({bank})).reason,'mount_readiness_or_rotation_unknown');
});
check('unknown geometry and unavailable path do not fabricate a gain',()=>{
  const p=new AmmunitionPolicy(model),a=input();delete a.target.h;assert.equal(p.chooseAmmo(a).shouldSwitch,false);
  assert.equal(new AmmunitionPolicy(model).chooseAmmo(input({mainPathAvailable:false})).shouldSwitch,false);
  assert.equal(new AmmunitionPolicy(model).chooseAmmo(input({firingSide:-1})).shouldSwitch,false);
});
check('HE is held until its actually observed reload completes even if target class changes',()=>{
  const p=new AmmunitionPolicy(model),first=p.chooseAmmo(input());assert.equal(first.ammo,'HE');
  const at5=input({kind:'Battleship',hp:97200,wait:22,ammo:'HE',now:5});
  const r=p.chooseAmmo(at5);assert.equal(r.ammo,'HE');assert.equal(r.shouldSwitch,false);
  assert.equal(r.holdUntil,27);assert.equal(r.reason,'complete_observed_ammo_change_before_reconsidering');
});
check('a recommendation alone does not pretend execution occurred or reload actual guns',()=>{
  const p=new AmmunitionPolicy(model),a=input(),before=JSON.stringify(a.bank);p.chooseAmmo(a);
  const next=input({now:5,wait:22});const r=p.chooseAmmo(next);
  assert.equal(p.state.lastAmmo,'AP');assert.equal(JSON.stringify(a.bank),before);assert.equal(r.ammo,'HE');assert.equal(r.shouldSwitch,true);
});
check('HE already loaded for a BB fires first rather than throwing that volley away',()=>{
  const r=new AmmunitionPolicy(model).chooseAmmo(input({kind:'Battleship',hp:97200,wait:0,ammo:'HE'}));
  assert.equal(r.ammo,'HE');assert.equal(r.reason,'fire_loaded_current_ammo_before_full_reload_change');
});
check('a broadside BB can justify HE-to-AP after paying the reload cost',()=>{
  const r=new AmmunitionPolicy(model).chooseAmmo(input({kind:'Battleship',hp:97200,ammo:'HE'}));cases.bbReload=r;
  assert.equal(r.ammo,'AP');assert.equal(r.shouldSwitch,true);assert(r.comparison.nominalGain.seconds>5);
});
check('BB class alone does not force AP when current end-on HE has better assumed yield',()=>{
  const r=new AmmunitionPolicy(model).chooseAmmo(input({kind:'Battleship',hp:30000,ammo:'HE',enemy:target('Battleship',30000,{h:90})}));
  assert.equal(r.ammo,'HE');assert.equal(r.shouldSwitch,false);
});
check('submarine HE preference still passes the same payoff calculation',()=>{
  const r=new AmmunitionPolicy(model).chooseAmmo(input({kind:'Submarine',hp:6000}));assert.equal(r.ammo,'HE');assert.equal(r.shouldSwitch,true);
});
check('battle reset clears prior reload commitment and clock reversal is rejected',()=>{
  const p=new AmmunitionPolicy(model);p.chooseAmmo(input());p.chooseAmmo(input({now:5,wait:22,ammo:'HE'}));
  assert.throws(()=>p.chooseAmmo(input({now:4,ammo:'HE'})),/backwards/);
  const r=p.chooseAmmo({...input({wait:0}),battleId:'new-battle'});assert.equal(r.ammo,'AP');assert.equal(r.holdUntil,0);
});
check('pure comparisons leave physical observation and caller state unchanged',()=>{
  const a=input(),s={battleId:a.battleId,lastNow:0,lastAmmo:'AP',holdUntil:0,pending:null},before=JSON.stringify({a,s});
  chooseAmmo(a,{model,state:s});assert.equal(JSON.stringify({a,s}),before);
});
check('external mutation of returned decision state does not corrupt the policy',()=>{
  const p=new AmmunitionPolicy(model),r=p.chooseAmmo(input());r.nextState.lastAmmo='HE';r.nextState.holdUntil=999;
  assert.equal(p.state.lastAmmo,'AP');assert.notEqual(p.state.holdUntil,999);
});
check('partial bank schedules retain per-mount readiness and disabled mounts',()=>{
  const bank=seedBank(model,90);bank[0].available=false;bank[1].readyAt=22;bank[2].readyAt=17;bank[3].readyAt=17;
  const r=new AmmunitionPolicy(model).chooseAmmo(input({bank}));
  assert(r.comparison.keep.shots.length>0);assert(r.comparison.keep.shots.every(s=>!s.mountIndices.includes(0)));
  assert(r.comparison.keep.shots[0].releaseIn>=17);assert(r.comparison.keep.shots[0].barrels<=6);
});
check('actuator integration fires loaded AP then switches during reload once',()=>{
  const a=new OfflineExecutor(model,{battleId:'ammo-integration',own:{x:0,n:0,h:0,speed:0},initialGunRelativeDegrees:90,ammoSwitchPolicy:'full_reload'}),p=new AmmunitionPolicy(model);
  let seq=0,lastShot=null;const events=[];
  while(a.clock<10){
    const t=target(),o={battleId:a.battleId,sequence:seq++,now:a.clock,enemies:[t],ownAlive:true};
    const decision=p.chooseAmmo({battleId:a.battleId,now:a.clock,own:a.own,target:t,currentAmmo:a.mainAmmo,bank:a.bank,lastShot});
    a.setIntent({battleId:a.battleId,sequence:o.sequence,issuedAt:o.now,expiresAt:o.now+1.5,mainTargetId:t.id,firingSide:1,
      navigation:{gear:0,rudder:0},mainAmmo:decision.ammo,allowMain:true},o);
    const r=a.step(o,.5);events.push(...r.events);for(const e of r.events)if(e.kind==='main_salvo')lastShot=e;
  }
  const shots=events.filter(e=>e.kind==='main_salvo');assert.equal(shots.length,1);assert.equal(shots[0].ammo,'AP');
  assert.equal(a.mainAmmo,'HE');assert.equal(a.stats.ammoChanges,1);assert(a.bank.every(b=>b.readyAt>=27));
});
check('repeated target class changes cannot repeatedly restart the same in-progress switch',()=>{
  const a=new OfflineExecutor(model,{battleId:'ammo-class-changes',own:{x:0,n:0,h:0,speed:0},initialGunRelativeDegrees:90,ammoSwitchPolicy:'full_reload'}),p=new AmmunitionPolicy(model);
  let seq=0,lastShot=null;
  while(a.clock<26){
    const kind=a.clock<5?'Destroyer':Math.floor(a.clock/5)%2?'Battleship':'Destroyer',t=target(kind,kind==='Destroyer'?18000:97200,{id:kind});
    const o={battleId:a.battleId,sequence:seq++,now:a.clock,enemies:[t],ownAlive:true};
    const r=p.chooseAmmo({battleId:a.battleId,now:a.clock,own:a.own,target:t,currentAmmo:a.mainAmmo,bank:a.bank,lastShot});
    a.setIntent({battleId:a.battleId,sequence:o.sequence,issuedAt:o.now,expiresAt:o.now+1.5,mainTargetId:t.id,firingSide:1,
      navigation:{gear:0,rudder:0},mainAmmo:r.ammo,allowMain:true},o);
    for(const e of a.step(o,.5).events)if(e.kind==='main_salvo')lastShot=e;
  }
  assert.equal(a.stats.ammoChanges,1);assert(a.bank.every(b=>b.readyAt<30));
});
const report={schema:1,passed:checks.every(c=>c.passed),checks,cases,clientInputs:0,
  modelScope:'uncalibrated AP/HE effective-damage hypothesis; no live ammo binding or guaranteed target destruction'};
fs.writeFileSync('output/ammunition-policy-checks.json',JSON.stringify(report,null,2));
console.log(JSON.stringify({passed:report.passed,checks:checks.length,failed:checks.filter(c=>!c.passed)},null,2));
if(!report.passed)process.exitCode=1;
