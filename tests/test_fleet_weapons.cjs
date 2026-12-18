'use strict';
const assert=require('node:assert/strict');
const {test}=require('node:test');
const {battery,ownModel}=require('../wows_autopilot/fleet_weapons.js');
const {torpedoAttackCandidates,torpedoPosture,oceanTrainingTorpedoField}=require('../wows_autopilot/battle_director.js');
const {loadSecondaryBundle}=require('../tools/director_training_worker.cjs');
const {stepGap}=require('../wows_autopilot/torpedo_evasion.js');
const map={mapName:'IDS_SPACES/00_CO_OCEAN',widthKm:36,heightKm:36,
           calibrationId:'13699633/Ocean/36km/static-grid-and-recorded-scale'};
const field=oceanTrainingTorpedoField(map);
const target={id:'bb',active:true,visible:true,kind:'Battleship',hpAbsolute:61000,x:3,n:0,h:90,
              motionEstimate:{speedIsMeasured:true,eastKmPerSecond:0,northKmPerSecond:0,headingDeg:90}};
for(const [parameter,main,aux,count,speed,near,far] of [
  [4284429648,6,18,0], [3760109296,3,10,4,56,33,142],
  [3676223216,3,10,4,56,33,142], [3539908432,3,10,3,60,30,150]
]){
  test('Bound batteries and launch geometry for '+parameter,()=>{
    const spec=battery(parameter);
    const model=ownModel({},null,parameter,spec.shells.HE.id);
    assert.equal(model.mounts.length,main);
    assert.throws(()=>ownModel({},null,parameter,4171219760));
    assert.equal(loadSecondaryBundle(undefined,parameter).bundle.mounts.length,aux);
    if(!count){assert.equal(model.torpedoMounts.length,0);return;}
    const ammo=spec.torpedo[0].projectile.id;
    const own={x:0,n:0,h:0};
    const r=torpedoAttackCandidates(own,[target],field,[0,1],ammo,{0:own,1:own});
    assert.deepEqual(r.candidates,['bb']);
    const review=r.reviewed[0],path=review.launcherPaths[0];
    assert.deepEqual(review.sideLaunchers,[1]);
    assert.deepEqual(path.arc,[near,far]);
    assert.equal(path.spread.clearCount,count);
    assert.ok(Math.abs(path.track.seconds*speed*.0026854-3)<1e-6);
    assert.equal(review.baseDamage.basePerLauncher,review.baseDamage.basePerHit*count);
    const close=torpedoPosture({...own,h:70},review);
    assert.ok(close);
    assert.ok(!torpedoAttackCandidates(own,[target],field,[1],-1,{1:own}).candidates.length);
  });
}
test('Swept torpedo gap uses the current hull at the same world pose',()=>{
  const own={x:0,north:0,heading_deg:0};
  const track={x:0,n:.28,vx:0,vn:0};
  assert.ok(stepGap(own,own,track,0,0,{axis:.2586,beam:.0363})<0);
  assert.ok(stepGap(own,own,track,0,0,{axis:.21485,beam:.02806})>0);
});

const {salvoPostures,canBear,seedBank,readyMounts}=require('../wows_autopilot/sustained_tactics.js');
for(const [ship,start,end] of [[4284429648,35,147],[3760109296,30,150],[3676223216,30,150],[3539908432,29,138]]){
  test('Firing solutions respect both edges and orientation for '+ship,()=>{
    const model=ownModel({},null,ship);
    const layout=salvoPostures(model);
    assert.equal(layout.bow,start+3);
    assert.equal(layout.stern,end-3);
    for(const side of [-1,1]){
      for(let n=0;n<=1800;n++){
        const a=n/10;
        assert.equal(model.mounts.every(m=>canBear(m,side*a)),a>=start&&a<=end);
      }
      for(const a of [layout.bow,layout.stern]){
        for(const drift of [-2,0,2]){
          const rel=side*(a+drift);
          assert.equal(readyMounts(model,seedBank(model,rel),rel,1).length,model.mounts.length);
        }
      }
    }
  });
}

test('Instruction uses closing contacts, not a lone exit before the first boosted reload',()=>{
  const {secondaryOpportunity}=require('../wows_autopilot/battle_director.js');
  const info={ready:true,fastestReloadSeconds:4,prospectiveRangeKm:15};
  const obs={own:{x:0,n:0,h:90,speed:0},secondaryInstruction:info,secondaryRangeKm:12.5};
  const ship=(x,v)=>({x,n:0,id:'test',motionEstimate:{speedIsMeasured:true,eastKmPerSecond:v,northKmPerSecond:0}});
  const departing=secondaryOpportunity(obs,ship(14.87,.069));
  assert.equal(departing.useful,false);
  assert.ok(departing.rangeAfterReloadKm>15);
  assert.equal(secondaryOpportunity(obs,ship(14.87,-.069)).useful,true);
  assert.equal(secondaryOpportunity(obs,ship(11.60,.07)).useful,true);
  assert.equal(secondaryOpportunity(obs,{x:14.87,n:0,id:'test'}).useful,true);
  assert.equal(secondaryOpportunity({...obs,own:{...obs.own,speed:32}},ship(14.87,.069)).useful,true);
});
