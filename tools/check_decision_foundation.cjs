const fs=require('node:fs'),assert=require('node:assert/strict');
const {DecisionFoundation,bindProfile}=require('../wows_autopilot/decision_foundation.js');
const {create}=require('../wows_autopilot/board_planner.js');
const {seedBank}=require('../wows_autopilot/sustained_tactics.js');
const {model}=JSON.parse(fs.readFileSync('output/board-planner-input.json','utf8'));
const catalog=JSON.parse(fs.readFileSync('output/tactical-ship-catalog.json','utf8'));
function packet(clock=100,sequence=1,battleId='offline-1'){
  const own=create(model).initial({x:0,n:0,h:0,speed:26});
  return {schema:1,build:'13699633',ownParameterId:4074714928,units:'km_degrees_knots_game_seconds',battleId,sequence,gameClock:clock,
    map:{frame:'centered_east_north_km',calibrationId:'synthetic-map-calibration',widthKm:36,heightKm:48},own,healthFraction:.8,mainRangeKm:16,
    bank:seedBank(model,40,clock),bankObservedAt:clock,applied:{gear:own.gear,rudder:0},
    visibleEnemies:[{id:'A',parameterId:4276041424,x:5,n:10,h:140,speed:20,yaw:0,healthFraction:.8,observedAt:clock,
      policy:{source:'explicit offline policy assumptions',version:1,effectiveRangeKm:30,advantageRangeKm:9,closePressure:.5,
        speedUpperKnots:35,turnRateUpperDegS:2,accelerationUpperKnotsS:.5}}],
    confirmedRemovedIds:[],commitment:null,mountBindingVerified:true,navigationClearanceKnown:true,modelScopeValidated:true};
}
let checks=0;const check=f=>{f();checks++;};
check(()=>{
  // Exercise the real adapter as well as its base class. It seeds context
  // before calling super.prepare, even on the first observation.
  const {DirectorFoundation}=require('./director_training_worker.cjs');
  const {loadSurfaceShipCatalog}=require('../wows_autopilot/surface_ship_catalog.js');
  const adapter=new DirectorFoundation(model,loadSurfaceShipCatalog());
  function input(id,session,seq){
    const p=packet(100+seq,seq,session);
    p.build=require('../wows_autopilot/client_revision').build;
    p.ownParameterId=id;
    p.visibleEnemies=[];
    p.publicMap={...p.map,mapName:'test',source:'synthetic fixture',obstacles:[],searchWaypoints:[{x:0,n:5}]};
    return p;
  }
  for(const id of [4074714928,3319740208,4074714928]){
    const session=String(id);
    assert.throws(()=>adapter.prepare(input(3330225968,session,1),101),/identity mismatch/);
    const first=adapter.prepare(input(id,session,1),101);
    assert.equal(first.status,'planning_proposal');
    assert.equal(adapter.ownParameterId,id);
    assert.throws(()=>adapter.prepare(input(id===4074714928?3319740208:4074714928,session,2),102),
                  /identity changed/);
    assert.equal(adapter.sequence,1);
    assert.equal(adapter.prepare(input(id,session,2),102).sourceSequence,2);
  }
  if(process.argv.includes('--shared-bundle-stdin')){
    const bundle=JSON.parse(fs.readFileSync(0,'utf8'));
    const {spawnSync}=require('node:child_process');
    function request(id,session,seq,modelBundle=bundle){
      const p=input(id,session,seq);
      p.sharedMotion=modelBundle;
      Object.assign(p.own,{enginePreviousGear:p.own.gear,courseSlip:0,turnDrag:0,cruising:false});
      return JSON.stringify({packet:p,now:p.gameClock});
    }
    const bad=structuredClone(bundle);
    bad.identity.build='unknown';
    const lines=[
      request(3319740208,'first',1,bad),
      request(3319740208,'first',1),
      request(4074714928,'first',2),
      request(3319740208,'first',2),
      request(4074714928,'second',1),
      request(3330225968,'third',1),
    ];
    const run=spawnSync(process.execPath,[require.resolve('./director_training_worker.cjs'),'--require-shared-motion'],
      {input:lines.join('\n')+'\n',encoding:'utf8',maxBuffer:4*1024*1024,timeout:15000,windowsHide:true});
    if(run.error)throw run.error;
    assert.equal(run.status,0,run.stderr);
    const replies=run.stdout.trim().split('\n').map(line=>JSON.parse(line));
    assert.deepEqual(replies.map(r=>r.status),['observation_rejected','planning_proposal','observation_rejected',
      'planning_proposal','planning_proposal','observation_rejected'],replies.map(r=>r.error||r.status).join('; '));
    assert.match(replies[2].error,/identity changed/);
  }
});
// The portable verifier must never generate fixtures or start a game.
if(process.argv.includes('--director-smoke'))process.exit(0);
check(()=>{
  const a=new DecisionFoundation(model,catalog),p=packet();
  p.ownParameterId=3319740208;
  a.prepare(p,100);
  assert.throws(()=>a.prepare(packet(101,2),101),/identity changed/);
  assert.equal(a.sequence,1);
  a.prepare(packet(101,2,'new-battle'),101);
  const npc=packet(102,3,'bots');npc.ownParameterId=3330225968;
  assert.throws(()=>a.prepare(npc,102),/identity mismatch/);
});
check(()=>{
  const a=new DecisionFoundation(model,catalog),p=packet();
  Object.assign(p.visibleEnemies[0],{hpAbsolute:100000,maxHpObserved:125000,healthFraction:.8});
  const r=a.prepare(p,100);
  assert.equal(r.strategy.threatAssessments[0].damage.targetHealth,100000);
  assert.notEqual(r.strategy.threatAssessments[0].damage.targetHealth,catalog.ships['4276041424'].base_health*.8);
});
check(()=>{
  const a=new DecisionFoundation(model,catalog),p=packet();
  Object.assign(p.visibleEnemies[0],{hpAbsolute:100000,maxHpObserved:90000});
  assert.throws(()=>a.prepare(p,100),/health/);
});
check(()=>{const dm=catalog.ships['4273911792'];assert.equal(dm.batteries.artillery[0].mounts[0].reload_s,5.5);assert(dm.nominal_alpha_capacity_per_second_interval[1]>0);assert.equal(dm.effective_loadout_known,false);});
check(()=>{const shim=catalog.ships['4282267344'];assert.equal(shim.batteries.torpedoes.length,3);assert.equal(shim.torpedo_configuration_ambiguous,true);});
check(()=>{assert.throws(()=>bindProfile(catalog,4282267344,packet().visibleEnemies[0].policy),/torpedo/);});
check(()=>{assert.throws(()=>bindProfile(catalog,999,packet().visibleEnemies[0].policy),/unsupported/);});
check(()=>{
  const a=new DecisionFoundation(model,catalog),p=packet(),r=a.prepare(p,100.1);
  assert.equal(r.execute,false);assert.equal(r.weaponReleaseAuthorized,false);assert.equal(r.execution.fireTarget,'A');
  assert.equal(r.diagnostics.visibleContactBindings[0].parameterId,4276041424);
  assert.equal(a.requireCurrent(r,{battleId:p.battleId,sequence:1,now:101}).execute,false);
  assert.throws(()=>a.requireCurrent(r,{battleId:p.battleId,sequence:1,now:103}),/lease/);
  assert.throws(()=>a.requireCurrent(r,{battleId:'other',sequence:1,now:101}),/lease/);
  assert.throws(()=>a.prepare(p,100.1),/advance/);
});
check(()=>{
  const a=new DecisionFoundation(model,catalog),p=packet();p.mountBindingVerified=false;
  const r=a.prepare(p,100);assert(r.integrationVetoes.includes('mount_identity_or_yaw_binding_unverified'));
  assert.throws(()=>a.requireCurrent(r,{battleId:p.battleId,sequence:1,now:100}),/prerequisites/);
});
check(()=>{const a=new DecisionFoundation(model,catalog),p=packet();assert.throws(()=>a.prepare(p,102),/expired/);assert.equal(a.context,null);});
check(()=>{const a=new DecisionFoundation(model,catalog),p=packet();p.visibleEnemies[0].observedAt=90;assert.throws(()=>a.prepare(p,100),/expired/);});
check(()=>{const a=new DecisionFoundation(model,catalog),p=packet();p.units='meters';assert.throws(()=>a.prepare(p,100),/units/);});
check(()=>{const a=new DecisionFoundation(model,catalog),p=packet();p.ownParameterId=4276041424;assert.throws(()=>a.prepare(p,100),/identity/);});
check(()=>{
  const a=new DecisionFoundation(model,catalog);a.prepare(packet(),100);
  const p=packet(101,2);p.visibleEnemies=[];const r=a.prepare(p,101);assert.equal(r.execution.fireTarget,null);assert.deepEqual(r.diagnostics.missingContacts,['A']);
  assert.equal(a.memory.get('A').x,5);
  const p2=packet(1,1,'offline-2');p2.visibleEnemies=[];const r2=a.prepare(p2,1);assert.deepEqual(r2.diagnostics.missingContacts,[]);assert.equal(a.memory.size,0);
});
check(()=>{
  const a=new DecisionFoundation(model,catalog);a.prepare(packet(),100);const p=packet(101,2);p.visibleEnemies=[];p.confirmedRemovedIds=['A'];
  const r=a.prepare(p,101);assert.equal(r.strategy.mode,'no_contact');assert.deepEqual(r.diagnostics.missingContacts,[]);
});
check(()=>{
  const a=new DecisionFoundation(model,catalog);a.prepare(packet(),100);const p=packet(101,2);p.map.widthKm=60;
  assert.throws(()=>a.prepare(p,101),/calibration/);assert.equal(a.sequence,1);
});
check(()=>{
  const a=new DecisionFoundation(model,catalog),p=packet();p.visibleEnemies.push(structuredClone(p.visibleEnemies[0]));
  assert.throws(()=>a.prepare(p,100),/unique/);
});
check(()=>{
  const a=new DecisionFoundation(model,catalog),p=packet();p.commitment={target:'A',side:-1,mode:'track',angle:140,gear:3,battleId:'old'};
  assert.throws(()=>a.prepare(p,100),/commitment/);
});
check(()=>{
  const a=new DecisionFoundation(model,catalog),p=packet();delete p.commitment;
  const r=a.prepare(p,100);assert(r.integrationVetoes.includes('attack_sector_commitment_not_declared'));
});
check(()=>{
  const a=new DecisionFoundation(model,catalog),p=packet();p.bank[0].available=false;
  const r=a.prepare(p,100);assert.equal(r.weaponReleaseAuthorized,false);
  p.sequence=2;p.gameClock=101;p.visibleEnemies[0].observedAt=101;delete p.bank[0].available;
  assert.throws(()=>a.prepare(p,101),/availability/);
});
check(()=>{
  const p=packet(),a=new DecisionFoundation(model,catalog);p.visibleEnemies[0].parameterId=4273911792;
  const r=a.prepare(p,100);assert.equal(r.diagnostics.visibleContactBindings[0].kind,'Cruiser');
  assert.equal(r.diagnostics.visibleContactBindings[0].maximumMainCaliberMm,203);
});
check(()=>{
  const p=packet(),a=new DecisionFoundation(model,catalog);p.bankObservedAt=90;
  assert.throws(()=>a.prepare(p,100),/mount observation expired/);
});
check(()=>{
  const a=new DecisionFoundation(model,catalog);a.prepare(packet(),100);const p=packet(101,2);p.visibleEnemies[0].parameterId=4273911792;
  assert.throws(()=>a.prepare(p,101),/model identity changed/);assert.equal(a.sequence,1);
});
check(()=>{
  const a=new DecisionFoundation(model,catalog),p=packet();p.visibleEnemies[0].healthFraction=0;
  assert.throws(()=>a.prepare(p,100),/health fraction/);
});
fs.writeFileSync('output/decision-foundation-packet-example.json',JSON.stringify({packet:packet(),now:100.1},null,2));
fs.writeFileSync('output/decision-foundation-checks.json',JSON.stringify({passed:checks,clientInputs:0,shipFacts:4},null,2));
console.log(JSON.stringify({passed:checks,clientInputs:0}));
