'use strict';
const assert=require('node:assert/strict');
const {test}=require('node:test');
const {battery,ownModel,fitBattery}=require('../wows_autopilot/fleet_weapons.js');
const {BattleDirector,targetPredictor,torpedoAttackCandidates,torpedoPosture,oceanTrainingTorpedoField}=require('../wows_autopilot/battle_director.js');
const {loadSecondaryBundle}=require('../tools/director_training_worker.cjs');
const {stepGap}=require('../wows_autopilot/torpedo_evasion.js');
const map={mapName:'IDS_SPACES/00_CO_OCEAN',widthKm:36,heightKm:36,
           calibrationId:'13699633/Ocean/36km/static-grid-and-recorded-scale'};
const field=oceanTrainingTorpedoField(map);
test('Ship fit is hull-bound, does not compound and reaches the launch forecast',()=>{
  const parameter=4277057328,b=battery(parameter),ammo=b.torpedo[0].projectile;
  const stock=ownModel({},installed(parameter),parameter);
  const top=ownModel({},installed(parameter,'B_Hull'),parameter);
  assert.notEqual(top.nominalScale.secondary,stock.nominalScale.secondary);
  assert.throws(()=>ownModel({},null,parameter));
  const fit={parameterId:parameter,hull:'B_Hull',rotationScale:1.15*1.2,rotationBonus:0,mainPeriod:18,
    mainDamage:{AP:1,HE:1.1},secondaryDamage:1.3,secondaryPeriodScale:.81,
    torpedo:{id:ammo.id,speed:68.25,rangeKm:8.01,damage:15755,reload:80,rotationScale:1.2}};
  assert.throws(()=>fitBattery(stock,fit));
  for(let n=0;n<4;n++){
    const scale=fitBattery(top,fit);
    assert.equal(scale.HE,top.nominalScale.HE*1.1);
    assert.equal(top.mounts[0].rotationSpeedDegS,6.5*fit.rotationScale);
    assert.equal(top.mounts[1].reloadSeconds,18);
  }
  assert.equal(stock.mounts[0].rotationSpeedDegS,6.5);
  const own={x:0,n:0,h:0};
  const offer=torpedoAttackCandidates(own,[target],field,[1],ammo.id,{1:own},[],fit.torpedo);
  const track=offer.reviewed[0].launcherPaths[0].track;
  assert.equal(offer.reviewed[0].baseDamage.basePerHit,15755);
  assert.ok(Math.abs(track.seconds*68.25*.0026854-3)<1e-6);
  const other=torpedoAttackCandidates(own,[target],field,[1],ammo.id,{1:own});
  assert.ok(Math.abs(other.reviewed[0].launcherPaths[0].track.seconds*65*.0026854-3)<1e-6);
});
const target={id:'bb',active:true,visible:true,kind:'Battleship',hpAbsolute:61000,x:3,n:0,h:90,
              motionEstimate:{speedIsMeasured:true,eastKmPerSecond:0,northKmPerSecond:0,headingDeg:90}};
const installed=(id,hull='A_Hull')=>battery(id).hulls?{identity:{hull,ship_parameter_id:id},kinematics:{}}:null;
for(const [parameter,arcs,topArcs] of [
  [4077860656,[[35,144]],[[37,135]]],
  [4076812080,[[17,158]],[[17,158]]],
  [4075763504,[[22,150],[25,151]],[[26,150],[29,151]]]
]){
  test('Installed racks, not a shared ammo ID, set current and future launch geometry '+parameter,()=>{
    const record=battery(parameter),own={x:0,n:0,h:0};
    const ammo=record.torpedo[0].projectile.id;
    assert.throws(()=>ownModel({},installed(parameter,'C_Hull'),parameter));
    assert.deepEqual(torpedoAttackCandidates(own,[target],field,[1],ammo,{1:own}).candidates,[]);
    for(const hull of ['B_Hull','A_Hull','B_Hull']){
      const model=ownModel({},installed(parameter,hull),parameter),racks=model.torpedoMounts;
      const bounds=hull==='A_Hull'?arcs:topArcs,lanes=hull==='A_Hull'?3:4;
      assert.equal(racks.length,bounds.length*2);
      assert.equal(model.combatProfile.torpedo_launchers,racks.length);
      assert.equal(model.combatProfile.instruction,null);
      const available=racks.map((r,i)=>i),origins=Object.fromEntries(available.map(i=>[i,own]));
      const fit={id:ammo,speed:52.5,rangeKm:10,damage:15000};
      for(const side of [-1,1]){
        const other={...target,x:side*target.x};
        const result=torpedoAttackCandidates(own,[other],field,available,ammo,origins,[],fit,racks);
        assert.deepEqual(result.candidates,['bb']);
        const review=result.reviewed[0];
        assert.equal(review.baseDamage.basePerLauncher,lanes*15000);
        assert.deepEqual(review.launcherPaths.map(t=>t.arc),bounds);
        for(const path of review.launcherPaths){
          assert.equal(path.spread.clearCount,lanes);
          assert.equal(path.spread.baseDamageIfAllClearLanesHit,lanes*15000);
          assert.ok(Math.abs(path.track.projectileSpeedKmS-52.5*.0026854)<1e-9);
        }
        const forecast=BattleDirector.prototype.torpedoFutureStance.call({model},
          {own,torpedoAmmoId:ammo,torpedoFit:fit},null,review,targetPredictor(other),field,0);
        assert.equal(forecast.samples[0].ok,true);
      }
      assert.deepEqual(torpedoAttackCandidates(own,[target],field,available,ammo+1,origins,[],fit,racks).candidates,[]);
      const second=loadSecondaryBundle(undefined,parameter,hull).bundle;
      assert.equal(second.mounts.length,parameter===4077860656?18:16);
      if(parameter===4077860656)assert.equal(second.mounts.some(m=>m.ammoName.includes('88MM')),hull==='A_Hull');
    }
  });
}
test('Shared 406 mm ammunition uses the bound ship height for terrain and flight time',()=>{
  const {loadBallisticLine}=require('../wows_autopilot/ballistic_line');
  const gun=battery(4076812080);
  for(const ammo of Object.values(gun.shells)){
    const rows=require('../assets/ballistics/13699633/'+ammo.id+'.json');
    const next=rows.by_ship['4075763504'];
    const i=rows.flightSeconds.findIndex((t,j)=>t!==next.flightSeconds[j]);
    assert.ok(i>=0);
    for(const [id,t]of [[4076812080,rows],[4075763504,next]]){
      const line=loadBallisticLine('54_FAROE',undefined,null,ammo.id,id,'B_Hull');
      assert.equal(line.flightSeconds(t.rangesKm[i]),t.flightSeconds[i]);
    }
  }
});
for(const [parameter,main,aux,count,speed,near,far] of [
  [4284429648,6,18,0], [3760109296,3,10,4,56,33,142],
  [3676223216,3,10,4,56,33,142], [3539908432,3,10,3,60,30,150],
  [4276041040,6,14,0], [4274992464,6,16,0],
  [4277057328,2,11,4,65,38,160], [4276008752,2,10,4,65,25,155],
  [4274960176,3,12,4,65,41,145], [4284397360,3,13,5,65,45,145]
]){
  test('Bound batteries and launch geometry for '+parameter,()=>{
    const spec=battery(parameter);
    const model=ownModel({},installed(parameter),parameter,spec.shells.HE.id);
    assert.equal(model.mounts.length,main);
    assert.throws(()=>ownModel({},null,parameter,4171219760));
    assert.equal(loadSecondaryBundle(undefined,parameter,'A_Hull').bundle.mounts.length,aux);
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
// Inclusive dead zones exclude an endpoint even if the opposing turret's
// mechanical traverse includes that same angle.
for(const [ship,start,end,openBow=false,openStern=false] of [
  [4284429648,35,147],[3760109296,30,150],[3676223216,30,150],[3539908432,29,138],
  [4276041040,30,150,true,true],[4274992464,30,150],[4277057328,35,145],[4276008752,36,145],
  [4274960176,27,144,true],[4284397360,28,137,true],
  [4077860656,26,148,true],[4076812080,35,145],[4075763504,30,149]]){
  test('Firing solutions respect both edges and orientation for '+ship,()=>{
    const model=ownModel({},installed(ship),ship);
    const layout=salvoPostures(model);
    assert.equal(layout.bow,start+3+Number(openBow));
    assert.equal(layout.stern,end-3-Number(openStern));
    for(const side of [-1,1]){
      for(let n=0;n<=1800;n++){
        const a=n/10;
        assert.equal(model.mounts.every(m=>canBear(m,side*a)),
          (openBow?a>start:a>=start)&&(openStern?a<end:a<=end));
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
