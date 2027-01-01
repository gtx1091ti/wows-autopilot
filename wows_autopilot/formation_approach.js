'use strict';
// A public lane describes water the other team can approach through.
// Nothing in this file creates an enemy, a reload or a shot authorization.
const {axis,signed,bearing,wrap,distance,K,canBear}=require('./sustained_tactics.js');
const {interruptsManeuver,unresolvedNearby}=require('./torpedo_course.js');
const {coastalTraffic}=require('./engagement_course.js');
const {isolatedForecast}=require('./engagement_space.js');
const rad=Math.PI/180,clamp=(v,lo=0,hi=1)=>Math.min(hi,Math.max(lo,v));
const moved=(p,h,d)=>({x:p.x+Math.sin(h*rad)*d,n:p.n+Math.cos(h*rad)*d});
const along=(a,b,f)=>(b.x-a.x)*f.x+(b.n-a.n)*f.n;

// An off-lane sighting can change fire allocation without invalidating
// the route to cover. Only keep an existing leg when it takes us farther
// away and there is still room to review before either battery can fire.
function outsideApproach(obs,line,model,follow){
  if(!follow?.point||!line?.belongs||obs.impacts?.size||line.engaged?.size||
     line.homeDefense?.returning)return false;
  const left=new Set(line.seen);
  const helm=1/model.motion?.rudder_rate_per_second;
  if(!(Number.isFinite(helm)&&helm>0&&obs.mainRangeKm>0))return false;
  for(const e of obs.enemies||[]){
    if(!e.active||line.belongs(e))return false;
    const speed=e.profile?.maxSpeed,reach=e.profile?.range;
    if(!(speed>0&&reach>0&&Number.isFinite(e.x+e.n)))return false;
    const now=distance(obs.own,e),later=distance(follow.point,e);
    const stale=e.visible===false?e.lastSeenAge:0;
    if(!(later>now&&stale>=0&&now-speed*K*(helm+stale)>Math.max(reach,obs.mainRangeKm)))return false;
    left.delete(e.id);
  }
  return left.size===0;
}
function allowed(obs,director,router,follow=null){
  const line=director.line;
  return director.model?.combatProfile?.solver==='secondary_surface'&&line?.lanes?.length===3&&
    line.current===1&&!line.sunk?.size&&!line.visited&&!line.cleared&&
    !obs.impacts?.size&&((!line.seen?.size&&!obs.enemies?.some(q=>q.active))||outsideApproach(obs,line,director.model,follow))&&
    obs.allies?.length>0&&!obs.terminalDestination&&!obs.terminalThreat&&
    !obs.offlineTransitGoal&&!obs.grounded&&!obs.own.obstructed&&!obs.executionFeedback?.collision&&
    !director.clearanceRecovery&&!interruptsManeuver(obs)&&!unresolvedNearby(obs)&&
    obs.secondaryRangeKnown&&obs.lineOfFire?.arc&&obs.lineOfFire.mainClear&&obs.lineOfFire.secondaryClear&&
    router?.field?.capsule&&router.clearance&&router.segment&&director.planner?.advance&&
    director.planner.torpedoHull&&director.model.motion?.turning_radius_km>0&&
    director.model.motion?.propulsion?.max_forward>0&&director.model.mounts?.length;
}

// Use broad, independent bands. Nearer screens do not travel at the
// same pace as the battleships. Slow the template in the objective
// waters instead of blindly extrapolating ships across the entire map.
function fronts(s,t){
  const {range:r,line,depth,router,edge}=s,anchor=line.lanes[1];
  const key=Math.round(t/4);
  if(s.samples.has(key))return s.samples.get(key);
  const bands=[];
  for(const [kn,floor,half] of [[26,.24,.21],[34,.11,.14]]){
    const m=Math.max(r*floor,depth-Math.max(0,key*4-20)*kn*K);
    for(const [i,cap]of line.lanes.entries()){
      const points=[];
      const x=line.offset(cap)-line.offset(anchor);
      for(const [da,df]of [[0,0],[-1,-1],[1,-1],[-1,1],[1,1]]){
        const side=x+da*half*r,z=m+df*r*.12;
        const p={x:anchor.x+side*line.across.x+z*line.forward.x,
          n:anchor.n+side*line.across.n+z*line.forward.n};
        if(router.clearance(p)>=edge)points.push(p);
      }
      if(points.length)bands.push({lane:i,heavy:kn===26,points});
    }
  }
  s.samples.set(key,bands);
  return bands;
}

// Score the relation with every accessible flank BEFORE taking the
// best shooting opportunity. The same bearing may protect both the
// bow and the stern. Opposite groups can still close the space between.
function survey(s,o,t){
  const {obs,range:r,line,model}=s,fire=obs.lineOfFire;
  const pressure=[],guns=[0,0,0],main=[0,0,0];
  let trapped=0,load=0,breach=0,covered=0;
  for(const b of fronts(s,t)){
    let gun=0,battery=0,force=0,x=0,y=0;
    const weight=1/b.points.length;
    for(const p of b.points){
      const d=distance(o,p),bearingDeg=bearing(o,p),rel=signed(bearingDeg-o.h);
      const side=axis(rel);
      if(d<=obs.mainRangeKm&&fire.mainClear(o,p)){
        const usable=model.mounts.filter(m=>canBear(m,rel)).length/model.mounts.length;
        battery+=weight*usable;
        if(d<=r&&fire.secondaryClear(o,p))gun+=weight*clamp((side-7)/22)*clamp((r-d)/(.2*r)+.55);
      }
      // The reverse proxy is used only for unsighted approach water.
      // Once a real enemy is visible its own ammo and fire clock apply.
      const limit=b.heavy?Math.max(18,r):r*1.15;
      if(d>limit)continue;
      if(!fire.mainClear(p,o)){covered+=weight;continue;}
      const near=clamp((limit-d)/(.6*limit));
      const w=(b.heavy?1:.62)*weight*near;
      force+=w;x+=w*Math.sin(bearingDeg*rad);y+=w*Math.cos(bearingDeg*rad);
      breach+=w*clamp((side-32)/38);
      trapped+=w*clamp((.54*r-d)/(.27*r));
    }
    guns[b.lane]=Math.max(guns[b.lane],gun);
    main[b.lane]=Math.max(main[b.lane],battery);
    if(!force)continue;
    load+=force;
    pressure.push({force,lane:b.lane,bearing:Math.atan2(x,y)/rad});
  }
  let divided=0;
  for(let i=0;i<pressure.length;i++)for(let j=0;j<i;j++){
    const a=pressure[i],b=pressure[j];
    if(a.lane===b.lane)continue;
    const spread=Math.abs(signed(a.bearing-b.bearing));
    divided+=Math.min(a.force,b.force)*clamp((spread-28)/56);
  }
  const primary=Math.max(...main),secondary=Math.max(...guns);
  const crowd=Math.max(0,load-1);
  const value=1.10*secondary+.55*primary-.27*breach-.37*divided-.30*crowd-.7*trapped;
  return {value,primary,secondary,divided,breach,load,trapped,covered,lanes:guns};
}

// Compare occupancy at the same time, not just the overlap of two
// lateral projections of the spawn. The centre of a possible crossing
// is much more uncertain than the observed neighbours in the first
// few seconds. The latter still pass the full immediate safety check.
function formationTraffic(s,poses,delay=0){
  const {obs,radius}=s;
  let risk=0;
  for(const other of obs.allies){
    if(other.active===false)continue;
    if(!Number.isFinite(other.x+other.n+other.h+other.vx+other.vn))return Infinity;
    const speed=Math.hypot(other.vx,other.vn),h=other.h*rad;
    const ux=Math.sin(h),un=Math.cos(h);
    const reach=radius+(s.director.planner.torpedoHull?.axis||0);
    for(const cruise of [22*K,32*K,42*K]){
      let clearance=Infinity;
      for(let i=0;i<poses.length;i+=3){
        const [x,n]=poses[i],t=delay+i*.5;
        // Integrate the launch from rest (or current speed) instead
        // of granting either ship full speed at the first sample.
        const travel=cruise*t+(speed-cruise)*17*(1-Math.exp(-t/17));
        const d=Math.hypot(x-other.x-travel*ux,n-other.n-travel*un);
        if(t<=16&&d<reach*.7)return Infinity;
        clearance=Math.min(clearance,d);
      }
      risk+=clamp(1-clearance/(2*reach))**2/3;
    }
  }
  return risk;
}
function pathTo(s,point,prev,lag=0){
  const {obs,director,edge,router}=s,planner=director.planner;
  let ship=prev?.ship||obs.own;
  const controls=prev?{...prev.controls}:{...obs.applied,navigationWait:Math.max(lag,obs.applied.navigationWait||0)};
  const poses=[[ship.x,ship.n,ship.h]];
  const order={mode:'heading',heading:bearing(ship,point),gear:4};
  const limit=2*Math.min(216,Math.ceil(1.4*distance(ship,point)/s.speed+30));
  let t=prev?.t||0;
  for(let j=0;j<limit&&distance(ship,point)>1.5;j++){
    order.heading=bearing(ship,point);
    ship=planner.advance(ship,controls,[],order,.5,planner.motion,obs.now+t);
    poses.push([ship.x,ship.n,ship.h]);
    t+=.5;
  }
  if(distance(ship,point)>1.5||!Number.isFinite(ship.x+ship.n+ship.h+ship.speed))return null;
  const clear=Math.min(...router.field.capsule(poses));
  if(!(clear>=edge))return null;
  // Nearby allies are verified now and on every execution pass. Do
  // not extrapolate an ally's spawn orientation for three minutes.
  if(!prev&&!coastalTraffic(obs,poses.slice(0,33),director.map,router.trackingKm,planner.torpedoHull))return null;
  const traffic=formationTraffic(s,poses,prev?.t||0);
  if(!Number.isFinite(traffic))return null;
  return {ship,controls,t,clear,traffic};
}

function settings(obs,director,router,depth){
  const {line,model}=director;
  const range=Math.min(obs.secondaryRangeKm,obs.sustainedSecondaryRangeKm||Infinity);
  const radius=model.motion.turning_radius_km,speed=model.motion.propulsion.max_forward*K;
  const edge=Math.max(router.trackingKm,router.margin);
  if(!(range>0&&radius>0&&speed>0&&edge>0&&depth>0))return null;
  return {line,model,range,radius,speed,edge,depth,samples:new Map(),obs,director,router};
}

function corridors(s,start,point){
  const {line,router,radius:r,range,edge,speed}=s;
  const stem=point||start.ship;
  const forward=line.forward,theta=Math.atan2(forward.x,forward.n)/rad;
  const side=Math.sign(line.offset(stem)-line.offset(line.lanes[1]))||1;
  const sign=Math.sign(forward.n*line.across.x-forward.x*line.across.n)*side;
  const ahead=along(stem,line.lanes[1],forward);
  const length=clamp(ahead-.22*range,4*r,.52*range);
  const out=[];
  const swept=Math.max(router.manoeuvreKm||0,edge);
  for(const delta of [-55,-40,-25,-12,0,12,25,40,55,70]){
    const h=wrap(theta+sign*delta);
    if(Math.abs(signed(h-start.ship.h))>77)continue;
    const end=moved(stem,h,length),course=bearing(start.ship,end);
    if(router.clearance(end)<r+swept||!router.segment(start.ship,end,swept))continue;
    const wings=[-62,-32,0,32,62].filter(v=>router.segment(end,moved(end,course+v,3*r),swept));
    if(wings.length<2)continue;
    const t=start.t+distance(start.ship,end)/speed;
    const centre=survey(s,{...end,h:course},t);
    if(centre.primary<.25||centre.secondary<=0)continue;
    const into=moved(end,course,2*r);
    if(!router.segment(end,into,swept))continue;
    const future=survey(s,{...into,h:course},t+2*r/speed);
    const w=distance(start.ship,end);
    const mid=survey(s,{...moved(start.ship,course,.5*w),h:course},start.t+.5*w/speed);
    // Sight of several bands is useful for one salvo, but openness
    // on diverging bearings during the next turn consumes that same
    // firing position. Charge the period of coincident pressure, not
    // the mere fact that another lane or a nearby ally exists.
    const overlap=Math.max(centre.divided,future.divided);
    const congestion=Math.max(centre.trapped,future.trapped);
    const yaw=Math.abs(signed(bearing(end,line.lanes[1])-course));
    const regain=Math.max(0,yaw-90)*rad*r/(speed*.78);
    const cycle=Math.max(...s.model.mounts.map(m=>m.reloadSeconds||m.reload||0));
    const returnCost=regain/Math.max(cycle,2*r/speed);
    const score=.48*centre.value+.37*future.value+.30*mid.value+.04*wings.length-
      .0018*Math.abs(signed(course-start.ship.h))-.44*overlap-.36*congestion-.74*returnCost;
    out.push({point:end,heading:course,centre,future,mid,score});
  }
  return out.sort((a,b)=>b.score-a.score);
}
const summary=v=>({primary:v.primary,secondary:v.secondary,pressure:v.load,pincer:v.divided,
  openSide:v.breach,crowding:v.trapped,screened:v.covered});
function legReport(row){
  return {heading:row.heading,seconds:row.eta,room:row.room,value:row.score,
    arrival:summary(row.entry),intermediate:summary(row.mid),entry:summary(row.centre),exit:summary(row.future)};
}

// The covered route can round one island before it reaches the first
// station. Do not price that station as a straight line through land.
// Use a swept reference for comparison only. The ordinary router remains
// responsible for the actual waypoint on the inside route.
function routedReference(s,prior){
  if(prior.kind!=='covered_entry'||prior.direct!==false)return null;
  const from=s.obs.own,to=prior.point;
  const route=s.router.route?.(from,to);
  if(!route?.reachable||route.clearanceRecovery||route.projectedDestination||
      route.points?.length!==2||distance(route.points[1],to)>.01)return null;
  const via=route.points[0],incoming=bearing(from,via);
  const bend=signed(bearing(via,to)-incoming);
  const outside=incoming+bend/2-Math.sign(bend)*90;
  for(const width of [0,.5,1,1.5]){
    const corner=moved(via,outside,s.radius*width);
    const start=pathTo(s,corner);
    if(!start)continue;
    const end=pathTo(s,to,start);
    if(!end)continue;
    const late=pathTo(s,corner,null,.5);
    if(!late||!pathTo(s,to,late))continue;
    return {...end,traffic:start.traffic+end.traffic,clear:Math.min(start.clear,end.clear),routed:true};
  }
  return null;
}

function approachChoices(s,prior){
  const {line,router,radius:r,range,edge,obs,depth}=s;
  const stem=obs.own,u=line.forward,theta=Math.atan2(u.x,u.n)/rad;
  const length=clamp(distance(stem,prior.point),.7*range,.84*range);
  const options=[],ref=prior.point;
  const sample=(point,original)=>{
    const h=bearing(stem,point);
    if(!original){
      const delta=Math.abs(signed(h-stem.h));
      if(delta>70||!router.segment(stem,point,Math.max(edge,router.manoeuvreKm||0))||
         router.clearance(point)<r+edge||along(stem,point,u)<2*r||
         Math.abs(signed(h-bearing(stem,ref)))<4)return;
    }
    const start=original&&prior.direct===false?routedReference(s,prior):pathTo(s,point);
    if(!start)return;
    const entry=survey(s,start.ship,start.t);
    for(const choice of corridors(s,start,point).slice(0,2)){
      const finish=pathTo(s,choice.point,start);
      if(!finish||finish.ship.speed<s.speed/K*.42)continue;
      const traffic=start.traffic+finish.traffic;
      // A perfect exit across the map does not repay a silent reload
      // on the way there. Crossing the centre also consumes movement
      // budget when an outlet on this shoulder is already available.
      const lateral=line.offset(stem)-line.offset(line.lanes[1]);
      const farSide=lateral*(line.offset(point)-line.offset(line.lanes[1]))<0;
      const progress=along(stem,point,u);
      const extra=Math.max(0,distance(stem,point)-progress);
      // Prefer an early firing line over borrowing a second bank that
      // only becomes available between converging enemy directions.
      const reliable=entry.primary-Math.max(choice.centre.divided,choice.future.divided);
      const score=choice.score+.32*entry.value+.5*reliable-.004*Math.max(0,finish.t-1.2*depth/s.speed)-
        .48*traffic-.58*extra/range-(farSide ? .27*clamp(Math.abs(lateral)/r) : 0)-
        .96*Math.max(0,.5-entry.primary);
      options.push({...choice,entry,score,traffic,heading:h,leg:point,original,routed:!!start.routed,eta:finish.t,
        room:Math.min(start.clear,finish.clear)});
      break;
    }
  };
  sample(ref,true);
  for(const a of [0,20,30,36,44,55,65])for(const sign of a?[1,-1]:[1])sample(moved(stem,theta+a*sign,length),false);
  const route=options.find(q=>q.original);
  if(route&&route.future.divided>route.future.secondary&&route.future.trapped>route.centre.trapped){
    // All azimuths at a single distance can miss the same turning
    // window. Re-evaluate the promising shoulders one turn earlier;
    // this does not replace either of the two swept path checks.
    const shoulders=options.filter(q=>!q.original&&q.future.load<route.future.load&&q.score>route.score)
      .sort((a,b)=>b.score-a.score).slice(0,3);
    const sooner=Math.max(.7*range,length-2*r);
    if(length-sooner>edge)for(const q of shoulders){
      sample(moved(stem,q.heading,sooner),false);
      const inner=q.heading-Math.sign(signed(q.heading-theta))*Math.atan2(r,length)/rad;
      sample(moved(stem,inner,(length+sooner)/2),false);
    }
  }
  return options;
}
// Count usable firing positions, not the broadside area of a route
// which has already spent its next turn between two approaching groups.
// This is a comparison of public water corridors, never a hit probability.
const usable=(p,k)=>p[k]/(1+p.divided*p.trapped);
function screenedOutlet(ref,v){
  const a=ref.centre,b=ref.future,c=v.centre,d=v.future;
  if(!(b.divided>b.secondary&&b.divided>a.divided&&b.load>Math.max(1,a.load)&&
       b.trapped>a.trapped&&d.trapped<b.trapped&&d.load<b.load&&
       c.divided+d.divided<a.divided+b.divided&&v.score>ref.score))return false;
  if(!(c.primary>=.85*a.primary&&c.secondary>=.85*a.secondary&&d.primary>0&&d.secondary>0))return false;
  // If pressure is concentrated on one bearing it costs no extra sector.
  // Only simultaneous crossfire coupled with lost turning room discounts
  // it. Both branches use precisely the same two observations.
  return ['primary','secondary'].every(k=>usable(c,k)+usable(d,k)>=usable(a,k)+usable(b,k));
}
// A bend in the route to the original station is not evidence
// that the water beyond it is screened. Compare only two complete,
// reachable entries. Leave the inside route in charge on a trade-off.
function betterOutlet(ref,v){
  if(!ref?.routed||v.original||v.routed||!(v.score>ref.score&&v.eta<=ref.eta&&
      v.room>=ref.room&&v.traffic<=ref.traffic))return false;
  const a=ref.centre,b=ref.future,c=v.centre,d=v.future;
  if(!(c.divided<a.divided&&d.divided<b.divided&&c.trapped<=a.trapped&&
       d.trapped<=b.trapped&&c.load<=a.load&&d.load<=b.load))return false;
  return ['primary','secondary'].every(k=>c[k]>0&&d[k]>0&&c[k]+d[k]>=a[k]+b[k]);
}
// A lateral approach can already be shooting before reaching the
// second waypoint. Only waive the forward-distance preference when
// every sampled firing position retains access at lower pressure.
function workingTransit(s,ref,v){
  if(!ref||ref.routed||v.original||v.routed||!(v.score>ref.score&&v.room>=ref.room&&
     v.traffic<=ref.traffic&&v.entry.primary>=ref.entry.primary&&v.entry.secondary>=ref.entry.secondary))return false;
  const centre=s.line.offset(s.line.lanes[1]);
  if((s.line.offset(ref.leg)-centre)*(s.line.offset(v.leg)-centre)<0)return false;
  const exposure=pose=>pose.divided+pose.trapped;
  for(const kind of ['centre','future']){
    const a=ref[kind],b=v[kind];
    if(!(b.primary>=a.primary&&b.secondary>=a.secondary&&b.load<a.load&&exposure(b)<exposure(a)))return false;
  }
  return true;
}
// Even a clear tangent can carry us between two converging lines.
// Pressure may fall slightly while the remaining lines spread apart.
// Compare fire that survives the crossing, charging for transit time.
// Traffic is priced in each score after the independent hull checks.
function lateralOutlet(s,ref,v){
  if(!ref||ref.routed||v.routed||v.original||!(ref.eta>0&&v.eta>0&&v.score>ref.score&&
     v.score>0&&Number.isFinite(v.traffic)&&v.entry.primary>=ref.entry.primary))return false;
  const middle=s.line.offset(s.line.lanes[1]);
  if((s.line.offset(ref.leg)-middle)*(s.line.offset(v.leg)-middle)<0)return false;
  const a=ref.centre,b=ref.future;
  if(!(a.divided>a.secondary&&b.divided>b.secondary&&b.trapped>a.trapped&&Math.min(a.load,b.load)>1))return false;
  for(const at of ['centre','future']){
    const x=ref[at],y=v[at];
    if(!(y.trapped<x.trapped&&y.divided<x.divided&&y.load<x.load))return false;
    for(const k of ['primary','secondary']){
      if(!(y[k]>0&&usable(y,k)/v.eta>=usable(x,k)/ref.eta))return false;
    }
  }
  return true;
}
function planApproach(obs,director,router,prior){
  if(prior&&!['staging_flank','contact_station','covered_entry','inner_flank'].includes(prior.kind)||
    !allowed(obs,director,router))return prior;
  const line=director.line,depth=along(obs.own,line.lanes[1],line.forward);
  const s=settings(obs,director,router,depth);
  if(!s||depth<s.range*.8)return prior;
  return isolatedForecast(director.planner,()=>{
    // A clear centreline is not a firing plan. If the tangent search
    // supplied no entry, stop the comparison at first possible contact,
    // then compare the exits instead of steering straight to the cap.
    let entry=prior;
    if(!entry){
      const h=bearing(obs.own,line.lanes[1]);
      const intercept=(2*depth-s.range)*s.speed/(s.speed+34*K);
      const distanceToTurn=Math.min(s.range*.8,intercept);
      if(!(distanceToTurn>4*s.radius)||Math.abs(signed(h-obs.own.h))>65)return prior;
      entry={kind:'contact_station',point:moved(obs.own,h,distanceToTurn),lane:1,heading:h,side:1};
    }
    const options=approachChoices(s,entry);
    const reference=options.find(c=>c.original);
    const pinched=reference&&reference.future.divided>reference.future.secondary*.75&&
      reference.future.trapped>0&&reference.centre.secondary<reference.future.secondary;
    // A sheltered first waypoint was valued WITH its next firing leg.
    // Returning just the first waypoint made a second routing decision
    // at the mouth of the channel send the ship between the batteries.
    // Keep an indirect/water-route entry with the existing local router.
    const covered=entry.kind==='covered_entry';
    const tangent=entry.kind==='inner_flank';
    if(covered&&!reference)return prior;
    const split=covered&&
      reference.future.divided>reference.future.secondary&&
      reference.future.load>reference.centre.load;
    const rank=q=>q.score+(q.original&&!pinched&&!split ? .17 : 0);
    for(const v of options.sort((a,b)=>rank(b)-rank(a))){
      const lateral=(tangent||covered)&&lateralOutlet(s,reference,v);
      if(tangent&&!lateral)continue;
      if(v.routed)return prior;
      if(!v.original&&reference){
        const replacesBend=betterOutlet(reference,v);
        if(reference.routed&&!replacesBend)continue;
        if(covered&&!pinched&&!split&&!replacesBend&&!lateral)continue;
        const forward=along(obs.own,v.leg,line.forward),committed=along(obs.own,reference.leg,line.forward);
        const lostTime=(committed-forward)/s.speed;
        const saved=reference.centre.divided+reference.future.divided-v.centre.divided-v.future.divided;
        const continuous=lateral||(split&&screenedOutlet(reference,v))||(!covered&&workingTransit(s,reference,v));
        const improvement=continuous||replacesBend||(pinched&&v.future.trapped<.5*reference.future.trapped||
          split&&v.centre.divided<reference.centre.divided&&v.future.trapped<=reference.future.trapped+.05)&&
          v.future.divided<.5*reference.future.divided&&v.centre.secondary>=reference.centre.secondary&&
          v.future.load<reference.future.load;
        if(covered&&split&&!pinched&&!improvement)continue;
        if(!improvement&&(lostTime>Math.min(1,saved)*s.radius/s.speed*2||
           v.centre.trapped>reference.centre.trapped+.05||
           v.centre.load>reference.centre.load+.15))continue;
        if(!continuous&&(v.centre.secondary+v.future.secondary<.85*(reference.centre.secondary+reference.future.secondary)||
           v.centre.primary+v.future.primary<.85*(reference.centre.primary+reference.future.primary)||
           v.centre.divided+v.future.divided>reference.centre.divided+reference.future.divided+.05))continue;
      }
      if(!v.original&&!reference&&entry.kind!=='staging_flank'&&entry.kind!=='contact_station')continue;
      if((!prior||!v.original)&&v.score<.2)continue;
      const delayed=pathTo(s,v.leg,null,Math.max(.5,obs.controlLag||0));
      if(!delayed||!pathTo(s,v.point,delayed))continue;
      const end={point:v.point,heading:bearing(v.leg,v.point),lane:entry.lane,kind:'firing_approach',
        side:Math.sign(signed(bearing(v.point,line.lanes[1])-v.heading))||entry.side};
      const data={battle:obs.battleId,clock:obs.now,depth,reference:reference?legReport(reference):null,
        selected:legReport(v),traffic:v.traffic,tested:options.length,point:v.point,weaponReleaseAuthorized:false};
      const leg=v.original?entry:{point:v.leg,heading:v.heading,lane:entry.lane,
        side:Math.sign(signed(bearing(v.leg,line.lanes[1])-v.heading))||entry.side,kind:'staging_flank'};
      return {...leg,approachPlan:data,follow:end};
    }
    return prior;
  });
}

// A new contact changes how the next leg must be sailed. It does
// not make a terrain-screened position worthless. Retain only a
// geographical hypothesis while the unseen formation still matters.
function openingOutlet(obs,director,route){
  const plan=route?.approachPlan,follow=route?.kind==='firing_approach'?route:route?.follow;
  if(!plan?.reference?.entry||!plan.reference.exit||!plan.selected?.entry||!plan.selected.exit||
     !follow?.point||follow.kind!=='firing_approach'||
     !obs.battleId||plan.battle!==obs.battleId||obs.combatProfile?.solver!=='secondary_surface'||
     route.lane!==director.line?.current||route.lane!==1||
     obs.terminalDestination||obs.terminalThreat||obs.grounded||obs.own.obstructed||
     obs.engagementLine?.homeDefense?.returning)return null;
  const {selected:v,reference:r}=plan;
  const end=Math.min(plan.clock+v.seconds,follow.until??Infinity);
  if(!(obs.now>=plan.clock&&obs.now<end&&v.value>r.value&&v.entry.secondary>0&&v.exit.secondary>0))return null;
  const total=obs.engagementLine?.account?.rosterTotal;
  const unknown=obs.engagementLine?.account?.neverObserved;
  if(!(total>0&&unknown>0&&unknown<=total))return null;
  const sector=q=>q.entry.pincer+q.exit.pincer;
  const benefit=Math.min(sector(r)-sector(v),v.value-r.value);
  if(!(benefit>0))return null;
  const offset=signed(bearing(obs.own,follow.point)-follow.heading);
  if(!Number.isFinite(offset)||Math.abs(offset)>=90)return null;
  return {...follow,battle:obs.battleId,at:follow.at??plan.clock,until:end,uncertainty:unknown/total,
    advantage:benefit,weaponReleaseAuthorized:false};
}

function nextApproach(obs,director,router,leg){
  if(!leg?.follow||leg.completed||leg.lane!==director.line?.current||!allowed(obs,director,router,leg.follow))return null;
  const {clock,depth}=leg.approachPlan,age=obs.now-clock;
  const s=settings(obs,director,router,depth);
  if(!s||!(age>0&&age<2*depth/s.speed))return null;
  const p=leg.follow.point;
  if(!router.segment(obs.own,p,s.edge))return null;
  return isolatedForecast(director.planner,()=>{
    const good=pathTo(s,p),late=pathTo(s,p,null,Math.max(.5,obs.controlLag||0));
    if(!good||!late)return null;
    const position=survey(s,{...p,h:good.ship.h},age+good.t);
    if(position.secondary<=0||position.primary<=0)return null;
    return {...leg.follow,approachPlan:leg.approachPlan,heading:bearing(obs.own,p),room:Math.min(good.clear,late.clear),
      battle:obs.battleId,at:obs.now,until:obs.now+Math.max(good.t,late.t),
      projected:summary(position)};
  });
}
module.exports={fronts,settings,survey,formationTraffic,pathTo,corridors,approachChoices,planApproach,nextApproach,openingOutlet,
  outsideApproach,routedReference,screenedOutlet,betterOutlet,workingTransit,lateralOutlet};
