/* Behavioral checks of real planner/command/rollout wiring, without IO. */
const fs=require('node:fs'),assert=require('node:assert/strict'),crypto=require('node:crypto');
const {SustainedPlanner,seedBank,enemyForecast,clone,trainBank,salvoReadiness,bearing,signed}=require('../wows_autopilot/sustained_tactics.js');
const {BattleDirector}=require('../wows_autopilot/battle_director.js');
const {phaseAt,stripCycle}=require('../wows_autopilot/reload_hull_cycle.js');
const {model}=JSON.parse(fs.readFileSync('output/board-planner-input.json','utf8'));
const checks=[],evidence=[];
function check(name,fn){try{fn();checks.push({name,passed:true});}catch(error){checks.push({name,passed:false,error:error.stack});}}
function enemy(id='A',b=25,d=11.8,speed=27,h=0){return {id,kind:'Battleship',x:d*Math.sin(b*Math.PI/180),n:d*Math.cos(b*Math.PI/180),h,speed,yaw:0,
  active:true,visible:true,hp:100,profile:{main:1,brawl:.5,closeRange:9,range:26,maxSpeed:35,maxTurn:2,maxAcceleration:1,
    opportunity:1,torpedoCapable:false,binding:{kind:'Battleship',baseHealth:97200}}};}
function fixture({speed=30,gear=4,range=11.8,ready=127,extra=[]}={}){
  const planner=new SustainedPlanner(model,{horizon:60,adaptiveHorizon:false,navigationIntervalSeconds:1});
  const own=planner.motion.initial({x:0,n:0,h:0,speed});own.gear=gear;
  const obs={now:100,own,enemies:[enemy('A',25,range),...extra],bank:seedBank(model,25,ready),
    applied:{gear,rudder:0,navigationWait:1},commitment:{target:'A',side:1,mode:'track',angle:38,gear},
    healthFraction:1,duelStrength:1,bounds:24,mainRangeKm:16};
  return {planner,obs};
}
function apply(planner,obs){
  const forecasts=[enemyForecast(obs.enemies,planner.horizon,.5,'hold',obs.own)];
  const base=planner.simulate(obs,stripCycle(obs.commitment),forecasts[0]);
  return planner.applyReloadHull(obs,base,forecasts,{mode:'sustain_duel'});
}
function move(planner,obs,combo,seconds){
  const out=clone(obs);
  for(let t=0;t<seconds;t+=.5){
    out.own=planner.advance(out.own,out.applied,out.enemies,combo,.5,planner.motion,out.now);
    for(const e of out.enemies){e.x+=Math.sin(e.h*Math.PI/180)*e.speed*.0026854*.5;e.n+=Math.cos(e.h*Math.PI/180)*e.speed*.0026854*.5;}
    out.now+=.5;
  }
  out.commitment=combo;return out;
}
function brief(out){return {combo:out.chosen.combo,audit:out.audit,pressure:out.chosen.peak,risk:out.chosen.risk,
  outsideRisk:out.chosen.outsideRisk,gun:out.chosen.reloadHullAudit?.fullShotAt,recovery:out.chosen.reloadHullAudit?.recoveredAt};}

check('fast same-side all-loading battery can open and return across three motion branches',()=>{
  const {planner,obs}=fixture(),out=apply(planner,obs);evidence.push({case:'fast1v1',...brief(out)});
  assert.equal(out.chosen.combo.reloadHull.kind,'cycle');assert.equal(out.audit.branchCount,3);
  assert(out.audit.candidates.filter(c=>c.kind==='cycle'&&c.supported).every(c=>c.gunWindows.every(Number.isFinite)&&c.recoveries.every(Number.isFinite)));
  assert.equal(out.chosen.combo.angle,38);assert.equal(out.audit.activeAngle,32);assert.equal(out.audit.enemyReloadKnown,false);
});
check('slow close-range coasting preserves defensive half battery instead of an impossible full round trip',()=>{
  const {planner,obs}=fixture({speed:4,gear:0,range:4.8,ready:108});obs.enemies[0].h=205;obs.enemies[0].speed=30;
  const out=apply(planner,obs);evidence.push({case:'slowclose',...brief(out)});
  assert.equal(out.chosen.combo.gear,0,'a reload maneuver cannot raise a stopped telegraph');
  assert.equal(out.chosen.combo.reloadHull.kind,'defensive_hold');assert.equal(out.audit.activeAngle,32);
  assert.equal(out.audit.expectedFullShotAt,null);assert(out.chosen.shots>0);
});
check('opposite-side battleship prevents target-only gun reward from justifying the same opening',()=>{
  const {planner,obs}=fixture({extra:[enemy('B',-150,8,22,0)]}),out=apply(planner,obs);evidence.push({case:'other_side_BB',...brief(out)});
  assert.notEqual(out.chosen.combo.reloadHull?.kind,'cycle');
  assert(out.audit.candidates.filter(c=>c.kind==='cycle').every(c=>!c.supported));
});
check('one operational ready mount prevents a new reload-closing maneuver',()=>{
  const {planner,obs}=fixture();obs.bank[0].readyAt=obs.now;
  const out=apply(planner,obs);assert.equal(out.chosen.combo.reloadHull,undefined);
  assert.equal(out.audit.reason,'available_ready_mount_prevents_new_cycle');
});
check('without a threatening battleship there is no automatic loss of full fire for an armor cycle',()=>{
  const {planner,obs}=fixture();obs.enemies[0].kind='Cruiser';obs.enemies[0].profile.binding.kind='Cruiser';
  assert.equal(apply(planner,obs).chosen.combo.reloadHull,undefined);
});
check('successive fresh observations preserve the original source-clock anchor',()=>{
  const {planner,obs}=fixture();let out=apply(planner,obs),current=obs;const anchor=out.chosen.combo.reloadHull.anchorClock,id=out.audit.id;
  for(let i=0;i<5;i++){
    current=move(planner,current,out.chosen.combo,1);out=apply(planner,current);
    assert.equal(out.chosen.combo.reloadHull.anchorClock,anchor);assert.equal(out.audit.id,id);
  }
});
check('new READY observation preempts a closed waiting phase without inventing a new reload',()=>{
  const {planner,obs}=fixture(),first=apply(planner,obs),current=move(planner,obs,first.chosen.combo,1);
  current.bank[0].readyAt=current.now;
  const out=apply(planner,current);assert.equal(out.chosen.combo.reloadHull,undefined);
  assert.equal(out.audit.reason,'ready_mount_preempts_closing_wait');
});
check('a real new all-loading epoch may start a new anchor after the previous shot opportunity',()=>{
  const {planner,obs}=fixture(),first=apply(planner,obs),current=move(planner,obs,first.chosen.combo,27);
  current.bank.forEach(b=>b.readyAt=current.now+27);
  const out=apply(planner,current);assert.equal(out.chosen.combo.reloadHull?.anchorClock,current.now);
});
check('a partial release keeps the remaining ready mounts eligible instead of restarting a whole-battery cycle',()=>{
  const {planner,obs}=fixture(),first=apply(planner,obs),current=move(planner,obs,first.chosen.combo,27);
  current.bank[0].readyAt=current.now+27;current.bank[1].readyAt=current.now+27;
  const out=apply(planner,current);assert.equal(out.chosen.combo.reloadHull,undefined);
  assert.equal(out.audit.reason,'partial_release_preserves_remaining_ready_opportunity');
});
check('changed target/side invalidates rather than transporting an old program into a new engagement',()=>{
  for(const changed of [{side:-1},{target:'B'}]){
    const {planner,obs}=fixture({extra:[enemy('B',35,14,27,0)]}),first=apply(planner,obs);
    const current=move(planner,obs,first.chosen.combo,1);current.commitment={...current.commitment,...changed};
    const out=apply(planner,current);assert.equal(out.chosen.combo.reloadHull,undefined);
  }
});
check('observed motion deviation invalidates and the same reload cannot restart its clock',()=>{
  const {planner,obs}=fixture(),first=apply(planner,obs),current=move(planner,obs,first.chosen.combo,1);
  current.own.x+=.5;
  const out=apply(planner,current);assert.equal(out.chosen.combo.reloadHull,undefined);assert.equal(out.audit.reason,'observed_hull_departed_prediction');
  current.now+=1;const again=apply(planner,current);assert.equal(again.chosen.combo.reloadHull,undefined);
  assert.equal(again.audit.reason,'same_reload_epoch_not_restarted');
});
check('actual command and candidate rollout use the same phase with no hidden wall clock',()=>{
  const {planner,obs}=fixture(),out=apply(planner,obs),combo=out.chosen.combo;
  const forecast=enemyForecast(obs.enemies,planner.horizon,.5,'hold',obs.own);
  const prediction=planner.simulate(obs,combo,forecast,{details:true,horizonSeconds:40});
  let current=obs;
  for(let t=0;t<=40;t+=1){
    const expected=prediction.rows.find(r=>r.t===t);assert(expected);
    assert(Math.hypot(expected.x-current.own.x,expected.n-current.own.n)<1e-10);
    if(t<40)current=move(planner,current,combo,1);
  }
  assert.equal(phaseAt(combo.reloadHull,obs.now).activeAngle,32);
  assert.equal(phaseAt(combo.reloadHull,combo.reloadHull.openingAt).activeAngle,38);
  // Both headings can require the same saturated rudder at a single starting yaw.
  // Somewhere around the requested posture the two phases must produce distinct orders.
  assert(Array.from({length:360},(_,h)=>({...obs.own,h})).some(own=>{
    const tucked=planner.command(own,obs.enemies,combo,obs.now);
    const open=planner.command(own,obs.enemies,combo,combo.reloadHull.openingAt);
    return tucked.rudder!==open.rudder;
  }));
});
check('expired proposal phase cannot keep controlling rudder past its anchored deadline',()=>{
  const {planner,obs}=fixture(),out=apply(planner,obs),combo=out.chosen.combo;
  assert.equal(phaseAt(combo.reloadHull,combo.reloadHull.expiresAt),null);
  assert.deepEqual(planner.command(obs.own,obs.enemies,combo,combo.reloadHull.expiresAt),
    planner.command(obs.own,obs.enemies,stripCycle(combo),combo.reloadHull.expiresAt));
});
check('a fresh intervening battleship revalidates the entire remaining motion, not only the chosen target',()=>{
  const {planner,obs}=fixture(),first=apply(planner,obs),current=move(planner,obs,first.chosen.combo,1);
  current.enemies.push(enemy('B',-150,8,22,0));const out=apply(planner,current);
  assert.notEqual(out.chosen.combo.reloadHull?.kind,'cycle');
});
check('global decision sees the phase forecast and never claims a phase is armor or firing permission',()=>{
  const {planner,obs}=fixture();const before=performance.now();const out=planner.decide(obs);
  evidence.push({case:'global_decision',milliseconds:performance.now()-before,combo:out.combo,strategy:out.strategy.reloadHullCycle});
  assert(out.strategy.reloadHullCycle);assert.equal(out.strategy.reloadHullCycle.weaponReleaseAuthorized,false);
  assert.equal(out.strategy.reloadHullCycle.exactSafetyProven,false);
  assert.equal(out.combo.reloadHull?.kind,'cycle');
  assert.equal(out.strategy.engagementBasis.activePurposeAngle,out.strategy.reloadHullCycle.activeAngle);
});
check('full global replanning across fresh frames keeps an accepted anchor and firing side',()=>{
  const {planner,obs}=fixture();let out=planner.decide(obs),current=obs;
  const anchor=out.combo.reloadHull.anchorClock,side=out.combo.side,target=out.combo.target;
  for(let i=0;i<5;i++){
    current=move(planner,current,out.combo,1);out=planner.decide(current);
    assert.equal(out.combo.reloadHull?.anchorClock,anchor);assert.equal(out.combo.side,side);assert.equal(out.combo.target,target);
  }
});
check('continuous real planner command loop reaches its full gun window rather than cancelling on small score fluctuations',()=>{
  const {planner,obs}=fixture();let current=obs,decision=null;const rows=[],shots=[];
  for(let i=0;i<80;i++){
    if(i%2===0){
      decision=planner.decide(current);current.commitment=decision.combo;
      rows.push({clock:current.now,phase:decision.strategy.reloadHullCycle.phase,
        reason:decision.reason,anchor:decision.combo.reloadHull?.anchorClock,
        target:decision.combo.target,side:decision.combo.side,gear:decision.combo.gear,
        activeAngle:decision.strategy.reloadHullCycle.activeAngle,
        cycleReason:decision.strategy.reloadHullCycle.reason,
        currentScore:decision.currentForecast?.score,chosenScore:decision.forecast?.score,
        top:decision.top,
        measuredAngle:Math.abs(signed(bearing(current.own,current.enemies[0])-current.own.h))});
    }
    current=move(planner,current,decision.combo,.5);
    const relative=signed(bearing(current.own,current.enemies[0])-current.own.h);
    trainBank(model,current.bank,relative,.5);
    const battery=salvoReadiness(model,current.bank,relative,current.now);
    if(battery.canFire){
      shots.push({clock:current.now,barrels:battery.barrels});
      for(const k of battery.ready)current.bank[k].readyAt=current.now+current.bank[k].reloadSeconds;
    }
  }
  fs.mkdirSync('output/reload-hull-cycle',{recursive:true});
  fs.writeFileSync('output/reload-hull-cycle/continuous-clock-check.json',JSON.stringify({synthetic:true,gameInputs:0,rows,shots},null,2));
  assert.equal(shots[0]?.barrels,8);assert(shots[0].clock<=128);
  assert(rows.filter(r=>r.clock<shots[0].clock).every(r=>r.anchor===100));
  assert(rows.every(r=>r.target==='A'&&r.side===1));
});
check('map navigation replacement cancels the tactical phase ownership',()=>{
  const map={widthKm:36,heightKm:36,obstacles:[],searchWaypoints:[{x:0,n:7}]};
  const {planner,obs}=fixture(),first=apply(planner,obs);
  const director=new BattleDirector(model,map,{planner});
  const transit={...obs,enemies:[],commitment:first.chosen.combo};const out=director.decide(transit);
  assert.equal(out.combo.reloadHull,undefined);assert.equal(planner.reloadHullPlan,null);
});
const files=['wows_autopilot/reload_hull_cycle.js','wows_autopilot/sustained_tactics.js',
  'wows_autopilot/battle_director.js','wows_autopilot/decision_foundation.js','tools/check_reload_hull_cycle.cjs'];
const report={checks,evidence,passed:checks.every(c=>c.passed),gameInputs:0,liveValidated:false,
  sourceHashes:Object.fromEntries(files.map(f=>[f,crypto.createHash('sha256').update(fs.readFileSync(f)).digest('hex')]))};
fs.mkdirSync('output/reload-hull-cycle',{recursive:true});fs.writeFileSync('output/reload-hull-cycle/checks.json',JSON.stringify(report,null,2));
console.log(JSON.stringify({passed:report.passed,checks:checks.length,failures:checks.filter(c=>!c.passed)}));
if(!report.passed)process.exitCode=1;
