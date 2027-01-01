'use strict';
// All times here are seconds from the current observation. A battery
// has a time to *fire* and a distinct time to intersect a moving hull.
// Neither clock describes the projectile already in the air.
const {batteryProfile,flight,gunFor,dispersion,referenceRate,projectileProfile,sectorGap}=require('./gunnery.js');
const {incomingLine,cruiser}=require('./incoming_fire.js');
const rad=Math.PI/180,K=.0026854;
const clamp=(n,a=0,b=1)=>Math.max(a,Math.min(b,n));
const distance=(a,b)=>Math.hypot(a.x-b.x,a.n-b.n);
const axis=a=>Math.abs(((a%180)+270)%180-90);
const finite=Number.isFinite;
function setupBattery(obs,e,cycle,gun){
  if(obs.combatProfile?.solver!=='secondary_surface'||!gun||!e.incomingReviewed||
     e.profile?.binding?.mainBatteryAvailable===false)return null;
  const range=distance(obs.own,e);
  const guns=gunFor(e.parameterId,gun.ammo);
  // Rated DPM is independent of ammunition for the defensive trial.
  // For example, an equal-rated SAP may be first in the ship catalogue.
  // Keep the same gun, mount count and cycle. Anticipate its AP threat
  // without ever relabelling a projectile which has already been seen.
  const ap=guns?.ammo.find(id=>projectileProfile(id)?.type==='AP'&&flight(id,range)?.seconds>0);
  const ammo=ap??gun.ammo;
  const arc=flight(ammo,range);
  if(!(arc?.seconds>0&&e.profile.range>0&&range>0))return null;
  const earliestFlight=ammo===gun.ammo?undefined:Math.min(arc.seconds,flight(gun.ammo,range)?.seconds??Infinity);
  const width=dispersion(guns,range);
  const train=guns?.arcs?.map(a=>a.rotation)??[];
  const slew=train.length===gun.mounts&&train.every(r=>finite(r)&&r>0)?Math.max(...train):null;
  // A partially observed salvo, even with the other mounts temporarily
  // masked on this bearing, cannot underwrite a swing to another bearing.
  const certain=!!(cycle?.allFired&&cycle.guardIn>0&&cycle.mounts===gun.mounts);
  return {id:e.id,ammo,flight:arc.seconds,earliestFlight,d:range,reload:gun.reload,until:certain?cycle.guardIn:0,
    power:clamp(gun.rate/referenceRate(),.35,2.5),slew,mounts:gun.mounts,
    base:guns?.arcs?.map(m=>m.base),yaw:Math.abs(e.yaw||0),
    scatter:width?Math.max(.02,width.horizontal/width.sigma/1000):.12};
}

function timeToLand(clock,km){
  // Conservative lower travel allowance. Projected range can change
  // greatly on a stern chase. Do not borrow the full current flight time.
  return clamp(Math.min(clock.flight,clock.earliestFlight??Infinity)*km/clock.d*.8-.45,0,12);
}

function protectedThrough(clock,km){
  return clock?.until>0?clock.until+timeToLand(clock,km):0;
}

// A change of aim is not proof that every turret moved. Measured
// turret yaws narrow the estimate individually. For missing mounts use
// a soft, short-lived prior from the requested bearing, never a reload.
function directionalLoad(c,azimuth,km,at){
  const aim=c.aim;
  if(!c.slew||!(c.mounts>0)||(!aim&&!c.sync?.length))return 1;
  const rate=1.25*c.slew+Math.max(1,c.yaw+.6)+.15/(rad*Math.max(.5,km));
  const turn=(a,age)=>Math.max(0,(Math.abs(((azimuth-a)%360+540)%360-180)-5)/rate-age);
  let prior=1;
  if(aim&&!aim.plausible&&aim.rangeError>.8){
    const delay=turn(aim.bearing,aim.age);
    prior=1-.65*clamp((delay-at)/2);
  }
  let total=0;
  for(let i=0;i<c.mounts;i++){
    const gun=c.sync?.find(m=>m.index===i);
    const load=gun?1-.9*clamp((turn(gun.bearing,gun.age)-at)/1.5):prior;
    total+=load;
  }
  return total/c.mounts;
}
function incomingAt(obs,e,ship,origin){
  return obs.incomingAtImpact?obs.incomingAtImpact(e,ship,origin):incomingLine(obs,e,ship,origin);
}

// Always re-evaluate active projectiles separately. No pose on this
// time line can erase an existing round, a reef or a torpedo.
function pauseFactor(clock,km,t){
  const through=protectedThrough(clock,km);
  return through>t?clamp(1-(through-t)/2,.08,1):1;
}

// Compare two alternative routes, with all unlocated batteries kept
// out of the measured fire clock. A disk is a bound only. It is never
// an enemy position or a reason to discount a visible weapon.
function returnAssessment(obs,hull){
  if(obs.combatProfile?.solver!=='secondary_surface'||!obs.incomingAtImpact||!obs.salvoReview||
     !(hull?.axis>0&&hull.beam>0))return null;
  const sources=[],bounds=[];
  for(const e of obs.enemies){
    if(!e.active||(e.kind||e.profile?.binding?.kind)!=='Battleship'||
       e.profile?.binding?.mainBatteryAvailable===false)continue;
    const limit=e.profile?.range;
    if(!(finite(limit)&&limit>0&&finite(e.x+e.n)))return null;
    if(e.visible!==false&&e.exchangeClock&&finite(e.h)){
      const m=e.motionEstimate,h=e.h*rad;
      const observed=m?.speedIsMeasured&&finite(m.eastKmPerSecond)&&finite(m.northKmPerSecond);
      const vx=observed?m.eastKmPerSecond:e.speed*K*Math.sin(h);
      const vn=observed?m.northKmPerSecond:e.speed*K*Math.cos(h);
      if(!finite(vx+vn))return null;
      sources.push({e,c:e.exchangeClock,limit,vx,vn});
      continue;
    }
    const age=e.visible===false?e.lastSeenAge:0;
    const uncertainty=e.visible===false?e.uncertainty:0;
    const gun=batteryProfile(e.parameterId);
    const speed=Math.max(e.profile?.maxSpeed,Math.abs(e.lastSpeed||0))*K;
    if(!(finite(speed)&&speed>0&&finite(age)&&age>=0&&finite(uncertainty)&&uncertainty>=0&&gun?.rate>0))return null;
    bounds.push({e,limit,disk:{spread:Math.max(uncertainty,speed*age),speed},
      power:clamp(gun.rate/referenceRate(),.35,2.5)});
  }
  if(!sources.length||obs.lastSeenBattleships?.some(t=>t.operational!==false&&
    !bounds.some(b=>b.e.id===t.id&&b.e.parameterId===t.parameterId)))return null;
  return {obs,sources,bounds,hull};
}

// Price only additional exposure to an unknown battery. A less exposed
// estimate is not a verified benefit, and cannot make a bad turn pass.
function additionalPressure(plan,a,b){
  let sum=0,peak=0;
  if(!plan.bounds?.length)return 0;
  for(let i=1;i<a.length;i+=2){
    let change=0;
    for(const row of plan.bounds){
      const before=shadowPressure(row,a[i],i/2).cost,after=shadowPressure(row,b[i],i/2).cost;
      change+=Math.max(0,after-before);
    }
    sum+=change;peak=Math.max(peak,change);
  }
  return sum/Math.floor(a.length/2)+.45*peak;
}
function prepareExchange(obs,hull,span=16,withShadow=false,wholeTurn=false){
  if(obs.combatProfile?.solver!=='secondary_surface'||!obs.incomingForecast||
     !obs.salvoReview||!(hull?.axis>0&&hull.beam>0))return null;
  const sources=[],shadows=[],remote=[];
  for(const e of obs.enemies){
    if(!e.active||(e.kind||e.profile?.binding?.kind)!=='Battleship'||
       e.profile?.binding?.mainBatteryAvailable===false)continue;
    const limit=Math.min(cruiser(obs)?18:16,e.profile.range);
    if(distance(obs.own,e)>limit+.28*span)continue;
    if(e.visible===false){
      // An off-lane sighting is a disk of reachable positions, never
      // a new clock. Keep it until the full candidate has been checked.
      // A short response still requires the normal observed tracks.
      const rate=e.profile?.maxSpeed,age=e.lastSeenAge;
      if(wholeTurn&&!withShadow&&finite(age)&&age>=0&&finite(e.uncertainty)&&
         finite(rate)&&rate>0&&e.uncertainty>=rate*K*age&&
         finite(e.x+e.n+limit)&&limit>0&&distance(obs.own,e)>limit+e.uncertainty){
        remote.push({e,limit,drift:Math.max(rate,Math.abs(e.lastSpeed||0))*K,
          uncertainty:e.uncertainty});
        continue;
      }
      // A missing ship cannot loan a reload to the other flank. Only
      // compare a brief, reversible response to observed projectiles
      // when the same observation has retained its possible water tracks.
      const track=obs.lastSeenBattleships?.find(t=>t.id===e.id&&t.parameterId===e.parameterId);
      const gun=batteryProfile(e.parameterId);
      // A remote, out-of-sight gun can still constrain the near fight.
      // It has no point fix or clock. Compare the full reachable disk
      // instead of discarding the other, measured batteries. Never infer
      // the disk from a missing or malformed near-contact observation.
      if(!track&&withShadow&&!wholeTurn&&span<=16&&gun&&distance(obs.own,e)>limit&&
         finite(age)&&age>=0&&finite(rate)&&rate>0&&finite(e.uncertainty)&&
         e.uncertainty>=rate*K*age&&finite(e.x+e.n+limit)&&limit>0&&
         !obs.lastSeenBattleships?.some(t=>t.id===e.id)){
        const speed=Math.max(rate,Math.abs(e.lastSpeed||0))*K;
        if(!finite(speed))return null;
        shadows.push({e,limit,disk:{spread:Math.max(e.uncertainty,speed*age),speed},
          power:clamp(gun.rate/referenceRate(),.35,2.5)});
        continue;
      }
      if(!withShadow||span>16||!gun||!track?.operational||!finite(track.age)||
         track.age<0||track.age>60||track.poses?.length<2*span+1||
         !(track.poses?.[0]?.length>=2)||!finite(e.x+e.n+limit))return null;
      shadows.push({e,track,limit,power:clamp(gun.rate/referenceRate(),.35,2.5)});
      continue;
    }
    // A gun beyond its flight table might be visible on the other
    // flank. Defer *only* that distance check to the swept course.
    // No timer is inferred, and no short response can use this pass.
    if(wholeTurn&&!e.exchangeClock&&finite(limit)&&limit>0&&distance(obs.own,e)>limit){
      remote.push({e,limit});continue;
    }
    if(!e.exchangeClock||!finite(e.h))return null;
    const c=e.exchangeClock;
    const drift=e.motionEstimate;
    let vx=(e.speed||0)*K*Math.sin(e.h*rad),vn=(e.speed||0)*K*Math.cos(e.h*rad);
    if(drift?.speedIsMeasured&&finite(drift.eastKmPerSecond)&&finite(drift.northKmPerSecond)){
      vx=drift.eastKmPerSecond;vn=drift.northKmPerSecond;
    }
    sources.push({e,c,limit,vx,vn});
  }
  if(!sources.length)return null;
  // A retained track with no matching contact must not fall out of
  // the assessment, even if the last observed fix is outside the radius.
  if(withShadow&&obs.lastSeenBattleships?.some(t=>t.operational!==false&&
      !shadows.some(s=>s.track===t)))return null;
  return {obs,sources,hull,shadows,remote,wholeTurn};
}

function projected(e,vx,vn,t){
  return {x:e.x+vx*t,n:e.n+vn*t};
}
function at(p,t){
  const i=Math.min(p.length-1,Math.max(0,Math.round(t*2))),s=p[i];
  return Array.isArray(s)?{x:s[0],n:s[1],h:s[2],speed:s[3]}:s;
}
function broadside(a){
  // Projected area as well as obliquity matter. Keep an exposed bow,
  // deck and overmatch floor: this is not a guaranteed bounce angle.
  return .18+.42*Math.sin(a*rad)**2+.8*clamp((a-25)/38)**1.35;
}

// A fixed last sighting and its alternative water tracks describe ONE
// possible battery. Do not add five copies of its power or extrapolate
// the receiving hull again. No opening or manoeuvre credit is inferred.
function shadowPressure(row,ship,t){
  const {e,limit,track,power}=row;
  if(row.disk){
    const radius=row.disk.spread+row.disk.speed*t;
    const d=distance(ship,e),nearest=Math.max(0,d-radius);
    if(nearest>limit)return {cost:0,angle:0,near:0};
    const central=axis(Math.atan2(e.x-ship.x,e.n-ship.n)/rad-ship.h);
    const angle=radius>=d?90:Math.min(90,central+Math.asin(radius/d)/rad);
    const cost=power*clamp(12/Math.max(.01,nearest),.55,1.9)*broadside(angle);
    return {cost:cost*(1+.36*(1-clamp((ship.speed||0)/30))),angle,near:nearest<12?angle:0};
  }
  const poses=track.poses[Math.round(t*2)];
  let worst=0,angle=0,near=0;
  const inspect=p=>{
    const km=distance(ship,p);
    if(km>limit)return;
    const a=km<.01?90:axis(Math.atan2(p.x-ship.x,p.n-ship.n)/rad-ship.h);
    angle=Math.max(angle,a);
    if(km<12)near=Math.max(near,a);
    worst=Math.max(worst,power*clamp(12/km,.55,1.9)*broadside(a));
  };
  inspect(e);
  for(const p of poses||[])inspect(p);
  return {cost:worst*(1+.36*(1-clamp((ship.speed||0)/30))),angle,near};
}

// Estimate each source independently at the possible time of ARRIVAL.
// A loaded opponent may hold fire, so evaluate the whole exposure window.
// An unverified earlier shot gets no evasion credit. A measured speed
// or heading change after launch can only reduce the line's cost if the
// displacement actually exceeds part of the projected footprint.
function pathPressure(plan,points){
  if(!plan||points.length<3)return null;
  const {obs,hull}=plan,span=(points.length-1)*.5,lines=[];
  const count=Math.ceil(span);
  let sum=0,peak=0,close=0,dual=0,open=0,masked=0;
  const times=new Uint8Array(count+1),load=new Float64Array(count+1);
  for(const {e,c,limit,vx,vn} of plan.sources){
    let worst=0,area=0,near=0,armed=0,hot=0,first=null,quiet=0,minSpeed=Infinity;
    for(let k=1;k<=count;k++){
      const t=Math.min(k,span),ship=at(points,t);
      const arrive=projected(e,vx,vn,t),d=distance(ship,arrive);
      const flightSec=c.flight*d/c.d,launch=t-flightSec;
      const origin=projected(e,vx,vn,Math.max(0,launch));
      const km=distance(origin,ship);
      if(km>limit||km<.01)continue;
      const u=(ship.x-origin.x)/km,v=(ship.n-origin.n)/km;
      const angle=axis(Math.atan2(u,v)/rad-ship.h);
      if(!incomingAt(obs,e,ship,origin))continue;
      if(protectedThrough(c,km)>t+.5){
        if(angle>=50)quiet++;
        continue;
      }
      if(first==null)first=t;
      const aimWeight=directionalLoad(c,Math.atan2(u,v)/rad,km,Math.max(0,launch));
      const raw=km<12&&aimWeight>=.8?angle:0;
      near=Math.max(near,raw);
      let relief=0;
      if(launch>=1&&ship.speed>0){
        const atShot=at(points,launch),prior=at(points,launch-.5);
        const along=Math.max(0,t-Math.round(launch*2)/2);
        const dx=ship.x-atShot.x-(atShot.x-prior.x)*2*along;
        const dn=ship.n-atShot.n-(atShot.n-prior.n)*2*along;
        const drift=Math.hypot(dx,dn);
        const cross=Math.abs(dx*v-dn*u);
        const spread=c.scatter*clamp(km/c.d,.5,1.5);
        const footprint=hull.beam+hull.axis*Math.sin(angle*rad)+spread;
        // Most of an end-on displacement lies along the shot. Treat
        // depth uncertainty conservatively, especially at point blank.
        const offset=Math.max(cross/footprint,drift/(hull.axis+spread*2.5));
        relief=.56*clamp(offset-.2)*clamp((flightSec-2)/4);
      }
      const speed=clamp(Math.max(0,ship.speed||0)/30);
      const urgency=clamp(12/km,.55,1.9);
      const cost=c.power*urgency*aimWeight*broadside(angle)*(1-relief)*(1+.36*(1-speed));
      area+=cost;worst=Math.max(worst,cost);load[k]+=cost;
      if(angle>=55&&aimWeight>=.8){
        times[k]++;hot++;
        minSpeed=Math.min(minSpeed,ship.speed||0);
        if(km<12)armed++;
      }
    }
    close=Math.max(close,near);open+=hot;masked+=quiet;
    const value=.6*worst+.4*area/count;
    sum+=value;
    lines.push({id:e.id,first,near,armed,hot,quiet,worst,area:area/count,value,
      minSpeed:finite(minSpeed)?minSpeed:null});
  }
  for(const row of plan.shadows||[]){
    let worst=0,near=0,hot=0,armed=0,area=0,minSpeed=Infinity;
    for(let k=1;k<=count;k++){
      const t=Math.min(k,span),ship=at(points,t);
      const q=shadowPressure(row,ship,t);
      // Only the reversible preparation pass supplies a verified clock.
      // Bound a launch from the closest plausible muzzle. Never shift
      // an already observed shell's arrival using this estimate.
      if(row.until>0){
        const earliest=row.until+earliestTransit(row,ship,hull);
        if(earliest>t+.5)continue;
      }
      worst=Math.max(worst,q.cost);area+=q.cost;load[k]+=q.cost;
      near=Math.max(near,q.near);
      if(q.angle>=55){hot++;times[k]++;minSpeed=Math.min(minSpeed,ship.speed||0);}
      if(q.near>=55)armed++;
    }
    const value=.6*worst+.4*area/count;
    sum+=value;close=Math.max(close,near);open+=hot;
    lines.push({id:row.e.id,uncertain:true,reloading:row.until>0,near,hot,armed,quiet:0,worst,area:area/count,value,
      minSpeed:finite(minSpeed)?minSpeed:null});
  }
  for(let k=1;k<=count;k++){
    if(times[k]>=2)dual++;
    peak=Math.max(peak,load[k]);
  }
  return {lines,sum,peak,close,dual,open,masked,value:.65*sum+.35*peak};
}

function earliestTransit(row,ship,hull){
  const e=row.e,limit=e.profile?.maxSpeed;
  if(!(row.muzzle>0&&limit>0&&e.uncertainty>=0))return 0;
  // Speed upper bound, no drag, plus room for both hull ends. The
  // observed game-space travel scale is under three. Err on the early side.
  const closest=distance(ship,e)-e.uncertainty-K*limit*row.until-hull.axis-hull.beam-.35;
  return Math.max(0,closest*1000/(row.muzzle*3)-.25);
}

// A short exposure to an empty gun need not veto the pass. A second
// loaded line must not inherit the first one's reload or a different
// target's score. Both paths share exactly the same observation.
function coversPass(before,after){
  if(!before||!after||before.lines.length!==after.lines.length||
     after.dual>before.dual||after.close>Math.max(45,before.close+1))return false;
  for(let i=0;i<after.lines.length;i++){
    const a=before.lines[i],b=after.lines[i];
    const timed=a.reloading&&b.reloading&&a.uncertain&&b.uncertain&&
      !b.armed&&!b.hot&&b.near<=45&&after.peak<=before.peak&&after.value<before.value;
    if(a.id!==b.id||b.armed>a.armed||b.near>Math.max(45,a.near+1)||
       b.hot>a.hot&&b.minSpeed<18||!timed&&(b.value>a.value+.14||b.worst>a.worst+.24))return false;
  }
  return after.value<=before.value+.10&&after.peak<=before.peak+.22;
}

// A turning trajectory can spoil a shot even before a reactive order.
// Check the projected miss relative to straight travel from each possible
// firing pose, then compare short changes in power *inside the turn*.
// This is a movement reserve, not immunity to dispersion or blind fire.
function insideSweep(p,nominal,hull,available){
  // Both capsules have the same radius. The farthest centreline
  // displacement is at one of the two ends, not always at the centre.
  if(!(available>0&&hull?.axis>0))return false;
  const dx=p.x-nominal.x,dn=p.n-nominal.n;
  const ex=hull.axis*(Math.sin(p.h*rad)-Math.sin(nominal.h*rad));
  const en=hull.axis*(Math.cos(p.h*rad)-Math.cos(nominal.h*rad));
  return Math.max(Math.hypot(dx+ex,dn+en),Math.hypot(dx-ex,dn-en))<available;
}

// If several trajectories arrive together, the ship gets ONE response,
// starting after the last required observation. A change of power or
// rudder is only useful while that same forecast hull can satisfy every
// lead and remain inside the already checked passage. This is a forecast,
// not permission to issue the response instead of the live helm.
function jointReserve(plan,v,checks,atImpact,motion,router){
  if(!router.field?.capsule||!checks.length)return 0;
  const from=Math.max(...checks.map(q=>q.respond));
  if(from+3>=atImpact)return 0;
  const delay=Math.ceil(2*(.65+plan.obs.salvoReview.lag));
  const start=from+delay;
  if(start>=atImpact||!v.steps[start]||!v.states[start])return 0;
  const buffer=Math.min(v.gap-router.trackingKm,v.minShip-1);
  if(!(buffer>0))return 0;
  for(const power of [4,1])for(const rudder of [null,-2,2,0]){
    let ship=v.states[start],[gear,helm]=v.steps[start],ok=true;
    const swept=[[ship.x,ship.n,ship.h]];
    for(let i=start+1;i<=atImpact;i++){
      gear+=Math.sign(power-gear);
      helm+=Math.sign((rudder??v.steps[i][1])-helm);
      const next=motion.step(ship,gear,helm,.5);
      if(!insideSweep(next,v.states[i],plan.hull,buffer)||
          !(distance(next,ship)<=.5*K*Math.max(Math.abs(ship.speed),Math.abs(next.speed))+.005)){
        ok=false;break;
      }
      ship=next;
      swept.push([ship.x,ship.n,ship.h]);
    }
    if(!ok||ship.speed<.5*v.states[from].speed)continue;
    let current;
    for(const q of checks){
      const d=q.metric(ship);
      if(!(d>=q.need)){ok=false;break;}
      current=d;
    }
    if(ok){
      const clearance=router.field.capsule(swept);
      if(clearance?.length===swept.length&&clearance.every(d=>d>=router.trackingKm))return current;
    }
  }
  return 0;
}

function evadeReserve(plan,origin,v,release,respond,atImpact,motion,router,need,simultaneous){
  const start=v.states[respond],aim=v.states[release],point=at(v.poses,atImpact/2);
  const dt=(atImpact-release)/2;
  if(!start||!point||!aim||!(aim.speed>0&&start.speed>0&&atImpact-respond>3))return 0;
  const d=distance(origin,aim);
  if(!d)return 0;
  // The shooter led the hull as it moved at launch. Only new control
  // changes must wait for observation, command and rudder response.
  const b=(aim.h-(aim.courseSlip||0))*rad;
  const x=aim.x+Math.sin(b)*K*aim.speed*dt,n=aim.n+Math.cos(b)*K*aim.speed*dt;
  const u=(aim.x-origin.x)/d,w=(aim.n-origin.n)/d;
  const metric=q=>{
    const dx=q.x-x,dn=q.n-n,aspect=axis(Math.atan2(u,w)/rad-q.h)*rad;
    const {axis:length,beam}=plan.hull;
    const across=Math.abs(dx*w-dn*u),along=Math.abs(dx*u+dn*w);
    // A beam-on hull can spoil the lead by changing speed. Against
    // axial fire the same speed change has much less lateral effect.
    return Math.hypot(across/(beam+length*Math.sin(aspect)),along/(beam+length*Math.cos(aspect)+.08));
  };
  let best=metric(point);
  // Credit overlapping lines only when the same planned hull path
  // spoils BOTH leads. Never sum mutually exclusive throttle pulses.
  const previous=simultaneous.get(atImpact);
  const natural=best>=need;
  if(plan.wholeTurn&&router.field?.capsule&&plan.obs.battleId&&Number.isFinite(plan.obs.salvoReview?.lag)){
    const checks=previous||[];
    checks.push({metric,respond,need,natural});
    simultaneous.set(atImpact,checks);
    if(checks.every(q=>q.natural))return best;
    return jointReserve(plan,v,checks,atImpact,motion,router);
  }
  simultaneous.set(atImpact,natural);
  if(previous!==undefined)return previous&&natural?best:0;
  if(natural)return best;
  for(const telegraph of [4,1]){
    let ship=start,gear=v.steps[respond][0],inside=true;
    const delay=Math.ceil(2*(.65+(plan.obs.salvoReview.lag||0)));
    for(let i=respond+1;i<=atImpact;i++){
      const [requested,helm]=v.steps[i];
      if(i-respond<=delay){ship=v.states[i];gear=requested;continue;}
      gear+=Math.sign(telegraph-gear);
      ship=motion.step(ship,gear,helm,.5);
      if(!insideSweep(ship,v.states[i],plan.hull,v.gap-router.trackingKm)){
        inside=false;
        break;
      }
    }
    // The actual short order will still need a new live certificate.
    if(!inside||ship.speed<.50*start.speed)continue;
    best=Math.max(best,metric(ship));
  }
  return best;
}

// Recheck a partially discharged battery against this particular line.
// Do not extend a reload to a gun we did not see discharge. It can veto
// the turn as soon as a turn by either hull could unmask its sector.
function maskedAtRelease(plan,e,c,p,t,d){
  const cycle=e.fireCycle;
  if(!cycle||cycle.allFired||!cycle.guardIn||!finite(e.h)||
      !(e.profile?.maxTurn>0&&e.profile.maxSpeed>0&&cycle.mounts===c.mounts))return false;
  const at=Math.max(0,t+.5-timeToLand(c,d));
  if(!(cycle.batteryIn>at&&cycle.guardIn>at))return false;
  const row=plan.obs.salvoReview?.sources?.find(q=>q.id===e.id);
  if(!row?.masked?.length||row.total!==c.mounts||
     row.masked.length+row.observed!==c.mounts||row.fired?.length!==row.observed)return false;
  const km=distance(e,p),reach=(e.profile.maxSpeed*K)*at+plan.hull.axis+plan.hull.beam+.35;
  if(!(reach<km))return false;
  const heading=Math.atan2(p.x-e.x,p.n-e.n)/rad-e.h;
  const spread=4+at*e.profile.maxTurn+Math.asin(reach/km)/rad;
  return row.masked.every(i=>sectorGap(e.parameterId,i,c.mounts,heading)>spread);
}

// No enemy count or single range decides the turn. Require usable
// steering during every open crossing and an angled, closing exit.
function turnPass(plan,v,model,motion,router){
  if(!plan||plan.shadows?.length||!v.states?.length||!v.steps?.length||v.gap<router.trackingKm||
     v.dead||v.unknown||v.minShip<2*model.motion.turning_radius_km+.65||
     !v.closing||v.away>.25||v.end.speed<.46*model.motion.propulsion.max_forward)return null;
  const span=(v.poses.length-1)/2,byTime=new Map();
  for(const {e,limit,drift,uncertainty} of plan.remote||[]){
    // No turn may make the unmodelled gun relevant, even with the
    // target closing at the full surface-track bound. Include both
    // hulls and a half-step of clearance between samples.
    const pace=drift??K*Math.max(70,Math.abs(e.speed||0));
    for(let i=0;i<v.states.length;i++){
      const ship=v.states[i],d=distance(e,ship),reach=.35+plan.hull.axis+plan.hull.beam+
        (uncertainty??0)+pace*(i+1)/2;
      if(d>limit+reach)continue;
      // Only the final, already tucked-in part of a turn may approach
      // a previously remote sector. Every bearing in the uncertainty
      // cone must still see a protected end of the hull.
      if(drift==null||!(d>reach)||i===0)return null;
      const cone=Math.asin(reach/d)/rad;
      const aspect=axis(Math.atan2(e.x-ship.x,e.n-ship.n)/rad-ship.h);
      if(!(aspect+cone<=30))return null;
    }
  }
  let spent=0,free=0,screened=0,minimum=Infinity,last=-1,oldest=Infinity;
  for(const {e,c,limit,vx,vn} of plan.sources){
    for(let i=1;i<v.poses.length;i+=2){
      const t=i/2,p=v.states[i],source=projected(e,vx,vn,t),d=distance(source,p);
      if(!(d>0&&d<=limit))continue;
      const flightS=flight(c.ammo,d)?.seconds;
      if(!(flightS>0))return null;
      const release=Math.max(0,Math.ceil(2*(t-flightS)));
      const origin=projected(e,vx,vn,release/2);
      const a=axis(Math.atan2(origin.x-p.x,origin.n-p.n)/rad-p.h);
      if(a<=45||!incomingAt(plan.obs,e,p,origin))continue;
      if(t+.5<protectedThrough(c,d)){free++;continue;}
      if(maskedAtRelease(plan,e,c,p,t,d)){screened++;continue;}
      if(a<50)continue;
      if(p.speed<.50*model.motion.propulsion.max_forward||
         !plan.wholeTurn&&byTime.has(i))return null;
      const available=timeToLand(c,d);
      const j=Math.max(0,i-Math.floor(2*available));
      // The initial hull position is common to all proposed turns.
      if(!j&&t<available-.5&&plan.obs.salvoReview.lag<=.75&&!plan.obs.impacts?.size)continue;
      const need=.25+.30*clamp((a-50)/35)+.12*clamp((c.power-1)/1.5);
      // When there is no full rudder response left, require a miss
      // even against the later aim estimate. The extra motion at the
      // start of the flight cannot be used to justify a close crossing.
      const settled=plan.wholeTurn&&available*model.motion.rudder_rate_per_second>=1;
      const lead=settled?Math.min(j,release):j;
      const reserve=evadeReserve(plan,origin,v,lead,j,i,motion,router,need,byTime);
      if(reserve<need)return null;
      spent++;minimum=Math.min(minimum,reserve);oldest=Math.min(oldest,available);last=Math.max(t,last);
    }
  }
  if(!spent&&!free&&!screened||last>span-2)return null;
  return {openSamples:spent,reloadSamples:free,maskedSamples:screened,minLeadShift:finite(minimum)?minimum:null,
    leastResponseS:finite(oldest)?oldest:null,lastOpenS:last,span};
}
module.exports={returnAssessment,additionalPressure,setupBattery,protectedThrough,pauseFactor,prepareExchange,pathPressure,coversPass,broadside,timeToLand,turnPass,directionalLoad,insideSweep,maskedAtRelease,jointReserve};
