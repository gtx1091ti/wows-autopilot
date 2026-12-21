'use strict';
// Ship IDs are serialized as numbers in the battle packet, strings only in
// the JSON dictionary. A missing hull never inherits another ship's guns.
const data=require('../assets/fleet/weapons.json');
const roles=require('../assets/fleet/roles.json');
const byShip=new Map();
if(roles.schema!==1||roles.build!==data.build)throw Error('incompatible ship role catalogue');
for(const [role,{label,ship_class,solver,ships,main_ammunition}] of Object.entries(roles.roles)){
  if(!['keep_selected','HE','torpedo_only'].includes(main_ammunition))throw Error('invalid role ammunition policy');
  for(const id of ships){
    if(byShip.has(id))throw Error('duplicate ship role');
    const b=battery(id);
    if((solver==='knife_destroyer')!==(main_ammunition==='torpedo_only')||
       (solver==='knife_destroyer')!==(ship_class==='Destroyer')||
       (solver==='knife_destroyer' && (b.torpedo.length!==4||b.secondary.mounts.length)))
      throw Error('inconsistent knife profile');
    byShip.set(id,Object.freeze({role,label,ship_class,solver,main_ammunition,ship_parameter_id:id,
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
    combatProfile:combatProfile(parameter),
    ...(bundle?{motion:{...bundle.parameters,turning_radius_km:bundle.kinematics.turning_radius_km,
                         yaw_tau:bundle.kinematics.yaw_tau_s},sharedMotion:bundle}:{})};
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
module.exports={battery,combatProfile,reviewed,ownModel,sameInstallation,REFERENCE,VARIANT};
