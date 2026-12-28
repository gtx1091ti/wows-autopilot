'use strict';

// Planning permission only. Never change the observation list, platform
// safety context, or the lifetime of an evasion already owned by the helm.
const {axisSegmentDistance,TRIGGER_KM,MAX_HORIZON_S}=require('./torpedo_evasion');
const K=.0026854, DEG=Math.PI/180, DT=.5;
const MAX_TRACK_SPEED=150*K; // same upper bound as the director packet
const MAX_HULL_SPEED=70*K; // validated own speed envelope, in either direction
const finite=Number.isFinite;
const signed=a=>((a%360+540)%360)-180;

// These predicates also work for old snapshots without an assessment.
// Missing geometry must not become permission to move.
function interruptsManeuver(obs){
  return obs.torpedoCourse?.blocking??!!(obs.evasionCommitted||obs.torpedoes?.length||obs.unresolvedTorpedoCount);
}
function unresolvedNearby(obs){
  return obs.torpedoCourse?.uncertain??!!obs.unresolvedTorpedoCount;
}

// Some manoeuvres (a complete turn plus its exit) extend beyond the
// ordinary evasion horizon. A clear *reference* course is not enough to
// spend a rudder or throttle change there. Prove disjointness even from
// the expanding disc of every attainable hull position, at the same time
// as the observed torpedo. No bearing samples, short cuts at the end of
// the ordinary sweep or assumptions about when the torpedo disappears.
function clearForTurn(obs,hull,span){
  const missing=obs.unresolvedTorpedoCount||0,fixes=obs.unresolvedTorpedoPositions||[];
  if(obs.evasionCommitted||!Array.isArray(fixes)||missing!==fixes.length||interruptsManeuver(obs))return false;
  if(!obs.torpedoes?.length&&!missing)return true;
  if(!obs.torpedoCourse||obs.torpedoCourse.uncertain||!(span>0&&finite(span))||
     !(hull?.beam>0&&hull.axis>=0)||![obs.own?.x,obs.own?.n,obs.own?.speed].every(finite)||
     Math.abs(obs.own.speed)*K>MAX_HULL_SPEED)return false;
  const rate=MAX_HULL_SPEED+.01;
  // A fresh fix without speed can move in *any* direction at up to the
  // track bound. Include the complete uncertainty cone of both hulls.
  for(const p of fixes){
    const error=p?.uncertaintyKm??.05;
    if(!p||![p.x,p.n,error].every(finite)||error<0||
       !(Math.hypot(p.x-obs.own.x,p.n-obs.own.n)>
         hull.axis+hull.beam+error+TRIGGER_KM+(MAX_TRACK_SPEED+rate)*span))return false;
  }
  return (obs.torpedoes||[]).every(p=>{
    if(!p||![p.x,p.n,p.h,p.speed].every(finite)||p.speed<0||p.speed*K>MAX_TRACK_SPEED)return false;
    const error=p.uncertaintyKm??.05;
    if(!(finite(error)&&error>=0))return false;
    const u=p.x-obs.own.x,v=p.n-obs.own.n;
    const vx=p.speed*K*Math.sin(p.h*DEG),vn=p.speed*K*Math.cos(p.h*DEG);
    const r=hull.axis+hull.beam+error+TRIGGER_KM;
    const a=vx*vx+vn*vn-rate*rate,b=u*vx+v*vn-r*rate,c=u*u+v*v-r*r;
    if(!(c>0&&c+span*(2*b+span*a)>0))return false;
    return !(a>0&&b<0&&-b<span*a)||c>b*b/a;
  });
}

// Compare simultaneous body-frame segments. Adjacent turns are subdivided
// just as in the tactical collision test, including bow and stern end caps.
// The evasion planner's margin includes observation error and its growth.
function segmentConflict(a,b,t,dt,k,hull){
  const x=k.x+t*k.vx-a.x,n=k.n+t*k.vn-a.n;
  const dx=k.vx*dt-(b.x-a.x),dn=k.vn*dt-(b.n-a.n);
  const margin=hull.beam+k.error+TRIGGER_KM+(.01+k.spread)*(t+dt);
  const len2=dx*dx+dn*dn,u=len2?Math.min(1,Math.max(0,-(x*dx+n*dn)/len2)):0;
  if((x+u*dx)**2+(n+u*dn)**2>(margin+hull.axis)**2)return false;
  const turn=signed(b.h-a.h),steps=Math.max(1,Math.ceil(Math.abs(turn)/2));
  let lastL,lastU;
  for(let i=0;i<=steps;i++){
    const f=i/steps,angle=(a.h+turn*f)*DEG,co=Math.cos(angle),si=Math.sin(angle);
    const l=(x+dx*f)*si+(n+dn*f)*co,v=(x+dx*f)*co-(n+dn*f)*si;
    if(i&&axisSegmentDistance(lastL,lastU,l,v,hull.axis)<=margin)return true;
    lastL=l;lastU=v;
  }
  return false;
}

function courseSegmentBlocked(guard,a,b,t,dt){
  if(!guard||t>=MAX_HORIZON_S)return false;
  for(const k of guard.tracks)if(segmentConflict(a,b,t,dt,k,guard.hull))return true;
  return false;
}

// One rolling horizon for prospective control. An unresolved velocity is
// a growing disc, not a stationary torpedo and not a veto across the map.
function bindTorpedoCourse(obs,planner){
  const raw=obs.torpedoes||[],missing=obs.unresolvedTorpedoCount||0;
  if(obs.torpedoCourse||(!raw.length&&!missing&&!obs.evasionCommitted))return obs;
  const hull=planner.torpedoHull;
  const positions=obs.unresolvedTorpedoPositions||[];
  const tracks=[];
  let unknown=missing!==positions.length;
  const add=(p,unmeasured)=>{
    if(!p||![p.x,p.n].every(finite)||!unmeasured&&(!finite(p.h)||!finite(p.speed)||p.speed<0)||
       p.uncertaintyKm!=null&&(!finite(p.uncertaintyKm)||p.uncertaintyKm<0)){unknown=true;return;}
    const h=unmeasured?0:p.h*DEG,v=unmeasured?0:p.speed*K;
    const vx=v*Math.sin(h),vn=v*Math.cos(h),error=p.uncertaintyKm??.05;
    const spread=unmeasured?MAX_TRACK_SPEED:0;
    // Cheap disjointness proof for the entire horizon. Even a hull
    // moving at the maximum accepted speed cannot reach this segment.
    // Only the extra tactical sweep is pruned. Raw collision and the
    // independent helm guard always keep the complete observation.
    const x=p.x-obs.own.x,n=p.n-obs.own.n;
    const u=v?Math.min(MAX_HORIZON_S,Math.max(0,-(x*vx+n*vn)/(v*v))):0;
    const bound=hull.axis+hull.beam+error+TRIGGER_KM+MAX_HORIZON_S*(MAX_HULL_SPEED+.01+spread);
    if((x+u*vx)**2+(n+u*vn)**2>bound*bound)return;
    tracks.push({x:p.x,n:p.n,vx,vn,error,spread});
  };
  for(const p of raw)add(p,false);
  for(const p of positions)add(p,true);
  const plan=obs.commitment,subject=plan?.mode==='track'&&obs.enemies.find(e=>
    e.id===plan.target&&e.active&&e.visible!==false);
  const tracking=!!subject&&finite(plan.angle)&&[-1,1].includes(plan.side);
  const planned=tracking||['heading','route','escape'].includes(plan?.mode)&&finite(plan.heading);
  const applied={...obs.applied};
  let own=obs.own,uncertain=unknown,first=null;
  const hits=new Set();
  // Follow the last accepted course, then independently check the actual
  // path of every new candidate. With no course, project the latched axes.
  const targets=tracking?[{...subject}]:[];
  const estimate=subject?.motionEstimate;
  const measured=estimate?.speedIsMeasured&&finite(estimate.eastKmPerSecond)&&finite(estimate.northKmPerSecond);
  const vx=measured?estimate.eastKmPerSecond:(subject?.speed||0)*K*Math.sin((subject?.h||0)*DEG);
  const vn=measured?estimate.northKmPerSecond:(subject?.speed||0)*K*Math.cos((subject?.h||0)*DEG);
  for(let t=0;t<MAX_HORIZON_S&&hits.size<tracks.length;t+=DT){
    if(tracking){
      targets[0].x=subject.x+vx*t;
      targets[0].n=subject.n+vn*t;
    }
    // Do not seed the tactical search's quantized swing cache with
    // reference-path values when the torpedo is about to be ruled out.
    const next=planned?planner.advance(own,applied,targets,plan,DT,planner.motion,obs.now+t,null,false):
      planner.motion.step(own,applied.gear,applied.rudder,DT);
    if(![next.x,next.n,next.h].every(finite)){uncertain=true;break;}
    for(const k of tracks){
      if(hits.has(k)||!segmentConflict(own,next,t,DT,k,hull))continue;
      hits.add(k);first??=t+DT;
      if(k.spread)uncertain=true;
    }
    own=next;
  }
  const active=!!obs.evasionCommitted;
  const verdict={blocking:active||uncertain||hits.size>0,uncertain,committed:active,
    observed:raw.length,unresolved:missing,swept:tracks.length,conflicts:hits.size,firstConflictSeconds:first,
    horizonSeconds:MAX_HORIZON_S,reference:planned?plan.mode:'latched'};
  // If even the reference is unsafe (or no velocity is known), let
  // the committed evasion and its least-risk comparator plan the escape.
  // An uncertainty disc touching every option is never a physical impact.
  // For newly admitted manoeuvres compare their own sweep too.
  return {...obs,torpedoCourse:verdict,torpedoGuard:verdict.blocking||!tracks.length?null:{tracks,hull}};
}
module.exports={bindTorpedoCourse,interruptsManeuver,unresolvedNearby,courseSegmentBlocked,segmentConflict,clearForTurn};
