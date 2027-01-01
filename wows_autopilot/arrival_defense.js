'use strict';
// Assess the one trajectory that is actually offered, including any planned
// power change. An unrealized emergency turn must not earn a safety credit.
const {flight,projectileProfile,gunFor,dispersion}=require('./gunnery.js');
const {directionalLoad}=require('./exchange_clock.js');
const {axis,K,bearing,wrap,signed}=require('./sustained_tactics.js');
const rad=Math.PI/180,finite=Number.isFinite;
const clamp=v=>Math.max(0,Math.min(1,v));

// Time is measured from this observation. A half-second grid index is
// insufficient for a ship moving more than 100 map metres per second.
function poseAt(points,t){
  if(t<0||t>(points.length-1)/2)return null;
  const i=Math.floor(t*2),a=points[i],b=points[i+1],u=t*2-i;
  if(!u)return a;
  return {x:a.x+u*(b.x-a.x),n:a.n+u*(b.n-a.n),h:wrap(a.h+u*signed(b.h-a.h))};
}

// At the possible instant of launch aim through the middle of the
// waterline along the present velocity. Once fixed, do not re-aim at
// the future turn. Future launch hypotheses get their own original lead.
function forecast(path,source,release){
  const {e,c,vx,vn}=source;
  const ship=poseAt(path.points,release);
  if(!ship)return null;
  const at=Math.round(release*2),p=path.points[at],prior=path.points[at-1];
  if(!p)return null;
  const x=e.x+release*vx,n=e.n+release*vn;
  const h=(p.h-(p.courseSlip||0))*rad;
  const dx=prior?2*(p.x-prior.x):Math.sin(h)*K*p.speed;
  const dn=prior?2*(p.n-prior.n):Math.cos(h)*K*p.speed;
  let t=c.flight,km,goal;
  for(let i=0;i<3;i++){
    goal={x:ship.x+t*dx,n:ship.n+t*dn};
    km=Math.hypot(goal.x-x,goal.n-n);
    const shell=flight(c.ammo,km);
    if(!shell||!(km>0&&km<=source.limit))return null;
    t=shell.seconds;
  }
  const pose=poseAt(path.points,release+t);
  if(!pose)return null;
  return {release,arrival:release+t,km,pose,origin:{x,n},
    angle:axis(bearing(pose,{x,n})-pose.h),
    line:{...goal,ux:(goal.x-x)/km,un:(goal.n-n)/km}};
}

// Use the ray, not the bearing of the ship at the end of its run.
// This is a screen for possible future fire against a vertical belt.
// Real incoming rounds are swept against individual hull sections below.
function receivingPose(line,p,fall,profile,hull,scatter){
  const side=axis(Math.atan2(line.ux,line.un)/rad-p.h);
  const sine=Math.sin(side*rad);
  const normal=Math.acos(clamp(sine*Math.cos(fall*rad)))/rad;
  const across=Math.abs((p.x-line.x)*line.un-(p.n-line.n)*line.ux);
  const reach=hull.beam+hull.axis*sine+scatter;
  const concentration=clamp(1-across/reach);
  const onset=profile?.ricochet,full=profile?.guaranteed;
  const angle=profile?.type==='AP'&&full>onset&&onset>0?
    clamp((full-normal)/(full-onset)):1;
  // Zero means outside this particular central threat, not immune to hits.
  return {side,normal,across,reach,exposed:angle*concentration,
    open:profile?.type==='AP'&&normal<=onset&&across<reach};
}

// Does a possible volley still overlap this actual trajectory? The
// one-sigma core is useful for ranking, but cannot prove a miss. Use
// the full installed spread and the projected capsule for the outside
// limit. Never extrapolate an observed projectile with this prior.
function arrivalFootprint(ray,source,hull,fall,aspect){
  const gun=source.e.parameterId&&gunFor(source.e.parameterId,source.c.ammo);
  const fan=gun&&dispersion(gun,ray.km);
  if(!fan||!(fan.horizontal>0&&fan.vertical>0&&fall>=0&&fall<90))return 1;
  const {pose,line}=ray,theta=aspect.side*rad;
  const lateral=hull.beam+hull.axis*Math.sin(theta);
  const depth=hull.beam+hull.axis*Math.cos(theta);
  // Past the water impact the shell is below the receiving hull. On
  // the near side a high hit remains possible, so do not credit it.
  const along=(pose.x-line.x)*line.ux+(pose.n-line.n)*line.un;
  const across=Math.max(0,aspect.across-lateral)*1000/fan.horizontal;
  const short=Math.max(0,along-depth)*1000*Math.sin(fall*rad)/fan.vertical;
  const outside=Math.hypot(across,short);
  return finite(outside)?clamp(1-outside*outside):1;
}

function batteryArrivals(plan,points,radius,age=0){
  if(!plan||!(radius>0)||points?.length!==33||!finite(age))return null;
  const {obs,hull}=plan,lines=[];
  let worst=0,load=0,open=0,stranded=0;
  for(const q of plan.sources){
    const {e,c}=q;
    const profile=projectileProfile(c.ammo);
    if(!profile||!(c.flight>0)||!(c.d>0)||!finite(c.until)||!finite(c.scatter))return null;
    // Project from the observation clock to the first actionable pose.
    const src=age?{...q,e:{...e,x:e.x+age*q.vx,n:e.n+age*q.vn}}:q;
    let peak=0,cost=0,flat=0,stuck=0,first=null,peakPose=null;
    const at=Math.floor(2*Math.max(0,c.until-age))*.5;
    // A loaded opponent may fire now or hold. Keep the observations
    // fixed; never aim a released shell at the end of the new manoeuvre.
    for(let start=at;start<16;start+=1){
      const f=forecast({points},src,start);
      if(!f||f.arrival>16)continue;
      const p=f.pose,bearing=Math.atan2(f.line.ux,f.line.un)/rad;
      const tick=f.arrival*2,i=Math.floor(tick);
      const speed=points[i].speed+(tick-i)*((points[i+1]?.speed??points[i].speed)-points[i].speed);
      if(!finite(speed))return null;
      const curve=flight(c.ammo,f.km);
      if(!curve)continue;
      const score=receivingPose(f.line,p,curve.fall,profile,hull,c.scatter*f.km/c.d);
      if(!score.exposed)continue;
      const contact=arrivalFootprint(f,src,hull,curve.fall,score);
      if(!contact)continue;
      if(obs.incomingAtImpact?.(e,p,f.origin)===false)continue;
      const attention=directionalLoad(c,bearing,f.km,start+age);
      const danger=c.power*attention*score.exposed*contact;
      // How far could the hull possibly turn during this flight at its
      // projected speed? This optimistic bound can add urgency; it cannot
      // authorize an exposed turn or erase a shell already in flight.
      const delay=.5+obs.salvoReview.lag;
      const swing=Math.abs(speed)*K/radius/rad*Math.max(0,f.arrival-start-delay);
      const missing=score.open?Math.max(0,profile.guaranteed-score.normal-swing):0;
      const blocked=score.open&&attention>=.8;
      if(blocked){
        flat++;if(missing>0)stuck++;
        if(first===null)first=age+f.arrival;
      }
      const part=danger*(1+missing/Math.max(1,profile.guaranteed||90));
      cost+=part;
      if(part>peak){
        peak=part;
        peakPose={launch:age+start,arrival:age+f.arrival,angle:score.side,
          incidence:score.normal,speed,crossM:1000*score.across};
      }
    }
    lines.push({id:e.id,peak,cost,flat,stuck,first,peakPose});
    worst=Math.max(worst,peak);load+=cost;open+=flat;stranded+=stuck;
  }
  return {lines,worst,open,stranded,load};
}

// No source inherits the firing window, armour or turn of another.
// Compare absolute unsupported arrivals before fine-grained preferences.
function preservesReception(a,b){
  if(!a||!b||a.lines.length!==b.lines.length)return false;
  return a.lines.every((x,j)=>{
    const y=b.lines[j];
    return x.id===y.id&&y.stuck<=x.stuck&&y.flat<=x.flat;
  });
}

// Independent launches on a common time line. The opposing ship can stay
// loaded. A requested aim direction strengthens that ONE source, it never
// proves the other batteries are idle. The costs are relative, not damage.
// Sample all feasible firing times, retaining when the rounds would meet
// the hull so that opposing flanks need not peak simultaneously.
function firingWindows(plan,points,radius,helm=0){
  if(!plan?.sources?.length||!(radius>0)||!plan.obs.incomingAtImpact||
     !points||points.length<33||points.length>137)return null;
  const span=(points.length-1)*.5,size=Math.ceil(span)+1;
  const windows=[],overlap=new Float64Array(size),sides=new Uint8Array(size);
  const vulnerableBanks=Array.from({length:size},()=>[]);
  const delay=.5+(plan.obs.salvoReview?.lag??0);
  let high=0,total=0;
  for(const q of plan.sources){
    const {e,c}=q,profile=projectileProfile(c.ammo);
    if(!profile||!(c.power>0&&c.scatter>0&&c.flight>0&&c.d>0)||!finite(c.until))return null;
    const aimed=!!c.aim?.plausible;
    const row={id:e.id,aimed,peak:0,average:0,flat:0,stalled:0,critical:0,open:0,peakAt:null,first:null};
    const byTime=new Float64Array(size),broad=new Uint8Array(size);
    for(let start=Math.floor(2*Math.max(0,c.until))*.5;start<span;start+=1){
      const f=forecast({points},q,start);
      if(!f)continue;
      const {pose,origin,line,km,arrival}=f;
      if(plan.obs.incomingAtImpact(e,pose,origin)===false)continue;
      const arc=flight(c.ammo,km);
      if(!arc)return null;
      const hit=receivingPose(line,pose,arc.fall,profile,plan.hull,c.scatter*km/c.d);
      const contact=arrivalFootprint(f,q,plan.hull,arc.fall,hit);
      if(!contact)continue;
      const i=Math.floor(2*arrival),at=points[i];
      const speed=at.speed+(2*arrival-i)*((points[i+1]?.speed??at.speed)-at.speed);
      if(!finite(speed))return null;
      const load=directionalLoad(c,Math.atan2(line.ux,line.un)/rad,km,start);
      const rating=c.power*Math.max(.55,Math.min(2,12/km))*load*contact;
      // The projected displacement can only reduce exposure if it changes
      // the footprint. A stopped hull cannot earn relief from a future key.
      const across=clamp(1-hit.across/hit.reach);
      const area=(.18+.44*Math.sin(hit.side*rad)**2)*(.4+.6*across);
      const vulnerable=profile.type==='AP'?hit.exposed:0;
      const margin=clamp(1-Math.abs(speed)/30);
      // An upper bound on what could still be corrected after discharge:
      // an unrealizable angle is penalised, a theoretical one is not
      // credited as a dodge. Actual displacement is evaluated above.
      const transit=arrival-start;
      const launchSpeed=Math.max(0,points[Math.round(2*start)].speed);
      const way=Math.max(0,Math.min(launchSpeed,speed));
      const turnTime=Math.max(0,transit-delay);
      const response=turnTime-Math.min(helm,turnTime)*.5;
      const authority=response*way*K/radius/rad;
      const shortfall=hit.open?Math.max(0,profile.guaranteed-hit.normal-authority):0;
      const cost=rating*(area+.85*vulnerable)*(1+.42*margin+shortfall/60);
      const k=Math.round(arrival);
      // Aim may change. Its evidence weakens over a turret traverse, but
      // even an unobserved weapon keeps its full geometric contribution.
      const attention=aimed?1+.6/(1+start/c.flight):1;
      const weighted=cost*attention;
      byTime[k]=Math.max(byTime[k],weighted);
      const width=profile.type==='AP'?Math.max(0,90-profile.guaranteed):40;
      const angle=Math.atan2(line.ux,line.un)/rad;
      const list=vulnerableBanks[k];
      const packet={id:e.id,bearing:angle,margin:width+authority,weight:rating*attention,km};
      const j=list.findIndex(s=>s.id===e.id);
      if(j<0)list.push(packet);
      else if(list[j].margin>packet.margin)list[j]=packet;
      if(row.first==null)row.first=arrival;
      if(cost>row.peak){
        row.peak=cost;
        row.peakAt={launch:start,arrival,angle:hit.side,km,speed};
      }
      if(hit.side>=55&&across>0&&load>=.8){
        broad[k]=1;row.flat++;
        if(Math.abs(speed)<18)row.stalled++;
        if(shortfall>0)row.critical++;
      }
      if(hit.open&&load>=.8)row.open++;
    }
    for(let i=0;i<byTime.length;i++){
      row.average+=byTime[i]/span;
      overlap[i]+=byTime[i];sides[i]+=broad[i];
    }
    windows.push(row);
    total+=row.average;
    high=Math.max(high,row.peak);
  }
  let squeeze=0,trapped=0,firstConflict=null,maximum=0;
  for(let k=0;k<size;k++){
    const line=vulnerableBanks[k];
    let worst=0;
    for(let i=0;i<line.length;i++)for(let j=0;j<i;j++){
      const a=line[i],b=line[j];
      // A shared hull has one orientation. Opposite bearings can share
      // bow and stern cover. Distinct releases only compete on arrival.
      const error=axis(a.bearing-b.bearing)-a.margin-b.margin;
      if(error>0)worst=Math.max(worst,error*Math.min(a.weight,b.weight));
    }
    if(worst>0){
      trapped++;squeeze+=worst;
      maximum=Math.max(maximum,worst);
      if(firstConflict==null)firstConflict=k;
    }
  }
  const peak=Math.max(...overlap);
  return {lines:windows,peak,high,total,dual:sides.filter(n=>n>1).length,trapped,squeeze,firstConflict,maximum,
    value:total+.45*peak+.35*high+squeeze/(span*12)};
}

function improvesWindows(base,trial,source){
  if(!base||!trial||base.lines.length!==trial.lines.length||trial.dual>base.dual||
     trial.peak>base.peak||trial.high>base.high||trial.total>=base.total||
     trial.squeeze>base.squeeze)return false;
  let improved=false;
  for(let i=0;i<base.lines.length;i++){
    const a=base.lines[i],b=trial.lines[i];
    if(a.id!==b.id||a.aimed!==b.aimed||a.first==null&&b.first!=null||
       b.stalled>a.stalled||b.aimed&&b.open>a.open)return false;
    if(b.critical>a.critical)return false;
    if(a.id===source&&b.peak<a.peak&&b.average<a.average)improved=true;
  }
  return improved;
}

// The ready clock belongs to the opposing battery, not the current
// offensive target or a single-frame aim flag. Allow spending speed
// during reload only if we can recover usable way before contact or
// the course already presents a covered receiving pose.
function retainsPower(plan,reference,candidate){
  for(const q of plan.sources){
    const fire=Math.max(0,Math.floor(q.c.until*2)/2);
    if(fire>=16)continue;
    const track=forecast({points:candidate},q,fire);
    if(!track||plan.obs.incomingAtImpact?.(q.e,track.pose,track.origin)===false)continue;
    const at=Math.min(32,Math.round(2*track.arrival)),release=2*fire;
    const current=candidate[release].speed,exiting=candidate[at].speed;
    if(!(current<reference[release].speed||exiting<reference[at].speed))continue;
    const arc=flight(q.c.ammo,track.km),profile=projectileProfile(q.c.ammo);
    if(!arc||!profile)return false;
    const hit=receivingPose(track.line,track.pose,arc.fall,profile,plan.hull,q.c.scatter*track.km/q.c.d);
    if(hit.exposed>0)return false;
    if(current<reference[release].speed&&exiting<reference[at].speed){
      // On an already protected course, a lower cruise speed may
      // suffice. Forward acceleration must actually have resumed
      // before the potential shot, not just appear on the telegraph.
      if(!release||current<=0||current<=candidate[release-1].speed)return false;
    }
  }
  return true;
}

// Convert the corner-origin, quarter-second wave simulation to the same
// half-second centre-origin path used by ordinary engagements.
function projectedCourse(points,step,map){
  const skip=.5/step;
  if(!Number.isInteger(skip)||skip<1||!points||points.length<=32*skip)return null;
  const path=[];
  for(let i=0;i<=32*skip;i+=skip){
    const p=points[i];
    if(!p||![p.x,p.north,p.heading_deg,p.speed_knots].every(finite))return null;
    path.push({x:p.x-map.widthKm/2,n:p.north-map.heightKm/2,h:p.heading_deg,
      speed:p.speed_knots,courseSlip:p.course_slip_deg||0});
  }
  return path;
}

module.exports={receivingPose,arrivalFootprint,batteryArrivals,preservesReception,retainsPower,projectedCourse,forecast,poseAt,
  firingWindows,improvesWindows};
