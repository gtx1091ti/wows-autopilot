'use strict';
// Committed torpedo evasion (user ruling 2026-12-13, live battle 3 review).
//
// Battle 3, 24455-24471 s: a five-torpedo fan with a 383 m gap was visible 16 s before impact. The director
// asked for a hard-left comb (correct: the calibrated model clears it by >80 m) but every change of orders was
// vetoed by a 200 m centre-distance rule that no path through the gap can meet, so the hull stayed on its last
// order (full ahead, right full) and took two torpedoes. Ruling:
//   1. one evasion planner on the shared calibrated motion model, the same tracks and the same geometry as the
//      Python execution guard; candidates are manoeuvre programs (rudder side, telegraph, when the telegraph
//      changes, when the rudder is released), ranked by the smallest hull-capsule gap to any torpedo;
//   2. once chosen, the program is executed to the end: the strategy layer cannot change rudder or telegraph
//      until every torpedo of the wave is past the hull. Only a new threatening torpedo, or the committed program
//      now predicting contact or an invalid terrain path, replans;
//   3. when no program is clean the least-bad one is chosen; holding the last order is never a default.
// Use the hull from the bound steering context and the observed torpedo
// velocity. Subtract track uncertainty and 10 m/s growth as in the Python guard.
const HALF_BEAM=.0336,AXIS=.28205-HALF_BEAM,DEFAULT_HULL={axis:AXIS,beam:HALF_BEAM};
const ACK_SECONDS=.5,DT=.25;
const {helmStepper}=require('./helm_schedule.js');
const TRIGGER_KM=.10;          // robust gap below which the strategic order is replaced by an evasion program
const SATURATION_KM=.15;       // robust gaps above this are equally safe; ties go to the strategic order
const WAVE_KM=.30;             // raw gap under hold/strategy that makes a torpedo part of the wave
const CONTACT_KM=.02;          // raw gap: the committed program now predicts contact -> replan
const REPLAN_GAIN_KM=.03;      // a replan replaces the committed program only when this much better
// Discovery remains limited to 24 s. For a confirmed wave only, check
// candidate hulls until the torpedoes pass, with a separate computation
// bound shared with navigation_validation.TORPEDO_PROGRAM_MAX_SECONDS.
const MIN_HORIZON_S=6,MAX_HORIZON_S=24,MAX_PASSAGE_S=36,PASS_MARGIN_KM=.15;

function pointSegment(px,py,ax,ay,bx,by){
  const dx=bx-ax,dy=by-ay,l=dx*dx+dy*dy,u=l?Math.max(0,Math.min(1,((px-ax)*dx+(py-ay)*dy)/l)):0;
  return Math.hypot(px-ax-u*dx,py-ay-u*dy);
}
// Distance between the relative torpedo segment (l0,u0)->(l1,u1) and the hull axis [-AXIS,AXIS] on u=0.
function axisSegmentDistance(l0,u0,l1,u1,AXIS=DEFAULT_HULL.axis){
  if(u0*u1<=0&&u0!==u1){const l=l0+(l1-l0)*u0/(u0-u1);if(Math.abs(l)<=AXIS)return 0;}
  return Math.min(pointSegment(-AXIS,0,l0,u0,l1,u1),pointSegment(AXIS,0,l0,u0,l1,u1),
    pointSegment(l0,u0,-AXIS,0,AXIS,0),pointSegment(l1,u1,-AXIS,0,AXIS,0));
}
function body(s,x,n){
  const a=s.heading_deg*Math.PI/180,dx=x-s.x,dn=n-s.north;
  return [dx*Math.sin(a)+dn*Math.cos(a),dx*Math.cos(a)-dn*Math.sin(a)];
}
// Raw capsule gap while the torpedo moves from its t0 to its t1 position relative to hull states a and b.
function stepGap(a,b,track,t0,t1,hull=DEFAULT_HULL){
  const [l0,u0]=body(a,track.x+track.vx*t0,track.n+track.vn*t0);
  const [l1,u1]=body(b,track.x+track.vx*t1,track.n+track.vn*t1);
  return axisSegmentDistance(l0,u0,l1,u1,hull.axis)-hull.beam;
}
// points[i] is the state at i*DT seconds after actuation; track positions are at (age + seconds).
function trackGap(points,track,age,hull){
  let raw=Infinity,robust=Infinity,at=null;
  for(let i=1;i<points.length;i++){
    const t0=(i-1)*DT,t1=i*DT,gap=stepGap(points[i-1],points[i],track,age+t0,age+t1,hull);
    if(gap<raw){raw=gap;at=t1;}
    robust=Math.min(robust,gap-track.uncertainty-.01*(age+t1));
  }
  return {raw,robust,at};
}
function pathGaps(points,tracks,age,hull){
  const byId={};let raw=Infinity,robust=Infinity;
  for(const t of tracks){
    const g=trackGap(points,t,age,hull);byId[JSON.stringify(t.id)]=g;
    raw=Math.min(raw,g.raw);robust=Math.min(robust,g.robust);
  }
  return {raw,robust,byId};
}
// Each phase is a requested order. Independent axes can both take a step
// in one ACK interval, subject to their own pending receipts. Archived
// single-channel runs retain their original telegraph-first cadence.
function phaseAt(phases,t){let p=phases[0];for(const q of phases)if(q.at<=t+1e-9)p=q;return p;}
function project(model,start,current,phases,seconds,passage=null,ctx=null){
  const points=[start];let c={telegraph:current.telegraph,rudder:current.rudder},s=start,nextInput=ACK_SECONDS;
  const parallel=ctx?.independent_helm?helmStepper(ctx,ACK_SECONDS):null;
  const steps=Math.round(seconds/DT);
  const limit=passage?.tracks.length?Math.max(steps,Math.floor(passage.limit/DT)):steps;
  for(let i=0;i<limit;i++){
    if(i>=steps&&passage.tracks.every(k=>passed(s,k,passage.age+i*DT,passage.hull)))break;
    const t=i*DT;
    if(parallel)c=parallel(i,phaseAt(phases,t));
    else if(t>=nextInput-1e-9){
      const goal=phaseAt(phases,t);
      if(c.telegraph!==goal.telegraph)c={...c,telegraph:c.telegraph+Math.sign(goal.telegraph-c.telegraph)};
      else if(c.rudder!==goal.rudder)c={...c,rudder:c.rudder+Math.sign(goal.rudder-c.rudder)};
      nextInput=t+ACK_SECONDS;
    }
    s=model.advance(s,c,DT);points.push(s);
  }
  return points;
}
function advanceAge(model,ctx){
  let s=ctx.initial;
  for(let left=ctx.age;left>1e-9;){const dt=Math.min(left,DT);s=model.advance(s,ctx.current,dt);left-=dt;}
  return s;
}
function usableTracks(ctx){
  return (ctx.tracks||[]).filter(t=>Array.isArray(t.id)&&[t.x,t.n,t.vx,t.vn,t.uncertainty].every(Number.isFinite));
}
// Seconds until every listed torpedo is PASS_MARGIN past the hull's current position along its own track.
function waveHorizon(start,tracks,age,hull=DEFAULT_HULL){
  let h=MIN_HORIZON_S;
  for(const t of tracks){
    const v=Math.hypot(t.vx,t.vn);if(!(v>0))continue;
    const along=((start.x-t.x-t.vx*age)*t.vx+(start.north-t.n-t.vn*age)*t.vn)/v;
    h=Math.max(h,(along+hull.axis+hull.beam+PASS_MARGIN_KM)/v);
  }
  return Math.min(MAX_HORIZON_S,Math.ceil(h/DT)*DT);
}
function passed(state,t,age,hull=DEFAULT_HULL){
  const v=Math.hypot(t.vx,t.vn);if(!(v>0))return true;
  const along=((t.x+t.vx*age-state.x)*t.vx+(t.n+t.vn*age-state.north)*t.vn)/v;
  return along>hull.axis+hull.beam+PASS_MARGIN_KM;
}
function programs(current,{reverseAllowed,jammed=[]}){
  const out=[],seen=new Set(),fixedRudder=jammed.includes('rudder');
  const gears=jammed.includes('telegraph')?[current.telegraph]:
    [reverseAllowed?-1:0,0,1,2,3,4].filter((g,i,a)=>a.indexOf(g)===i);
  for(const rudder of fixedRudder?[current.rudder]:[-2,-1,0,1,2])for(const release of rudder&&!fixedRudder?[null,4,8]:[null])
    for(const gear of gears)for(const delay of gear===current.telegraph?[0]:[0,2,4]){
      const marks=new Set([0,delay,release].filter(v=>v!==null)),phases=[];
      for(const at of [...marks].sort((a,b)=>a-b))
        phases.push({at,telegraph:at>=delay?gear:current.telegraph,rudder:release!==null&&at>=release?0:rudder});
      const key=JSON.stringify(phases);if(seen.has(key))continue;seen.add(key);
      out.push({phases,gear,rudder,delay,release});
    }
  return out;
}
function rank(c,wish,current){
  const last=c.phases.at(-1);
  return [-Math.min(SATURATION_KM,c.robust),
    Number(last.telegraph!==wish.telegraph)+Number(last.rudder!==wish.rudder),
    Math.abs(c.gear-current.telegraph)+Math.abs(c.rudder-current.rudder),-c.gear];
}
function precedes(a,b){for(let i=0;i<a.length;i++)if(Math.abs(a[i]-b[i])>1e-9)return a[i]<b[i];return false;}
// terrainCheck(points) -> true when the path has no terrain/ship hazard the caller would veto.
// Scored against every usable track (never evade into another torpedo); the horizon covers the wave only.
function planEvasion(model,ctx,wish,{terrainCheck=null,tracks=null,wave=null}={}){
  const start=advanceAge(model,ctx),all=tracks||usableTracks(ctx);
  const members=wave?all.filter(t=>wave.has(JSON.stringify(t.id))):all;
  const scan=waveHorizon(start,members,ctx.age,ctx.ownHull);
  const passage={tracks:members,age:ctx.age,hull:ctx.ownHull,limit:MAX_PASSAGE_S};
  const reverseAllowed=Math.abs(start.speed_knots)<=9.5;
  let best=null,evaluated=0,rejected=0;
  const scored=[];
  for(const p of programs(ctx.current,{reverseAllowed,jammed:ctx.jammed_axes})){
    const points=project(model,start,ctx.current,p.phases,scan,passage,ctx),g=pathGaps(points,all,ctx.age,ctx.ownHull);evaluated++;
    scored.push({...p,points,raw:g.raw,robust:g.robust,byId:g.byId});
  }
  scored.forEach(c=>c.rank=rank(c,wish,ctx.current));
  scored.sort((a,b)=>precedes(a.rank,b.rank)?-1:precedes(b.rank,a.rank)?1:0);
  for(const c of scored){
    if(terrainCheck&&!terrainCheck(c.points,c.phases)){rejected++;continue;}
    best=c;break;
  }
  // No navigable programme: defer to the normal navigation guard.
  const horizon=best?(best.points.length-1)*DT:scan;
  return {best,evaluated,rejected,horizon,start,scan};
}
function summary(c){
  return {phases:c.phases,rawGapKm:c.raw,robustGapKm:c.robust,
    gapsKm:Object.fromEntries(Object.entries(c.byId).map(([k,v])=>[k,{raw:v.raw,robust:v.robust,atSeconds:v.at}]))};
}
class TorpedoEvasion {
  constructor(){this.reset();}
  reset(){this.active=null;this.fixed=null;}
  // ctx: steering safety context (corner km, tracks with uncertainty, age, initial, current). wish: strategic
  // {telegraph,rudder}. now: game clock of ctx.initial. Returns null (no evasion) or the order and a report.
  update(model,ctx,wish,now,{terrainCheck=null}={}){
    // A jam changes the reachable trajectories, including a queued helm
    // release. Replan from observed controls, even if the same wave persists.
    const jam=ctx.jammed_axes||[],engine=jam.includes('telegraph'),rudder=jam.includes('rudder');
    const fixed=(engine?'t'+ctx.current.telegraph:'')+(rudder?'r'+ctx.current.rudder:'');
    if(fixed!==this.fixed){this.active=null;this.fixed=fixed;}
    if(engine&&rudder)return null;
    if(fixed)wish={telegraph:engine?ctx.current.telegraph:wish.telegraph,
                   rudder:rudder?ctx.current.rudder:wish.rudder};
    const tracks=usableTracks(ctx),start=advanceAge(model,ctx),clock=now+ctx.age;
    const known=new Map(tracks.map(t=>[JSON.stringify(t.id),t]));
    let replan=null;
    if(this.active){
      const a=this.active;
      for(const [id,t] of known)a.lastTracks.set(id,{...t,clock:now});
      const remaining=[...a.wave].filter(id=>{
        const t=a.lastTracks.get(id);if(!t)return false;
        return !passed(start,t,ctx.age+(now-t.clock),ctx.ownHull);
      });
      const elapsed=clock-a.startedAt;
      const observed=remaining.map(id=>known.get(id)).filter(Boolean);
      if(!remaining.length||elapsed>=a.horizon&&!observed.length){
        const finished=this.finish(remaining.length?'horizon_elapsed':'wave_passed',clock);
        // A new fan can arrive on the same sample that retires the old
        // one. Test the new order before handing back the helm. finish()
        // cleared active, so this can enter the discovery path only once.
        if(tracks.some(t=>!a.wave.has(JSON.stringify(t.id))))
          return this.update(model,ctx,wish,now,{terrainCheck})||finished;
        return finished;
      }
      if(elapsed>=MAX_PASSAGE_S){
        // Renew from current observations only. Never run on an expired
        // commitment or grant a free strategic tick in front of a new wave.
        this.reset();
        return this.update(model,ctx,wish,now,{terrainCheck});
      }
      const rest=a.phases.filter(p=>p.at>elapsed+1e-9).map(p=>({...p,at:p.at-elapsed}));
      const now0=phaseAt(a.phases,elapsed);
      const phases=[{at:0,telegraph:now0.telegraph,rudder:now0.rudder},...rest];
      // At sea_hope 573 the minimum was at the very last sample. A
      // countdown to the original endpoint hid the collision for 19 s.
      // Check the remainder against the moving hull on *this* observation.
      const remainingTime=Math.max(MIN_HORIZON_S,a.horizon-elapsed);
      const keep=project(model,start,ctx.current,phases,remainingTime,
        {tracks:observed,age:ctx.age,hull:ctx.ownHull,limit:MAX_PASSAGE_S-elapsed},ctx);
      // Publish the evaluated end to the execution guard, including the
      // minimum review window. Sub-step rounding must not extend a lease.
      const checkedUntil=Math.min(MAX_PASSAGE_S,elapsed+(keep.length-1)*DT);
      if(observed.length&&checkedUntil>a.horizon+DT/2)a.horizon=checkedUntil;
      const g=pathGaps(keep,tracks,ctx.age,ctx.ownHull);
      const fresh=tracks.filter(t=>!a.wave.has(JSON.stringify(t.id))&&g.byId[JSON.stringify(t.id)].raw<WAVE_KM);
      if(terrainCheck&&!terrainCheck(keep,phases))replan='committed_path_no_longer_navigable';
      else if(fresh.length)replan='new_threatening_torpedo';
      else if(g.raw<CONTACT_KM)replan='committed_program_predicts_contact';
      if(!replan){
        a.checks++;a.latest={rawGapKm:g.raw,robustGapKm:g.robust};
        return this.order(now0,'committed',clock);
      }
      for(const t of fresh)a.wave.add(JSON.stringify(t.id));
      const plan=planEvasion(model,ctx,wish,{terrainCheck,tracks,wave:a.wave});
      if(!plan.best)return this.finish('no_navigable_program',clock);
      if(replan==='committed_program_predicts_contact'&&plan.best.robust<g.robust+REPLAN_GAIN_KM){
        a.checks++;a.latest={rawGapKm:g.raw,robustGapKm:g.robust,replanDeclined:plan.best.robust};
        return this.order(now0,'committed',clock);
      }
      return this.commit(plan,clock,replan,a.wave,a.lastTracks,now);
    }
    if(!tracks.length)return null;
    const horizon=waveHorizon(start,tracks,ctx.age,ctx.ownHull);
    const hold=pathGaps(project(model,start,ctx.current,[{at:0,...ctx.current}],horizon,null,ctx),tracks,ctx.age,ctx.ownHull);
    const strategic=pathGaps(project(model,start,ctx.current,[{at:0,...wish}],horizon,null,ctx),tracks,ctx.age,ctx.ownHull);
    if(strategic.robust>=TRIGGER_KM)return null;   // the strategic order itself is clear of every torpedo
    const wave=new Set(tracks.filter(t=>{const id=JSON.stringify(t.id);
      return Math.min(hold.byId[id].raw,strategic.byId[id].raw)<WAVE_KM;}).map(t=>JSON.stringify(t.id)));
    if(!wave.size)return null;
    const plan=planEvasion(model,ctx,wish,{terrainCheck,tracks,wave});
    if(!plan.best)return {order:null,report:{state:'deferred',reason:'no_navigable_program',
      planned:{evaluated:plan.evaluated,terrainRejected:plan.rejected}}};
    for(const [id,g] of Object.entries(plan.best.byId))if(g.raw<WAVE_KM)wave.add(id);
    return this.commit(plan,clock,'strategic_order_within_torpedo_margin',wave,new Map(tracks.map(t=>[JSON.stringify(t.id),{...t,clock:now}])),now,
      {holdRobustGapKm:hold.robust,strategicRobustGapKm:strategic.robust});
  }
  commit(plan,clock,reason,wave,lastTracks,now,extra={}){
    const b=plan.best;
    this.active={phases:b.phases,startedAt:clock,horizon:plan.horizon,wave,lastTracks,checks:0,reason,
      planned:{...summary(b),evaluated:plan.evaluated,terrainRejected:plan.rejected,scanSeconds:plan.scan,passageSeconds:plan.horizon,...extra},latest:null};
    return this.order(b.phases[0],reason==='strategic_order_within_torpedo_margin'?'planned':'replanned',clock);
  }
  order(phase,state,clock){
    const a=this.active;
    return {order:{telegraph:phase.telegraph,rudder:phase.rudder},report:{state,reason:a.reason,
      startedAtGameClock:a.startedAt,horizonSeconds:a.horizon,elapsedSeconds:clock-a.startedAt,
      phases:a.phases.map(p=>({...p,gameClock:a.startedAt+p.at})),wave:[...a.wave].map(s=>JSON.parse(s)),
      planned:a.planned,latest:a.latest,checks:a.checks}};
  }
  finish(reason,clock){
    const a=this.active;this.active=null;
    return {order:null,report:{state:'finished',reason,startedAtGameClock:a.startedAt,endedAtGameClock:clock,
      wave:[...a.wave].map(s=>JSON.parse(s)),planned:a.planned,latest:a.latest}};
  }
}
module.exports={TorpedoEvasion,planEvasion,project,pathGaps,trackGap,stepGap,axisSegmentDistance,programs,waveHorizon,
  advanceAge,TRIGGER_KM,SATURATION_KM,WAVE_KM,CONTACT_KM,HALF_BEAM,AXIS,ACK_SECONDS,DT,MAX_HORIZON_S,MAX_PASSAGE_S};
