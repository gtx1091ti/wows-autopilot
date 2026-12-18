'use strict';
// Ship IDs are serialized as numbers in the battle packet, strings only in
// the JSON dictionary. A missing hull never inherits another ship's guns.
const data=require('../assets/fleet/weapons.json');
const REFERENCE=4074714928,VARIANT=3319740208;
function battery(parameter){
  const record=Number.isInteger(parameter)&&data.ships[String(parameter)];
  if(data.build!=='13699633'||data.schema!==1||!record||record.parameter_id!==parameter)
    throw Error('own battery identity mismatch');
  return record;
}
function reviewed(parameter){return parameter===REFERENCE||parameter===VARIANT;}
function damageScale(b){
  const ref=battery(REFERENCE),count=record=>record.main.reduce((v,m)=>v+m.barrels,0);
  // Ratios of nominal one-side output. The broad effective damage assumptions
  // remain uncalibrated and never replace a hit or a destruction receipt.
  const ratio=type=>count(b)*b.shells[type].alphaDamage/(count(ref)*ref.shells[type].alphaDamage);
  return {AP:ratio('AP'),HE:ratio('HE'),secondary:b.secondary.fullSideReference/ref.secondary.fullSideReference};
}
function ownModel(model,bundle,parameter,ammoId){
  const b=battery(parameter);
  const ammo=ammoId??b.shells.AP.id;
  if(!Object.values(b.shells).some(x=>x.id===ammo))throw Error('own ammunition identity mismatch');
  const mounts=reviewed(parameter)?model.mounts:b.main.map(m=>({
    base:m.base,sector:m.sector,dead:m.dead,barrels:m.barrels,reloadSeconds:m.reload,rotationSpeedDegS:m.rotation
  }));
  return {...model,mounts,ownParameterId:parameter,mainAmmoId:ammo,torpedoMounts:b.torpedo,nominalScale:damageScale(b),
    ...(bundle?{motion:{...bundle.parameters,turning_radius_km:bundle.kinematics.turning_radius_km,
                         yaw_tau:bundle.kinematics.yaw_tau_s},sharedMotion:bundle}:{})};
}
function sameInstallation(a,b){
  // Only a newly observed speed/rudder/boost mode can change a bound model.
  // Unversioned legacy packets stay strictly immutable.
  const x=a?.identity,y=b?.identity;
  if(!x||!y||!(/^[a-f0-9]{64}$/).test(x.installed_sha256||'')||
     !Array.isArray(x.mobility)||!Array.isArray(y.mobility)||y.mobility.length!==3||
     JSON.stringify(x.mobility)===JSON.stringify(y.mobility))return false;
  for(const k of ['installed_sha256','source_sha256','ship_parameter_id','ship_parameter','build','hull','engine'])
    if(x[k]!==y[k])return false;
  if(JSON.stringify(x.equipment)!==JSON.stringify(y.equipment)||
     JSON.stringify(a.hullDimensionsM)!==JSON.stringify(b.hullDimensionsM))return false;
  const [speed,shift,boost]=y.mobility,p=b.parameters;
  return typeof boost==='boolean'&&boost===Boolean(Object.keys(y.boost||{}).length)&&
    (speed===null||Number.isFinite(speed)&&speed>0&&speed<100&&Math.abs(speed-p.propulsion.max_forward)<.2)&&
    (shift===null||Number.isFinite(shift)&&shift>0&&Math.abs(shift-2/p.rudder_rate_per_second)<.01)&&
    Number.isFinite(b.kinematics.turning_radius_km)&&b.kinematics.turning_radius_km>0;
}
module.exports={battery,reviewed,ownModel,sameInstallation,REFERENCE,VARIANT};
