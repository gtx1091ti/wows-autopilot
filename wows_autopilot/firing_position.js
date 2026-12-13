'use strict';
const {MAIN_LINE_MIN_P}=require('./line_of_fire.js');
// WP15 (user ruling 2026-12-13): the one obstruction criterion, computed for every visible ship. Our position when
// the battery is ready, the ship's predicted position after ready time + shell flight time, and the shell arc
// between them against the terrain (line.arc). No HUD observation and no comparison between candidates: among
// clear ships the target ranking decides. Without a ballistic terrain model (map not covered) the land-length
// model of line_of_fire.js applies.
class FiringLineReview{
  constructor(){this.current=new Map();this.motion=new Map();}
  motionInputs(now,enemies){
    // Smooth noisy motion estimates only; map decisions are never retained.
    const result=new Map(),next=new Map();
    for(const e of enemies){
      const m=e.motionEstimate;
      if(!e.active||e.visible===false||!m?.speedIsMeasured||m.stationaryConfirmed||
         ![m.eastKmPerSecond,m.northKmPerSecond].every(Number.isFinite))continue;
      const last=this.motion.get(e.id),dt=now-last?.now;
      const continuous=dt>0&&dt<=1&&last.parameterId===e.parameterId&&
        Math.abs(((e.h-last.h+540)%360)-180)<8&&Math.hypot(e.x-last.x,e.n-last.n)<.25;
      const filtered={...m};
      if(continuous){
        const w=1-Math.exp(-dt/1.4);
        for(const k of ['eastKmPerSecond','northKmPerSecond','accelerationKmS2']){
          if(Number.isFinite(m[k])&&Number.isFinite(last.m[k]))
            filtered[k]=last.m[k]+w*(m[k]-last.m[k]);
        }
      }
      next.set(e.id,{now,parameterId:e.parameterId,h:e.h,x:e.x,n:e.n,m:filtered});
      result.set(e.id,{...e,motionEstimate:filtered});
    }
    this.motion=next;
    return result;
  }
  update(now,own,enemies,line,mainRange=16,predict=null,readiness=null){
    this.current.clear();
    const flightOf=km=>{const r=Math.min(mainRange,km);return line?.flightSeconds?line.flightSeconds(r):r*.75;};
    for(const e of enemies){
      if(!e.active||e.visible===false)continue;
      const range=Math.hypot(e.x-own.x,e.n-own.n);
      const timing=range<=mainRange?readiness?.(e):null;
      const wait=timing?.wait??0;
      const origin=timing?.origin??own;
      const estimate=range<=mainRange&&predict?predict(e,wait+flightOf(mainRange)+1):null;
      let point=e,flight=flightOf(Math.hypot(e.x-origin.x,e.n-origin.n));
      if(estimate){
        const atReady=estimate.positionAt(wait);
        if(atReady&&Number.isFinite(atReady.x)&&Number.isFinite(atReady.n))point=atReady;
        for(let k=0;k<2;k++){
          flight=flightOf(Math.hypot(point.x-origin.x,point.n-origin.n));
          const p=estimate.positionAt(wait+flight);
          if(p&&Number.isFinite(p.x)&&Number.isFinite(p.n))point=p;
        }
      }
      const arc=line?.arc?line.arc(origin,point):null;
      const measured=arc?null:line?.measure?.(origin,point);
      const pClear=arc?(arc.clear?1:0):measured?.pClear??(line&&!line.mainClear(origin,point)?0:1);
      this.current.set(e.id,{target:e.id,point:{x:point.x,n:point.n},projected:point!==e,
        origin:{x:origin.x,n:origin.n},seconds:wait+flight,range,pClear,blocked:pClear<MAIN_LINE_MIN_P,
        rangeAtReviewKm:arc?.rangeKm??Math.hypot(point.x-origin.x,point.n-origin.n),
        terrainBox:arc?.clear===false?arc.blockingBox:null,
        clearanceM:Number.isFinite(arc?.clearanceM)?arc.clearanceM:null,blockingKm:arc?.clear===false&&arc.blockingBox?[arc.blockingBox.fromKm,arc.blockingBox.toKm]:null,
        landKm:measured?.landKm??null,readySeconds:timing?.wait??null,flightSeconds:flight,
        source:arc?.source??measured?.source??'unknown'});
    }
  }
  cameraPreview(now,own,enemy,line,mainRange,predict){
    // A partial reload may reopen the camera much earlier than the planned
    // group window. Review only the selected view and never mutate its rank.
    const planned=this.current.get(enemy?.id);
    if(!line?.arc||planned?.blocked!==false||!(planned.readySeconds>0))return;
    const immediate=new FiringLineReview();
    immediate.update(now,own,[enemy],line,mainRange,predict);
    const row=immediate.current.get(enemy.id);
    if(row?.source==='shell_arc_terrain_boxes')
      planned.cameraNow={blocked:row.blocked,seconds:row.seconds,clearanceM:row.clearanceM,
        origin:row.origin,point:row.point};
  }
  blocked(id){return this.current.get(id)?.blocked===true;}
}
function firingPosition(own,target,router,line,range){
  if(!router||!line||!(range>0))return null;
  let best=null;
  for(const d of [1,2,3.5,5])for(let i=0;i<16;i++){
    const a=i*Math.PI/8,q={x:own.x+d*Math.sin(a),n:own.n+d*Math.cos(a)};
    const toTarget=Math.hypot(q.x-target.x,q.n-target.n);
    if(toTarget<5||toTarget>range||!router.segment(own,q)||!line.mainClear(q,target))continue;
    const secondary=line.secondaryClear(q,target);
    const cost=d+(secondary?0:2);
    if(!best||cost<best.cost)best={point:q,cost,secondary,rangeKm:toTarget};
  }
  return best;
}
// Present-frame eligibility only. Forecasts still test geometry at future poses.
function fireBlocked(obs,e,assessment){
  if(obs.lineReview?.has(e.id))return obs.lineReview.get(e.id).blocked;
  return obs.blockedFireIds?.has(e.id)||assessment?.terrainBlocked===true||
    (!!obs.lineOfFire&&!obs.lineOfFire.mainClear(obs.own,e));
}
module.exports={FiringLineReview,firingPosition,fireBlocked};
