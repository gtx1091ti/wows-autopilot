/* Actual Director worker seam and exact per-source allocation cache, no IO. */
const fs=require('node:fs'),assert=require('node:assert/strict'),crypto=require('node:crypto');
const {DirectorFoundation,loadSecondaryBundle,createSecondaryAllocation}=require('./director_training_worker.cjs');
const {loadSurfaceShipCatalog}=require('../wows_autopilot/surface_ship_catalog.js');
const {mountCoverage,allocateSecondary}=require('../wows_autopilot/secondary_battery.js');
const {seedBank}=require('../wows_autopilot/sustained_tactics.js');
const {create}=require('../wows_autopilot/board_planner.js');
const {model}=JSON.parse(fs.readFileSync('output/board-planner-input.json','utf8'));
const loaded=loadSecondaryBundle(),checks=[];
function check(name,fn){fn();checks.push({name,passed:true});}
const own={x:0,n:0,h:0,teamId:1};
const contact=(id,b=25,d=8)=>({id,x:Math.sin(b*Math.PI/180)*d,n:Math.cos(b*Math.PI/180)*d,
  active:true,visible:true,teamId:2,hp:100});
function configured(packet={secondaryRangeKm:12.5}){const a=createSecondaryAllocation(loaded.bundle);a.reset(packet);return a;}

check('source-bound 20-mount facts replace coarse angle reward',()=>{
  assert.equal(loaded.provenance.physicalMountCount,20);assert.equal(loaded.provenance.liveVerified,false);
  const a=configured();const result=a.allocation(own,[contact('A')],'A');
  assert(Math.abs(result.totalAssignedFraction-mountCoverage(loaded.bundle,25).fraction)<1e-12);
  assert(result.totalAssignedFraction>.73);assert.notEqual(result.totalAssignedFraction,(25-5)/45);
});
check('packet range controls allocation and a new source does not borrow the old range',()=>{
  const a=configured({secondaryRangeKm:6});assert.equal(a.allocation(own,[contact('A')],'A').totalAssignedFraction,0);
  a.reset({secondaryRangeKm:9});assert(a.allocation(own,[contact('A')],'A').totalAssignedFraction>0);
  assert.equal(a.diagnostics().rangeKm,9);
});
check('unknown live range is not credited as the bridge planning fallback',()=>{
  for(const packet of [{},{secondaryRangeKm:null},{secondaryRangeKm:12.5,ownWeaponRanges:{secondaryKnown:false,roles:{secondary:'last_observed_planning_only'}}}]){
    const a=configured(packet),result=a.allocation(own,[contact('A')],'A');
    assert.equal(result.opportunityKnown,false);assert.equal(result.totalAssignedFraction,0);assert.equal(a.diagnostics().rangeKnown,false);
  }
  const a=configured({secondaryRangeKm:10,ownWeaponRanges:{secondaryKnown:true,roles:{secondary:'fresh_observed_effective_range'}}});
  assert.equal(a.diagnostics().rangeSource,'fresh_observed_effective_range');
});
check('priority behind a conservative obstacle does not absorb mounts from a clear recipient',()=>{
  const a=configured(),blocked=contact('blocked',0,10),clear=contact('clear',40,8);
  const result=a.allocation(own,[blocked,clear],'blocked',[{x:0,n:5,radiusKm:1}]);
  assert(result.allocations.some(r=>r.targetId==='clear'));assert(!result.allocations.some(r=>r.targetId==='blocked'));
  assert.equal(result.physicalBallisticClearanceVerified,false);
  assert.equal(result.occlusionSource,'conservative_navigation_circle_line_proxy');
});
check('one physical mount never feeds both recipients',()=>{
  const a=configured();const result=a.allocation(own,[contact('A',25),contact('B',-25)],'A');
  const ids=result.allocations.flatMap(r=>r.mountIds);assert.equal(new Set(ids).size,ids.length);
  assert(result.totalAssignedFraction<=loaded.bundle.totalPhysicalFraction+1e-12);
});
check('single target ordering matches the original allocator on exact angles and crowded cases',()=>{
  const compact=value=>value.allocations.map(r=>({targetId:r.targetId,mountIds:[...r.mountIds].sort(),fraction:r.fraction})).sort((a,b)=>String(a.targetId).localeCompare(String(b.targetId)));
  for(const count of [1,3,12])for(const h of [0,25,90,179.99])for(const priority of [null,'E0','E2']){
    const ship={...own,h},contacts=Array.from({length:count},(_,i)=>contact('E'+i,15+i*29,5+i*.45)),a=configured();
    const expected=compact(allocateSecondary(loaded.bundle,ship,contacts,{priorityTargetId:priority,rangeKm:12.5}));
    const actual=compact(a.allocation(ship,contacts,priority));
    assert.deepEqual(actual.map(r=>[r.targetId,r.mountIds]),expected.map(r=>[r.targetId,r.mountIds]));
    actual.forEach((r,i)=>assert(Math.abs(r.fraction-expected[i].fraction)<1e-12));
  }
});
check('equivalent mount coverage is reused after fresh geometry and recipient ordering',()=>{
  const a=configured(),targets=[contact('A'),contact('B',40)];
  a.allocation(own,targets,'A');a.allocation({...own},structuredClone(targets),'A');
  assert.equal(a.diagnostics().cacheHits,1);
  a.allocation({...own,h:.0000001},targets,'A');a.allocation(own,targets,'B');
  assert.equal(a.diagnostics().physicalEvaluations,2);
  a.reset({secondaryRangeKm:12.5});a.allocation(own,targets,'A');
  assert.equal(a.diagnostics().cacheHits,0);assert.equal(a.diagnostics().physicalEvaluations,1);
});
check('indexed coverage agrees on both sides of every physical sector and dead-zone edge',()=>{
  const a=configured(),target=contact('A',0,8);
  for(const m of loaded.bundle.mounts)for(const edge of [...m.sectorDegrees,...m.deadZonesDegrees.flat()]){
    for(const offset of [-1e-6,-1e-10,0,1e-10,1e-6]){
      const angle=m.baseDegrees+edge+offset;
      const actual=a.allocation({...own,h:-angle},[target],'A');
      assert.deepEqual(actual.allocations.flatMap(r=>r.mountIds),mountCoverage(loaded.bundle,angle).mountIds);
    }
  }
});
check('different obstacle geometry cannot reuse an allocation',()=>{
  const a=configured(),target=contact('A',0,10);
  assert(a.allocation(own,[target],'A',[]).totalAssignedFraction>0);
  const obstacles=[{x:0,n:5,radiusKm:1}];
  assert.equal(a.allocation(own,[target],'A',obstacles).totalAssignedFraction,0);
  obstacles[0].x=4;assert(a.allocation(own,[target],'A',obstacles).totalAssignedFraction>0);
});
check('actual DirectorFoundation keeps one-second cadence and publishes allocation provenance',()=>{
  const catalog=loadSurfaceShipCatalog(),adapter=new DirectorFoundation(model,catalog);
  const packet={schema:1,build:'13699633',ownParameterId:4074714928,units:'km_degrees_knots_game_seconds',
    battleId:'secondary-worker-check',sequence:1,gameClock:100,
    map:{frame:'centered_east_north_km',calibrationId:'synthetic-map',widthKm:36,heightKm:36},
    publicMap:{mapName:'synthetic-map',frame:'centered_east_north_km',calibrationId:'synthetic-map',
      source:'synthetic worker seam fixture',widthKm:36,heightKm:36,obstacles:[],searchWaypoints:[{x:0,n:8}]},
    own:create(model).initial({x:0,n:0,h:0,speed:26}),healthFraction:1,mainRangeKm:16,secondaryRangeKm:12.5,
    bank:seedBank(model,38,127),bankObservedAt:100,applied:{gear:3,rudder:0},
    visibleEnemies:[{id:'A',parameterId:4276041424,x:5,n:10,h:0,speed:20,yaw:0,healthFraction:1,observedAt:100,
      policy:{source:'declared fixture',version:1,effectiveRangeKm:26,advantageRangeKm:9,closePressure:.5,speedUpperKnots:40,turnRateUpperDegS:3,accelerationUpperKnotsS:2}}],
    confirmedRemovedIds:[],commitment:null};
  const proposal=adapter.prepare(packet,100),proof=proposal.diagnostics.director.secondaryModel;
  assert.equal(typeof adapter.director.planner.secondaryAllocator,'function');
  assert.equal(adapter.director.planner.navigationIntervalSeconds,1);assert(proof.physicalEvaluations>0);
  assert.equal(proof.physicalMountCount,20);assert.equal(proof.rangeKm,12.5);
  assert.equal(proposal.sourceSequence,1);assert.equal(proposal.expiresAt,102);assert.equal(proposal.execute,false);
});
const sources=['tools/director_training_worker.cjs','wows_autopilot/secondary_battery.js','output/schlieffen-secondary-mounts.json'];
const result={passed:true,checks:checks.length,cases:checks,clientInputs:0,liveVerified:false,
  sourceHashes:Object.fromEntries(sources.map(p=>[p,crypto.createHash('sha256').update(fs.readFileSync(p)).digest('hex')]))};
fs.writeFileSync('output/director-secondary-allocator-checks.json',JSON.stringify(result,null,2));
console.log(JSON.stringify({passed:true,checks:checks.length,clientInputs:0}));
