'use strict';
// Inbound BB shell envelopes. No assumptions about enemy turret yaw, readiness
// or currently loaded ammunition. Only reject fire blocked for every variant.
const {inflateSync}=require('node:zlib');
const {columnClearance}=require('./terrain_columns.js');
const CRUISER_REVIEW_KM=18;
const loaded=new Map();
function table(id){
  if(loaded.has(id))return loaded.get(id);
  const data=require('../assets/fleet/incoming-arcs.json');
  if(data.schema!==1||data.build!=='13699633'||data.fractions!==51)throw Error('incoming trajectory catalogue mismatch');
  const item=data.curves[id],cols=data.fractions;
  if(!item||!Number.isInteger(item.rows)||item.rows<2||item.rows>data.ranges_km.length||
     item.flight.length!==item.rows||item.flight.some(t=>!(t>0)))throw Error('invalid enemy shell data');
  const bytes=item.rows*cols*2,buf=inflateSync(Buffer.from(item.dm,'base64'),{maxOutputLength:bytes});
  if(buf.length!==bytes)throw Error('invalid incoming height grid');
  const value={heights:new Uint16Array(buf.buffer,buf.byteOffset,bytes/2),flight:item.flight,
    last:data.ranges_km[item.rows-1],cols};
  loaded.set(id,value);
  return value;
}
function incomingArcs(grid,scale){
  const models=new Map();
  return (source,own,predict=null)=>{
    const parameter=source.parameterId??source.profile?.binding?.parameterId;
    if(!Number.isInteger(parameter)||!grid)return null;
    let curves=models.get(parameter);
    if(!curves){
      const entries=require('../assets/fleet/incoming-arcs.json').ships[String(parameter)];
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
      const result=columnClearance(grid,source,p,range,height,scale);
      if(!result){unknown=true;continue;}
      const clearanceM=result.clearanceM;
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
function incomingLine(obs,e,own){
  if(cruiser(obs)&&e.cruiserDefense)return !e.incomingBlocked;
  return !obs.lineOfFire||obs.lineOfFire.mainClear(e,own);
}
function reviewIncoming(obs,ballistic,planner){
  if(!cruiser(obs))return obs;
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
    const reachable=km<=Math.min(CRUISER_REVIEW_KM,e.profile.range)&&e.profile.binding?.mainBatteryAvailable!==false;
    const arc=reachable&&e.visible!==false&&ballistic?.incoming?ballistic.incoming(e,obs.own,coast):null;
    const blocked=arc?.clear===false;
    checks.push({id:e.id,km,visible:e.visible!==false,reachable,blocked,clear:arc?.clear??null,
      clearanceM:Number.isFinite(arc?.clearanceM)?arc.clearanceM:null,flight:arc?.flight??null,possibleAmmo:arc?.ammo??null});
    return {...e,cruiserDefense:true,incomingBlocked:blocked||e.profile.binding?.mainBatteryAvailable===false};
  });
  return {...obs,enemies,incomingReview:{radiusKm:CRUISER_REVIEW_KM,checks}};
}
module.exports={incomingArcs,reviewIncoming,cruiser,incomingLine,threatWeight,CRUISER_REVIEW_KM};
