'use strict';
const revision=require('./client_revision');
// Threats are priced in time and reachable water. No armor assumption
// or firing designation is part of a ship's exposure to the enemy fleet.
const {K,distance,moveControls}=require('./sustained_tactics');
const {timeFactor}=require('./salvo_cycle');
const {incomingLine}=require('./incoming_fire');
const profiles=revision.fleet('fire-profiles');
const arrivals=revision.fleet('gunboat-flight');
const {gunFor,dispersion}=require('./gunnery');
if(arrivals.schema!==1||arrivals.build!==revision.build||arrivals.step_km!==.5||
    profiles.source_sha256!==arrivals.source_sha256)throw Error('unbound gunboat arrival tables');
const rad=Math.PI/180,step=.5,finite=Number.isFinite;
const sq=x=>x*x,clamp=(v,lo,hi)=>Math.max(lo,Math.min(hi,v));

function bindApproach(e){
  const spec=profiles.ships[e.parameterId];
  const row=arrivals.ships[e.parameterId];
  const times=row&&arrivals.curves[row[0]];
  const hull=spec?.hull_m;
  // Unrecognised types remain a threat. Flight at undiminished muzzle
  // speed is a lower bound, not an observed time or a target solution.
  const minSecondsKm=1000/((row?.[1]||1200)*2.75);
  const groups=spec?.groups.filter(g=>g.role==='main')||[];
  const mounts=groups.length===1&&groups[0].indexed?groups[0].mounts.length:0;
  return {times,minSecondsKm,hull,mounts};
}
function travel(track,d){
  const times=track.times,i=d/arrivals.step_km;
  if(!times)return d*track.minSecondsKm;
  if(i<=1)return i*times[0];
  if(i>=times.length)return Math.max(times.at(-1),d*track.minSecondsKm);
  const k=Math.floor(i);
  return times[k-1]+(times[k]-times[k-1])*(i-k);
}
// Range for engaging destroyers and stand-off from large ships are
// separate rules. A hidden/partial/masked battery gives no exception.
const STAND_OFF_KM=8;
function quietUntil(tr){
  const cycle=tr.e.fireCycle;
  if(!tr.large||tr.e.visible===false||!cycle?.allFired||cycle.until?.length!==cycle.mounts||
     !tr.mounts||cycle.mounts!==tr.mounts)return 0;
  // One steering update of margin. Expire the exception by the end of
  // the forecast, even when an unusually long timer claims more time.
  return Math.max(0,Math.min(44,cycle.guardIn-.5));
}
// A fast sweep through the boundary is different from parking there.
// A complete turn can qualify, but only with observed forward authority
// throughout the dip AND an actual outward crossing on this same path.
function flyingPass(tr,path,i,start,limit,env){
  if(!env||!(path[i-1].speed>0))return -1;
  const required=Math.max(2*env.footprint,Math.sqrt(2*env.radius*env.displacement));
  let budget=Infinity;
  for(let k=i;k<path.length;k++){
    const p=path[k],q=tr.at(start+k*step),d=distance(p,q);
    const arrival=travel(tr,Math.max(0,d-(limit-STAND_OFF_KM)));
    const speed=Math.min(path[k-1].speed,p.speed);
    // Do not count deceleration through zero as momentum, nor let the
    // length of the rolling horizon stand in for an imminent departure.
    if(!(speed*K*Math.max(0,arrival-.35)>=required))return -1;
    budget=Math.min(budget,2*arrival+env.response);
    if((k-i+1)*step>budget)return -1;
    if(d>=limit)return k;
  }
  return -1;
}
function standOff(tracks,path,start=0,env=null){
  let nearest=Infinity,blocked=0,newContacts=0,depth=0,seconds=0,area=0,first=null,early=0;
  let firstContact=null,windowUse=0,margin=0,fastSeconds=0;
  for(const tr of tracks){
    if(!tr.large||tr.e.visible===false)continue;
    const until=quietUntil(tr);
    const initial=tr.at(start),firstPose=path[0];
    // Two observations can be sampled at slightly different instants.
    // A shorter measured distance can only make a proposed approach
    // more conservative. Do not propagate a stale range into a new fix.
    const measured=tr.e.observedRangeKm;
    const bias=finite(measured)&&measured>0&&tr.origin?
      Math.max(0,distance(tr.origin,tr.e)-measured):0;
    const limit=STAND_OFF_KM+bias;
    let x=firstPose.x-initial.x,n=firstPose.n-initial.n;
    const inside=x*x+n*n<limit*limit&&until<=start;
    let bad=false,min2=x*x+n*n,unreserved=Infinity,fastEnd=-1;
    for(let i=1;i<path.length;i++){
      const t=start+i*step,q=tr.at(t),p=path[i];
      const ax=p.x-q.x,an=p.n-q.n,dx=ax-x,dn=an-n;
      const length=dx*dx+dn*dn;
      // Closest point of the relative sweep. The exact expiry may be
      // between two poses, and needs its own sub-interval.
      const u=length?clamp(-(x*dx+n*dn)/length,0,1):1;
      const d2=sq(x+u*dx)+sq(n+u*dn);
      min2=Math.min(min2,d2);
      if(until>t-step&&d2<limit*limit)windowUse++;
      if(t>=until){
        const a=until>t-step?(until-t+step)/step:0;
        const close=a<=u?d2:sq(x+a*dx)+sq(n+a*dn);
        if(close<limit*limit-1e-9&&i>fastEnd)
          fastEnd=flyingPass(tr,path,i,start,limit,env);
        if(i<=fastEnd){
          fastSeconds+=step;
          x=ax;n=an;
          continue;
        }
        unreserved=Math.min(close,unreserved);
        if(close<limit*limit-1e-9){
          const intrusion=limit-Math.sqrt(close);
          const when=t-step+Math.max(u,a)*step;
          if(first===null||when<first){first=when;firstContact=tr.e.id;}
          bad=true;
          depth=Math.max(depth,intrusion);
          seconds+=step;
          area+=intrusion*step;
          early+=(1-(i-1)/path.length)*step;
        }
      }
      x=ax;n=an;
    }
    nearest=Math.min(nearest,Math.sqrt(min2)-bias);
    margin=Math.max(margin,Math.max(0,limit+.3-Math.sqrt(unreserved)));
    if(bad){blocked++;if(!inside)newContacts++;}
  }
  return {blocked,newContacts,depth,seconds,first,firstContact,windowUse,fastSeconds,nearest,
    loss:4*depth+.24*area+.08*seconds+.16*early+.65*margin};
}

function firingWindow(track,t){
  const c=track.e.fireCycle;
  // No extrapolation of a new reload from the ship's base period.
  // Only the first observed discharge interval can buy extra time.
  if(!c?.allFired||c.until?.length!==c.mounts||!(c.guardIn>t))return 0;
  return c.guardIn-t;
}

// The projected width is the target's broadside as seen by our guns,
// never our own broadside. The final HE/SAP plate test owns the aim point.
function gunOpportunity(aim,track,env,range){
  const spread=dispersion(env.gun,range,env.reach);
  if(!track.hull||!spread)return .85;
  const [length,beam]=track.hull;
  const angle=(aim.heading-track.atHeading(aim.time))*rad;
  const width=length*Math.abs(Math.sin(angle))+beam*Math.abs(Math.cos(angle));
  return clamp(width/Math.hypot(width,spread.horizontal*env.dispersion),0,1);
}

function fleetRisk(obs,tracks,p,t,env){
  let mass=0,x=0,n=0,crowd=0,contacts=0,nearest=Infinity,seen=0,lead=Infinity,urgency=0;
  for(const tr of tracks){
    if(!(tr.weight>0))continue;
    const e=tr.e,q=tr.at(t),d=Math.max(.01,distance(p,q));
    if(tr.large&&e.visible!==false)nearest=Math.min(nearest,d);
    // Contact is physical. It does not become harmless when a gun
    // discharges, or when two ships temporarily lose sight of one another.
    const hull=env.footprint+(tr.hull?.[0]||220)*.001;
    contacts+=tr.weight*sq(Math.max(0,2-d/hull))*10;
    if(e.profile?.binding?.mainBatteryAvailable===false||d>(e.profile?.range??26))continue;
    if(!incomingLine(obs,e,p,q))continue;
    const delay=firingWindow(tr,t);
    const seconds=travel(tr,d)+delay;
    const readiness=timeFactor(e.fireCycle,t);
    const threat=tr.weight*(tr.large?1:.56)*clamp(e.profile?.main||1,.5,1.35);
    // Concentration is driven by overlapping active batteries. Firing
    // half the turrets does not remove the other half from the count.
    const demand=threat*readiness;
    const need=env.reaction;
    const pressure=clamp(need/Math.max(.5,seconds),.2,5);
    const effect=demand*Math.min(1,pressure);
    mass+=effect;
    x+=effect*(q.x-p.x)/d;n+=effect*(q.n-p.n)/d;
    crowd+=demand;
    urgency+=demand*sq(Math.max(0,pressure-1));
    lead=Math.min(lead,seconds);
    seen++;
  }
  const dispersion=mass>0?clamp(1-Math.hypot(x,n)/mass,0,1):0;
  const cross=dispersion*mass;
  const loss=contacts+.12*mass+.26*sq(Math.max(0,mass-1))+.94*cross+1.35*urgency;
  return {nearest,loss,cross,dispersion,crowd,seen,contacts,mass,lead,urgency};
}

// First approach and map search need sample points even before a shot
// exists. These contours only seed routes, never limit a firing position.
function envelopeFor(obs,model,tracks){
  const reach=obs.mainRangeKm,radius=model.motion.turning_radius_km;
  const top=model.motion.propulsion.max_forward;
  const response=Math.max(1,1/model.motion.rudder_rate_per_second);
  const dimensions=profiles.ships[model.ownParameterId]?.hull_m;
  const footprint=(dimensions?.[0]||145)*.001;
  const beam=(dimensions?.[1]||14)*.001;
  const displacement=2*Math.sqrt(beam*footprint);
  // Time to move part of a hull width under power or a turning circle.
  const v=K*top;
  const reaction=.5+response*.5+Math.sqrt(2*radius*displacement)/v;
  const large=tracks.filter(k=>k.large&&k.e.visible!==false&&k.times);
  let base=0;
  for(const tr of large){
    const i=tr.times.findIndex(x=>x>=reaction);
    base=Math.max(base,i<0?reach:(i+1)*.5);
  }
  const inner=Math.min(base||v*reaction+radius,reach);
  const desired=clamp(inner+radius,Math.min(.5*reach,2*radius),reach);
  const gun=gunFor(model.ownParameterId,model.mainAmmoId);
  const cycle=Math.max(0,...obs.bank.filter(g=>g.available).map(g=>g.reloadSeconds||0));
  const traverse=Math.min(...model.mounts.filter((m,i)=>obs.bank[i]?.available).map(m=>m.rotationSpeedDegS));
  return {reach,desired,inner,radius,response,top,footprint,displacement,reaction,cycle,traverse,
          spool:model.motion.propulsion.spool_forward,
          gun,dispersion:obs.mainDispersion??1};
}

// Compare real acceleration / helm authority to extrapolated straight
// travel by the earliest arrival. The full pulse library is reserved for
// known shells. This reserve cannot declare a shot or a route safe.
function responseRoom(planner,obs,p,pressure){
  if(!(pressure.mass>0&&finite(pressure.lead)))return {loss:0,room:null};
  const previous=obs.prefix?.response.get(p);
  if(previous)return previous;
  const window=clamp(Math.floor((pressure.lead-.35)/step),1,16);
  const angle=(p.h-(p.courseSlip||0))*rad;
  const x=p.x+p.speed*K*window*step*Math.sin(angle),n=p.n+p.speed*K*window*step*Math.cos(angle);
  const side=Math.sign(p.rudder||p.yaw||1);
  let room=0;
  for(const gear of [-1,4]){
    const wish={gear,rudder:side*2};
    const act={gear:p.gear,rudder:Math.round(p.rudder*2)};
    let q=p,wait=0;
    for(let i=0;i<window;i++){
      if(wait<=1e-9)wait=moveControls(act,wish,planner.independentHelm,planner.navigationIntervalSeconds);
      wait-=step;
      q=planner.motion.step(q,act.gear,act.rudder,step);
    }
    room=Math.max(room,Math.hypot(q.x-x,q.n-n));
  }
  const hull=planner.torpedoHull;
  const need=2*Math.sqrt(hull.beam*(hull.axis+hull.beam))*
    (1+.22*Math.max(0,pressure.mass-1)+.4*pressure.cross);
  const deficit=sq(Math.max(0,1-room/need))*Math.min(2,pressure.mass+.7*pressure.cross);
  // A stationary juke can protect one arrival. Several ready lanes also
  // need transverse travel and residual steering after that first juke.
  const overlap=Math.max(0,pressure.mass-1)+.8*pressure.cross;
  const transit=Math.abs(p.speed)*K*window*step;
  // Several flight paths require moving a whole hull and preserving
  // another turn. At negative speed the measured travel still counts.
  const follow=2*(hull.axis+hull.beam)+Math.min(2,overlap)*need;
  const repeat=overlap*sq(Math.max(0,1-transit/follow));
  const result={loss:deficit+repeat,room};
  obs.prefix?.response.set(p,result);
  return result;
}
module.exports={STAND_OFF_KM,standOff,quietUntil,bindApproach,travel,firingWindow,gunOpportunity,fleetRisk,envelopeFor,responseRoom};
