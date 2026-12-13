/* Physical budget and angular geometry checks, not effective damage validation. */
const fs=require('node:fs'),crypto=require('node:crypto'),assert=require('node:assert/strict');
const {validateBundle,canBear,mountCoverage,allocateSecondary}=require('../wows_autopilot/secondary_battery.js');
const bundle=JSON.parse(fs.readFileSync('output/schlieffen-secondary-mounts.json','utf8'));
const own={x:0,n:0,h:0,teamId:1},rad=a=>a*Math.PI/180;
const contact=(id,a,d=7)=>({id,x:Math.sin(rad(a))*d,n:Math.cos(rad(a))*d,visible:true,active:true,teamId:2,hpAbsolute:20000});
let checks=0;const check=f=>{f();checks++;};const near=(a,b)=>assert(Math.abs(a-b)<1e-10,`${a} != ${b}`);
check(()=>{
  validateBundle(bundle);assert.equal(bundle.mounts.length,20);assert.equal(bundle.live_verified,false);
  near(bundle.mounts.reduce((n,m)=>n+m.weight,0),2);near(bundle.fullSideReference,6415.492957746479);
  for(const [file,hash]of Object.entries(bundle.sourceHashes))assert.equal(crypto.createHash('sha256').update(fs.readFileSync(file)).digest('hex'),hash);
});
for(const [a,w]of [[0,.14928649835345775],[15,.7338090010976949],[38,.8507135016465422],[57,1],[90,1],[140,.8507135016465422],[160,.7338090010976949],[180,.14928649835345775]])check(()=>{
  const c=mountCoverage(bundle,a),n=mountCoverage(bundle,-a);near(c.fraction,w);near(n.fraction,w);
  const allocation=allocateSecondary(bundle,own,[contact('A',a)]);
  near(allocation.totalAssignedFraction,w);assert.equal(allocation.allocations.length,1);
  assert.deepEqual(allocation.allocations[0].mountIds,c.mountIds);
});
check(()=>{
  const old=bundle.samples.find(s=>s.relativeDegrees===-15),right=bundle.samples.find(s=>s.relativeDegrees===15);
  near(old.fraction,right.fraction);assert.notEqual(old.legacyConservativeLutFraction,right.legacyConservativeLutFraction);
  assert(mountCoverage(bundle,15,{angularUncertaintyDegrees:.25}).fraction<=mountCoverage(bundle,15).fraction);
  near(mountCoverage(bundle,15,{angularUncertaintyDegrees:.25}).fraction,mountCoverage(bundle,-15,{angularUncertaintyDegrees:.25}).fraction);
});
check(()=>{
  const result=allocateSecondary(bundle,own,[contact('A',90,7),contact('B',90,8)]);
  near(result.totalAssignedFraction,1);assert.equal(result.allocations.length,1);assert.equal(result.allocations[0].targetId,'A');
  assert.equal(result.assignments.length,10);
});
check(()=>{
  const result=allocateSecondary(bundle,own,[contact('A',90,7),contact('B',90,8)],{priorityTargetId:'B'});
  near(result.totalAssignedFraction,1);assert.equal(result.allocations[0].targetId,'B');
});
check(()=>{
  const result=allocateSecondary(bundle,own,[contact('port',-90),contact('starboard',90)],{priorityTargetId:'port'});
  near(result.totalAssignedFraction,2);assert.equal(result.assignments.length,20);
  assert.equal(new Set(result.assignments.map(a=>a.mountId)).size,20);
  for(const allocation of result.allocations)near(allocation.fraction,1);
});
check(()=>{
  const atBow=allocateSecondary(bundle,own,[contact('A',0),contact('B',0)],{priorityTargetId:'B'});
  near(atBow.totalAssignedFraction,mountCoverage(bundle,0).fraction);
  assert.equal(atBow.allocations.length,1);assert.equal(atBow.allocations[0].targetId,'B');
  const atStern=allocateSecondary(bundle,own,[contact('A',180),contact('B',180)]);
  assert.equal(new Set(atStern.assignments.map(a=>a.mountId)).size,atStern.assignments.length);
  near(atStern.totalAssignedFraction,mountCoverage(bundle,180).fraction);
});
check(()=>{
  const targets=[contact('front',15,6),contact('side',90,7),contact('aft',160,8)];
  const result=allocateSecondary(bundle,own,targets,{priorityTargetId:'front'});
  assert(result.allocations.length>1);assert.equal(new Set(result.assignments.map(a=>a.mountId)).size,result.assignments.length);
  for(const assignment of result.assignments){
    const m=bundle.mounts.find(m=>m.id===assignment.mountId),c=targets.find(c=>c.id===assignment.targetId);
    assert(canBear(m,Math.atan2(c.x,c.n)*180/Math.PI));
  }
  assert(result.totalAssignedFraction<=result.totalAvailablePhysicalFraction+1e-9);
});
check(()=>{
  const targets=[{...contact('hidden',90),visible:false},{...contact('dead',90),active:false},
    {...contact('zero',90),hpAbsolute:0},{...contact('friend',90),teamId:1},
    {...contact('unknownAlive',90),active:undefined},{...contact('unknownVisible',90),visible:undefined}];
  assert.equal(allocateSecondary(bundle,own,targets).assignments.length,0);
  assert.equal(allocateSecondary(bundle,own,[{...contact('valid',90),hpAbsolute:null}]).assignments.length,10);
});
check(()=>{
  const visible=contact('A',90),hidden={...contact('B',90,1),visible:false};
  const r=allocateSecondary(bundle,own,[visible,hidden],{priorityTargetId:'B'});
  assert.equal(r.allocations[0].targetId,'A');
});
check(()=>{
  const coverage=mountCoverage(bundle,90),disabled=coverage.mountIds.slice(0,3);
  const result=allocateSecondary(bundle,own,[contact('A',90)],{disabledMountIds:disabled});
  assert(result.totalAssignedFraction<1);
  assert(result.assignments.every(a=>!disabled.includes(a.mountId)));
  const expected=1-bundle.mounts.filter(m=>disabled.includes(m.id)).reduce((n,m)=>n+m.weight,0);
  near(result.totalAssignedFraction,expected);
  assert.equal(allocateSecondary(bundle,own,[contact('A',90)],{disabledMountIds:bundle.mounts.map(m=>m.id)}).assignments.length,0);
});
check(()=>{
  const r=allocateSecondary(bundle,own,[contact('A',90)],{canEngage:()=>false});
  assert.equal(r.assignments.length,0);assert.equal(r.occlusionChecked,true);
});
check(()=>{
  assert.equal(allocateSecondary(bundle,own,[contact('A',90,12.6)]).assignments.length,0);
  assert.equal(allocateSecondary(bundle,own,[contact('A',90,12.5)]).assignments.length,10);
});
check(()=>{
  const enemies=[contact('A',38),contact('B',-140,8)],o={...own,h:62};
  const rotate=c=>({...c,x:Math.sin(rad(62))*c.n+Math.cos(rad(62))*c.x,n:Math.cos(rad(62))*c.n-Math.sin(rad(62))*c.x});
  const first=allocateSecondary(bundle,own,enemies),second=allocateSecondary(bundle,o,enemies.map(rotate));
  assert.deepEqual(first.assignments,second.assignments);
});
check(()=>{
  const enemies=[contact('A',15,6),contact('B',38,7),contact('C',-140,8)];
  const one=allocateSecondary(bundle,own,enemies,{priorityTargetId:'B'});
  const mirror=allocateSecondary(bundle,own,enemies.map(e=>({...e,x:-e.x})),{priorityTargetId:'B'});
  near(one.totalAssignedFraction,mirror.totalAssignedFraction);
  for(const allocation of one.allocations)near(allocation.fraction,mirror.allocations.find(a=>a.id===allocation.id).fraction);
  for(let a=0;a<=180;a+=.5)near(mountCoverage(bundle,a).fraction,mountCoverage(bundle,-a).fraction);
});
check(()=>{
  const m={baseDegrees:180,sectorDegrees:[-124,1],deadZonesDegrees:[]};
  assert.equal(canBear(m,30),false);assert.equal(canBear(m,57),true);
  const withHole={baseDegrees:0,sectorDegrees:[0,0],deadZonesDegrees:[[10,11]]};
  assert(canBear(withHole,9));assert(!canBear(withHole,9,{angularUncertaintyDegrees:3}));
});
check(()=>{
  assert.throws(()=>allocateSecondary(bundle,own,[contact('A',90),contact('A',-90)]),/duplicate/);
  assert.throws(()=>allocateSecondary(bundle,own,[],{rangeKm:NaN}),/finite/);
  assert.throws(()=>mountCoverage(bundle,90,{angularUncertaintyDegrees:-1}),/uncertainty/);
  assert.throws(()=>allocateSecondary(bundle,own,[],{disabledMountIds:['unknown']}),/unknown disabled/);
  const copy=structuredClone(bundle);copy.mounts.push(copy.mounts[0]);assert.throws(()=>validateBundle(copy),/unique/);
});
const report={passed:checks,gameInputs:0,sourceHashes:bundle.sourceHashes,
  fullSideReference:bundle.fullSideReference,totalPhysicalFraction:bundle.totalPhysicalFraction,
  directSamples:bundle.samples,semantics:'Physical horizontal access and one-mount-one-recipient budget only; effective DPS is supplied separately.',
  live_verified:false};
fs.writeFileSync('output/secondary-battery-checks.json',JSON.stringify(report,null,2));
console.log(JSON.stringify({passed:checks,physicalMounts:bundle.mounts.length,totalPhysicalFraction:bundle.totalPhysicalFraction,gameInputs:0}));
