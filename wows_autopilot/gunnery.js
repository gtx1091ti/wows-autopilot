'use strict';
const revision=require('./client_revision');
// Game-space shell profiles for tactical forecasting and the offline range.
// Nominal guns only. Sigma and the ellipse do not reveal the actual random
// seed, enemy build, fuse outcome, saturation or server hit registration.
const data=revision.fleet('gunnery');
if(data.schema!==1||data.build!==revision.build||data.step_km!==.5)throw Error('unsupported gunnery profiles');
const clamp=(x,a,b)=>Math.max(a,Math.min(b,x));
function gunFor(ship,ammo){
  return data.ships[ship]?.find(b=>b.ammo.includes(ammo));
}
function fastestMuzzle(ship){
  const speeds=(data.ships[ship]||[]).flatMap(b=>b.ammo.map(id=>data.shells[id]?.bulletSpeed));
  if(!speeds.length||speeds.some(v=>!(v>0&&Number.isFinite(v))))return null;
  return Math.max(...speeds);
}
// A nominal salvo and its rate are different quantities. Use one mutually
// exclusive gun/ammunition fit, never sum stock, upgraded, HE and AP loads.
const capacities=new Map();
function batteryProfile(ship){
  if(capacities.has(ship))return capacities.get(ship);
  let best=null;
  for(const gun of data.ships[ship]||[])for(const id of gun.ammo){
    const round=data.shells[id];
    if(!(round?.alphaDamage>0&&gun.barrels>0&&gun.reload>0))continue;
    const alpha=round.alphaDamage*gun.barrels;
    if(!best||alpha/gun.reload>best.rate)best=Object.freeze({alpha,rate:alpha/gun.reload,
      reload:gun.reload,mounts:gun.mounts,caliber:round.bulletDiametr,ammo:id});
  }
  if(best)capacities.set(ship,best);
  return best;
}
function projectileProfile(ammo){
  const s=data.shells[ammo];
  if(s?.ammoType)return {type:s.ammoType,alpha:s.alphaDamage,caliber:s.bulletDiametr,
    ricochet:s.bulletRicochetAt,guaranteed:s.bulletAlwaysRicochetAt};
  if(!Number.isInteger(ammo)||ammo<=0)return null;
  const extras=revision.fleet('impact-index');
  return extras.schema===1&&extras.build===data.build?extras.artillery?.[ammo]??null:null;
}
// Fixed for the entire build. Adding a masked or far-away contact must
// never change the weight of an existing firing lane.
let reference;
function referenceRate(){
  if(!reference){
    const values=(data.pressure_reference??Object.keys(data.ships)).map(k=>batteryProfile(Number(k))?.rate)
      .filter(rate=>rate>0).sort((a,b)=>a-b);
    reference=values[Math.floor(values.length/2)];
  }
  return reference;
}
function flight(ammo,km){
  const a=data.shells[ammo],c=a&&data.curves[a.curve];
  if(!c||!(km>0)||km>c.seconds.length*data.step_km)return null;
  const index=Math.max(0,km/data.step_km-1),i=Math.min(c.seconds.length-2,Math.floor(index)),u=index-i;
  const sample=r=>r[i]+(r[i+1]-r[i])*u;
  const velocity=sample(c.velocity),fall=sample(c.fall);
  const penetration=a.ammoType==='AP'?1e-7*a.bulletKrupp*
    (a.bulletMass*velocity**2)**.69*a.bulletDiametr**(-1.07):
    a.ammoType==='CS'?a.alphaPiercingCS:a.alphaPiercingHE;
  return {seconds:sample(c.seconds)*Math.min(1,km/data.step_km),velocity,fall,penetration};
}
function dispersion(gun,km,maxKm=gun?.maxRange/1000){
  if(!gun||!(km>0&&maxKm>0&&gun.idealDistance>0&&gun.taper>0&&gun.sigma>0))return null;
  // Native BW horizontal radius; convert BW into map metres. The vertical
  // axis here is perpendicular to the arrival ray, not the sea footprint.
  const metres=km*1000;
  const horizontal=metres*(gun.idealRadius-gun.minRadius)/gun.idealDistance+
    gun.minRadius*30*Math.min(1,metres/gun.taper);
  const d=clamp(km/maxKm,0,1);
  const coefficient=d<gun.delim?gun.radiusOnZero+(gun.radiusOnDelim-gun.radiusOnZero)*d/gun.delim:
    gun.radiusOnDelim+(gun.radiusOnMax-gun.radiusOnDelim)*(d-gun.delim)/Math.max(.0001,1-gun.delim);
  return {horizontal,vertical:horizontal*coefficient,sigma:gun.sigma};
}
function plate(ammo,impact,thickness,angle){
  const a=data.shells[ammo];
  if(!a||!impact||!Number.isFinite(angle)||angle<0||angle>90||!(thickness>0))return null;
  if(a.ammoType==='HE')return {ricochet:0,pass:impact.penetration>=thickness?1:0};
  if(a.ammoType!=='AP'&&a.ammoType!=='CS')return null;
  const overmatch=a.bulletDiametr*1000>14.3*thickness;
  const ricochet=overmatch?0:angle>=a.bulletAlwaysRicochetAt?1:clamp(
    (angle-a.bulletRicochetAt)/Math.max(.001,a.bulletAlwaysRicochetAt-a.bulletRicochetAt),0,1);
  // The fixed-penetration SAP rule uses nominal plate thickness and
  // the actual incidence for ricochet, as in fixed_aim.py.
  const effective=a.ammoType==='CS'?thickness:thickness/Math.cos(Math.max(0,angle-a.bulletCapNormalizeMaxAngle)*Math.PI/180);
  return {ricochet,pass:impact.penetration>=effective?1-ricochet:0,effective,overmatch};
}
// Conservative gap to a possible forward/rear mount sector. Ignore dead
// zones here. A different unverified artillery configuration is a threat.
function sectorGap(parameter,index,mounts,relative){
  const options=data.ships[parameter];
  if(!options?.length||!Number.isFinite(relative))return 0;
  const wrap=x=>(x%360+360)%360;
  let gap=180;
  for(const b of options){
    const m=b.arcs?.[index];
    if(!m||b.mounts!==mounts||b.arcs.length!==mounts)return 0;
    const [lo,hi]=m.sector;
    const local=wrap(relative-m.base);
    if(lo===hi||wrap(local-lo)<=wrap(hi-lo))return 0;
    gap=Math.min(gap,wrap(lo-local),wrap(local-hi));
  }
  return gap;
}
module.exports={gunFor,fastestMuzzle,flight,dispersion,plate,sectorGap,batteryProfile,projectileProfile,referenceRate};
