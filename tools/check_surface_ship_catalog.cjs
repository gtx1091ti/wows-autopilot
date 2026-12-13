// Offline integration checks for actual expanded facts and both process entrypoints.
const fs=require('node:fs'),path=require('node:path'),os=require('node:os');
const assert=require('node:assert/strict'),{spawnSync}=require('node:child_process');
const {loadSurfaceShipCatalog}=require('../wows_autopilot/surface_ship_catalog.js');
const {DecisionFoundation,bindProfile}=require('../wows_autopilot/decision_foundation.js');
const {create}=require('../wows_autopilot/board_planner.js');
const {seedBank}=require('../wows_autopilot/sustained_tactics.js');
const {model}=JSON.parse(fs.readFileSync('output/board-planner-input.json','utf8'));
const reviewed=JSON.parse(fs.readFileSync('output/tactical-ship-catalog.json','utf8'));
const catalog=loadSurfaceShipCatalog();
let checks=0;
const check=fn=>{fn();checks++;};
const policy=facts=>({source:'offline explicit surface defensive policy',version:1,
  effectiveRangeKm:Math.max(1,...[...facts.batteries.artillery,...facts.batteries.atba].map(b=>b.base_range_km||0)),
  advantageRangeKm:7,closePressure:.5,speedUpperKnots:Math.max(1,facts.base_speed_knots)*1.2,
  turnRateUpperDegS:3,accelerationUpperKnotsS:1,torpedoThreatBoundDeclared:true});
function packet(facts){
  const own=create(model).initial({x:0,n:0,h:0,speed:26});
  return {schema:1,build:catalog.build,ownParameterId:4074714928,units:'km_degrees_knots_game_seconds',
    battleId:'expanded-offline',sequence:1,gameClock:100,
    map:{frame:'centered_east_north_km',calibrationId:'synthetic-catalog-check',widthKm:36,heightKm:48},
    own,healthFraction:.8,mainRangeKm:16,bank:seedBank(model,40,100),bankObservedAt:100,
    applied:{gear:own.gear,rudder:0},visibleEnemies:[{id:'expanded',parameterId:facts.parameter_id,
      x:5,n:10,h:140,speed:Math.min(90,facts.base_speed_knots),yaw:0,healthFraction:.8,observedAt:100,policy:policy(facts)}],
    confirmedRemovedIds:[],commitment:null,mountBindingVerified:true,navigationClearanceKnown:true,modelScopeValidated:true};
}
const carrier=Object.values(catalog.ships).find(s=>s.kind==='AirCarrier'&&!s.batteries.artillery.length);
const fast=Object.values(catalog.ships).find(s=>s.base_speed_knots>70);
check(()=>{
  assert.equal(Object.keys(catalog.ships).length,1186);
  assert.equal(catalog.provenance.reviewedOverrideIds.length,4);
  for(const [id,ship] of Object.entries(reviewed.ships))assert.deepEqual(catalog.ships[id],ship);
});
check(()=>{
  for(const [id,ship] of Object.entries(reviewed.ships)){
    const p=policy(ship),actual=bindProfile(catalog,Number(id),p),prior=bindProfile(reviewed,Number(id),p);
    assert.deepEqual(actual,prior);
    const ratio=ship.nominal_alpha_capacity_per_second_interval[1]/reviewed.ships['4074714928'].nominal_alpha_capacity_per_second_interval[1];
    assert.equal(actual.main,Math.max(.1,Math.min(3,ratio)));
    assert.equal(actual.binding.maximumMainCaliberMm,Math.max(...ship.batteries.artillery.flatMap(b=>b.mounts.flatMap(m=>m.ammo.map(a=>(a.caliber_m||0)*1000)))));
  }
});
check(()=>{
  for(const ship of Object.values(catalog.ships)){
    const profile=bindProfile(catalog,ship.parameter_id,policy(ship));
    assert(Number.isFinite(profile.main),ship.name);
    assert(Number.isFinite(profile.binding.maximumMainCaliberMm),ship.name);
    assert(Number.isFinite(profile.maxSpeed)&&profile.maxSpeed>0,ship.name);
  }
});
check(()=>{
  const profile=bindProfile(catalog,carrier.parameter_id,policy(carrier));
  assert.equal(profile.main,0);assert.equal(profile.binding.maximumMainCaliberMm,0);
  assert.equal(profile.binding.airThreatModelled,false);
  assert.equal(profile.binding.mainBatteryAvailable,false);
  assert.equal(profile.binding.rangeRole,'secondary_or_declared_defensive_bound');
  const result=new DecisionFoundation(model,catalog).prepare(packet(carrier),100);
  assert.equal(result.status,'planning_proposal');assert.equal(result.execute,false);
  assert.equal(result.diagnostics.visibleContactBindings[0].kind,'AirCarrier');
});
check(()=>{
  const p=packet(fast);assert(p.visibleEnemies[0].speed>70);
  const result=new DecisionFoundation(model,catalog).prepare(p,100);
  assert.equal(result.status,'planning_proposal');
  p.own.speed=70.1;
  assert.throws(()=>new DecisionFoundation(model,catalog).prepare(p,100),/own motion state outside/);
});
check(()=>{
  assert.throws(()=>bindProfile(catalog,999999,policy(carrier)),/unsupported ship/);
  const invalid=structuredClone(catalog);invalid.ships[carrier.parameter_id].kind='Submarine';
  assert.throws(()=>bindProfile(invalid,carrier.parameter_id,policy(carrier)),/non-surface/);
});
check(()=>{
  const dir=fs.mkdtempSync(path.join(os.tmpdir(),'surface-catalog-'));
  try{
    fs.mkdirSync(path.join(dir,'output'));
    fs.writeFileSync(path.join(dir,'output/live-expanded-ship-catalog.json'),JSON.stringify({...reviewed,build:'wrong'}));
    fs.writeFileSync(path.join(dir,'output/tactical-ship-catalog.json'),JSON.stringify(reviewed));
    assert.throws(()=>loadSurfaceShipCatalog(dir),/build/);
  }finally{
    assert.equal(path.dirname(path.resolve(dir)),path.resolve(os.tmpdir()));
    assert(path.basename(dir).startsWith('surface-catalog-'));
    fs.rmSync(dir,{recursive:true,force:true});
  }
});
for(const tool of ['tools/plan_sustained_packet.cjs','tools/director_training_worker.cjs'])check(()=>{
  const p=packet(carrier);
  p.publicMap={frame:p.map.frame,mapName:'offline_catalog_map',calibrationId:p.map.calibrationId,
    source:'explicit offline empty arena',widthKm:p.map.widthKm,heightKm:p.map.heightKm,
    obstacles:[],searchWaypoints:[{x:0,n:5}]};
  const result=spawnSync(process.execPath,[tool],{input:JSON.stringify({packet:p,now:100})+'\n',
    encoding:'utf8',windowsHide:true,timeout:30000});
  assert.equal(result.status,0,result.stderr);
  const proposal=JSON.parse(result.stdout.trim());
  assert.equal(proposal.status,'planning_proposal',JSON.stringify(proposal));
  assert.equal(proposal.diagnostics.visibleContactBindings[0].parameterId,carrier.parameter_id);
  assert.equal(proposal.diagnostics.visibleContactBindings[0].mainBatteryAvailable,false);
  assert.equal(proposal.execute,false);assert.equal(proposal.weaponReleaseAuthorized,false);
  if(tool.includes('director'))assert.equal(proposal.diagnostics.director.used,true);
});
const result={passed:checks,shipFacts:Object.keys(catalog.ships).length,reviewedOverrides:4,
  allProfilesFinite:true,carrierMainPressure:0,airThreatModelled:false,clientInputs:0};
fs.writeFileSync('output/surface-ship-catalog-checks.json',JSON.stringify(result,null,2)+'\n');
console.log(JSON.stringify(result));
