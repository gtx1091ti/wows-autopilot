/* Horizontal per-mount allocation only. No OS/client IO or damage calibration.
   A source mount may feed ONE recipient per allocation, including at bow/stern
   where port/starboard labels would otherwise duplicate overlapping mounts. */
const wrap=x=>(x%360+360)%360;
const finite=(v,label)=>{if(!Number.isFinite(v))throw Error('finite '+label+' required');return v;};
const inside=(angle,start,end,full=false)=>start===end?full:wrap(angle-start)<=wrap(end-start);
const bearing=(a,b)=>wrap(Math.atan2(b.x-a.x,b.n-a.n)*180/Math.PI);
function validateBundle(bundle){
  if(bundle?.schema!==1||!bundle.build||!Number.isFinite(bundle.parameterId)||!Array.isArray(bundle.mounts))
    throw Error('versioned secondary mount bundle required');
  finite(bundle.fullSideReference,'full side reference');
  if(bundle.fullSideReference<=0)throw Error('positive full side reference required');
  const ids=new Set();
  for(const m of bundle.mounts){
    if(typeof m.id!=='string'||!m.id||ids.has(m.id))throw Error('unique physical secondary mount id required');
    ids.add(m.id);finite(m.baseDegrees,'base angle');finite(m.nominalAlphaPerSecond,'nominal weight');
    if(m.nominalAlphaPerSecond<=0||!Array.isArray(m.sectorDegrees)||m.sectorDegrees.length!==2||
      !m.sectorDegrees.every(Number.isFinite)||!Array.isArray(m.deadZonesDegrees)||
      !m.deadZonesDegrees.every(z=>Array.isArray(z)&&z.length===2&&z.every(Number.isFinite)))throw Error('invalid secondary sector');
  }
  return bundle;
}
function rawCanBear(mount,relative){
  const local=wrap(relative-mount.baseDegrees);
  return inside(local,...mount.sectorDegrees,true)&&!mount.deadZonesDegrees.some(z=>inside(local,...z));
}
function canBear(mount,relative,{angularUncertaintyDegrees=0}={}){
  finite(relative,'relative bearing');finite(angularUncertaintyDegrees,'angular uncertainty');
  if(angularUncertaintyDegrees<0||angularUncertaintyDegrees>180)throw Error('angular uncertainty outside 0..180');
  if(angularUncertaintyDegrees===0)return rawCanBear(mount,relative);
  // Check interval endpoints, every internal sector boundary and the midpoint
  // between boundaries. Endpoints alone would miss a narrow internal dead zone.
  const lo=relative-angularUncertaintyDegrees,hi=relative+angularUncertaintyDegrees,edges=[lo,hi];
  const boundaries=[...mount.sectorDegrees,...mount.deadZonesDegrees.flat()].map(x=>wrap(mount.baseDegrees+x));
  for(const edge of boundaries){
    const first=Math.ceil((lo-edge)/360),last=Math.floor((hi-edge)/360);
    for(let k=first;k<=last;k++)edges.push(edge+360*k);
  }
  edges.sort((a,b)=>a-b);
  const probes=[...edges];for(let i=1;i<edges.length;i++)probes.push((edges[i-1]+edges[i])/2);
  return probes.every(a=>rawCanBear(mount,a));
}
function mountCoverage(bundle,relative,options={}){
  validateBundle(bundle);
  const disabled=new Set((options.disabledMountIds||[]).map(String));
  for(const id of disabled)if(!bundle.mounts.some(m=>m.id===id))throw Error('unknown disabled mount '+id);
  const mounts=bundle.mounts.filter(m=>!disabled.has(m.id)&&canBear(m,relative,options));
  const nominal=mounts.reduce((n,m)=>n+m.nominalAlphaPerSecond,0);
  return {mountIds:mounts.map(m=>m.id),nominalAlphaPerSecond:nominal,
    fraction:nominal/bundle.fullSideReference,effectiveDpsMultiplier:nominal/bundle.fullSideReference};
}
function allocateSecondary(bundle,own,contacts,options={}){
  validateBundle(bundle);for(const key of ['x','n','h'])finite(own?.[key],'own '+key);
  if(!Array.isArray(contacts))throw Error('current observed contacts required');
  const rangeKm=options.rangeKm??12.5;
  finite(rangeKm,'secondary range');if(rangeKm<=0)throw Error('positive secondary range required');
  const priority=options.priorityTargetId===undefined||options.priorityTargetId===null?null:String(options.priorityTargetId);
  const disabled=new Set((options.disabledMountIds||[]).map(String)),ids=new Set(),eligible=[];
  for(const id of disabled)if(!bundle.mounts.some(m=>m.id===id))throw Error('unknown disabled mount '+id);
  for(const c of contacts){
    if(c?.id===undefined||c.id===null)throw Error('contact identity required');
    const id=String(c.id);if(ids.has(id))throw Error('duplicate contact identity');ids.add(id);
    // Unknown visibility is not affirmative permission for secondary damage.
    if(c.visible!==true||(c.active!==true&&c.alive!==true)||c.active===false||c.alive===false||c.own===true||
      own.teamId!==undefined&&c.teamId===own.teamId||
      Number.isFinite(c.hpAbsolute)&&c.hpAbsolute<=0||Number.isFinite(c.health)&&c.health<=0||
      Number.isFinite(c.hp)&&c.hp<=0)continue;
    finite(c.x,'contact east');finite(c.n,'contact north');
    const distance=Math.hypot(c.x-own.x,c.n-own.n);
    if(distance>rangeKm||distance<1e-8)continue;
    eligible.push({contact:c,key:id,distance,relative:wrap(bearing(own,c)-own.h)});
  }
  const assignments=[],byTarget=new Map();
  for(const mount of bundle.mounts){
    if(disabled.has(mount.id))continue;
    const available=eligible.filter(e=>canBear(mount,e.relative,options)&&
      (!options.canEngage||options.canEngage(own,e.contact,mount)===true));
    available.sort((a,b)=>(a.key===priority?-1:0)-(b.key===priority?-1:0)||a.distance-b.distance||a.key.localeCompare(b.key));
    const selected=available[0];if(!selected)continue;
    const fraction=mount.nominalAlphaPerSecond/bundle.fullSideReference;
    assignments.push({mountId:mount.id,targetId:selected.contact.id,nominalAlphaPerSecond:mount.nominalAlphaPerSecond,fraction});
    if(!byTarget.has(selected.key))byTarget.set(selected.key,{id:selected.contact.id,targetId:selected.contact.id,
      mountIds:[],rangeKm:selected.distance,relativeDegrees:selected.relative,nominalAlphaPerSecond:0,fraction:0,effectiveDpsMultiplier:0});
    const target=byTarget.get(selected.key);target.mountIds.push(mount.id);target.nominalAlphaPerSecond+=mount.nominalAlphaPerSecond;
    target.fraction+=fraction;target.effectiveDpsMultiplier=target.fraction;
  }
  const allocations=[...byTarget.values()],total=assignments.reduce((n,a)=>n+a.fraction,0);
  const physical=bundle.mounts.filter(m=>!disabled.has(m.id)).reduce((n,m)=>n+m.nominalAlphaPerSecond/bundle.fullSideReference,0);
  if(new Set(assignments.map(a=>a.mountId)).size!==assignments.length||total>physical+1e-9)throw Error('secondary physical budget violated');
  return {schema:1,build:bundle.build,parameterId:bundle.parameterId,assignments,allocations,targets:allocations,
    totalAssignedFraction:total,totalAvailablePhysicalFraction:physical,
    priorityTargetId:options.priorityTargetId??null,
    allocationPolicy:'eligible priority target, otherwise nearest visible enemy per mount',
    meaning:'fractions scale caller-provided full-single-side effective DPS; not damage or hit probability',
    horizontalOnly:true,occlusionChecked:typeof options.canEngage==='function',
    rangeKm,rangeSource:options.rangeKm===undefined?'default_policy_assumption':'caller_provided',live_verified:false,execute:false};
}
module.exports={validateBundle,canBear,mountCoverage,allocateSecondary};
