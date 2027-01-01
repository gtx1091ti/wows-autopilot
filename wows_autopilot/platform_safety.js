'use strict';
const {beginCertificate,completeCertificate,pruneCertificate,refineCertificate,prefixBound,PASS_KM,HARD_CAP_MS,
  PRUNE_BELOW_KM,PRUNE_MARGIN_KM}=require('./degraded_robust.js');
const {stepGap}=require('./torpedo_evasion.js');
const TORPEDO_GAP_KM=0;   // robust hull-capsule gap (uncertainty and 10 m/s growth already subtracted)
const ESCAPE_FLOOR_KM=.025,STALL_KN=1,STALL_S=10,ESCAPE_REVERSE_KN=9,ESCAPE_REVERSE_HOLD_S=10;

// Post-selection safety check. All inputs use the same corner-origin km
// coordinates as validate_navigation. This module cannot choose a target or helm.
function alternative(c,terminalSpeed) {
  if(Math.abs(c.rudder)!==2)return null;
  if(c.telegraph===2)return [2,15.75,1.0];
  if(c.telegraph!==3)return null;
  return Math.abs(21.30-terminalSpeed)>=Math.abs(25.77-terminalSpeed)?[3,21.30,.945]:[3,25.77,.968];
}
function next(applied,target){
  const c={...applied};
  if(c.telegraph!==target.telegraph)c.telegraph+=Math.sign(target.telegraph-c.telegraph);
  else if(c.rudder!==target.rudder)c.rudder+=Math.sign(target.rudder-c.rudder);
  return c;
}
function segment(ax,an,bx,bn){
  const dx=bx-ax,dn=bn-an,den=dx*dx+dn*dn;
  const t=den?Math.max(0,Math.min(1,-(ax*dx+an*dn)/den)):0;
  return Math.hypot(ax+t*dx,an+t*dn);
}
// Match navigation_validation.hull_gap, including distinct own and contact
// capsules. These constants apply only to records predating hull observations.
const HALF_BEAM=.0336,AXIS=.28205-HALF_BEAM;
const LEGACY_HULL={axis:AXIS,beam:HALF_BEAM};
function ends(x,n,h,axis=AXIS){const a=h*Math.PI/180,u=[axis*Math.sin(a),axis*Math.cos(a)];return [[x-u[0],n-u[1]],[x+u[0],n+u[1]]];}
function pointSegment(o,a,b){
  const dx=b[0]-a[0],dn=b[1]-a[1],l=dx*dx+dn*dn,u=l?Math.max(0,Math.min(1,((o[0]-a[0])*dx+(o[1]-a[1])*dn)/l)):0;
  return Math.hypot(o[0]-a[0]-u*dx,o[1]-a[1]-u*dn);
}
function segmentPair(p,q,r,t){
  const cr=(o,a,b)=>(a[0]-o[0])*(b[1]-o[1])-(a[1]-o[1])*(b[0]-o[0]);
  const d1=cr(r,t,p),d2=cr(r,t,q),d3=cr(p,q,r),d4=cr(p,q,t);
  if(d1&&d2&&d3&&d4&&(d1>0)!==(d2>0)&&(d3>0)!==(d4>0))return 0;
  return Math.min(pointSegment(p,r,t),pointSegment(q,r,t),pointSegment(r,p,q),pointSegment(t,p,q));
}
function hullGap(s,c,cx,cn,hull=LEGACY_HULL){
  const [p,q]=ends(s.x,s.north,s.heading_deg,hull.axis);
  const [axis,beam]=c.hull??[AXIS,HALF_BEAM];
  if(!Number.isFinite(c.h))return segmentPair(p,q,[cx,cn],[cx,cn])-hull.beam-(axis+beam);
  const [r,t]=ends(cx,cn,c.h,axis);return segmentPair(p,q,r,t)-(hull.beam+beam);
}
function boundaryGap(s,w,h,hull=LEGACY_HULL){
  return Math.min(...ends(s.x,s.north,s.heading_deg,hull.axis).map(([x,n])=>Math.min(x,w-x,n,h-n)))-hull.beam;
}
function project(model,start,applied,target,platform){
  const points=[start];let c=applied,s=start,deadline=.5;
  for(let i=0;i<64;i++){
    const t=i*.25;
    if(t>=deadline){c=next(c,target);deadline=t+.5;}
    s=model.advance(s,c,.25,platform);points.push(s);
  }
  return points;
}
// Include the sweep before ACK. A previously submitted pulse cannot be cancelled.
function projectWithReceipt(model,start,ctx,desired,platform,holdAfterNext,passive=false){
  if(ctx.independent_helm){
    const steps=require('./helm_schedule.js').helmSchedule(ctx,desired,64,2,{hold:holdAfterNext,passive,serial:!!ctx.degradedIntent,nextSingle:next});
    const points=[start];
    for(const c of steps)points.push(model.advance(points.at(-1),c,.25,platform));
    return points;
  }
  const points=[start],receipt=ctx.pending_navigation;
  let c={...ctx.current},s=start,pending=receipt?{at:receipt.remaining_s,c:{...c,[receipt.axis]:receipt.value}}:null;
  let issued=false;
  for(let i=0;i<64;i++){
    const t=i*.25;
    if(pending&&t>=pending.at){c=pending.c;pending=null;}
    if(!passive&&i%2===0&&!pending&&!(holdAfterNext&&issued)){
      const target=next(c,desired);
      if(target.telegraph!==c.telegraph||target.rudder!==c.rudder){pending={at:t+2,c:target};issued=true;}
    }
    s=model.advance(s,c,.25,platform);points.push(s);
  }
  return points;
}
function preferDegraded(retained,best,current,pass=0) {
  if(!retained||(pass>0?retained.clearance<pass:retained.clearance<=0)||!best)return best;
  const alignment=retained.selected.rudder!==current.rudder||retained.selected.telegraph!==current.telegraph;
  if(alignment&&retained.selected.rudder*best.selected.rudder<0)return retained;
  return best.clearance-retained.clearance<.010?retained:best;
}
function circularClearance(points,o){
  let minimum=Infinity;
  for(let i=0;i<points.length;i++){
    const a=points[Math.max(i-1,0)],b=points[i];
    minimum=Math.min(minimum,segment(a.x-o.x,a.north-o.n,b.x-o.x,b.north-o.n)-o.radius);
  }
  return minimum;
}
function checkPath(points,ctx,baseline,hold=null){
  let map=Infinity,ship=null,torpedo=null;const hazards=new Set();
  const exact=Number.isFinite(ctx.fieldBufferKm),shipBy=new Map(),torpedoBy=new Map();
  for(const o of ctx.obstacles){
    const start=Math.hypot(points[0].x-o.x,points[0].north-o.n)-o.radius;
    const last=points.at(-1),finish=Math.hypot(last.x-o.x,last.north-o.n)-o.radius;
    const minimum=circularClearance(points,o);
    map=Math.min(map,minimum);
    const relieving=start<.5&&((minimum>=start-.01&&finish>=start+Math.min(.05,.5-start))||
                               (baseline&&minimum>=circularClearance(baseline,o)-1e-6));
    if(!ctx.terrainField&&minimum<.5&&!relieving)hazards.add('public_obstacle');
  }
  const proxy=map;
  let minimumBoundary=Infinity;
  let field=null;
  if(ctx.terrainField){
    const poses=points.map(p=>[p.x-ctx.width/2,p.north-ctx.height/2,p.heading_deg]);
    const gaps=ctx.terrainField.capsule(poses);
    field=Math.min(...gaps);
    map=field;
    // Same relief as the proxy guard: inside the buffer, a branch that does not
    // worsen (>=start-10 m) and ends measurably farther out is not a new hazard.
    // WP14: buffer beyond the exact capsule = measured tracking uncertainty (worker sets it).
    const buffer=ctx.fieldBufferKm??.300;
    const g0=gaps[0],relieving=g0<buffer&&field>=g0-.010&&gaps.at(-1)>=g0+Math.min(.050,buffer-g0);
    if(field<buffer&&!relieving)hazards.add('public_obstacle');
  }
  for(let i=0;i<points.length;i++){
    const p=points[Math.max(0,i-1)],s=points[i],t=ctx.age+i*.25,prev=ctx.age+Math.max(0,i-1)*.25;
    // WP14: with the measured buffer, boundary and ship clearances are exact hull-capsule gaps.
    const boundary=exact?boundaryGap(s,ctx.width,ctx.height,ctx.ownHull):Math.min(s.x,ctx.width-s.x,s.north,ctx.height-s.north);
    minimumBoundary=Math.min(minimumBoundary,boundary);
    map=Math.min(map,boundary);if(boundary<(exact?ctx.fieldBufferKm:.5))hazards.add('map_boundary');
    for(const c of ctx.contacts){
      const growth=(c.known ? .01 : .15)*t;
      const d=exact?Math.min(hullGap(p,c,c.x+c.vx*prev,c.n+c.vn*prev,ctx.ownHull),hullGap(s,c,c.x+c.vx*t,c.n+c.vn*t,ctx.ownHull))-
          Math.hypot((s.x-p.x)-c.vx*(t-prev),(s.north-p.north)-c.vn*(t-prev))/2-growth:
        segment(c.x+c.vx*prev-p.x,c.n+c.vn*prev-p.north,c.x+c.vx*t-s.x,c.n+c.vn*t-s.north)-growth;
      ship=ship===null?d:Math.min(ship,d);if(d<(exact?ctx.fieldBufferKm:.45))hazards.add('visible_ship_path');
      shipBy.set(c.id,Math.min(shipBy.get(c.id)??Infinity,d));
    }
    for(const c of ctx.tracks){
      // User ruling 2026-12-13 (battle 3): hull-capsule gap, shared with torpedo_evasion and the Python guard.
      const d=stepGap(p,s,c,prev,t,ctx.ownHull)-c.uncertainty-.01*t;
      const id=JSON.stringify(c.id);
      torpedoBy.set(id,Math.min(torpedoBy.get(id)??Infinity,d));
      torpedo=torpedo===null?d:Math.min(torpedo,d);if(d<TORPEDO_GAP_KM)hazards.add('observed_torpedo_path');
    }
  }
  // WP14 (live 2026-12-09, offline channel 0 rev): holding the latched orders is never checked, so a
  // change that is no worse than holding must not be vetoed in favour of that hold. Per hazard kind
  // (per contact for ships) a branch no worse than the hold projection is waived and recorded.
  const waived=[];
  if(exact&&hold){
    const keep=new Set(hazards);
    if(keep.has('public_obstacle')&&field!==null&&hold.field!==null&&field>=hold.field-1e-6){keep.delete('public_obstacle');waived.push('public_obstacle');}
    if(keep.has('map_boundary')&&minimumBoundary>=hold.minimumBoundary-1e-6){keep.delete('map_boundary');waived.push('map_boundary');}
    if(keep.has('visible_ship_path')&&[...shipBy].every(([id,d])=>d>=ctx.fieldBufferKm||d>=(hold.shipBy.get(id)??Infinity)-1e-6)){
      keep.delete('visible_ship_path');waived.push('visible_ship_path');}
    hazards.clear();for(const k of keep)hazards.add(k);
  }
  // Battle 3: a per-torpedo 'no worse than holding' rule vetoed the comb that opened one torpedo's gap by
  // 300 m while closing another's by 20 m, and the latched order sailed into both. Compare the worst gap.
  if(hold&&hazards.has('observed_torpedo_path')&&hold.torpedo!==null&&torpedo!==null&&torpedo>=hold.torpedo-1e-6){
    hazards.delete('observed_torpedo_path');waived.push('observed_torpedo_path');
  }
  return {map,minimumBoundary,ship,shipBy,torpedo,torpedoBy,hazards:[...hazards].sort(),...(waived.length?{waived}:{}),...(ctx.terrainField?{proxy,field}:{})};
}
// Bound each observed hull's swept centre line against the area reachable
// by this ship. A clear coastline says nothing about a crossing ally.
// This can only request more validation, never waive a contact.
function trafficInReach(ctx,start,run){
  if(!ctx.contacts?.length)return false;
  const own=ctx.ownHull||LEGACY_HULL,t=ctx.age+16;
  for(const c of ctx.contacts){
    const [axis,beam]=c.hull??[AXIS,HALF_BEAM];
    const chord=segment(c.x+c.vx*ctx.age-start.x,c.n+c.vn*ctx.age-start.north,
      c.x+c.vx*t-start.x,c.n+c.vn*t-start.north);
    const uncertainty=(c.known ? .01 : .15)*t;
    // Include the checkPath quarter-second swept segment allowance.
    const step=(run/16+Math.hypot(c.vx,c.vn))*.125;
    const limit=run+own.axis+own.beam+axis+beam+ctx.fieldBufferKm+uncertainty+step;
    if(!(chord>limit))return true;
  }
  return false;
}
// Independent acknowledgements do not mean both notches arrive together.
// Receipt order and loss do not depend on the tactical/transit phase.
function independentSteps(model,ctx,start,goal,baseline,hold){
  const a=ctx.current;
  if(!ctx.independent_helm||!ctx.terrainField||!(ctx.fieldBufferKm>0)||
     ctx.pending_axes?.length||ctx.pending_navigation||ctx.degradedIntent||ctx.degradedEscape||
     ctx.confirmed_contact||ctx.initial.obstructed||ctx.tracks.length||ctx.existingHazards.length||
     ctx.jammed_axes?.length||a.telegraph===goal.telegraph&&a.rudder===goal.rudder)return [];
  const cap=model.parameters?.propulsion?.max_forward;
  if(!(cap>0)||typeof ctx.terrainField.at!=='function')return [];
  const gap=ctx.terrainField.at(start.x-ctx.width/2,start.north-ctx.height/2);
  const scale=model.kinematics?.km_per_second_per_knot??model.parameters.km_per_second_per_knot??.0026854;
  const run=16*Math.max(cap,model.parameters.propulsion.max_reverse||0,Math.abs(start.speed_knots))*scale;
  if(gap>run+.6+ctx.fieldBufferKm&&!trafficInReach(ctx,start,run))return [];
  const one=(n,m)=>n+Math.sign(m-n);
  const step=(c,g)=>({telegraph:one(c.telegraph,g.telegraph),rudder:one(c.rudder,g.rudder)});
  const next=step(a,goal);
  const branches=[];
  function check(mode,first,delay,converge=false,fast=false){
    const points=[start];let applied=first;
    for(let i=0;i<64;i++){
      if(i===delay)applied=next;
      if(converge&&(fast?i>=1:i>=delay+2&&i%2===0))applied=step(applied,goal);
      points.push(model.advance(points.at(-1),applied,.25));
    }
    const proof={mode,...checkPath(points,ctx,baseline,hold),end:points.at(-1)};
    branches.push(proof);
    return !proof.hazards.length;
  }
  if(!check('immediate_hold',next,0))return branches;
  if(next.rudder!==goal.rudder||next.telegraph!==goal.telegraph){
    if(!check('immediate_convergence',next,0,true)||!check('quick_convergence',a,2,true))return branches;
    if(ctx.early_helm_ack&&!check('parallel_early_ack',next,0,true,true))return branches;
  }
  if(next.rudder!==a.rudder&&next.telegraph!==a.telegraph){
    for(const k of ['telegraph','rudder']){
      const initial={...a,[k]:next[k]};
      if(!check('only_'+k,initial,Infinity)||!check('leading_'+k,initial,8))break;
    }
  }
  return branches;
}

function steeringSafety(model,ctx,desired,keepPath=false,receiptAware=false){
  receiptAware=receiptAware||ctx.independent_helm===true;
  let start=ctx.initial;
  for(let left=ctx.age;left>1e-9;){const dt=Math.min(left,.25);start=model.advance(start,ctx.current,dt);left-=dt;}
  const after=next(ctx.current,desired);
  const braking=after.telegraph!==ctx.current.telegraph&&
    (after.telegraph<ctx.current.telegraph&&after.telegraph>=0||ctx.current.telegraph<0&&after.telegraph===0);
  const baseline=braking?(receiptAware?projectWithReceipt(model,start,ctx,ctx.current,null,true,true):project(model,start,ctx.current,ctx.current,null)):null;
  const branches=[];
  const changes=desired.telegraph!==ctx.current.telegraph||desired.rudder!==ctx.current.rudder;
  const hold=changes&&(Number.isFinite(ctx.fieldBufferKm)||ctx.tracks.length)?checkPath(receiptAware?projectWithReceipt(model,start,ctx,ctx.current,null,true,true):
    project(model,start,ctx.current,ctx.current,null),ctx,null):null;
  for(const [name,target] of [['next_pulse_then_latched_hold',after],['ack_paced_convergence',desired]]){
    const rollout=platform=>receiptAware?projectWithReceipt(model,start,ctx,desired,platform,name==='next_pulse_then_latched_hold'):project(model,start,after,target,platform);
    const nominal=rollout(null);
    const platform=model.kinematics?.fleet_response?null:alternative(target,nominal.at(-1).speed_knots);
    const add=(mode,points)=>branches.push({mode,...checkPath(points,ctx,baseline,hold),end:points.at(-1),
      ...(keepPath&&mode==='ack_paced_convergence'?{path:points}:{})});
    add(name,nominal);
    if(platform)add(name+'_platform',rollout(platform));
  }
  if(branches.every(b=>!b.hazards.length))
    branches.push(...independentSteps(model,ctx,start,desired,baseline,hold));
  return {allowed:ctx.existingHazards.length===0&&branches.every(b=>!b.hazards.length),branches};
}
// A clear full turn is not necessarily reversible. Before spending the
// last rudder notch, check the first release the actuator will actually
// have to accept: 1 s to replan plus 2 s to acknowledge, then 16 s in
// which the NEXT pulse could remain latched. Keep the safe half-rudder
// only when it also has a verified path back to neutral.
function releaseReserve(model,ctx,order){
  const c=ctx.current,buffer=ctx.fieldBufferKm;
  // A throttle pulse during an established turn can remove the last
  // safe release, even if continuing at full rudder is clear.
  const gaining=order.telegraph>c.telegraph&&order.rudder===c.rudder;
  if(!ctx.forwardTransit||!ctx.independent_helm||!ctx.terrainField||!(buffer>0)||
     ctx.pending_axes?.length||ctx.pending_navigation||ctx.existingHazards.length||
     (ctx.tracks.length&&!gaining)||ctx.jammed_axes?.length||ctx.initial.obstructed||ctx.confirmed_contact||
     ctx.degradedIntent||ctx.degradedEscape||c.telegraph<1||(!gaining&&order.telegraph!==c.telegraph)||
     Math.abs(order.rudder)!==2||c.rudder*order.rudder<0||
     ctx.initial.speed_knots<=9.5||!model.parameters?.propulsion||typeof ctx.terrainField.at!=='function')return null;
  const half={...c,rudder:Math.sign(order.rudder)};
  let initial=ctx.initial;
  for(let dt=ctx.age;dt>1e-9;dt-=.25)initial=model.advance(initial,c,Math.min(dt,.25));
  const field=ctx.terrainField;
  const first=field.at(initial.x-ctx.width/2,initial.north-ctx.height/2);
  const leadSeconds=3,turnAt=4*leadSeconds,end=turnAt+64;
  const reach=(16+leadSeconds)*Math.max(model.parameters.propulsion.max_forward,Math.abs(initial.speed_knots))*.0026854;
  if(first>reach+.5+buffer)return null;
  const trial=(command,next,verify=false)=>{
    let ship=initial;
    const poses=[],path=verify?[]:null;
    for(let i=0;i<=end;i++){
      if(path)path.push(ship);
      else poses.push([ship.x-ctx.width/2,ship.north-ctx.height/2,ship.heading_deg]);
      if(i<end)ship=model.advance(ship,i<2&&c.rudder===0?half:i<turnAt?command:next,.25);
    }
    if(path){
      const proof=checkPath(path,ctx,null);
      return proof.hazards.length?-Infinity:proof.field;
    }
    return Math.min(...field.capsule(poses));
  };
  if(gaining){
    // Compare the first executable notch and an unchanged telegraph.
    // Check the entire retained route against ships and torpedoes,
    // including the release. Never clear a hazard by comparison to hold.
    const pulse={...c,telegraph:c.telegraph+1};
    const unwind=trial(pulse,{...half,telegraph:pulse.telegraph});
    if(unwind>=buffer)return null;
    const preserved=trial(c,half,true);
    if(!(preserved>=buffer))return null;
    const proof=steeringSafety(model,ctx,c,false,true);
    if(!proof.allowed||proof.branches.some(b=>!(b.field>=buffer)||b.waived?.length))return null;
    return {state:'alternative_checked',selected:{...c},selectionReason:'keep_power_for_helm_release',
      releaseReserve:{unwindKm:unwind,currentKm:preserved,bufferKm:buffer,leadSeconds,trialGear:pulse.telegraph},
      evaluated:2,eligible:1};
  }
  const unwind=trial(order,half);
  if(unwind>=buffer)return null;
  const hold=trial(order,order);
  const neutral=trial(half,{...c,rudder:0});
  if(neutral<buffer)return null;
  // A fallback must satisfy today's full set of independent constraints.
  // An unsafe hold, or one which needs a waiver, cannot earn this choice.
  const proof=steeringSafety(model,ctx,half,false,true);
  if(!proof.allowed||proof.branches.some(b=>!(b.field>=buffer)||b.waived?.length))return null;
  return {state:'alternative_checked',selected:half,selectionReason:'preserve_rudder_release',
    releaseReserve:{unwindKm:unwind,continuedKm:hold,neutralKm:neutral,bufferKm:buffer,leadSeconds},
    evaluated:2,eligible:1};
}

// When a vetoed correction would otherwise leave the old helm latched,
// try changing only throttle and re-test the refused helm after the change.
// No future pulse is sent or authorised here. A fresh observation must
// still pass the independent execution guard before any second step.
function reenableHelm(model,ctx,order,original,best){
  const c=ctx.current;
  if(!ctx.forwardTransit||!ctx.independent_helm||!ctx.terrainField||!ctx.fieldBufferKm||
     ctx.initial.obstructed||ctx.confirmed_contact||ctx.degradedIntent||ctx.degradedEscape||
     ctx.pending_axes?.length||ctx.pending_navigation||ctx.jammed_axes?.length||
     ctx.tracks.length||ctx.existingHazards.length||c.rudder===order.rudder||
     c.telegraph<1||order.telegraph<1||Math.abs(c.rudder)!==2||
     best.rudder!==c.rudder||best.telegraph!==c.telegraph||
     !original.branches.some(b=>b.hazards.includes('public_obstacle'))||
     original.branches.some(b=>b.hazards.some(h=>h!=='public_obstacle')))return null;
  const verified=proof=>proof.allowed&&proof.branches.every(b=>b.field>=ctx.fieldBufferKm&&!b.waived?.length);
  for(const gear of [c.telegraph+1,c.telegraph-1]){
    if(gear<1||gear>4)continue;
    const first={...c,telegraph:gear};
    const following={...order,telegraph:gear};
    const test=steeringSafety(model,ctx,first,false,true);
    if(!verified(test))continue;
    let projected=ctx.initial,elapsed=0;
    const checks=[];
    for(const actual of [.5,1,2]){
      while(actual-elapsed>1e-9){
        const dt=Math.min(.25,actual-elapsed);
        projected=model.advance(projected,first,dt);
        elapsed+=dt;
      }
      const after=steeringSafety(model,{...ctx,initial:projected,current:first},following,false,true);
      if(!verified(after))break;
      checks.push({afterSeconds:actual,minimumKm:Math.min(...after.branches.map(b=>b.field))});
    }
    if(checks.length===3)return {selected:first,selectionReason:'recover_helm_with_independent_throttle',
      releaseReserve:{following,checks,forecastOnly:true}};
  }
  return null;
}

// A latched-helm trajectory is mandatory safety evidence. It is not
// necessarily the desired route: a brief turn is normally followed by
// centring. Rank only the already-verified alternatives against that
// nominal course. Never use this hint to clear a rejected control.
function courseReference(ctx,poses,baseline){
  if(!Array.isArray(poses)||poses.length<33||!Number.isFinite(ctx.age)||ctx.age<0||
     !poses.every(s=>s&&Number.isFinite(s.x)&&Number.isFinite(s.n)))return baseline;
  const x=ctx.width/2,n=ctx.height/2;
  if(!(Math.hypot(poses[0].x+x-ctx.initial.x,poses[0].n+n-ctx.initial.north)<=.001))return baseline;
  return baseline.map((_,i)=>{
    const pos=Math.min(poses.length-1,i*.5+2*ctx.age);
    const j=Math.min(poses.length-2,Math.floor(pos)),u=pos-j;
    return {x:x+poses[j].x*(1-u)+poses[j+1].x*u,north:n+poses[j].n*(1-u)+poses[j+1].n*u};
  });
}

function selectPlatformControl(model,ctx,order,planned=null) {
  const after=next(ctx.current,order);
  if(!ctx.terrainField&&!alternative(after,0)&&!alternative(order,0))return {state:'single_curve',selected:order};
  const original=steeringSafety(model,ctx,order,true,!!ctx.degradedIntent||!!ctx.pending_navigation||!!ctx.pending_axes?.length);
  const nominal=original.branches.filter(b=>!b.mode.endsWith('_platform'));
  // With the escape armed, guard-accepted movers are ranked by time to the waypoint
  // whenever the requested order is vetoed, or is a stop while stationary.
  const stopEscape=!!ctx.terrainField&&!!ctx.degradedEscape&&!ctx.existingHazards.length&&
    (!original.allowed||(order.telegraph===0&&Math.abs(ctx.safeSpeed)<STALL_KN));
  if(!stopEscape&&original.allowed){
    const reserve=releaseReserve(model,ctx,order);
    if(reserve)return reserve;
  }
  if(!stopEscape&&(original.allowed||ctx.existingHazards.length||(!ctx.terrainField&&nominal.some(b=>b.hazards.length))))
    return {state:original.allowed?'clear':'existing_veto',selected:order};
  const latched=nominal.find(b=>b.mode==='ack_paced_convergence').path;
  const reference=courseReference(ctx,planned,latched);
  let best=null,degraded=null,retained=null,evaluated=0,eligible=0;const pool=[],movers=[];
  let start=ctx.initial;
  for(let left=ctx.age;left>1e-9;){const dt=Math.min(left,.25);start=model.advance(start,ctx.current,dt);left-=dt;}
  const budget={started:Number(process.hrtime.bigint())/1e6};
  function precedes(rank,other){
    const diff=rank.findIndex((v,i)=>v!==other[i]);
    return diff>=0&&rank[diff]<other[diff];
  }
  for(let gear=-1;gear<=4;gear++){
    // Reverse stays out of forward transit, except for the armed stall escape at
    // close-quarters speed (<=9 kn; user rule: reverse only at low speed near land).
    const reverseEscape=!!ctx.degradedEscape&&ctx.safeSpeed<=ESCAPE_REVERSE_KN;
    if(gear<0&&((ctx.forwardTransit&&!reverseEscape)||ctx.safeSpeed>17))continue;
    for(let rudder=-2;rudder<=2;rudder++){
      if(ctx.jammed_axes?.includes('telegraph')&&gear!==ctx.current.telegraph)continue;
      if(ctx.jammed_axes?.includes('rudder')&&rudder!==ctx.current.rudder)continue;
      evaluated++;
      const candidate={telegraph:gear,rudder},proof=steeringSafety(model,ctx,candidate,true,true);
      const path=proof.branches.find(b=>b.mode==='ack_paced_convergence').path;
      const loss=path.reduce((sum,s,i)=>sum+(s.x-reference[i].x)**2+(s.north-reference[i].north)**2,0)/path.length;
      const rank=[loss,Math.abs(gear-ctx.current.telegraph)+Math.abs(rudder-ctx.current.rudder),Math.abs(rudder),-gear];
      if(proof.allowed){
        eligible++;
        // Escape movers must also pass the immediate-pulse projection that the Python
        // execution guard uses (it applies the next key at t=0, not after ACK).
        if(stopEscape&&gear){if(steeringSafety(model,ctx,candidate).allowed)movers.push(candidate);continue;}
        // At rest opposite wheel inputs can give exactly the same track, notch
        // count and gear (e.g. while a neighbouring ship has no velocity yet).
        // Preserve the requested turn in that tie, independent of loop order.
        // Only fully checked candidates participate; degraded ranking is unchanged.
        rank.push(Math.abs(rudder-order.rudder));
        if(!best||precedes(rank,best.rank))best={selected:candidate,rank};
      }else if(!ctx.initial.obstructed&&!ctx.confirmed_contact&&!ctx.existingHazards.length&&
               proof.branches.every(b=>b.hazards.every(h=>h==='public_obstacle')&&
                 (!ctx.terrainField||b.field>=(ctx.fieldBufferKm??.3)||b.proxy<.5))){
        // Degraded ranking: ack-paced convergence robust bound only. The latched
        // first-pulse branch is a risk record and a tie-breaker within 10 m.
        const latched=Math.min(...proof.branches.filter(b=>b.mode.startsWith('next_pulse')).map(b=>b.map));
        const robust=ctx.terrainField?beginCertificate(model,ctx,candidate,start):null;
        const clearance=robust?null:Math.min(...proof.branches.map(b=>b.map));
        const entry={selected:candidate,rank,clearance,latched,robust};
        pool.push(entry);
        if(ctx.degradedIntent?.telegraph===gear&&ctx.degradedIntent.rudder===rudder)retained=entry;
      }
    }
  }
  // Escape priority: full-guard forward > degraded forward (robust >= +25 m, below)
  // > full-guard reverse > degraded reverse; a running reverse hold keeps reverse first.
  let fullReverse=null;
  const moverResult=(pick,count)=>({state:'alternative_checked',selected:pick.c,eligible,evaluated,selectionReason:'degraded_stall_escape',
    stallEscape:{cost_s:pick.cost,options:count,direction:pick.c.telegraph>0?'forward':'reverse',from:original.allowed?'stop':'veto'}});
  if(stopEscape&&movers.length){
    const {costToWaypoint}=require('./close_quarters_reverse.js');
    const rank=list=>list.map(c=>({c,cost:costToWaypoint(model,ctx,c,ctx.degradedEscape.goal)}))
      .filter(o=>Number.isFinite(o.cost)).sort((a,b)=>a.cost-b.cost);
    const fwd=rank(movers.filter(c=>c.telegraph>0)),rev=rank(movers.filter(c=>c.telegraph<0));
    const pick=(ctx.degradedEscape.reverseHold&&rev[0])||fwd[0];
    if(pick)return moverResult(pick,movers.length);
    fullReverse=rev[0]||null;
  }
  // Escape armed and only stops pass the full guard: fall through to the degraded
  // escape (robust >= +25 m forward options); keep the stop when there is none.
  const stopOnly=stopEscape&&pool.length>0&&!movers.some(c=>c.telegraph>0);
  if(stopEscape&&!stopOnly&&fullReverse)return moverResult(fullReverse,movers.length);
  if(best&&!stopOnly){
    const recovery=reenableHelm(model,ctx,order,original,best.selected);
    if(recovery)return {state:'alternative_checked',eligible,evaluated,...recovery};
    return {state:'alternative_checked',selected:best.selected,eligible,evaluated,nominalPathRmsM:1000*Math.sqrt(best.rank[0]),
      ...(reference!==latched?{selectionReason:'closest_verified_planned_course'}:{})};
  }
  if(ctx.terrainField){
    // Complete the 60 s horizon, best 16 s bound first (retained intent always in
    // full); prune candidates that cannot reach either ranking band.
    let bestFull=-Infinity;
    const order=pool.filter(e=>e.robust).sort((a,b)=>(b===retained)-(a===retained)||
      b.robust.prefix_partial_km-a.robust.prefix_partial_km);
    for(const e of order){
      const p=e.robust.prefix_partial_km;
      if(e!==retained&&p<PRUNE_BELOW_KM&&p<bestFull-PRUNE_MARGIN_KM)pruneCertificate(e.robust);
      else{completeCertificate(model,ctx,e.robust);bestFull=Math.max(bestFull,e.robust.interpolated_km);}
      e.clearance=e.robust.used_km;
    }
  }
  if(ctx.terrainField?.alpha){
    // Exact refinement, highest interpolated bound first; the retained intent is
    // always refined in full. Shared frame deadline: 200 ms from selection start.
    const deadline=budget.started+HARD_CAP_MS;let bestExact=-Infinity;
    const queue=pool.filter(e=>e.robust?.trigger==='pending_refinement')
      .sort((a,b)=>(b===retained)-(a===retained)||b.robust.interpolated_km-a.robust.interpolated_km);
    for(const e of queue){
      refineCertificate(e.robust,ctx.terrainField.alpha,deadline,e===retained?-Infinity:bestExact-.010);
      e.clearance=e.robust.used_km;
      if(e.robust.trigger==='interpolated_in_refinement_band')bestExact=Math.max(bestExact,e.robust.exact_js_km);
    }
  }
  const field=!!ctx.terrainField;
  if(pool.length&&field){
    const top=Math.max(...pool.map(e=>e.clearance));
    const tie=(a,b)=>(b.latched-a.latched)||(precedes(a.rank,b.rank)?-1:precedes(b.rank,a.rank)?1:0);
    let band;
    if(top<PASS_KM){
      // Collision fallback: nearest-term robust bound first (16 s), then the full bound.
      const deadline=budget.started+HARD_CAP_MS;
      for(const e of pool)e.prefix=e.robust?prefixBound(e.robust,ctx.terrainField.alpha,deadline):e.clearance;
      const ptop=Math.max(...pool.map(e=>e.prefix));
      band=pool.filter(e=>e.prefix>=ptop-.010);
      band.sort((a,b)=>(b.clearance-a.clearance)||tie(a,b));
    }else{
      band=pool.filter(e=>e.clearance>=top-.010);
      band.sort(tie);
    }
    degraded=band[0];
  }else if(pool.length){
    // Proxy (formal) path: unchanged maximin over all branches.
    for(const e of pool){const r=[-e.clearance,...e.rank];if(!degraded||precedes(r,[-degraded.clearance,...degraded.rank]))degraded=e;}
  }
  // Degraded-stall escape (Claude ruling 2026-12-08, WP C1-stall). Maximin keeps a
  // stopped ship stopped: any forward candidate lowers the bound a little. After the
  // worker has seen >=10 s stationary in buffer_degraded it sets ctx.degradedEscape;
  // then forward gear-1/2 candidates whose robust 60 s bound is >= +25 m are ranked
  // by time to the route waypoint. Python still verifies the selected bound (>= +1 m).
  let escape=null,stallProbe=null;
  if(field&&ctx.degradedEscape&&pool.length&&Math.max(...pool.map(e=>e.clearance))>=PASS_KM){
    const {costToWaypoint}=require('./close_quarters_reverse.js');
    const rank=list=>list.filter(e=>e.clearance>=ESCAPE_FLOOR_KM)
      .map(e=>({e,cost:costToWaypoint(model,ctx,e.selected,ctx.degradedEscape.goal)}))
      .filter(o=>Number.isFinite(o.cost)).sort((a,b)=>a.cost-b.cost||b.e.clearance-a.e.clearance);
    const forward=pool.filter(e=>e.selected.telegraph>=1&&e.selected.telegraph<=2);
    const reverse=pool.filter(e=>e.selected.telegraph===-1);
    // Forward first. Reverse (gear -1) only when no forward option clears the floor;
    // a started reverse is held >=10 s (worker sets reverseHold) while it stays >=floor.
    let options=[],direction=null;
    if(ctx.degradedEscape.reverseHold){options=rank(reverse);direction='reverse_hold';}
    if(!options.length){options=rank(forward);direction='forward';}
    if(!options.length&&fullReverse)return moverResult(fullReverse,movers.length);
    if(!options.length){options=rank(reverse);direction='reverse';}
    if(options.length){escape={cost_s:options[0].cost,options:options.length,direction};degraded=options[0].e;}
    else stallProbe={forward_best_km:Math.max(-Infinity,...forward.map(e=>e.clearance)),
      reverse_best_km:Math.max(-Infinity,...reverse.map(e=>e.clearance))};
  }
  if(stopOnly&&!escape&&fullReverse)return moverResult(fullReverse,movers.length);
  if(stopOnly&&!escape)return best?{state:'alternative_checked',selected:best.selected,eligible,evaluated,stallProbe}:
    {state:'clear',selected:order,stallProbe};
  if(!escape)degraded=preferDegraded(retained,degraded,ctx.current,field?PASS_KM:0);
  if(degraded&&!field)return {state:degraded.clearance>0?'buffer_degraded':'collision_predicted',
    selected:degraded.selected,worstClearanceKm:degraded.clearance,eligible:0,evaluated};
  if(degraded){
    const timing=pool.filter(e=>e.robust).map(e=>e.robust);
    return {state:degraded.clearance>=PASS_KM?'buffer_degraded':'collision_predicted',
      selected:degraded.selected,worstClearanceKm:degraded.clearance,latchedClearanceKm:degraded.latched,
      robust:degraded.robust,eligible:0,evaluated,...(escape?{selectionReason:'degraded_stall_escape',stallEscape:escape}:{}),...(stallProbe?{stallProbe}:{}),
      degradedTiming:{selection_ms:Number(process.hrtime.bigint())/1e6-budget.started,
        candidates:timing.length,refined:timing.filter(r=>r.exact_js_km!==null).length,
        dominated:timing.filter(r=>r.trigger==='dominated_partial_exact').length,
        refine_ms:timing.reduce((a,r)=>a+r.refine_ms,0),total_ms:timing.reduce((a,r)=>a+r.total_ms,0),
        timeouts:timing.filter(r=>r.trigger==='refinement_timeout_interpolated_used').length,
        pruned:timing.filter(r=>r.pruned).length}};
  }
  return {state:'no_validated_substitute',selected:null};
}
function hullPairGap(ax,an,ah,bx,bn,bh,ownHull,otherHull){
  return hullGap({x:ax,north:an,heading_deg:ah},{h:bh,hull:otherHull},bx,bn,ownHull);
}
function hullBoundaryGap(x,n,h,w,ht,hull){return boundaryGap({x,north:n,heading_deg:h},w,ht,hull);}
module.exports={releaseReserve,checkPath,TORPEDO_GAP_KM,hullPairGap,hullBoundaryGap,alternative,steeringSafety,selectPlatformControl,preferDegraded,projectWithReceipt,ESCAPE_FLOOR_KM,STALL_KN,STALL_S,ESCAPE_REVERSE_HOLD_S};
