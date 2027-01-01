'use strict';
const revision=require('./client_revision');
// Inbound BB shell envelopes. No assumptions about enemy turret yaw, readiness
// or currently loaded ammunition. Only reject fire blocked for every variant.
const {inflateSync}=require('node:zlib');
const {columnClearance,sceneTable}=require('./terrain_columns.js');
const CRUISER_REVIEW_KM=18;
const loaded=new Map();
function table(id){
  if(loaded.has(id))return loaded.get(id);
  const data=revision.fleet('incoming-arcs');
  if(data.schema!==1||data.build!==revision.build||data.fractions!==51)throw Error('incoming trajectory catalogue mismatch');
  const item=data.curves[id],cols=data.fractions;
  if(!item||!Number.isInteger(item.rows)||item.rows<2||item.rows>data.ranges_km.length||
     item.flight.length!==item.rows||item.flight.some(t=>!(t>0)))throw Error('invalid enemy shell data');
  const bytes=item.rows*cols*2,buf=inflateSync(Buffer.from(item.dm,'base64'),{maxOutputLength:bytes});
  if(buf.length!==bytes)throw Error('invalid incoming height grid');
  const value={heights:sceneTable(new Uint16Array(buf.buffer,buf.byteOffset,bytes/2)),flight:item.flight,
    last:data.ranges_km[item.rows-1],cols};
  loaded.set(id,value);
  return value;
}
function incomingArcs(grid,scale){
  const models=new Map();
  return (source,own,predict=null,clearOnly=false)=>{
    const parameter=source.parameterId??source.profile?.binding?.parameterId;
    if(!Number.isInteger(parameter)||!grid)return null;
    let curves=models.get(parameter);
    if(!curves){
      const entries=revision.fleet('incoming-arcs').ships[String(parameter)];
      if(!entries)return null;
      curves=[...new Map(Object.entries(entries).map(([ammo,i])=>[i,{ammo:Number(ammo),...table(i)}])).values()];
      models.set(parameter,curves);
    }
    let best=null,unknown=false;
    for(const c of curves){
      let p=own,range,flight,lo,w;
      for(let i=0;i<(predict?3:1);i++){
        range=Math.hypot(p.x-source.x,p.n-source.n);
        if(!Number.isFinite(range))return null;
        const index=Math.max(0,Math.min(c.flight.length-1,(range-.5)*4));
        lo=Math.min(c.flight.length-2,Math.floor(index));w=index-lo;
        flight=(c.flight[lo]*(1-w)+c.flight[lo+1]*w)*Math.min(1,range/.5);
        if(predict&&i<2)p=predict(flight);
      }
      if(range>c.last||range<.5){unknown=true;continue;}
      const height=u=>{
        const pos=u*(c.cols-1),j=Math.min(c.cols-2,Math.floor(pos)),f=pos-j;
        const idx=lo*c.cols+j,upper=idx+c.cols,h=c.heights;
        return ((h[idx]*(1-f)+h[idx+1]*f)*(1-w)+(h[upper]*(1-f)+h[upper+1]*f)*w)*.1;
      };
      const result=columnClearance(grid,source,p,range,height,scale,clearOnly);
      if(!result){unknown=true;continue;}
      const clearanceM=result.clearanceM;
      if(clearOnly){
        if(clearanceM>0)return {clear:true};
        best={clear:false};
        continue;
      }
      if(!best||clearanceM>best.clearanceM)
        best={clear:clearanceM>0,clearanceM,ammo:c.ammo,flight,range,point:{x:p.x,n:p.n}};
      if(clearanceM>0)return best;
    }
    return unknown?null:best;
  };
}
function cruiser(obs){return obs.combatProfile?.role==='secondary_cruiser';}
function threatWeight(distance){
  if(distance>CRUISER_REVIEW_KM)return 0;
  return 1-.8*Math.max(0,distance-10)/(CRUISER_REVIEW_KM-10);
}
function incomingLine(obs,e,own,source=e){
  if(e.profile?.binding?.mainBatteryAvailable===false)return false;
  if(e.incomingReviewed){
    if(own===obs.own&&source===e&&!e.futurePosition)return !e.incomingBlocked;
    // Once the hull or source moves, today's island shadow is no
    // evidence of cover in the new position.
    if(obs.incomingForecast)return obs.incomingForecast(e,own,source);
    return true;
  }
  if(cruiser(obs)&&e.cruiserDefense)return !e.incomingBlocked;
  return !obs.lineOfFire||obs.lineOfFire.mainClear(source,own);
}
function reviewIncoming(obs,ballistic,planner){
  const light=cruiser(obs);
  if(!light&&!ballistic?.incoming)return obs;
  const radiusKm=light?CRUISER_REVIEW_KM:16;
  const samples=[obs.own];
  // The baseline is the present helm coasting to neutral. It cannot change
  // when only the offensive target or trained turret group changes.
  let order=obs.applied?.rudder||0;
  function coast(t){
    const i=Math.floor(t*2),fraction=t*2-i;
    while(samples.length<=i+1){
      order-=Math.sign(order);
      samples.push(planner.motion.step(samples.at(-1),obs.applied.gear,order,.5));
    }
    const a=samples[i],b=samples[i+1];
    return {x:a.x+(b.x-a.x)*fraction,n:a.n+(b.n-a.n)*fraction};
  }
  const checks=[];
  const enemies=obs.enemies.map(e=>{
    if(!e.active||(e.kind||e.profile?.binding?.kind)!=='Battleship')return e;
    const km=Math.hypot(e.x-obs.own.x,e.n-obs.own.n);
    const reachable=km<=Math.min(radiusKm,e.profile.range)&&e.profile.binding?.mainBatteryAvailable!==false;
    const arc=reachable&&e.visible!==false&&ballistic?.incoming?ballistic.incoming(e,obs.own,coast):null;
    const blocked=arc?.clear===false;
    checks.push({id:e.id,km,visible:e.visible!==false,reachable,blocked,clear:arc?.clear??null,
      clearanceM:Number.isFinite(arc?.clearanceM)?arc.clearanceM:null,flight:arc?.flight??null,possibleAmmo:arc?.ammo??null});
    return {...e,cruiserDefense:light,incomingReviewed:!!ballistic?.incoming,
      incomingBlocked:blocked||e.profile.binding?.mainBatteryAvailable===false};
  });
  // Exact shared pose prefixes only. Never persist a visibility result
  // between decisions. The extrapolated impact uses the candidate's
  // course (including hull slip) rather than the target of our guns.
  const slices=new WeakMap();
  const incomingForecast=ballistic?.incoming?(e,own,p=e)=>{
    if(e.visible===false||!e.parameterId)return true;
    let cache=slices.get(own);
    if(!cache){cache=new Map();slices.set(own,cache);}
    const prev=cache.get(e.id);
    if(prev&&prev.x===p.x&&prev.n===p.n)return prev.clear;
    const h=((own.h||0)-(own.courseSlip||0))*Math.PI/180;
    const dx=(own.speed||0)*.0026854*Math.sin(h),dn=(own.speed||0)*.0026854*Math.cos(h);
    const arc=ballistic.incoming(p===e?e:{parameterId:e.parameterId,x:p.x,n:p.n},own,
      t=>({x:own.x+t*dx,n:own.n+t*dn}),true);
    const clear=arc?.clear!==false;
    cache.set(e.id,{x:p.x,n:p.n,clear});
    return clear;
  }:null;
  // A time-indexed trajectory has already supplied the impact pose.
  // Leading it by another flight displaced the receiver across islands.
  const incomingAtImpact=ballistic?.incoming?(e,ship,origin=e)=>{
    if(e.visible===false||!e.parameterId)return true;
    return ballistic.incoming({parameterId:e.parameterId,x:origin.x,n:origin.n},ship,null,true)?.clear!==false;
  }:null;
  return {...obs,enemies,incomingForecast,incomingAtImpact,incomingReview:{radiusKm,checks}};
}
module.exports={incomingArcs,reviewIncoming,cruiser,incomingLine,threatWeight,CRUISER_REVIEW_KM};
