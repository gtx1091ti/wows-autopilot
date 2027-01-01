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
//      until every torpedo of the wave is past the hull. The wave planner
//      may revise its own exit on equivalent clearance and improved fire cover;
//   3. when no program is clean the least-bad one is chosen; holding the last order is never a default.
// Use the hull from the bound steering context and the observed torpedo
// velocity. Subtract track uncertainty and 10 m/s growth as in the Python guard.
const HALF_BEAM=.0336,AXIS=.28205-HALF_BEAM,DEFAULT_HULL={axis:AXIS,beam:HALF_BEAM};
const ACK_SECONDS=.5,DT=.25;
const {helmStepper}=require('./helm_schedule.js');
const TRIGGER_KM=.10;          // robust gap below which the strategic order is replaced by an evasion program
const SATURATION_KM=.15;       // tied above this gap, with a checked earlier helm release where possible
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
function programs(current,{reverseAllowed,jammed=[],exit=null}){
  const out=[],seen=new Set(),fixedRudder=jammed.includes('rudder');
  const gears=jammed.includes('telegraph')?[current.telegraph]:exit?[exit.telegraph]:
    [reverseAllowed?-1:0,0,1,2,3,4].filter((g,i,a)=>a.indexOf(g)===i);
  const helm=fixedRudder?[current.rudder]:exit?[exit.rudder]:[-2,-1,0,1,2];
  for(const rudder of helm)for(const release of rudder&&!fixedRudder?(exit?[null,4]:[null,4,8]):[null])
    for(const gear of gears)for(const delay of gear===current.telegraph?[0]:exit?[0,2]:[0,2,4]){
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

// A held hard turn can avoid the wave and expose the entire side to
// another battery. Only refine the original winner before committing.
// The first order, wave horizon and both minimum clearances are binding.
function protectedRelease(base,scored,ctx,terrainCheck){
  if(!base?.rudder||base.release!=null||base.robust<SATURATION_KM||
     typeof ctx.fireReview!=='function'||!terrainCheck||base.points.length<1+16/DT)return null;
  const old=ctx.fireReview(base.points,DT,ctx.age);
  if(!(old?.beam>=1&&old.radius>0))return null;
  let choice=null;
  for(const c of scored){
    if(c.release==null||c.rudder!==base.rudder||c.phases[0].telegraph!==base.phases[0].telegraph||
       c.robust<base.robust||c.raw<base.raw||c.points.length!==base.points.length||
       c.gear<Math.min(2,base.gear)||!terrainCheck(c.points,c.phases))continue;
    const next=ctx.fireReview(c.points,DT,ctx.age);
    if(!next||next.beam||next.peak>45||next.nearest<Math.max(1.5+3*old.radius,old.nearest-old.radius))continue;
    if(!choice||next.peak<choice.review.peak)choice={best:c,review:next};
  }
  if(!choice)return null;
  return {best:choice.best,receipt:{reason:'avoid_exposed_helm_hold',peakBefore:old.peak,
    peakAfter:choice.review.peak,rawBefore:base.raw,robustBefore:base.robust}};
}
// A rudder brought to centre after the first cut can still leave the
// ship rotating across the next battery. Test a counter-rudder leg only
// inside this planner, before committing. Keep the initial order, throttle
// sequence, all tracks and the full original passage horizon.
function counterRudder(base,model,start,ctx,passage,tracks,scan,terrainCheck){
  if(!base?.rudder||!base.release||base.raw<CONTACT_KM||!terrainCheck||
     typeof ctx.fireReview!=='function'||ctx.jammed_axes?.includes('rudder')||
     base.points.length<1+16/DT)return null;
  const old=ctx.fireReview(base.points,DT,ctx.age);
  if(!(old?.beam>0&&old.peak>=60&&old.radius>0&&Number.isFinite(old.helmSeconds)&&old.helmSeconds>0))return null;
  const response=Math.ceil(old.helmSeconds/ACK_SECONDS)*ACK_SECONDS;
  let pick=null;
  for(const at of [base.release/2,base.release]){
    if(at<base.delay)continue;
    for(const hold of [response,response*2])for(const level of [1,2]){
      if(at+hold>=(base.points.length-1)*DT)continue;
      const phases=[...base.phases.filter(p=>p.at<at),
        {at,telegraph:base.gear,rudder:-Math.sign(base.rudder)*level},
        {at:at+hold,telegraph:base.gear,rudder:0}];
      const points=project(model,start,ctx.current,phases,scan,passage,ctx);
      if(points.length!==base.points.length)continue;
      const g=pathGaps(points,tracks,ctx.age,ctx.ownHull);
      if(g.raw<base.raw||g.robust<base.robust||Object.entries(base.byId).some(([id,p])=>
         g.byId[id].raw<Math.min(WAVE_KM,p.raw)||g.byId[id].robust<Math.min(TRIGGER_KM,p.robust)))continue;
      if(!terrainCheck(points,phases))continue;
      const risk=ctx.fireReview(points,DT,ctx.age);
      if(!risk||risk.peak>=old.peak||risk.beam>=old.beam||
         risk.nearest<Math.max(1.5+3*old.radius,old.nearest-old.radius))continue;
      if(!pick||risk.beam<pick.risk.beam||risk.beam===pick.risk.beam&&risk.peak<pick.risk.peak)
        pick={best:{...base,...g,phases,points,release:at},risk};
    }
  }
  if(!pick)return null;
  return {best:pick.best,receipt:{reason:'checked_counter_rudder',peakBefore:old.peak,
    peakAfter:pick.risk.peak,beamBefore:old.beam,beamAfter:pick.risk.beam,
    rawBefore:base.raw,robustBefore:base.robust}};
}
// When every legal path crosses the same torpedo, worst-clearance
// saturates at minus the beam. Do not use a permanent hard rudder as
// an arbitrary tie-breaker. Recheck every individual track as well as
// the post-wave turn and water exit on equal or better torpedo margins.
function equalContactExit(base,scored,model,start,ctx,tracks,terrainCheck){
  if(!base?.rudder||base.raw>=0||typeof ctx.fireReview!=='function'||!terrainCheck||
     scored.some(c=>c.raw>0)||ctx.jammed_axes?.length)return null;
  const length=base.points.length,horizon=(length-1)*DT;
  const evaluate=c=>{
    const phases=[...c.phases.filter(p=>p.at<horizon),
      {at:horizon,telegraph:c.gear,rudder:0}];
    const future=project(model,start,ctx.current,phases,Math.max(16,horizon),null,ctx);
    const risk=ctx.fireReview(future,DT,ctx.age);
    if(!Number.isFinite(risk?.pressure))return null;
    return {future,phases,risk,pass:pathGaps(future,tracks,ctx.age,ctx.ownHull)};
  };
  const ref=evaluate(base);
  if(!ref||ref.risk.peak<35)return null;
  function protects(a,b){
    if(b.raw+1e-8<a.raw||b.robust+1e-8<a.robust)return false;
    return Object.entries(a.byId).every(([id,z])=>{
      const q=b.byId[id];
      return q&&q.raw+1e-8>=Math.min(WAVE_KM,z.raw)&&q.robust+1e-8>=Math.min(TRIGGER_KM,z.robust);
    });
  }
  let best=null,review=ref.risk,checked=0;
  for(const c of scored){
    if(c===base||c.points.length!==length||c.gear<Math.min(2,base.gear)||
        !protects(base,c))continue;
    const next=evaluate(c);
    checked++;
    if(!next||!protects(ref.pass,next.pass)||next.risk.peak>=ref.risk.peak-1||
       next.risk.beam>ref.risk.beam||next.risk.pressure>=review.pressure||
       next.risk.nearest<Math.min(ref.risk.nearest,1.5+3*ref.risk.radius))continue;
    if(!terrainCheck(c.points,c.phases)||!terrainCheck(next.future,next.phases))continue;
    best=c;review=next.risk;
  }
  return best?{best,receipt:{reason:'equal_torpedo_margin_protect_exit',checked,
    peakBefore:ref.risk.peak,peakAfter:review.peak,pressureBefore:ref.risk.pressure,pressureAfter:review.pressure,
    rawBefore:base.raw,robustBefore:base.robust,rawAfter:best.raw,robustAfter:best.robust}}:null;
}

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
  const release=equalContactExit(best,scored,model,start,ctx,all,terrainCheck)||
    protectedRelease(best,scored,ctx,terrainCheck)||
    counterRudder(best,model,start,ctx,passage,all,scan,terrainCheck);
  if(release)best=release.best;
  // No navigable programme: defer to the normal navigation guard.
  const horizon=best?(best.points.length-1)*DT:scan;
  return {best,evaluated,rejected,horizon,start,scan,...(release?{release:release.receipt}:{})};
}
function summary(c){
  return {phases:c.phases,rawGapKm:c.raw,robustGapKm:c.robust,
    gapsKm:Object.fromEntries(Object.entries(c.byId).map(([k,v])=>[k,{raw:v.raw,robust:v.robust,atSeconds:v.at}]))};
}
// A straight track which vanished at a shore cannot continue through
// the island. Require a complete current snapshot, the signed field
// and the actual solid mask to agree for the WHOLE error envelope.
// Never use a future time, a nav circle, or a ship clearance margin.
function stoppedInLand(ctx,t,now){
  const f=ctx.terrainField,g=f?.alpha?.grid,mask=f?.alpha?.mask;
  if(ctx.torpedo_snapshot_complete!==true||t?.linear!==true||!g||!mask||
     f.width!==ctx.width||f.height!==ctx.height||g.mapWidth!==f.width||g.mapHeight!==f.height||
     mask.length!==g.width*g.height||!(g.dx>0&&g.dn>0&&f.gradientBound>0)||
     ![t.clock,now,t.x,t.n,t.vx,t.vn,t.uncertainty,g.x0,g.n0,g.dx,g.dn,f.gradientBound].every(Number.isFinite)||
     !(t.uncertainty>=0)||!(Math.hypot(t.vx,t.vn)>0)||!(now>t.clock&&now-t.clock<=MAX_PASSAGE_S))return null;
  const x0=t.x-f.width/2,n0=t.n-f.height/2;
  // Only a marker already at the bank is eligible. A dropout on open
  // water remains an unresolved passage even if the extrapolation turns red.
  if(f.at(x0,n0)>t.uncertainty+Math.hypot(g.dx,g.dn))return null;
  const age=now-t.clock,x=x0+age*t.vx,n=n0+age*t.vn;
  const error=t.uncertainty+.01*age;
  const signedGap=f.at(x,n);
  if(!(signedGap+f.gradientBound*error<0))return null;
  const left=Math.floor((x-error-g.x0)/g.dx),right=Math.floor((x+error-g.x0)/g.dx);
  const top=Math.floor((g.n0-n-error)/g.dn),bottom=Math.floor((g.n0-n+error)/g.dn);
  if(left<0||top<0||bottom>=g.height||right>=g.width)return null;
  for(let j=top;j<=bottom;j++)for(let i=left;i<=right;i++)if(!mask[j*g.width+i])return null;
  return {ageSeconds:age,errorKm:error,depthKm:-signedGap};
}

// A lost observation neither erases a torpedo nor certifies that the
// previous helm is still the safest way past it. Propagate from the
// last real fix, never from another prediction. These extra tracks may
// constrain an exit only. They cannot launch or renew a wave.
function corridorTracks(tracks,remaining,lastTracks,now){
  const live=new Map(tracks.map(t=>[JSON.stringify(t.id),t]));
  const wave=[],projected=[];
  for(const id of remaining){
    const current=live.get(id);
    if(current){wave.push(current);continue;}
    const t=lastTracks.get(id);
    if(t?.linear!==true||JSON.stringify(t.id)!==id||![t.clock,t.x,t.n,t.vx,t.vn,t.uncertainty].every(Number.isFinite)||
       !(t.uncertainty>=0)||!(Math.hypot(t.vx,t.vn)>0))return null;
    const age=now-t.clock;
    if(!(age>0&&age<MAX_PASSAGE_S))return null;
    const bound={...t,x:t.x+t.vx*age,n:t.n+t.vn*age,uncertainty:t.uncertainty+.01*age,
      extrapolatedSeconds:age};
    projected.push(bound);wave.push(bound);
  }
  return {all:projected.length?tracks.concat(projected):tracks,wave,projected};
}
// A commitment owns the entire wave, including its exit. A new course
// request alone cannot take it over. Recheck the remaining tracks on
// both paths, including the extra time taken by a delayed command.
function revisePassage(model,ctx,a,phases,wish,tracks,waveTracks,remaining,elapsed,terrainCheck){
  const fixed=phases[0],limit=MAX_PASSAGE_S-elapsed;
  const exit=ctx.rejoin&&Number.isFinite(ctx.rejoin.heading)&&Number.isFinite(ctx.rejoin.left)&&
    ctx.rejoin.left>ACK_SECONDS?ctx.rejoin:null;
  const overlap=limit<16+ACK_SECONDS;
  // An impact forecast is not a lease. Inspect the same full 16 s
  // even when fewer seconds remain on a fully observed exit.
  if(overlap&&(!exit||limit<MIN_HORIZON_S+ACK_SECONDS||ctx.torpedo_snapshot_complete!==true||
       tracks.some(t=>t.linear!==true||t.extrapolatedSeconds)))return null;
  if(typeof ctx.waveComparison!=='function'||!terrainCheck||a.exitReviewed||
     !(Number.isInteger(wish.telegraph)&&wish.telegraph>0&&wish.telegraph<=4)||
     !Number.isInteger(wish.rudder)||Math.abs(wish.rudder)>2||!waveTracks.length||remaining.length!==waveTracks.length||
     ctx.jammed_axes?.length||!Number.isFinite(elapsed)||elapsed<0)return null;
  const matching=wish.telegraph===fixed.telegraph&&wish.rudder===fixed.rudder;
  const turning=typeof ctx.fireReview==='function'&&fixed.rudder&&fixed.telegraph>0;
  if(matching&&!turning)return null;
  // Rejoining a moving target need not mean holding the requested
  // rudder for the rest of the wave. Use the same power and release
  // stages as discovery. Never schedule an order past wave ownership.
  const choices=matching?[]:programs(ctx.current,{reverseAllowed:false,exit:wish}).filter(p=>
    p.delay<a.horizon-elapsed&&
    (p.phases[0].telegraph!==fixed.telegraph||p.phases[0].rudder!==fixed.rudder));
  const references=new Map();
  function baseline(delay){
    if(references.has(delay))return references.get(delay);
    const age=ctx.age+delay;
    const start=advanceAge(model,{...ctx,age});
    const span=Math.max(16,a.horizon-elapsed-delay);
    const passage={tracks:waveTracks,age,hull:ctx.ownHull,limit:limit-delay};
    const rest=delay?[{...phaseAt(phases,delay),at:0},...phases.filter(q=>q.at>delay).map(q=>({...q,at:q.at-delay}))]:phases;
    const before=project(model,start,ctx.current,rest,span,passage,ctx);
    const ref={age,start,span,passage,before,old:pathGaps(before,tracks,age,ctx.ownHull)};
    references.set(delay,ref);
    return ref;
  }
  // A tactical request for the same helm NOW says nothing about how
  // long that turn should continue. The wave is still the sole owner.
  // Test counter-steering while the remaining torpedoes are still known,
  // only for a measured, open threat. Return authority scales with the
  // actual rudder time, not a fixed duration for every ship.
  if(turning){
    const ref=baseline(0),risk=ctx.fireReview(ref.before,DT,ref.age);
    if(risk?.pressure>0&&risk.helmSeconds>0&&Number.isFinite(risk.helmSeconds)){
      const ramp=Math.max(1,Math.round(risk.helmSeconds));
      const span=Math.min(16,a.horizon-elapsed-ACK_SECONDS);
      const gears=new Set([fixed.telegraph,phaseAt(phases,ramp).telegraph,wish.telegraph]);
      for(const power of gears)for(const delay of [0,1,2,3,4]){
        if(delay>=span||power<1||power>4)continue;
        for(const rudder of [0,-Math.sign(fixed.rudder),-2*Math.sign(fixed.rudder)]){
          const exit=delay?[{...fixed,at:0}]:[];
          exit.push({at:delay,telegraph:power,rudder});
          if(rudder&&delay+2*ramp<span){
            // Prefer centring when the longer response buys nothing.
            const neutral={at:delay+2*ramp,telegraph:power,rudder:0};
            choices.push({phases:[...exit,neutral],returning:true});
          }
          choices.push({phases:exit,returning:true});
        }
      }
    }
  }
  function verify(proposed){
    let review;
    for(const delay of [0,ACK_SECONDS]){
      const {age,start,span,passage,before,old}=baseline(delay);
      const after=project(model,start,ctx.current,proposed,span,passage,ctx);
      const end=Math.min(after.length-1,Math.floor((limit-delay)/DT));
      if(waveTracks.some(t=>!passed(after[end],t,age+end*DT,ctx.ownHull)))return null;
      const next=pathGaps(after,tracks,age,ctx.ownHull);
      if(next.raw<CONTACT_KM)return null;
      // The fastest initial cut may be the best available path yet
      // still be inside the track error margin. In that case only a
      // strict improvement on BOTH minima is admissible. The per-track
      // checks below and the delayed input repeat are still mandatory.
      const uncertain=old.robust<0;
      if(uncertain){
        if(old.raw<CONTACT_KM||ctx.torpedo_snapshot_complete!==true||
           tracks.some(t=>t.extrapolatedSeconds||t.linear!==true)||
           !(next.raw>old.raw&&next.robust>old.robust))return null;
      }else if(next.robust<0)return null;
      for(const [id,g] of Object.entries(old.byId)){
        const other=next.byId[id];
        if(!other||other.raw<(uncertain?g.raw:Math.min(g.raw,SATURATION_KM))||
           other.robust<(uncertain?g.robust:Math.min(g.robust,SATURATION_KM)))return null;
      }
      if(!terrainCheck(after,proposed,age))return null;
      const turn=exit&&next.robust>=SATURATION_KM&&!uncertain&&ctx.torpedo_snapshot_complete===true&&
        tracks.every(t=>t.linear===true&&!t.extrapolatedSeconds)&&proposed.at(-1).at+delay<Math.min(exit.left,a.horizon-elapsed)?exit:null;
      const fire=ctx.waveComparison(before,after,DT,age,turn);
      if(!fire)return null;
      if(!delay)review={...fire,reason:'recover_while_covering_wave',rawBefore:old.raw,
        rawAfter:next.raw,robustBefore:old.robust,robustAfter:next.robust,
        atSeconds:elapsed,from:{telegraph:fixed.telegraph,rudder:fixed.rudder},
        requested:{telegraph:wish.telegraph,rudder:wish.rudder},exitPhases:proposed.map(p=>({...p}))};
      else review.delayedGapKm=next.robust;
      if(uncertain)review.insideTrackMargin=true;
    }
    return review;
  }
  let best=null;
  for(const candidate of choices){
    // The original exit has already regained the intended course under
    // the same per-track and impact checks. An auxiliary turn may fill
    // a missing exit, never extend a valid one by taking over its slot.
    if(best&&candidate.returning&&!best.review.coveringExit)break;
    if(overlap&&candidate.phases.at(-1).at+ACK_SECONDS>=Math.min(limit,a.horizon-elapsed,exit.left))continue;
    const review=verify(candidate.phases);
    if(!review)continue;
    if(candidate.returning)review.coveringExit=true;
    if(!best||review.unrecoverableAfter<best.review.unrecoverableAfter||
       review.unrecoverableAfter===best.review.unrecoverableAfter&&review.loadAfter<best.review.loadAfter)
      best={review,phases:candidate.phases};
  }
  return best;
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
        if(known.has(id))a.screened?.delete(id);
        else if(ctx.torpedo_snapshot_complete===true){
          if(a.screened?.has(id))return false;
          const proof=stoppedInLand(ctx,t,now);
          if(proof){
            (a.screened??=new Map()).set(id,{...proof,id:t.id});
            a.planned={...a.planned,shoreStops:[...a.screened.values()]};
            return false;
          }
        }
        return !passed(start,t,ctx.age+(now-t.clock),ctx.ownHull);
      });
      const elapsed=clock-a.startedAt;
      const observed=remaining.map(id=>known.get(id)).filter(Boolean);
      if(!remaining.length||elapsed>=a.horizon&&!observed.length){
        const finished=this.finish(remaining.length?'horizon_elapsed':a.screened?.size?'wave_screened_by_land':'wave_passed',clock);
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
        const envelope=(g.robust>=0||g.raw>=CONTACT_KM&&observed.length===remaining.length&&
          ctx.torpedo_snapshot_complete===true)&&!a.exitReviewed&&typeof ctx.waveComparison==='function'&&
          (remaining.length===observed.length||ctx.torpedo_snapshot_complete===true)&&
          corridorTracks(tracks,remaining,a.lastTracks,now);
        const exit=envelope&&revisePassage(model,ctx,a,phases,wish,envelope.all,envelope.wave,
          remaining,elapsed,terrainCheck);
        if(exit){
          if(envelope.projected.length){
            exit.review.coasted=envelope.projected.length;
            exit.review.maxAgeSeconds=Math.max(...envelope.projected.map(t=>t.extrapolatedSeconds));
          }
          a.exitReviewed=true;
          a.phases=a.phases.filter(q=>q.at<elapsed).concat(exit.phases.map(q=>({...q,at:elapsed+q.at})));
          a.planned={...a.planned,protectedRelease:exit.review};
          a.latest={rawGapKm:exit.review.rawAfter,robustGapKm:exit.review.robustAfter};
          return this.order(exit.phases[0],'committed',clock);
        }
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
      planned:{...summary(b),evaluated:plan.evaluated,terrainRejected:plan.rejected,scanSeconds:plan.scan,passageSeconds:plan.horizon,
        ...(plan.release?{protectedRelease:plan.release}:{}),...extra},latest:null};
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
module.exports={TorpedoEvasion,planEvasion,equalContactExit,protectedRelease,counterRudder,revisePassage,corridorTracks,stoppedInLand,project,pathGaps,trackGap,stepGap,axisSegmentDistance,programs,waveHorizon,
  advanceAge,TRIGGER_KM,SATURATION_KM,WAVE_KM,CONTACT_KM,HALF_BEAM,AXIS,ACK_SECONDS,DT,MAX_HORIZON_S,MAX_PASSAGE_S};
