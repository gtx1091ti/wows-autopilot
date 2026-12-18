'use strict';
// Degraded-mode terrain certificate (Claude ruling 2026-12-07).
// Ranking key: ack-paced convergence toward the candidate, worst over
// platform x ACK {0.5, 2.0} s x response {1.00, 1.04}. Horizon runs at least
// 16 s and continues until the hull stops closing on terrain (max 60 s).
// Candidates whose interpolated bound lies in (-80, +1) m are refined on the
// authenticated alpha>0 squares with a continuous swept-capsule lower bound.
const {hullGap,sweptPixelGap}=require('./alpha_capsule.js');

const DELAYS=[.5,2.0],FACTORS=[1.00,1.04],REFS=[null,'high','low'];
const STEP=.25,MIN_TICKS=64,MAX_TICKS=240,OPEN_TICKS=8;
const PASS_KM=.001,REFINE_LOW_KM=-.080,REFINE_SKIP_KM=.030;
const HARD_CAP_MS=200;
const now=()=>Number(process.hrtime.bigint())/1e6;

function nextControl(applied,target){
  const c={...applied};
  if(c.telegraph!==target.telegraph)c.telegraph+=Math.sign(target.telegraph-c.telegraph);
  else if(c.rudder!==target.rudder)c.rudder+=Math.sign(target.rudder-c.rudder);
  return c;
}
function platformFor(c,ref){
  if(ref===null||Math.abs(c.rudder)!==2)return null;
  if(c.telegraph===2)return [2,15.75,1.0];
  if(c.telegraph===3)return ref==='high'?[3,25.77,.968]:[3,21.30,.945];
  return null;
}
// Key timing does not depend on the state: precompute the applied control per tick.
function schedule(ctx,desired,delay){
  if(ctx.independent_helm)return require('./helm_schedule.js').helmSchedule(ctx,desired,MAX_TICKS,delay,{serial:true,nextSingle:nextControl});
  const receipt=ctx.pending_navigation,out=[];
  let c={...ctx.current},pending=receipt?{at:receipt.remaining_s,c:{...c,[receipt.axis]:receipt.value}}:null;
  for(let i=0;i<MAX_TICKS;i++){
    const t=i*STEP;
    if(pending&&t>=pending.at-1e-9){c=pending.c;pending=null;}
    if(i%2===0&&!pending){
      const target=nextControl(c,desired);
      if(target.telegraph!==c.telegraph||target.rudder!==c.rudder)pending={at:t+delay,c:target};
    }
    out.push(c);
  }
  return out;
}
// Horizon (Claude ruling 2026-12-07, revised): the full 60 s, ending earlier
// only once the ship has come to rest under a settled neutral telegraph. The
// first revision stopped after 8 non-closing ticks; with a held rudder the turn
// circle opens briefly and then closes again, so that rule certified a gear-1
// turn at +78.9 m whose 60 s bound is -80.6 m (channel-tierra g2 a40 contact).
const REST_KN=.5,REST_YAW=.05;
function atRest(s,controls,i){
  const last=controls[MAX_TICKS-1],c=controls[Math.max(0,i-1)];
  return last.telegraph===0&&c.telegraph===last.telegraph&&c.rudder===last.rudder&&
    Math.abs(s.speed_knots)<REST_KN&&Math.abs(s.yaw_rate_deg_s)<REST_YAW;
}
function horizonEnd(gaps,complete){return complete?gaps.length-1:-1;}
const PRUNE_BELOW_KM=-.080,PRUNE_MARGIN_KM=.010;
// Roll forward in chunks; stop once the horizon is decided. The first 16 s
// (MIN_TICKS) are rolled for every candidate; finishBranch completes the rest.
function beginBranch(model,start,controls,factor,ref,ctx,field){
  const poses=[[start.x-ctx.width/2,start.north-ctx.height/2,start.heading_deg]];
  let s=start,i=0;
  for(;i<MIN_TICKS;i++){
    const c=controls[i],n=model.advance(s,c,STEP/factor,model.kinematics?.fleet_response?null:platformFor(c,ref));
    n.x=s.x+(n.x-s.x)*factor;n.north=s.north+(n.north-s.north)*factor;
    s=n;poses.push([s.x-ctx.width/2,s.north-ctx.height/2,s.heading_deg]);
  }
  const gaps=field.capsule(poses);
  return {poses,s,i,controls,factor,ref,prefixGaps:gaps,prefixPartial:Math.min(...gaps)};
}
function finishBranch(model,ctx,field,b){
  let {s,i}=b;const {poses,controls,factor,ref}=b;
  while(i<MAX_TICKS&&!atRest(s,controls,i)){
    const until=Math.min(MAX_TICKS,i+16);
    for(;i<until;i++){
      const c=controls[i],n=model.advance(s,c,STEP/factor,model.kinematics?.fleet_response?null:platformFor(c,ref));
      n.x=s.x+(n.x-s.x)*factor;n.north=s.north+(n.north-s.north)*factor;
      s=n;poses.push([s.x-ctx.width/2,s.north-ctx.height/2,s.heading_deg]);
    }
  }
  b.gaps=i===MIN_TICKS?b.prefixGaps:field.capsule(poses);b.end=poses.length-1;b.s=s;b.i=i;
  return b;
}
function exactLower(poses,gaps,end,alpha,deadline){
  const pose=p=>({x:p[0],north:p[1],heading_deg:p[2]});
  const cache=new Map(),gap=i=>{if(!cache.has(i))cache.set(i,hullGap(pose(poses[i]),alpha.grid,alpha.mask,alpha.hull));return cache.get(i);};
  // Branch and bound, most critical segment first. The interpolated capsule is a
  // lower bound of the exact one, so a segment whose interpolated bound is not
  // below the running minimum (or clears 30 m) cannot change the result.
  const order=[];for(let i=1;i<=end;i++)order.push([Math.min(gaps[i],gaps[i-1]),i]);
  order.sort((a,b)=>a[0]-b[0]||a[1]-b[1]);
  let lower=Infinity,refined=0;
  for(const [bound,i] of order){
    if(bound>=REFINE_SKIP_KM||bound>=lower){lower=Math.min(lower,Math.max(bound,Math.min(lower,REFINE_SKIP_KM)));continue;}
    if(now()>deadline)return null;
    const r=sweptPixelGap(pose(poses[i-1]),pose(poses[i]),gap(i-1),gap(i),alpha.grid,alpha.mask,0,lower,alpha.hull);
    lower=Math.min(lower,r.lower);refined++;
  }
  return {lower,refined};
}
// Phase 1 (every degraded candidate): interpolated robust bound. beginCertificate
// rolls the first 16 s of all 12 branches; completeCertificate finishes the 60 s
// horizon. A candidate whose 16 s bound is already below -80 m and >=10 m under
// the best completed bound cannot reach either ranking band (its full bound is
// lower still and never refined), so the selector may leave it incomplete.
function beginCertificate(model,ctx,candidate,start){
  const field=ctx.terrainField,t0=now(),branches=[];
  for(const delay of DELAYS){
    const controls=schedule(ctx,candidate,delay);
    const eligible=!model.kinematics?.fleet_response&&controls.some(c=>platformFor(c,'high')!==null);
    for(const factor of FACTORS)for(const ref of (eligible?REFS:[null])){
      const b=beginBranch(model,start,controls,factor,ref,ctx,field);b.delay=delay;branches.push(b);
    }
  }
  const cert={prefix_partial_km:Math.min(...branches.map(b=>b.prefixPartial)),complete:false,pruned:false,
    branch_count:branches.length,total_ms:now()-t0};
  Object.defineProperty(cert,'branches',{value:branches,enumerable:false});
  return cert;
}
function completeCertificate(model,ctx,cert){
  const field=ctx.terrainField,t0=now(),branches=cert.branches;
  for(const b of branches){
    finishBranch(model,ctx,field,b);
    let m=Infinity;for(let i=0;i<=b.end;i++)m=Math.min(m,b.gaps[i]);
    b.interpolated=m;b.horizon_s=b.end*STEP;
  }
  const interpolated=Math.min(...branches.map(b=>b.interpolated));
  const w=branches.reduce((a,b)=>b.interpolated<a.interpolated?b:a);
  Object.assign(cert,{interpolated_km:interpolated,exact_js_km:null,used_km:interpolated,trigger:null,complete:true,
    horizon_s:Math.max(...branches.map(b=>b.horizon_s)),refine_ms:0,
    worst_branch:{delay:w.delay,factor:w.factor,ref:w.ref}});
  if(interpolated>REFINE_LOW_KM&&interpolated<PASS_KM)cert.trigger=field.alpha?'pending_refinement':'alpha_unavailable';
  cert.total_ms+=now()-t0;
  return cert;
}
// Selector-side pruning: leave the certificate incomplete. Its bound is reported
// as the 16 s value, an upper bound of both its 60 s and 16 s robust bounds.
function pruneCertificate(cert){
  Object.assign(cert,{pruned:true,interpolated_km:cert.prefix_partial_km,exact_js_km:null,used_km:cert.prefix_partial_km,
    trigger:'pruned_below_band',refine_ms:0,prefix_km:cert.prefix_partial_km,prefix_trigger:'pruned'});
  return cert;
}
function robustCertificate(model,ctx,candidate,start){
  return completeCertificate(model,ctx,beginCertificate(model,ctx,candidate,start));
}
// Phase 2: exact swept capsule. Branches run worst-first; a candidate that can no
// longer reach cutoff (best exact so far - 10 m) stops early as dominated.
function refineCertificate(cert,alpha,deadline,cutoff=-Infinity){
  if(cert.trigger!=='pending_refinement')return cert;
  const r0=now();let exact=Infinity,refined=0,worst=null;
  const order=[...cert.branches].sort((a,b)=>a.interpolated-b.interpolated);
  for(const b of order){
    const r=exactLower(b.poses,b.gaps,b.end,alpha,deadline);
    if(!r){cert.trigger='refinement_timeout_interpolated_used';cert.refine_ms=now()-r0;cert.total_ms+=cert.refine_ms;return cert;}
    refined+=r.refined;
    if(r.lower<exact){exact=r.lower;worst=b;}
    if(exact<cutoff){
      cert.trigger='dominated_partial_exact';cert.exact_js_km=exact;cert.used_km=Math.max(cert.interpolated_km,exact);
      cert.refine_ms=now()-r0;cert.total_ms+=cert.refine_ms;cert.refined_segments=refined;return cert;
    }
  }
  Object.assign(cert,{exact_js_km:exact,used_km:exact,trigger:'interpolated_in_refinement_band',refined_segments:refined,
    worst_branch:{delay:worst.delay,factor:worst.factor,ref:worst.ref}});
  cert.refine_ms=now()-r0;cert.total_ms+=cert.refine_ms;
  return cert;
}
// Collision fallback ranking key (Claude ruling 2026-12-07, revision 2). When no
// candidate passes the 60 s bound, the full-horizon minimum is dominated by a far
// turn-circle return that later frames can still avoid. Rank first by the robust
// bound over the first 16 s (exact where it lies in the refinement band, otherwise
// the interpolated lower bound). Decision and Python verification still use the
// full 60 s bound; this key only orders candidates inside collision_predicted.
const PREFIX_TICKS=MIN_TICKS;
function prefixBound(cert,alpha,deadline){
  if(cert.prefix_km!==undefined)return cert.prefix_km;
  let interp=Infinity;
  for(const b of cert.branches){
    let m=Infinity;const end=Math.min(b.end,PREFIX_TICKS);
    for(let i=0;i<=end;i++)m=Math.min(m,b.gaps[i]);
    b.prefixInterpolated=m;interp=Math.min(interp,m);
  }
  Object.assign(cert,{prefix_interpolated_km:interp,prefix_km:interp,prefix_trigger:'interpolated'});
  if(!alpha||!(interp>REFINE_LOW_KM&&interp<PASS_KM))return interp;
  const r0=now();let exact=Infinity;
  for(const b of [...cert.branches].sort((a,c)=>a.prefixInterpolated-c.prefixInterpolated)){
    // The exact bound is never below the interpolated one: such a branch cannot lower the minimum.
    if(b.prefixInterpolated>=exact)continue;
    const r=exactLower(b.poses,b.gaps,Math.min(b.end,PREFIX_TICKS),alpha,deadline);
    if(!r){cert.prefix_trigger='prefix_timeout_interpolated_used';cert.prefix_ms=now()-r0;return interp;}
    exact=Math.min(exact,r.lower);
  }
  Object.assign(cert,{prefix_km:exact,prefix_trigger:'prefix_exact',prefix_ms:now()-r0});
  return exact;
}
module.exports={robustCertificate,beginCertificate,completeCertificate,pruneCertificate,refineCertificate,prefixBound,PREFIX_TICKS,schedule,platformFor,horizonEnd,PASS_KM,REFINE_LOW_KM,HARD_CAP_MS,
  DELAYS,FACTORS,STEP,MIN_TICKS,MAX_TICKS,OPEN_TICKS,REFINE_SKIP_KM,REST_KN,REST_YAW,PRUNE_BELOW_KM,PRUNE_MARGIN_KM};
