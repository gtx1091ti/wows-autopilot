/* Audit actual execution events and terminal environmental evidence. */
const fs=require('node:fs'),assert=require('node:assert/strict');
const crypto=require('node:crypto');
const ids=['open-32-complete','islands-36-complete','wide-48x36-transfer'];
function audit(report){
  const checks=[],check=(label,test)=>{try{test();checks.push({label,passed:true});}catch(e){checks.push({label,passed:false,error:e.message});}};
  const env=report.environment,events=report.executionEvents;
  check('zero client input',()=>assert.equal(report.summary.clientInputs,0));
  check('victory agrees with full roster health and living own ship',()=>{
    assert.equal(report.summary.battleStatus,'victory');assert(env.ownHealth>0);
    assert(env.enemies.every(e=>e.health===0&&!e.active));assert.equal(env.confirmedRemovedIds.length,report.scene.enemies.length);
    assert(env.events.some(e=>e.kind==='battle_victory'&&e.reason==='complete_declared_roster_HP_zero'));
  });
  check('terminal observation belongs to actual completion clock',()=>{
    const row=report.rows.at(-1);assert.equal(row.t,report.summary.clock);assert.equal(row.battleStatus,report.summary.battleStatus);
    assert.equal(row.health,env.ownHealth);assert.deepEqual([...row.confirmedRemovedIds].sort(),[...env.confirmedRemovedIds].sort());
  });
  check('navigation is confirmed one incremental channel at a time',()=>{
    let last=-Infinity;for(const e of events.filter(e=>e.kind==='navigation_applied')){
      assert(e.at-last>=1-1e-7);last=e.at;
      const delta=Math.abs(e.previous.gear-e.applied.gear)+Math.abs(e.previous.rudder-e.applied.rudder);assert.equal(delta,1);
    }
  });
  check('main mount reload and physical ownership persist through target changes',()=>{
    const previous=new Map();for(const e of events.filter(e=>e.kind==='main_salvo')){
      assert.equal(e.weaponReleaseAuthorized,false);assert.equal(e.barrels,e.mountIndices.length*2);
      assert.equal(new Set(e.mountIndices).size,e.mountIndices.length);assert(e.releaseTarget.visible&&e.releaseTarget.active);
      for(const mount of e.mountIndices){if(previous.has(mount))assert(e.at-previous.get(mount)>=27-1e-7);previous.set(mount,e.at);}
      assert(e.arrivalAt>=e.at);
    }
  });
  check('no physical navigation contacts in accepted route',()=>assert.equal(report.summary.ownNavigationContacts,0));
  check('map obstacles and dimensions present',()=>{
    assert(report.scene.map.widthKm>0&&report.scene.map.heightKm>0);assert(Array.isArray(report.scene.map.obstacles));
    assert.equal(report.scene.map.calibration,'synthetic_layout_not_a_verified_WoWS_map');
  });
  check('implementation and static gun facts are versioned',()=>{
    assert.equal(Object.keys(report.implementationHashes||{}).length,10);assert(Object.keys(report.secondarySourceHashes||{}).length>=2);
    for(const [path,hash] of Object.entries(report.implementationHashes))
      assert.equal(crypto.createHash('sha256').update(fs.readFileSync(path)).digest('hex'),hash,'stale implementation evidence: '+path);
    for(const [path,hash] of Object.entries(report.secondarySourceHashes))
      assert.equal(crypto.createHash('sha256').update(fs.readFileSync(path)).digest('hex'),hash,'static source changed: '+path);
    assert.equal(Object.keys(report.inputHashes||{}).length,3);
    for(const [path,hash] of Object.entries(report.inputHashes))
      assert.equal(crypto.createHash('sha256').update(fs.readFileSync(path)).digest('hex'),hash,'input model changed: '+path);
  });
  check('repair accounting cannot create unbounded or unobserved health',()=>{
    assert(Math.abs(env.ownMaxHealth-report.summary.ownDamage+report.summary.ownRecovered-env.ownHealth)<1e-5);
    const uses=env.events.filter(e=>e.kind==='repair_activated');
    if(env.assumptions.repair){assert(uses.length<=env.assumptions.repair.charges);
      for(let i=1;i<uses.length;i++)assert(uses[i].t-uses[i-1].t>=env.assumptions.repair.durationSeconds+env.assumptions.repair.cooldownSeconds-1e-7);
    }else assert.equal(uses.length,0);
  });
  const incomingTorpedoLaunches=env.events.filter(e=>e.kind==='enemy_torpedoes_launched').length;
  return {id:report.scene.id,incomingEnabled:report.summary.incomingEnabled,passed:checks.every(c=>c.passed),checks,
    summary:report.summary,incomingTorpedoLaunches,
    incomingShellLaunches:env.events.filter(e=>e.kind==='enemy_shell_launched').length,
    interpretation:report.summary.incomingEnabled?'Nominal uncalibrated incoming model; not a measured live survival rate.':'Outgoing fire and lifecycle only; survival not tested.'};
}
function main(){
  const cases=[],missing=[];
  for(const id of ids)for(const mode of ['outgoing','incoming']){
    const path='output/full-battle/'+id+'-'+mode+'.json';
    if(!fs.existsSync(path)){missing.push(path);continue;}cases.push(audit(JSON.parse(fs.readFileSync(path,'utf8'))));
  }
  const report={schema:1,clientInputs:0,allSixNominalEpisodesPassed:missing.length===0&&cases.every(c=>c.passed),missing,cases,
    scope:'declared synthetic maps and expected damage with the local offline execution adapter',
    realMapAndGameAcceptance:false,aimProjectionValidated:false,damageCalibrationValidated:false};
  fs.writeFileSync('output/full-battle/audit.json',JSON.stringify(report,null,2));
  console.log(JSON.stringify({passed:report.allSixNominalEpisodesPassed,missing,cases:cases.map(c=>({id:c.id,incoming:c.incomingEnabled,passed:c.passed,
    status:c.summary.battleStatus,time:c.summary.clock,HP:c.summary.ownHealth,torpedoLaunches:c.incomingTorpedoLaunches,failures:c.checks.filter(k=>!k.passed)}))}));
  if(!report.allSixNominalEpisodesPassed)process.exitCode=1;
}
module.exports={audit};if(require.main===module)main();
