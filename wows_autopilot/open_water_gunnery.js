'use strict';
// Open-water gun destroyers. The route, the gun solution and the short
// dodge are independent decisions on one observed fleet and one clock.
const {K,wrap,signed,bearing,distance,destination,canBear,torpedoCrossings,RolloutMemo}=require('./sustained_tactics');
const {impactHull}=require('./impact_hull');
const {passingGap,sweepRay}=require('./engagement_maneuver');
const {impactExposure}=require('./salvo_cycle');
const {STAND_OFF_KM,standOff,quietUntil,bindApproach,gunOpportunity,fleetRisk,envelopeFor,responseRoom}=require('./gunboat_space');
const {advancePlan,addTransitions,exitCost}=require('./gunboat_courses');
const closePass=require('./gunboat_pass');
const {forecast,remember,remainingResponse,effort,searchPrograms,pulseOrder}=require('./short_maneuver');

const rad=Math.PI/180, finite=Number.isFinite;
const clamp=(v,lo,hi)=>Math.max(lo,Math.min(hi,v));
const sq=x=>x*x;
const kind=e=>e.kind||e.profile?.binding?.kind;
const big=e=>['Battleship','Cruiser','AirCarrier','AircraftCarrier'].includes(kind(e));
const live=e=>e.active&&e.visible!==false;
const step=.5;
const DD_PRIORITY_KM=8;
const {times:samples,weights:weight,retained,rangeReserve,returnSeconds,nextStation,stationCost,followUps,addFollowingCourses,fireWindow,routeAdvance}=
  require('./gunboat_continuity');
function legalContact(e,own,reach){
  if(!live(e)||(!big(e)&&kind(e)!=='Destroyer')||!finite(reach)||reach<=0)return false;
  const d=distance(own,e);
  return d>0&&d<=reach&&(e.observedRangeKm==null||
    (finite(e.observedRangeKm)&&e.observedRangeKm>0&&e.observedRangeKm<=reach));
}

function offset(p,angle,km){
  return {x:p.x+Math.sin(angle*rad)*km,n:p.n+Math.cos(angle*rad)*km};
}
function makeTrack(e,predict){
  const observed=live(e);
  const curve=observed?predict(e,96):null;
  const velocity=(observed?e.speed:e.lastSpeed)||0;
  const poses=[];
  function at(t){
    if(t<=0)return e;
    const index=Math.round(2*t);
    if(poses[index])return poses[index];
    const u=index*.5;
    const p=curve?curve.positionAt(u):offset(e,e.h||0,velocity*K*
      (observed?u:Math.min(10,(e.lastSeenAge||0)+u)));
    poses[index]=p;
    return p;
  }
  const atHeading=t=>curve?.headingAt?.(t)??e.h??0;
  return {e,at,atHeading,large:big(e),...bindApproach(e),weight:observed?1:Math.max(0,1-(e.lastSeenAge||0)/15)};
}

// The armament contributes bearings, not a generic 40/140 degree posture.
// Sample each side independently. A dead or disabled mount must not make
// the remaining full battery unattainable. Keep all disjoint maxima.
function gunWindows(model,bank){
  const spans=[];
  const working=model.mounts.filter((m,i)=>bank[i]?.available);
  const possible=working.reduce((n,m)=>n+m.barrels,0);
  for(const side of [-1,1]){
    let best=0;
    const runs=[];
    for(let a=0;a<=180;a++){
      const count=working.reduce((n,m)=>n+(canBear(m,side*a)?m.barrels:0),0);
      if(!count||count<best)continue;
      if(count>best){best=count;runs.length=0;}
      const prev=runs.at(-1);
      if(prev&&prev.hi===a-1)prev.hi=a;
      else runs.push({lo:a,hi:a});
    }
    for(const run of runs){
      const margin=Math.min(4,(run.hi-run.lo)/2);
      spans.push({side,barrels:best,lo:run.lo,hi:run.hi,
                  chase:run.lo+margin,kite:run.hi-margin});
    }
  }
  return {possible,spans};
}

function intercept(track,from,t,line){
  const body=track.at(t);
  let hit=body;
  let flight=0;
  if(line.flightSeconds){
    for(let i=0;i<2;i++){
      flight=line.flightSeconds(distance(from,hit));
      if(!finite(flight)||flight<=0||flight>15)return null;
      hit=track.at(t+flight);
    }
  }
  return {body,hit,flight,time:t+flight,heading:bearing(from,hit)};
}

function bearingMass(obs,tracks,env){
  const p=obs.own;
  let x=0,n=0,total=0;
  for(const tr of tracks){
    if(!tr.large||!live(tr.e))continue;
    const v=tr.at(14),d=Math.max(.01,distance(p,v));
    const strength=clamp((env.reach+6-d)/env.reach,0,1.3)/(d+2);
    total+=strength;
    x+=strength*(v.x-p.x)/d;n+=strength*(v.n-p.n)/d;
  }
  return total?{heading:wrap(Math.atan2(x,n)/rad),spread:1-Math.hypot(x,n)/total}:null;
}

function gunTargets(obs,tracks,line,env,planner){
  const targets=[];
  for(const tr of tracks){
    const e=tr.e;
    if(!legalContact(e,obs.own,env.reach))continue;
    const aim=intercept(tr,obs.own,0,line);
    if(!aim||distance(obs.own,aim.hit)>env.reach||!line.mainClear(obs.own,aim.hit))continue;
    const rel=signed(aim.heading-obs.own.h);
    let ready=0,possible=0,fastest=Infinity;
    for(let i=0;i<planner.model.mounts.length;i++){
      const m=planner.model.mounts[i],b=obs.bank[i];
      if(!b.available)continue;
      possible+=m.barrels;
      if(!canBear(m,rel))continue;
      const travel=Math.abs(destination(m,rel,b.yaw)-b.yaw)/m.rotationSpeedDegS;
      const delay=Math.max(0,b.readyAt-obs.now,travel);
      fastest=Math.min(fastest,delay);
      ready+=m.barrels/(1+delay/4.);
    }
    const d=distance(obs.own,e);
    const carry=e.id===obs.commitment?.target||e.id===obs.trainedTarget;
    // No destroyer-first branch. A usable nearer opportunity, trained
    // mounts and uninterrupted fire compete on the same terms.
    const utility=(.55+.45*gunOpportunity(aim,tr,env,d))*(.55+.45*ready/Math.max(1,possible))+
        (carry ? .06 : 0);
    const supplemental=kind(e)==='Destroyer'&&Math.max(d,e.observedRangeKm??0)>DD_PRIORITY_KM;
    targets.push({tr,aim,rel,d,carry,utility,possible,fastest,supplemental});
  }
  return targets.sort((a,b)=>b.utility-a.utility||a.d-b.d||String(a.tr.e.id).localeCompare(String(b.tr.e.id)));
}

// A present obstruction forbids the shot. It says nothing about the
// line after crossing a channel. Seek water with a usable gun lane and
// room to keep moving along it, before falling back to a geometric route.
function firingWater(obs,tracks,track,env,api,prior){
  const own=obs.own, choices=[];
  function inspect(end,retained=false){
    const margin=api.clearance(end);
    if(!(margin>Math.max(.25,env.radius*.55)))return;
    const km=distance(own,end);
    if(km<.35)return;
    const over=Math.min(32,km/(K*env.top));
    const aim=intercept(track,end,over,api.line);
    if(!aim)return;
    const d=distance(end,aim.hit);
    if(d>env.reach||!api.line.mainClear(end,aim.hit))return;
    const h=bearing(own,end),turn=Math.abs(signed(h-own.h));
    const direct=api.straight(own,end);
    const extension=offset(end,h,.6*env.radius);
    const forward=api.clearance(extension)>api.buffer&&api.line.mainClear(extension,aim.hit);
    const risk=fleetRisk(obs,tracks,end,over,env);
    const price=km+(direct?0:1.6)+turn*env.radius/55
      +.85*risk.loss+(forward?0:1.3)+Math.max(0,env.radius-margin)*2-(retained?env.radius:0);
    choices.push({end,price,direct,forward});
  }
  if(prior&&prior.id===track.e.id)inspect(prior.point,true);
  for(const km of [1.5,3.,4.5,6.5])for(let i=0;i<16;i++)inspect(offset(own,i*22.5,km));
  const future=track.at(24),approach=bearing(future,own);
  for(const angle of [-85,-60,-42,-26,-12,0,12,26,42,60,85]){
    inspect(offset(future,approach+angle,env.desired));
  }
  choices.sort((a,b)=>a.price-b.price);
  let result=null,tries=0;
  for(const item of choices){
    if(result&&item.price>result.price+.1)break;
    if(!item.direct&&++tries>3)continue;
    const leg=api.route(item.end);
    if(!leg?.reachable||!leg.points.length)continue;
    let p=own,water=0;
    for(const wp of leg.points){water+=distance(p,wp);p=wp;}
    const price=item.price+water-distance(own,item.end);
    if(!result||price<result.price)result={id:track.e.id,point:item.end,price,leg};
  }
  return result;
}

function planRoute(obs,tracks,env,group,targets,api,prior){
  const own=obs.own;
  const fleet=tracks.filter(k=>k.large&&live(k.e)).sort((a,b)=>distance(own,a.e)-distance(own,b.e));
  const nearby=fleet[0]||tracks.filter(k=>live(k.e)).sort((a,b)=>distance(own,a.e)-distance(own,b.e))[0];
  const fallback=api.fallback;
  let reference=nearby?nearby.at(12):fallback.point;
  const cap=obs.mapBounds;
  const clip=q=>({x:clamp(q.x,cap.xmin+.8,cap.xmax-.8),n:clamp(q.n,cap.nmin+.8,cap.nmax-.8)});
  const gap=reference?distance(own,reference):0;
  const inside=fleet.length&&gap<env.inner+env.radius;
  let point=reference,goal=fallback.goal;
  if(nearby){
    // Project a station on our side of the formation. The centre of a
    // charging group is never itself the navigation destination.
    const desired=nearby.large?env.desired:Math.min(6.,env.desired);
    const facing=bearing(reference,own);
    const edge=group?.heading??bearing(own,reference);
    const axis=group&&group.spread>.2?edge+180:facing;
    const candidates=[];
    const bearingOptions=inside?[axis,axis-30,axis+30]:[axis,axis-32,axis+32,axis-60,axis+60];
    for(const a of bearingOptions){
      const end=clip(offset(reference,a,desired));
      const danger=fleetRisk(obs,tracks,end,25,env);
      const access=api.clearance(end);
      if(!(access>0))continue;
      const km=distance(own,end);
      const straight=api.straight(own,end);
      const score=danger.loss*3+km*.33+Math.max(0,env.radius-access)*3+
        (straight?0:1.4)+(api.line.mainClear(end,reference)?0:3.5);
      candidates.push({end,score});
    }
    candidates.sort((a,b)=>a.score-b.score);
    point=candidates[0]?.end||clip(offset(reference,facing,desired));
    goal=inside?'recover_engagement_space':!targets.length?'approach_open_flank':'sustain_open_water_fire';
    if(!targets.length&&gap<env.reach&&!api.line.mainClear(own,reference)){
      // A technically safe station behind the same island does not
      // create an engagement. Take the first navigable leg around it.
      const clear=candidates.find(c=>api.line.mainClear(c.end,reference)&&distance(c.end,own)>.5);
      point=clear?.end||reference;
    }
  }
  const opening=!targets.length&&nearby?.large&&gap<=env.reach+3&&
      !api.line.mainClear(own,reference)?firingWater(obs,tracks,nearby,env,api,prior):null;
  if(opening){point=opening.point;goal='open_gun_lane';}
  const path=opening?.leg||(point&&api.route(point));
  const waypoint=path?.reachable?path.points.find(q=>distance(q,own)>.1)||point:null;
  const detour=(path?.points?.length||0)>1;
  const following=detour&&waypoint?path.points[path.points.indexOf(waypoint)+1]:null;
  // Out of range does not imply that flank speed will bring us back
  // sooner. A ship still sailing away may tighten its return with power
  // off, then open all mounts on a shallower course.
  const reentry=!targets.length&&nearby&&!opening&&!detour&&
    // A receding contact can need more than one horizon to regain.
    // Keep using its moving intercept while there is a direct lane.
    api.straight(own,reference)&&api.line.mainClear(own,reference);
  return {point,goal,waypoint,following,opening,reachable:!!path?.reachable,detour,
    reference,nearby,inside,reentry:!!reentry,promote:!!waypoint&&!targets.length};
}

function candidates(obs,nav,targets,group,arcs,env,last){
  const own=obs.own;
  const headings=new Set();
  const add=h=>{if(finite(h))headings.add(wrap(Math.round(wrap(h)*2)/2));};
  add(own.h);add(last?.heading);
  if(nav.waypoint)add(bearing(own,nav.waypoint));
  for(const shift of [-90,-58,-30,30,58,90,135,-135,180])add(own.h+shift);
  if(group)for(const shift of [0,55,-55,90,-90,125,-125,180])add(group.heading+shift);
  const leads=targets.slice(0,3).map(q=>q.aim.heading);
  if(!leads.length&&nav.reference)leads.push(bearing(own,nav.reference));
  for(const course of leads){
    for(const win of arcs.spans){
      add(course-win.side*win.chase);add(course-win.side*win.kite);
      add(course-win.side*90);
      if(nav.inside)add(course-win.side*150);
    }
    // Where a full battery would not keep up, also compare a partial
    // bank with greater radial speed.
    add(course);add(course+180);
  }
  const gearset=new Set([4]);
  if(targets.length||nav.reentry||nav.inside||nav.detour||obs.own.obstructed){
    gearset.add(3);gearset.add(2);gearset.add(1);
  }
  // Holding station stern-out is a normal gunnery option, independent
  // of the emergency shore escape. Roll the real telegraph down through
  // STOP and integrate inertia and reverse steering on the way back.
  if(targets.length||nav.reentry||obs.own.obstructed||obs.own.confirmedShoreContact){
    gearset.add(0);gearset.add(-1);
  }
  const orders=[];
  for(const gear of gearset)for(const heading of headings)
    orders.push({mode:'heading',gear,heading,side:1,target:null});
  return orders;
}

// Predict the same individual helm and telegraph steps used by execution.
// Courses that differ only after steering inertia releases still need their
// own trajectories; the motion model shares its coast-down cache.
function pathFor(planner,obs,order,seconds,phase=null,delayed=false){
  return forecast(planner,obs,order,phase,seconds,obs.prefix?.rollout,delayed?step:0);
}

function admissible(path,obs,api,planner,ref=null){
  const stepKm=step*K*planner.model.motion.propulsion.max_forward;
  let nearest=Infinity,at=0;
  const first=api.clearance(path[0]);
  const lower=Math.min(first,api.buffer);
  const torps=obs.torpedoes||[];
  const hit=new Set();
  for(let i=1;i<path.length;i++){
    const p=path[i];
    if(i>=at||i===path.length-1){
      const d=api.clearance(p);
      if(!finite(d)||d<lower-1e-6)return null;
      nearest=Math.min(nearest,d);
      // Conservative skipping in open sea. Near shores every half
      // second is checked with the actual hull footprint.
      at=i+clamp(Math.floor((d-lower)/Math.max(.05,stepKm*2)),1,5);
    }
    if(torps.length)torpedoCrossings(path[i-1],p,torps,(i-1)*step,step,hit,planner.torpedoHull);
    for(const ally of obs.allies||[]){
      const dx=ally.x+ally.vx*i*step-p.x,dn=ally.n+ally.vn*i*step-p.n;
      if(dx*dx+dn*dn<.16&&Math.hypot(dx,dn)<distance(path[0],ally))return null;
    }
  }
  if(ref&&hit.size>ref.hits)return null;
  return {nearest,hits:hit.size};
}

// Integrate available fire rather than rewarding a nominal bow/stern
// stance. Check the target at the end of its actual flight path. A target
// may remain selected while the last gun trains, but never through terrain.
function opportunity(obs,planner,track,path,env,line){
  let fraction=0,full=0,firing=0,possible=0,future=0,timeline=[];
  const mounts=planner.model.mounts;
  // RolloutMemo assigns the same object only to identical complete
  // control prefixes. Resume at the latest such sample, including the
  // actual traverse already made. Never reuse a nearby position.
  const cache=obs.prefix&&(track.samples??=new WeakMap());
  let yaw,previous=0,first=0;
  if(cache)for(let j=4;j>=0;j--){
    const at=samples[j],frame=cache.get(path[at*2]);
    if(!frame||frame.at!==at)continue;
    ({fraction,full,firing,possible,future}=frame);
    timeline=frame.timeline.slice();
    yaw=frame.yaw.slice();
    previous=at;first=j+1;
    break;
  }
  yaw??=obs.bank.map(m=>m.yaw);
  const total=obs.bank.reduce((n,m,i)=>n+(m.available?mounts[i].barrels:0),0);
  if(!total)return {fraction,full,firing,score:0};
  for(let j=first;j<samples.length;j++){
    const at=samples[j],ship=path[at*2];
    if(!ship)break;
    const w=weight[j];
    possible+=w;
    const foe=track.at(at),d=distance(ship,foe);
    const aim=intercept(track,ship,at,line);
    // The ballistic table legitimately ends outside range. The route
    // still needs a continuous distance gradient to return to range.
    const margin=env.reach-(aim?Math.max(d,distance(ship,aim.hit)):d);
    const clear=aim&&margin>=0&&line.mainClear(ship,aim.hit);
    const a=signed((aim?.heading??bearing(ship,foe))-ship.h);
    const dt=at-previous;previous=at;
    let open=0;
    for(let i=0;i<mounts.length;i++){
      const m=mounts[i],bank=obs.bank[i];
      if(!bank.available)continue;
      const goal=destination(m,a,yaw[i]),rotation=m.rotationSpeedDegS*dt;
      yaw[i]+=clamp(goal-yaw[i],-rotation,rotation);
      if(!clear||!canBear(m,a))continue;
      const remaining=Math.max(bank.readyAt-obs.now-at,Math.abs(goal-yaw[i])/m.rotationSpeedDegS);
      // A steering posture may be useful before a reload completes,
      // without increasing the authority of that weapon measurement.
      open+=m.barrels*clamp(1-(remaining-.5)/Math.max(1.,m.reloadSeconds),0,1);
    }
    fraction+=w*open/total;
    full+=w*(open>=total-1e-6?1:0);
    let value=0;
    if(open){
      // At the extreme edge, even a short dodge can interrupt several
      // reloads. Prefer room for one rudder response with the guns still
      // in range. Never add that margin to the actual firing authority.
      const room=clamp(margin/(env.top*K*env.response),0,1);
      value=w*open/total*(.55+.45*gunOpportunity(aim,track,env,d))*(.75+.25*room);
      firing+=value;
    }
    const flight=aim?.flight||0;
    // A shot at the outer boundary needs room through the next reload,
    // plus enough of the turn to arrest outward motion.
    const keep=open?rangeReserve(track,ship,at,a,margin,env):0;
    const reward=(2.65*value+.75*w*(open>=total-1e-6))*
      retained(track.life,at+flight)*(.55+.45*keep);
    future+=reward;
    timeline.push({angle:a,open,flight,reward,margin});
    if(cache&&j<=4)cache.set(ship,{at,fraction,full,firing,possible,future,timeline:timeline.slice(),yaw:yaw.slice()});
  }
  return {fraction:fraction/possible,full:full/possible,firing:firing/possible,tr:track,timeline,future,
          score:(2.65*firing+.75*full)/possible};
}

function movementScore(planner,obs,tracks,env,nav,path,room,order,last,api){
  let risk=0,peak=0,maxCross=0,reserveLoss=0,minKm=Infinity,minResponseKm=Infinity;
  for(let j=1;j<samples.length;j++){
    const t=samples[j],p=path[t*2],w=weight[j];
    let q=obs.prefix?.risk.get(p);
    if(!q){q=fleetRisk(obs,tracks,p,t,env);obs.prefix?.risk.set(p,q);}
    const km=q.nearest;
    minKm=Math.min(minKm,km);
    risk+=w*q.loss;
    peak=Math.max(peak,q.loss);
    maxCross=Math.max(maxCross,q.cross);
    if(j===3||j===5||j===7){
      const response=responseRoom(planner,obs,p,q);
      if(response.room!=null)minResponseKm=Math.min(minResponseKm,response.room);
      reserveLoss+=response.loss/3;
    }
  }
  const end=path.at(-1);
  const {progress,alignment}=routeAdvance(obs.own,end,nav,api);
  let route=0;
  if(nav.reentry){
    // A radial station moves with the formation. Passing its former
    // coordinates must not punish a ship that catches its opponent.
    let deficit=0;
    for(let j=1;j<samples.length;j++){
      const t=samples[j],ship=path[t*2],contact=nav.nearby.at(t);
      const aim=intercept(nav.nearby,ship,t,obs.lineOfFire)?.hit??contact;
      const missing=Math.max(0,distance(ship,contact)-env.reach,distance(ship,aim)-env.reach);
      deficit+=missing*weight[j];
      if(j===samples.length-1)deficit+=missing;
    }
    route=-deficit;
  }else if(nav.promote){
    let advance=0;
    // Two paths reaching the same final point are not equivalent if
    // one repeatedly defers its first useful helm order to the next leg.
    for(let j=1;j<samples.length;j++){
      advance+=weight[j]*routeAdvance(obs.own,path[samples[j]*2],nav,api).progress;
    }
    route=(advance+progress+.5*alignment)*(nav.opening ? .68 : nav.detour ? 1.22 : .93);
  }
  let helmWork=0;
  for(let i=1;i<=16;i++)helmWork+=Math.abs(path[i].rudder-path[i-1].rudder);
  let turn=0;
  for(let i=1;i<path.length;i++)turn+=Math.abs(signed(path[i].h-path[i-1].h));
  const sustain=last?Math.abs(signed(order.heading-last.heading))/180.+.18*Math.abs(order.gear-last.gear):0;
  const speed=g=>g<0?-planner.model.motion.propulsion.max_reverse:env.top*g/4;
  // Changing an order during spool-up has a cost only if it actually
  // reverses the pending acceleration, not for ordinary course tracking.
  const interrupted=last&&Math.abs(order.gear-last.gear)>0?
    Math.max(0,-(speed(last.gear)-obs.own.speed)*(speed(order.gear)-obs.own.speed))/sq(env.top):0;
  const coastPenalty=Math.max(0,env.radius-room.nearest)/Math.max(.01,env.radius);
  const movement=route-.67*risk-.21*peak-1.08*reserveLoss-
    .32*turn/90.-.35*sustain-.55*coastPenalty-4*room.hits-.05*helmWork-.6*interrupted;
  return {movement,risk,peak,minKm,maxCross,progress,reserveLoss,minResponseKm};
}

function roundsInFlight(obs){
  const out=[];
  for(const pool of [obs.impacts,obs.otherGunfire]){
    if(!pool)continue;
    for(const group of pool.values())for(const p of group){
      if(p.eta>0&&p.eta<=18&&[p.x,p.n,p.ux,p.un].every(finite))out.push(p);
    }
  }
  return out;
}

function shellCost(rounds,path,hull){
  let total=0,contacts=0,peak=0;
  for(const p of rounds){
    const gap=passingGap(p,path,hull);
    // No armor model or aspect multiplier. Angle affects the actual
    // moving intersection only, including when a shell arrives end-on.
    const risk=gap===null?impactExposure([p],path[Math.min(path.length-1,Math.round(p.eta*2))],hull):
       gap<=0?1-.5*Math.exp(gap/.012):.5*Math.exp(-gap/.018);
    const value=risk*Math.sqrt((p.profile?.alpha||4000)/4000);
    total+=value;peak=Math.max(peak,value);
    contacts+=gap!=null&&gap<=0?1:0;
  }
  return {total,peak,contacts};
}

// A command sent for an observed volley survives navigation replans only
// while one of the very same projectiles is still in flight. The retained
// path is integrated anew from the actual pose and active telegraph.
function evade(planner,obs,api,tracks,env,base,previous=null){
  const rounds=roundsInFlight(obs);
  if(!rounds.length)return null;
  const hull=impactHull(planner.model.ownParameterId,planner.torpedoHull);
  const origin=shellCost(rounds,base.path,hull);
  const last=Math.max(...rounds.map(p=>p.eta));
  const report={rounds:rounds.length,remaining:last,baseline:origin,selected:false};
  const keep=remainingResponse(previous,obs,rounds);
  if(origin.total<.025&&!keep)return {report};
  const duration=step*Math.ceil((last+env.response+4)/step);
  const finish=base.path[duration*2];
  const baseline=fleetRisk(obs,tracks,finish,duration,env);
  const normal=planner.command(obs.own,obs.enemies,base.order,obs.now,obs.applied);
  const reference=base.path.slice(0,1+duration*2);
  const limit=standOff(tracks,reference,0,env);
  const subject=base.focus&&!base.auxiliaryFire?base.focus.tr:null;
  const lanes=tracks.filter(tr=>tr.large&&live(tr.e)&&
      distance(tr.e,obs.own)<env.reach+2*env.top*K*duration&&retained(tr.life,duration)>0);
  const normalReturn=returnSeconds(lanes,finish,duration,env);
  const normalTime=subject?opportunity(obs,planner,subject,reference,env,api.line).fraction:0;
  const choices=[];
  let held=null;
  function collect(phase,retained){
    const path=pathFor(planner,obs,base.order,duration,phase);
    const hit=shellCost(rounds,path,hull);
    if(hit.contacts>origin.contacts||hit.total>origin.total-(retained?0:.012))return;
    const room=admissible(path,obs,api,planner,base.room);
    if(!room)return;
    const guard=standOff(tracks,path,0,env);
    if(guard.newContacts>limit.newContacts||guard.blocked>limit.blocked)return;
    const end=path.at(-1),relief=origin.total-hit.total;
    const danger=fleetRisk(obs,tracks,end,duration,env);
    const extra=Math.max(0,danger.loss-baseline.loss);
    const heading=Math.abs(signed(end.h-finish.h));
    const loss=subject?Math.max(0,normalTime-opportunity(obs,planner,subject,path,env,api.line).fraction):0;
    const disruption=effort(phase,normal)+.5*distance(end,finish)+heading/45.+.9*loss+.65*extra+
      Math.max(0,guard.loss-limit.loss);
    const benefit=relief-.32*disruption;
    if(!retained&&benefit<=0&&!(origin.contacts&&!hit.contacts))return;
    const extraSeconds=Math.max(0,returnSeconds(lanes,end,duration,env)-normalReturn);
    const row={phase,path,hit,disruption,benefit,retained,extraSeconds};
    if(retained)held=row;
    else choices.push(row);
  }
  if(keep)collect(keep,true);
  searchPrograms(obs,env,normal,rounds,collect,{multi:origin.contacts>0||origin.peak>.25});
  if(!choices.length&&!held)return {report};
  // The recorded steering interval is a full integration step. Compare
  // leading proposals against an equally delayed nominal course, including
  // the cost of reversing a command that has already started moving.
  const delayed=pathFor(planner,obs,base.order,duration,null,true);
  const refLate=shellCost(rounds,delayed,hull);
  const timing=timingCost(rounds,reference,hull,origin);
  const exposed=origin.contacts>0||refLate.contacts>0;
  choices.sort((a,b)=>b.benefit-a.benefit);
  const shortlist=choices.slice(0,8);
  if(exposed){
    // The path with the most spare room may need more rudder or braking
    // than the minimum-effort solutions. Always recheck that alternative.
    const safest=choices.filter(v=>!v.hit.contacts).sort((a,b)=>a.hit.total-b.hit.total);
    for(const item of safest.slice(0,4))if(!shortlist.includes(item))shortlist.push(item);
    // Keep the least disruptive clear route in contention even when
    // other candidates miss the salvo by a much wider margin.
    const nearest=safest.reduce((best,item)=>!best||
      item.extraSeconds+item.disruption<best.extraSeconds+best.disruption?item:best,null);
    if(nearest&&!shortlist.includes(nearest))shortlist.push(nearest);
  }
  if(held)shortlist.push(held);
  let best=null;
  for(const item of shortlist){
    const later=pathFor(planner,obs,base.order,duration,item.phase,true);
    const delayedHit=shellCost(rounds,later,hull);
    if(!admissible(later,obs,api,planner,base.room))continue;
    const lateGuard=standOff(tracks,later,0,env);
    const lateLimit=base.lateWindow??=standOff(tracks,delayed,0,env);
    if(lateGuard.newContacts>lateLimit.newContacts||lateGuard.blocked>lateLimit.blocked)continue;
    const check=timingCost(rounds,item.path,hull,item.hit);
    const relief=timing.total-check.total;
    const late=refLate.total-delayedHit.total;
    const stable=.7*relief+.3*late;
    item.clear=exposed&&stable>0&&check.clear&&!delayedHit.contacts&&
      timingCost(rounds,later,hull,delayedHit).clear;
    item.robust=stable;
    item.benefit=stable-.32*item.disruption;
    // A new heading/gear must improve the *remaining* flight by more
    // than the response uncertainty of the latched helm and telegraph.
    if(held&&item!==held){
      const change=Math.abs(item.phase.rudder-keep.rudder)/4+Math.abs(item.phase.gear-keep.gear)/5;
      item.benefit-=change*Math.min(1,env.response/last)*origin.peak*.3;
    }
    if(item.retained&&stable>=0)item.benefit=stable;
    if(item.clear||item.benefit>0){
      const returnDelay=.7*item.extraSeconds+.3*Math.max(0,
        returnSeconds(lanes,later.at(-1),duration,env)-returnSeconds(lanes,delayed.at(-1),duration,env));
      item.returnDelay=returnDelay;
      // First preserve a safe miss under both actuator timings. Within
      // that group compare the lost gun cycles, including a held pulse.
      item.rank=item.benefit-(item.clear?returnDelay/Math.max(1,env.cycle):0);
      if(!best||(item.clear!==best.clear?item.clear:item.rank>best.rank))best=item;
    }
  }
  if(!best)return {report};
  report.selected=true;
  report.retained=best.retained;
  report.clearInTimingSamples=best.clear;
  report.improvement=best.robust;
  report.returnDelay=best.returnDelay;
  report.rejoinHeading=base.order.heading;
  report.rejoinGear=base.order.gear;
  report.projected=best.hit;report.input=best.phase;report.cost=best.disruption;
  const carry=remember(best.phase,obs,rounds);
  return {...best,report,carry};
}

function timingCost(rounds,path,hull,central){
  let sum=central.total,clear=central.contacts===0;
  for(const p of rounds){
    if(!p.descending){clear=false;continue;}
    const weight=Math.sqrt((p.profile?.alpha||4000)/4000);
    const risk=d=>d<=0?1-.5*Math.exp(d/.012):.5*Math.exp(-d/.018);
    const centre=passingGap(p,path,hull);
    const before=sweepRay(p,path,hull,-.25).gap,after=sweepRay(p,path,hull,.25).gap;
    if(!(before>0&&after>0&&centre>0))clear=false;
    sum+=weight*(risk(before)+risk(after)-2*risk(centre))*.25;
  }
  return {total:sum,clear};
}

class OpenWaterGunnery {
  constructor(){
    this.plan=null;
    this.dodge=null;
    this.arcKey=null;
    this.arcs=null;
  }
  decide(director,obs,api){
    const planner=director.planner,model=planner.model;
    obs={...obs,prefix:{rollout:new RolloutMemo(step),risk:new WeakMap(),response:new WeakMap()}};
    const key=obs.bank.map(x=>+x.available).join('');
    if(this.arcKey!==key){
      this.arcs=gunWindows(model,obs.bank);
      this.arcKey=key;
    }
    planner.lastObservedNow=obs.now;
    if(planner.swingCache.size>3000)planner.swingCache.clear();
    const tracks=obs.enemies.filter(e=>e.active&&(big(e)||kind(e)==='Destroyer')&&
        (live(e)||(e.lastSeenAge||0)<15)).map(e=>({...makeTrack(e,api.predict),origin:obs.own}));
    const env=envelopeFor(obs,model,tracks);
    const group=bearingMass(obs,tracks,env);
    const contacts=gunTargets(obs,tracks,api.line,env,planner);
    const preferred=contacts.filter(c=>!c.supplemental);
    const returning=tracks.some(tr=>tr.large&&live(tr.e));
    // A distant destroyer can be fired on at our real range. When coming
    // back to larger ships it gets the guns only, never the route.
    const targets=preferred.length||returning?preferred:contacts;
    const future=followUps(tracks,targets,obs,env,director.contactHealth);
    const encounter=closePass.admit(obs,model,targets,api);
    const station=encounter?null:nextStation(tracks,targets,future,obs,env,api);
    const outer=encounter?tracks.filter(k=>k!==encounter.tr):tracks;
    const nav=planRoute(obs,tracks,env,group,targets,api,this.opening);
    this.opening=nav.opening?{id:nav.opening.id,point:nav.opening.point}:null;
    const prospective=!targets.length?tracks.filter(tr=>live(tr.e)&&(!returning||tr.large)&&
        distance(tr.e,obs.own)<env.reach+44*K*(env.top+Math.abs(tr.e.speed||0))).
        sort((a,b)=>distance(a.e,obs.own)-distance(b.e,obs.own)).slice(0,3):[];
    const here=fleetRisk(obs,tracks,obs.own,0,env);
    const last=advancePlan(this.plan,obs.now);
    const offers=candidates(obs,nav,targets,group,this.arcs,env,last);
    if(targets.length)addFollowingCourses(offers,obs.own,future,this.arcs);
    if(station)offers.push({mode:'heading',side:1,target:null,gear:4,heading:bearing(obs.own,station.waypoint)});
    if(encounter)closePass.addPassOrders(encounter,offers);
    const horizon=samples.at(-1);
    if(targets.length||prospective.length)
      addTransitions(planner,obs,tracks,nav,env,this.arcs,last,offers,pathFor,horizon);
    const shore=api.field?director.shoreRelease.observeField(obs,api.field):
      director.shoreRelease.observe(obs,director.map.obstacles||[]);
    let best=null,count=0;
    const ranked=[],paths=[];
    // Choose a firing opportunity on each candidate path. The physical
    // price of that path was computed before selecting its recipient.
    if(!shore)for(const order of offers){
      const path=pathFor(planner,obs,order,samples.at(-1));
      const room=admissible(path,obs,api,planner);
      if(!room)continue;
      const pass=encounter&&closePass.passWindow(encounter,path,api);
      // Waive the recovery cost only for the contact with a reachable
      // launch window. A different flank does not inherit its exception.
      const guard=standOff(pass?outer:tracks,path,0,env);
      paths.push({order,path,room,guard,pass});
    }
    // Physical torpedo tracks and terrain keep priority. Compare the
    // complete courses, including the scheduled turn/acceleration,
    // before excluding a preventable violation by a still-loaded ship.
    const safeOrder=(a,b)=>a.room.hits-b.room.hits||
      a.guard.newContacts-b.guard.newContacts||a.guard.blocked-b.guard.blocked;
    paths.sort(safeOrder);
    for(const candidate of paths){
      if(safeOrder(candidate,paths[0]))break;
      const {order,path,room,guard,pass}=candidate;
      const position=movementScore(planner,obs,tracks,env,nav,path,room,order,last,api);
      position.movement-=guard.loss;
      position.standOff=guard;
      let fire=-Infinity,focus=null,access=null,change=null;
      const nowTargets=pass?[encounter.target]:targets;
      const reviews=nowTargets.map(q=>opportunity(obs,planner,q.tr,path,env,api.line));
      if(!pass&&nowTargets.length&&this.arcs.possible){
        for(const tr of future)reviews.push(opportunity(obs,planner,tr,path,env,api.line));
      }
      for(let i=0;i<nowTargets.length;i++){
        const target=nowTargets[i],projected=reviews[i];
        const link=pass||!this.arcs.possible?{score:projected.score}:fireWindow(projected,reviews,env);
        const value=link.score+1.10*target.utility-(link.debt||0);
        if(value>fire){fire=value;focus=target;access=projected;change=link.change;}
      }
      if(!focus)fire=0;
      if(station){
        const transfer=stationCost(station,obs.own,path.at(-1),env,api);
        position.movement-=transfer.loss;
        position.pursuit=transfer;
      }
      if(change)position.handoff=change;
      // Score prospective fire without granting any weapon order
      // until the current target is observed inside its actual window.
      let openingValue=0;
      for(const candidate of prospective){
        const next=opportunity(obs,planner,candidate,path,env,api.line);
        openingValue=Math.max(openingValue,next.score);
      }
      count++;
      const score=position.movement+fire+openingValue+(pass?.value||0);
      ranked.push({score,position,path,room,order,focus,access,openingValue,pass});
    }
    ranked.sort((a,b)=>b.score-a.score);
    const exits=new WeakMap();
    for(const row of ranked){
      if(best&&row.score<=best.score)break;
      const end=row.path.at(-1);
      let exit=exits.get(end);
      if(!exit){
        exit=exitCost(planner,obs,row.pass?outer:tracks,env,api,row,horizon);
        exits.set(end,exit);
      }
      row.score-=exit.loss;
      row.position.exit=exit;
      if(!best||row.score>best.score)best=row;
    }
    // A stuck hull still uses the common reverse/source-bound safety
    // path. Never replace an unavailable water route with a blind charge.
    if(!best){
      const gear=shore&&!shore.relapse_stop?-1:0;
      const order={mode:'heading',heading:obs.own.h,gear,side:1,target:null};
      if(shore)order.releaseRudder=obs.applied.rudder;
      const path=pathFor(planner,obs,order,samples.at(-1));
      best={path,order,room:{hits:0},position:{risk:here.loss,peak:here.loss,maxCross:here.cross,
          minKm:here.nearest},focus:targets[0]||null,access:null};
    }
    if(!best.focus&&contacts.length){
      const candidate=contacts[0];
      best.focus=candidate;
      best.access=opportunity(obs,planner,candidate.tr,best.path,env,api.line);
      best.auxiliaryFire=true;
    }
    const focus=best.focus;
    const side=best.pass?encounter.q.side:(focus?Math.sign(focus.rel)||obs.commitment?.side||1:obs.commitment?.side||1);
    const target=focus?.tr.e.id??null;
    const {next,...first}=best.order;
    const combo={...first,target,side};
    const posture=focus?Math.abs(signed(focus.aim.heading-combo.heading)):null;
    const mode=posture==null?'transit':posture>100?'kite':posture<80?'pursue':'parallel';
    this.plan=count?{...best.order,clock:obs.now}:null;
    const response=count?evade(planner,obs,api,tracks,env,best,this.dodge):null;
    this.dodge=response?.carry??null;
    const strategy={
      mode:'open_water_gunnery',phase:mode,goal:nav.goal,target,
      navigation:{destination:nav.point,waypoint:nav.waypoint,reachable:nav.reachable,detour:nav.detour},
      openingFlank:group,
      navigationGuard:shore||{reason:count?'verified_open_water_path':'no_clear_open_water_path'},
      openWater:{reference:nav.nearby?.e.id??null,
        range:{reach:env.reach,response:env.response,reaction:env.reaction,top:env.top},
        position:best.position,
        currentPressure:here,gunWindows:this.arcs,fullBankFraction:best.access?.full??0,
        barrelTime:best.access?.fraction??0,targetAimAngle:posture,
        firingCandidates:contacts.map(t=>t.tr.e.id),nominalHeading:combo.heading,nominalGear:combo.gear,
        nominalTarget:target,clearOffers:count,destroyerPriorityKm:DD_PRIORITY_KM,
        supplementalTarget:focus?.supplemental?target:null,
        nextContact:best.position.handoff??null,
        transition:next??null,waterOffers:paths.length,standOffKm:STAND_OFF_KM,
        quiet:tracks.filter(k=>quietUntil(k)>0).map(k=>({id:k.e.id,seconds:quietUntil(k)})),
        projectedOpening:best.openingValue??0,openingStation:nav.opening?.point??null},
      // Same replay key and time-bound review as the surface fleet. Never
      // attach raw, unbound input or a second array of projectile tracks.
      salvoObservation:obs.salvoReview?{state:'observed',...obs.salvoReview}:
        obs.salvoObservation?{state:obs.salvoObservation.state==='observed'?'unavailable':obs.salvoObservation.state,
          reason:obs.salvoObservation.reason??'unbound_salvo_snapshot'}:null
    };
    if(best.pass){
      strategy.closeEncounter={target,side,window:best.pass};
      strategy.torpedoAttackCandidates=[target];
      strategy.goal='close_torpedo_counterattack';
    }
    if(response)strategy.shortManeuver=response.report;
    const picked={combo,strategy,alternativeCount:offers.length,reason:nav.goal,changed:target!==obs.commitment?.target,
      forecast:{peak:best.position.peak,risk:best.position.risk,opportunity:best.access?.firing??0},
      execute:false,weaponReleaseAuthorized:false};
    if(count&&!response?.phase)picked.salvoPreview=best.path.slice(0,35);
    if(response?.phase){
      picked.steeringCombo=pulseOrder(combo,response.phase,combo.heading);
      picked.salvoPreview=response.path.length>=35?response.path.slice(0,35):
        pathFor(planner,obs,best.order,17,response.phase);
    }
    director.attachIntent(obs,picked);
    return picked;
  }
}

module.exports={OpenWaterGunnery,DD_PRIORITY_KM,legalContact,gunWindows,makeTrack,fleetRisk,envelopeFor,
  gunTargets,pathFor,opportunity,shellCost,roundsInFlight,responseRoom,evade};
