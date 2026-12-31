'use strict';
// Ship IDs are serialized as numbers in the battle packet, strings only in
// the JSON dictionary. A missing hull never inherits another ship's guns.
const data=require('../assets/fleet/weapons.json');
const roles=require('../assets/fleet/roles.json');
const byShip=new Map();
if(roles.schema!==1||roles.build!==data.build)throw Error('incompatible ship role catalogue');
for(const [role,{label,ship_class,solver,ships,main_ammunition}] of Object.entries(roles.roles)){
  if(!['keep_selected','HE','fixed_penetration'].includes(main_ammunition))throw Error('invalid role ammunition policy');
  for(const id of ships){
    if(byShip.has(id))throw Error('duplicate ship role');
    const b=battery(id);
    const gunboat=solver==='open_water_gunnery',knife=solver==='knife_destroyer';
    if((knife && main_ammunition!=='HE')||gunboat!==(role==='open_water_destroyer')||
       (gunboat||knife)!==(ship_class==='Destroyer')||
       gunboat!==(main_ammunition==='fixed_penetration')||
       ((gunboat||knife)&&b.secondary.mounts.length)||(knife&&b.torpedo.length!==4)||
       (gunboat&&!(b.main_range_m>0&&b.main.length&&(b.shells.HE||b.shells.CS))))
      throw Error('inconsistent destroyer profile');
    const selection=gunboat?(b.shells.CS?'CS':'HE'):main_ammunition;
    byShip.set(id,Object.freeze({role,label,ship_class,solver,main_ammunition:selection,ship_parameter_id:id,
      torpedo_launchers:b.torpedo.length,instruction:b.instruction?.rageModeName??null}));
  }
}
if(byShip.size!==Object.keys(data.ships).length)throw Error('missing ship role');
function combatProfile(parameter){
  const record=byShip.get(parameter);
  if(!record)throw Error('unclassified duty ship');
  return record;
}
const REFERENCE=4074714928,VARIANT=3319740208;
function battery(parameter){
  const record=Number.isInteger(parameter)&&data.ships[String(parameter)];
  if(data.build!=='13699633'||data.schema!==1||!record||record.parameter_id!==parameter)
    throw Error('own battery identity mismatch');
  return record;
}
function reviewed(parameter){return parameter===REFERENCE||parameter===VARIANT;}
function secondaryFor(record,hull){
  if(!record?.hulls)return record.secondary;
  const installed=record.hulls[hull];
  if(!installed)throw Error('secondary mount set has no matching installed hull');
  return installed.secondary??record.secondary;
}
function torpedoesFor(record,hull){
  if(!record.hulls)return record.torpedo;
  const installed=record.hulls[hull];
  if(!installed)throw Error('torpedo mount set has no matching installed hull');
  return installed.torpedo??record.torpedo;
}
function damageScale(b){
  const ref=battery(REFERENCE),count=record=>record.main.reduce((v,m)=>v+m.barrels,0);
  // Ratios of nominal one-side output. The broad effective damage assumptions
  // remain uncalibrated and never replace a hit or a destruction receipt.
  const ratio=type=>count(b)*b.shells[type].alphaDamage/(count(ref)*ref.shells[type].alphaDamage);
  if(b.shells.CS)return {CS:count(b)*b.shells.CS.alphaDamage/(count(ref)*ref.shells.HE.alphaDamage),secondary:0};
  return {AP:ratio('AP'),HE:ratio('HE'),secondary:b.secondary.fullSideReference/ref.secondary.fullSideReference};
}
function ownModel(model,bundle,parameter,ammoId){
  const b=battery(parameter);
  const ammo=ammoId??(b.shells.CS??(combatProfile(parameter).solver==='open_water_gunnery'?b.shells.HE:b.shells.AP)).id;
  if(!Object.values(b.shells).some(x=>x.id===ammo))throw Error('own ammunition identity mismatch');
  const hull=bundle?.identity?.hull;
  const secondary=secondaryFor(b,hull);
  const mounts=reviewed(parameter)?model.mounts.map(m=>({...m})):b.main.map(m=>({
    base:m.base,sector:m.sector,dead:m.dead,barrels:m.barrels,reloadSeconds:m.reload,rotationSpeedDegS:m.rotation
  }));
  return {...model,mounts,installedHull:hull,ownParameterId:parameter,mainAmmoId:ammo,torpedoMounts:torpedoesFor(b,hull),
    nominalScale:damageScale({...b,secondary}),
    combatProfile:combatProfile(parameter),
    ...(bundle?{motion:{...bundle.parameters,turning_radius_km:bundle.kinematics.turning_radius_km,
                         yaw_tau:bundle.kinematics.yaw_tau_s},sharedMotion:bundle}:{})};
}
// Static mounts are copied, never modified in the JSON cache. Power/aim
// updates can be replayed any number of times without compounding bonuses.
function fitBattery(model,fit){
  if(!fit)return model.nominalScale;
  const b=battery(model.ownParameterId),positive=x=>Number.isFinite(x)&&x>0;
  const racks=torpedoesFor(b,model.installedHull);
  const damage=b.shells.CS?[fit.mainDamage?.CS]:[fit.mainDamage?.AP,fit.mainDamage?.HE];
  if(fit.parameterId!==model.ownParameterId||fit.hull!==model.installedHull||
      ![fit.rotationScale,fit.mainPeriod,...damage,
        fit.secondaryDamage,fit.secondaryPeriodScale].every(positive)||
      !Number.isFinite(fit.rotationBonus)||fit.rotationBonus<0||
      (racks.length?(fit.torpedo?.id!==racks[0].projectile.id||
        ![fit.torpedo.speed,fit.torpedo.rangeKm,fit.torpedo.damage,fit.torpedo.reload,
          fit.torpedo.rotationScale].every(positive)):fit.torpedo!==null))
    throw Error('unbound live battery');
  const base=model.baseMounts??=model.mounts.map(m=>({...m}));
  model.mounts.forEach((m,i)=>{
    m.rotationSpeedDegS=(base[i].rotationSpeedDegS??b.main[i].rotation)*fit.rotationScale+fit.rotationBonus;
    m.reloadSeconds=fit.mainPeriod;
  });
  const scale=model.nominalScale;
  if(b.shells.CS)return {CS:scale.CS*fit.mainDamage.CS,secondary:0};
  return {AP:scale.AP*fit.mainDamage.AP,HE:scale.HE*fit.mainDamage.HE,
    secondary:scale.secondary*fit.secondaryDamage};
}
function matchesBoost(identity,selector){
  const applied=identity.boost||{};
  if(typeof selector==='boolean')return selector===Boolean(Object.keys(applied).length);
  // Only the multi-ability case uses an exact selector. A catalogue match
  // authorizes a dynamics transition, never a new duty ship.
  if(typeof selector!=='string'||!selector.includes('@'))return false;
  const motion=require('../assets/fleet/motion.json');
  const options=motion.ships[String(identity.ship_parameter_id)]?.boosts;
  if(motion.build!==identity.build||identity.source_sha256!==motion.source_sha256||
     !options||Object.keys(options).length<2||!Object.hasOwn(options,selector))return false;
  const expected=options[selector];
  return Object.keys(applied).length===Object.keys(expected).length&&
    Object.keys(expected).every(k=>applied[k]===expected[k]);
}
function sameInstallation(a,b){
  // Only a newly observed speed/rudder/boost mode can change a bound model.
  // Unversioned legacy packets stay strictly immutable.
  const x=a?.identity,y=b?.identity;
  if(!x||!y||!(/^[a-f0-9]{64}$/).test(x.installed_sha256||'')||
     !Array.isArray(x.mobility)||!Array.isArray(y.mobility)||![3,4].includes(y.mobility.length)||
     y.mobility.length===4&&(!Number.isInteger(y.mobility[3])||y.mobility[3]<1||y.mobility[3]>7)||
     JSON.stringify(x.mobility)===JSON.stringify(y.mobility))return false;
  for(const k of ['installed_sha256','source_sha256','ship_parameter_id','ship_parameter','build','hull','engine'])
    if(x[k]!==y[k])return false;
  if(JSON.stringify(x.equipment)!==JSON.stringify(y.equipment)||
     JSON.stringify(a.hullDimensionsM)!==JSON.stringify(b.hullDimensionsM))return false;
  const [speed,shift,boost]=y.mobility,p=b.parameters;
  return matchesBoost(y,boost)&&
    (speed===null||Number.isFinite(speed)&&speed>0&&speed<100&&Math.abs(speed-p.propulsion.max_forward)<.2)&&
    (shift===null||Number.isFinite(shift)&&shift>0&&Math.abs(shift-2/p.rudder_rate_per_second)<.01)&&
    Number.isFinite(b.kinematics.turning_radius_km)&&b.kinematics.turning_radius_km>0;
}
module.exports={battery,combatProfile,reviewed,ownModel,fitBattery,secondaryFor,torpedoesFor,sameInstallation,REFERENCE,VARIANT};
