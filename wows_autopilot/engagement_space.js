'use strict';
const revision=require('./client_revision');
// Receding-horizon comparison of firing stations. This layer never sets a
// weapon target or emits an input. A branch is a measurable way to reach
// another attack after the next exchange, not a scheduled sequence of keys.
const {axis,bearing,distance,signed,wrap,canBear,K}=require('./sustained_tactics');
const {directionalLoad}=require('./exchange_clock');
const {projectileProfile,flight}=require('./gunnery');
const {forecast,receivingPose}=require('./arrival_defense');
const {interruptsManeuver,unresolvedNearby,courseSegmentBlocked}=require('./torpedo_course');
const {possibleBeam}=require('./last_seen_battleships');
const {coastalTraffic,batteryWindow,retainsWindow,incomingPass,passesIncoming,batteryOutput}=require('./engagement_course');
const rad=Math.PI/180,finite=Number.isFinite;
const clamp=(x,a=0,b=1)=>Math.max(a,Math.min(x,b));
const live=e=>e.active&&e.visible!==false;
const kind=e=>e.kind??e.profile?.binding?.kind;
const profileCache=new Map();

// Search coalesces nearby states in releaseSwing. A discretionary
// comparison must never change the next order just by filling that
// cache, even when we decide to keep the original route.
function isolatedForecast(planner,compare){
  const parent=planner.swingCache;
  planner.swingCache=new Map();
  try{return compare();}
  finally{planner.swingCache=parent;}
}

function mainProfile(id){
  if(profileCache.has(id))return profileCache.get(id);
  const data=revision.fleet('fire-profiles');
  const spec=data.ships[id];
  let best=null;
  for(const g of spec?.groups||[]){
    if(g.role!=='main'||!g.mounts.length)continue;
    const types=new Map();
    for(const m of g.mounts){
      for(const ammo of m.ammo){
        const card=projectileProfile(ammo),round=data.shells[ammo];
        if(!(card?.alpha>0&&m.barrels>0&&m.reload>0&&round?.speed>0&&card.type===round.type))continue;
        const t=types.get(card.type)??{card,ammo,speed:round.speed,rate:0,reload:m.reload};
        t.rate+=m.barrels*card.alpha/m.reload;
        types.set(card.type,t);
      }
    }
    if(!types.size)continue;
    const rate=Math.max(...Array.from(types.values(),v=>v.rate));
    if(!best||rate>best.rate)best={rate,types,ammo:new Set(g.mounts.flatMap(m=>m.ammo))};
  }
  profileCache.set(id,best);
  return best;
}

// A cruiser shooting elsewhere is not an extra veto. Only the gun and
// ship which sent a real main round into this hull corridor provide a
// clock. Repeated receipts do not extend it. No release or reload is
// inferred for an unobserved mount.
function observeBatteries(obs,book){
  const now=obs.now;
  if(!book||book.battle!==obs.battleId||now<book.now||now-book.now>2)
    book={battle:obs.battleId,now,shots:new Map(),observed:new Map()};
  book.now=now;
  for(const [k,expiry] of book.observed)if(now>expiry)book.observed.delete(k);
  for(const [k,v] of book.shots)if(now>v.validUntil||!obs.enemies.some(e=>
      e.id===k&&e.active&&e.parameterId===v.parameter))book.shots.delete(k);
  for(const p of obs.salvoReview?.shells||[]){
    if(!p.light||p.confirmedLate||!p.sourceVisible||!Number.isInteger(p.shotId)||
       !Number.isInteger(p.group)||!Number.isInteger(p.sourceVehicle)||p.sourceVehicle<=0||
       !(p.eta>0&&p.eta<=18&&p.travelKm>0)||![p.x,p.n,p.ux,p.un].every(finite))continue;
    const packet=[p.source,p.sourceVehicle,p.group,p.ammo].join('/');
    if(book.observed.has(packet))continue;
    const e=obs.enemies.find(e=>e.id===p.source&&live(e)&&kind(e)==='Cruiser');
    if(!e||!Number.isInteger(e.parameterId))continue;
    const gun=mainProfile(e.parameterId);
    if(!gun?.ammo.has(p.ammo))continue;
    const profile=projectileProfile(p.ammo),shell=gun.types.get(profile?.type);
    if(!shell)continue;
    const course=(obs.own.h-(obs.own.courseSlip||0))*rad;
    const travel=K*obs.own.speed*p.eta;
    const x=obs.own.x+travel*Math.sin(course)-p.x,n=obs.own.n+travel*Math.cos(course)-p.n;
    if(Math.hypot(x,n)>.3+.025*p.eta)continue;
    book.observed.set(packet,now+p.eta+shell.reload);
    book.shots.set(e.id,{parameter:e.parameterId,vehicle:p.sourceVehicle,group:p.group,
      ammo:p.ammo,type:shell.card.type,at:now,arrival:now+p.eta,validUntil:now+p.eta+shell.reload});
  }
  return book;
}

function lightPressure(obs,book,e){
  const shot=book?.shots.get(e.id);
  if(!shot||obs.now>shot.validUntil||shot.parameter!==e.parameterId||!live(e))return null;
  const gun=mainProfile(e.parameterId);
  if(!gun)return null;
  const ap=gun.types.get('AP'),he=gun.types.get('HE');
  const inferred=shot.type==='HE'&&he&&ap&&obs.salvoReview?.ownBurning===true;
  const shell=inferred?ap:gun.types.get(shot.type);
  if(!shell||!['AP','CS'].includes(shell.card.type))return null;
  // This is a prior for a subsequent volley. Never change the type,
  // bearing, flight or damage of any actual in-flight round.
  const weight=clamp(shell.rate/4400,.35,1)*(inferred?.55:1);
  return {id:e.id,ammo:shell.ammo,speed:shell.speed,card:shell.card,weight,
    evidence:inferred?'burning_after_observed_HE':'observed_main_'+shot.type};
}

function contactTrack(e,obs,span){
  const m=e.motionEstimate;
  const measured=m?.speedIsMeasured&&finite(m.eastKmPerSecond)&&finite(m.northKmPerSecond);
  const h=(e.h||0)*rad;
  const vx=measured?m.eastKmPerSecond:Math.sin(h)*(e.speed||0)*K;
  const vn=measured?m.northKmPerSecond:Math.cos(h)*(e.speed||0)*K;
  let end=span+20;
  if(obs.waterGap){
    for(let i=1;i<=end;i++){
      if(obs.waterGap({x:e.x+vx*i,n:e.n+vn*i})<=0){end=i-1;break;}
    }
  }
  const pos=t=>({x:e.x+Math.min(end,t)*vx,n:e.n+Math.min(end,t)*vn});
  return {e,vx,vn,end,pos,range:distance(obs.own,e)};
}

function scene(obs,director,router,book){
  const model=director.model,helm=1/model.motion.rudder_rate_per_second;
  const radius=model.motion.turning_radius_km,top=model.motion.propulsion.max_forward;
  const range=Math.min(obs.secondaryRangeKm,obs.sustainedSecondaryRangeKm||Infinity);
  const reload=Math.max(...obs.bank.filter(v=>v.available!==false).map(q=>q.reloadSeconds||0));
  if(!(helm>0&&finite(helm)&&radius>0&&top>0&&range>0&&reload>0))return null;
  const swing=radius/(top*K*.78),span=4*Math.ceil(clamp(helm+Math.max(4*swing,2*reload),44,68)/4);
  const first=2*Math.ceil(clamp(helm+swing*1.25,14,24)/2);
  const contacts=[],heavy=[],light=[];
  for(const e of obs.enemies){
    if(!live(e))continue;
    const track=contactTrack(e,obs,span);
    const km=track.range;
    if(km>Math.max(range,obs.mainRangeKm,18)+span*(top*K+Math.hypot(track.vx,track.vn)))continue;
    contacts.push(track);
    if(e.profile?.binding?.mainBatteryAvailable===false)continue;
    if(kind(e)==='Battleship'){
      const c=e.exchangeClock;
      if(!c||!(c.flight>0&&c.d>0&&c.power>0&&c.scatter>0&&c.reload>0)) {
        if(km<=Math.min(e.profile?.range||18,18))return null;
        continue;
      }
      const card=projectileProfile(c.ammo);
      if(!card)return null;
      heavy.push({...track,c,card,limit:e.profile.range});
    }else if(kind(e)==='Cruiser'){
      const gun=lightPressure(obs,book,e);
      if(gun)light.push({...track,gun});
    }
  }
  if(!contacts.length||!heavy.length&&!light.length)return null;
  // An observed release is required for a weapon clock. During a
  // crossing we also need a measure of how much of the formation will
  // be able to shoot, independently of the ship selected for output.
  const batteries=[];
  for(const q of contacts){
    const e=q.e,type=kind(e);
    if(e.profile?.binding?.mainBatteryAvailable===false)continue;
    if(type==='Battleship'){
      if(e.exchangeClock)batteries.push({...q,heavy:true,power:1});
    }else if(type==='Cruiser'||type==='Destroyer'){
      const gun=mainProfile(e.parameterId);
      if(!gun)continue;
      const card=light.find(x=>x.e===e)?.gun?.card;
      batteries.push({...q,card,power:clamp(gun.rate/4200,.24,1)*(type==='Destroyer'?.50:.78)});
    }
  }
  return {obs,director,router,model,helm,radius,top,range,reload,swing,span,first,contacts,heavy,light,
    batteries,hull:director.planner.torpedoHull,lag:obs.salvoReview.lag||0};
}

function propagate(scene,initial,order,stop,lag=0){
  const {obs,director}=scene,planner=director.planner;
  let points=initial?initial.points.slice():[obs.own];
  const controls=initial?{...initial.controls}:{...obs.applied,
    navigationWait:Math.max(lag,obs.applied.navigationWait||0)};
  const follow=order.mode==='track'&&scene.contacts.find(q=>q.e.id===order.target);
  if(order.mode==='track'&&!follow)return null;
  const ships=follow?[{...follow.e}]:obs.enemies;
  for(let j=points.length-1;j<2*stop;j++){
    const own=points[j],t=j/2;
    if(follow)Object.assign(ships[0],follow.pos(t));
    const next=planner.advance(own,controls,ships,order,.5,planner.motion,obs.now+t);
    if(!finite(next.x+next.n+next.h+next.speed)||courseSegmentBlocked(obs.torpedoGuard,own,next,t,.5))return null;
    points.push(next);
  }
  return {points,controls};
}

function routeFits(s,path){
  const {obs,router,director,hull}=s;
  if(!path)return false;
  const poses=path.poses=path.points.map(p=>[p.x,p.n,p.h]);
  path.gap=Math.min(...router.field.capsule(poses));
  if(!(path.gap>=router.trackingKm)||!coastalTraffic(obs,poses,director.map,router.trackingKm,hull))return false;
  for(const q of s.contacts){
    for(let j=1;j<poses.length;j+=2){
      if(distance(path.points[j],q.pos(.5*j))<.65+.5*(s.top*K+Math.hypot(q.vx,q.vn)))return false;
    }
  }
  if(obs.lastSeenBattleships?.length)for(let j=1;j<=32&&j<poses.length;j++){
    if(possibleBeam(path.points[j],obs.lastSeenBattleships,j/2,obs.lineOfFire))return false;
  }
  return true;
}

// Three-second samples of verified near launches in the Latouche
// asymmetrics. Observed opportunity, not a claim to know loaded ammo
// or unobserved guns. Range is blended across the transition. The
// hint is transient, and can never create a measured reload.
function launchPrior(c,t,km){
  const near=clamp((12-km)/4);
  const unknown=.038+.089*near;
  const focus=.128+.041*near;
  if(typeof c.aim?.plausible!=='boolean')return {probability:unknown,focus};
  const hinted=c.aim.plausible?focus:.002+.007*near;
  const age=Math.max(0,c.aim.age||0);
  const memory=Math.exp(-Math.max(0,t+age-.5)/3);
  return {probability:memory*hinted+(1-memory)*unknown,focus};
}
function launchWindow(c){
  // A possible release occupies a fraction of this source's next
  // cycle. The rest of the distribution is still free to shoot late.
  // This accumulator is local to one proposed path and one battery.
  let ready=1;
  const returns=[];
  return (t,km,attention)=>{
    while(returns.length&&returns[0].time<=t)ready+=returns.shift().spent;
    if(t<c.until-.5)return {spent:0,weight:0};
    const {probability,focus}=launchPrior(c,t,km);
    const spent=clamp(ready)*probability*attention;
    ready-=spent;
    returns.push({time:t+Math.max(3,.82*c.reload-.6),spent});
    // Preserve a worst-case component, especially when the opponent
    // is close. Only confirmed fire may remove the threat.
    const floor=clamp(1-.07*km,.18,.70);
    return {spent,weight:floor*attention+(1-floor)*spent/focus};
  };
}

// A discharge opportunity creates a footprint at arrival. Velocity is
// sampled at release, so a later course change can move the receiver but
// cannot retroactively steer the enemy aim. Exposure is a ranking cost.
function pressure(s,path){
  const {obs,hull,helm,top,radius}=s,points=path.points,span=(points.length-1)/2;
  const buckets=Array.from({length:Math.ceil(span/3)+1},()=>[]);
  let peak=0,soon=0,burst=0,aimedPeak=0,load=0,squeeze=0,worst=0,stalled=0,screen=0;
  for(const src of s.heavy){
    const {e,c,card}=src;
    const opportunity=launchWindow(c);
    const start=Math.max(0,Math.floor(c.until*2)/2);
    const rows=new Map();
    for(let t=start;t<span;t+=3){
      const o=t>src.end?{...src,e:{...e,...src.pos(t)},vx:0,vn:0}:src;
      const ray=forecast(path,o,t);
      if(!ray)continue;
      const {origin,pose,line,arrival,km}=ray;
      if(obs.incomingAtImpact(e,pose,origin)===false){screen++;continue;}
      const curve=flight(c.ammo,km);
      if(!curve)continue;
      const aspect=receivingPose(line,pose,curve.fall,card,hull,c.scatter*km/c.d);
      const aimed=c.aim?.plausible===true;
      const bearingDeg=Math.atan2(line.ux,line.un)/rad;
      const attention=directionalLoad(c,bearingDeg,km,t);
      const v=points[Math.min(points.length-1,Math.round(2*arrival))].speed;
      const reach=clamp(1-aspect.across/aspect.reach);
      const area=(.20+.5*Math.sin(aspect.side*rad)**2)*(.33+.67*reach);
      const reserved=Math.max(0,Math.min(points[2*t].speed,v));
      const spare=Math.max(0,arrival-t-.5-s.lag);
      // Heading available before impact, accounting for the rudder
      // ramp. This measures remaining options, not a promised dodge.
      const authority=(spare-.5*Math.min(helm,spare))*reserved*K/radius/rad;
      const closing=clamp((aspect.side-30-authority)/35);
      const quiet=clamp(1-Math.abs(v)/top);
      const {weight}=opportunity(t,km,attention);
      const w=c.power*weight*clamp(12/km,.35,2);
      const amount=w*(area+.87*aspect.exposed)*(1+.5*closing*quiet)*
        (aimed?1+.55*clamp(1-t/Math.max(helm,c.flight)):1);
      const level={amount,angle:aspect.side,weight:w,km,bearing:bearingDeg,
        available:authority+(card.type==='AP'?90-card.guaranteed:30),time:arrival,
        opening:closing,slow:quiet,id:e.id};
      const i=Math.round(arrival/3);
      if(!rows.has(i)||rows.get(i).amount<amount)rows.set(i,level);
      if(aimed&&t<=helm+c.flight)aimedPeak=Math.max(aimedPeak,amount);
      if(arrival<=16)soon=Math.max(soon,amount);
      worst=Math.max(worst,amount);
    }
    for(const [k,row]of rows)buckets[k].push(row);
  }
  for(const line of buckets){
    if(!line.length)continue;
    let value=0,conflict=0;
    for(let i=0;i<line.length;i++){
      const a=line[i];value+=a.amount;
      stalled+=a.slow*a.opening*a.weight;
      for(let j=0;j<i;j++){
        const b=line[j],outside=axis(a.bearing-b.bearing)-a.available-b.available;
        conflict=Math.max(conflict,clamp(outside/30)*Math.min(a.weight,b.weight));
      }
    }
    if(line[0].time<=16)burst=Math.max(burst,value);
    peak=Math.max(peak,value);load+=value;squeeze+=conflict;
  }
  const scale=3/span;
  const total=load*scale,cross=squeeze*scale,low=stalled*scale;
  return {total,cross,low,peak,burst,soon,aimedPeak,worst,screen,
    cost:total+.40*peak+.40*cross+.35*low+.18*aimedPeak};
}

// Opportunity cost of projecting the ship into converging fields of
// fire. This is not a second damage prediction or a new veto. A loaded
// battery behind an island and a discharged gun which cannot reload in
// time cannot constitute the second arm of a crossfire.
function convergingFire(s,own,t){
  const open=[];
  let total=0,lead=0,divided=0;
  for(const q of s.batteries||[]){
    const e=q.e,c=e.exchangeClock,h=q.heavy;
    const ship=q.pos(t),d=distance(own,ship);
    if(d>Math.min(e.profile.range||s.range,h?18:s.range*1.22))continue;
    let power=q.power;
    if(h){
      const arrival=flight(c.ammo,d);
      if(!arrival||t<c.until+arrival.seconds)continue;
      const origin=q.pos(t-arrival.seconds);
      if(s.obs.incomingAtImpact(e,own,origin)===false)continue;
      const at=t-arrival.seconds;
      const {probability,focus}=launchPrior(c,at,d);
      power*=directionalLoad(c,bearing(origin,own),d,at)*(.35+.65*probability/focus);
    }else if(!s.obs.lineOfFire.mainClear(ship,own))continue;
    const heading=bearing(own,ship),side=axis(heading-own.h);
    const control=clamp((s.range+3*s.radius-d)/(s.range*.65));
    const presentation=clamp((side-22)/45);
    // HE can hurt even end-on. Confirmed AP/SAP adds more pressure
    // against a square belt, independently of our own firing target.
    const value=power*control*(.58+((h||q.card?.guaranteed) ? .62 : .28)*presentation);
    for(const a of open){
      const span=Math.abs(signed(a.h-heading));
      const split=clamp((span-30)/54);
      divided+=Math.min(value,a.value)*split*(.3+.7*clamp((axis(span)-25)/35));
    }
    open.push({h:heading,value});
    total+=value;lead=Math.max(lead,value);
  }
  if(open.length<2)return 0;
  const reserve=clamp(own.speed/s.top);
  return (.72*Math.max(0,total-lead-.55)+.6*divided)*(1+.4*(1-reserve));
}

function prospects(s,path){
  const {obs,contacts,range,model,top,radius,director,light}=s;
  const line=obs.lineOfFire,span=(path.points.length-1)*.5;
  const mounts=model.mounts.filter((m,i)=>obs.bank[i]?.available!==false);
  let main=0,sec=0,quality=0,first=null,late=0,last=0,n=0,lateN=0,ca=0,close=0,blind=0;
  let nearest=Infinity,worstLight=0,standoff=0,concentration=0,peak=0;
  for(let j=4;j<path.points.length;j+=8){
    const t=j*.5,own=path.points[j];n++;
    const cross=convergingFire(s,own,t);
    concentration+=cross;peak=Math.max(peak,cross);
    let gun=0,side=0,expected=0,near=Infinity,bearingCost=0,localClose=0;
    const firing=[];
    for(const q of contacts){
      const target=q.pos(t),d=distance(own,target);
      nearest=Math.min(nearest,d);
      if(d<=range){
        const e={...q.e,...target};
        if(line.secondaryClear(own,e))firing.push(e);
      }
      if(d<=obs.mainRangeKm){
        const end=q.pos(t+(line.flightSeconds?.(d)??.75*d));
        const rel=signed(bearing(own,end)-own.h);
        if(line.mainClear(own,end)){
          near=Math.min(d,near);
          gun=Math.max(gun,mounts.filter(m=>canBear(m,rel)).length/Math.max(mounts.length,1));
        }
      }
      // Close range is costly when it consumes the time to turn out
      // against still active batteries. A single chase is not penalized
      // simply for entering the effective range of the secondaries.
      const ability=Math.max(0,own.speed)*K;
      const vx=q.vx-ability*Math.sin(own.h*rad),vn=q.vn-ability*Math.cos(own.h*rad);
      const closing=Math.max(0,-(vx*(target.x-own.x)+vn*(target.n-own.n))/Math.max(.1,d));
      const space=2*radius+closing*(s.helm+s.swing);
      const armed=kind(q.e)==='Battleship'||q.e.profile?.torpedoCapable;
      if(armed&&d<space+radius)localClose=Math.max(localClose,clamp(1-(d-space)/radius,0,2));
    }
    if(firing.length){
      const battery=batteryOutput(director.planner,own,firing,obs.engagementLine?.engagementSubject,
        line.secondaryClear,e=>clamp((range/Math.max(.1,distance(own,e)))**1.25,1,2));
      if(battery){
        side=battery.total;expected=battery.weighted;
        if(side>0&&first===null)first=t;
      }
    }
    for(const q of light){
      const origin=q.pos(t),d=distance(own,origin),g=q.gun;
      if(d>Math.min(q.e.profile.range,range)||!line.mainClear(origin,own))continue;
      const a=axis(bearing(own,origin)-own.h);
      const edge=g.card.guaranteed||60,onset=g.card.ricochet||45;
      const open=clamp((a-(90-edge))/Math.max(1,edge-onset));
      bearingCost+=g.weight*open*clamp((range-d)/Math.max(radius,range*.55))*(.5+.5*Math.sin(rad*a)**2);
    }
    worstLight=Math.max(worstLight,bearingCost);
    ca+=bearingCost;
    main+=gun;sec+=side;quality+=expected;
    if(t>=span*.6){late+=side;last+=gun;lateN++;standoff+=Math.min(1,Math.max(0,near-range)/range);}
    if(!gun&&!side)blind++;
    close+=localClose;
  }
  const end=path.points.at(-1);
  const pressureOfGuns=ca/n+.35*worstLight;
  const chance=.54*main/n+.78*sec/n+.28*quality/n+.3*late/lateN+.15*last/lateN;
  return {main:main/n,sec:sec/n,quality:quality/n,first,late:late/lateN,tailGun:last/lateN,
    overrun:close/n,idle:blind/n,nearest,light:pressureOfGuns,separation:standoff/lateN,
    speed:end.speed/top,concentration:concentration/n+.3*peak,chance};
}

function review(s,path){
  if(!routeFits(s,path))return null;
  const guns=prospects(s,path),risk=pressure(s,path);
  // Value firing time that can be repeated, including the second leg.
  // No unobserved sinking is credited in the exposure calculation.
  const score=guns.chance-.34*risk.cost-.55*guns.light-.64*guns.overrun-.14*guns.idle-.40*guns.concentration-
    .18*guns.separation+.09*clamp(guns.speed);
  return {path,guns,risk,score};
}
function offers(s,c,prior){
  const {obs,contacts,range,radius,top,helm}=s;
  const own=obs.own,anchor=contacts.find(q=>q.e.id===c.target);
  const nearest=contacts.reduce((a,b)=>a.range<b.range?a:b);
  const vector=q=>bearing(own,q.pos(s.first));
  const principal=vector(anchor);
  const p=s.director.planner.salvoPostures,angles=[p.bow,p.stern];
  const courses=[];
  const add=(heading,gear)=>{
    if(!finite(heading)||!Number.isInteger(gear)||gear<1||gear>4)return;
    heading=wrap(heading);
    if(courses.some(x=>x.gear===gear&&Math.abs(signed(x.heading-heading))<4))return;
    courses.push({target:c.target,mode:'heading',heading,gear,side:c.side});
  };
  if(prior)add(prior.heading,prior.gear);
  const hold=own.h;
  add(hold,4);add(hold,2);
  const pivot=nearest.range+radius<anchor.range?vector(nearest):principal;
  for(const sign of [-1,1]){
    // Reach the firing quarter from either side. Offer a turn around the
    // exposed end of the formation as well as an inward cut to shelter.
    for(const angle of angles)add(pivot+sign*angle,4);
    add(pivot+sign*(axis(signed(pivot-hold))>45?p.stern:p.bow),2);
    add(hold+sign*clamp(.8*top*K*(s.first-.5*helm)/radius/rad,30,74),4);
  }
  // A concentration on the same side may leave a channel on the outside
  // of the group. A measured reload can make that channel usable now.
  if(s.heavy.length){
    const centre=s.heavy.reduce((v,q)=>{
      const pt=q.pos(s.first),w=1/Math.max(1,q.range);
      return {x:v.x+(pt.x-own.x)*w,n:v.n+(pt.n-own.n)*w};
    },{x:0,n:0});
    if(Math.hypot(centre.x,centre.n)>.1){
      const h=Math.atan2(centre.x,centre.n)/rad;
      for(const sign of [-1,1])add(h+sign*p.bow,4);
    }
    if(nearest.range<=range+2*radius){
      const armed=s.heavy.reduce((a,b)=>a.c.until+a.c.flight<=b.c.until+b.c.flight?a:b);
      const h=vector(armed),rel=signed(h-hold),a=Math.abs(rel)>90?180-p.bow:p.bow;
      add(h-Math.sign(rel)*a,2);add(h-Math.sign(rel)*a,4);
    }
  }
  return courses;
}
function secondLegs(s,c,end){
  const target=s.contacts.find(q=>q.e.id===c.target),gun=end.points.at(-1),p=s.director.planner.salvoPostures;
  const front=target.pos(s.span),h=bearing(gun,front),d=distance(gun,front);
  const side=Math.sign(signed(h-gun.h))||c.side;
  const courses=[];
  function add(angle,gear){
    const heading=wrap(h-angle);
    if(!courses.some(q=>q.gear===gear&&Math.abs(signed(heading-q.heading))<3))
      courses.push({mode:'heading',target:c.target,heading,side:c.side,gear});
  }
  const forward=(s.span-s.first)*K*s.top;
  const gear=d-forward<s.range*.5?2:4;
  add(side*p.bow,gear);
  add(-side*p.bow,gear);
  if(d<s.range+forward){
    add(side*p.stern,d<s.range*.65?4:2);
    add(-side*p.stern,d<s.range*.65?4:2);
  }
  if(gear!==4)add(side*p.bow,4);
  return courses;
}

function acceptable(s,base,v,keep=false){
  if(!v)return false;
  const a=base.risk,b=v.risk;
  if(b.aimedPeak>a.aimedPeak+.01||b.burst>a.burst+.015||b.soon>a.soon+.01)return false;
  if(b.peak>a.peak+.03||b.cost>a.cost+.01||b.low>a.low+.03)return false;
  if(v.guns.overrun>base.guns.overrun+.01||v.guns.light>base.guns.light+.03)return false;
  // A nominally safer escape that leaves the secondaries permanently
  // behind is not a better fighting station.
  // Do not count the accuracy bonus for closing twice. Equal fire
  // access at a better protected station need not buy the last kilometre.
  const access=g=>g.chance-.28*g.quality;
  if(v.guns.sec<base.guns.sec-.075||v.guns.main<base.guns.main-.12||
     access(v.guns)<access(base.guns)-.045||v.guns.late<base.guns.late-.125||
     v.guns.separation>base.guns.separation+.04)return false;
  return v.score>base.score-(keep?.04:0);
}
function describe(v){
  const a=v.path.points.at(-1);
  return {angle:a.h,speed:a.speed,clearance:v.path.gap,primary:v.guns.main,secondary:v.guns.sec,
    late:v.guns.late,nearest:v.guns.nearest,overrun:v.guns.overrun,light:v.guns.light,
    peak:v.risk.peak,aimed:v.risk.aimedPeak,early:v.risk.burst,pressure:v.risk.total,
    lostRoom:v.risk.low,overlap:v.risk.cross,concentration:v.guns.concentration,score:v.score};
}
function immediate(s,order,base,waypoint,target,lag=0){
  const {obs,director,router,hull}=s;
  const rollout=c=>director.navigationRollout(obs,c,waypoint,null,true,null,null,{points:[],delay:lag});
  const next=rollout(order);
  if(!next||next.collision||next.newTerrainCollision||next.torpedoRisk||next.shipCollision||
     next.marginConflict||next.minClear<router.trackingKm||next.freedom!=='free'||
     next.nearTorpedo||next.maxDualRun>=2||next.points?.length!==33)return false;
  const ref=rollout(base);
  if(!ref||ref.points?.length!==33||next.flightExposure>ref.flightExposure+.001||
      next.maxDualRun>ref.maxDualRun||next.armedOverlap>ref.armedOverlap)return false;
  const p=path=>path.points.map(q=>[q.x,q.n,q.h]);
  const after=p(next),before=p(ref);
  if(obs.impacts?.size&&!passesIncoming(incomingPass(obs.impacts,before,hull),
     incomingPass(obs.impacts,after,hull)))return false;
  const old=batteryWindow(obs,director.model,target,before),shot=batteryWindow(obs,director.model,target,after);
  if(!old||!shot||!retainsWindow(old,shot))return false;
  return true;
}

// A reference can be viable only because it turns on its second leg.
// Remember that opportunity as a time and bearing, never a queued helm.
// A later review can replace the bearing but cannot buy another full leg.
function continuationClock(old,now,battle){
  const plan=old?.relay;
  if(!plan||!battle||old.battle!==battle||!finite(now)||!finite(old.at)||now<old.at||now-old.at>2||
     !finite(plan.due)||!finite(plan.end)||now>=plan.end||plan.due>=plan.end||
     !finite(plan.heading)||!Number.isInteger(plan.gear)||plan.gear<1||plan.gear>4)return null;
  return plan;
}
function chooseStation(s,base,waypoint,target,prior,info,relay=null){
  const {obs,director,range,span,first}=s;
  const delayed=.5;
  const path=propagate(s,null,base,first);
  const control=review(s,path);
  if(!control){info.reason='navigation_first';return null;}
  function finish(start,order,reference=null,aligned=false){
    const continuations=[];
    for(const next of [order,...secondLegs(s,base,start)]){
      const branch=review(s,propagate(s,start,next,span));
      if(branch)continuations.push({...branch,next});
    }
    const valid=reference?continuations.filter(v=>acceptable(s,reference,v,aligned)):continuations;
    if(!valid.length)return null;
    // Count spatially distinct working outlets at the END of the
    // manoeuvre. Five variations which all end at the same bank give
    // no more freedom than one. An exit without fire is not an outlet.
    const outlets=[];
    for(const v of continuations.sort((a,b)=>b.score-a.score)){
      if(!(v.guns.late>0&&v.guns.tailGun>0)||v.guns.overrun>control.guns.overrun+.05||
        v.risk.low>control.risk.low+.15||v.path.gap<s.router.trackingKm)continue;
      const p=v.path.points.at(-1);
      if(p.speed<=0||outlets.some(o=>distance(p,o)<s.radius))continue;
      outlets.push(p);
    }
    const best=valid.sort((a,b)=>b.score-a.score)[0];
    best.outlets=outlets.length;
    if(!reference&&best.next!==order){
      const held=continuations.find(v=>v.next===order);
      const improve=!held||best.score>held.score+.075&&
        (best.risk.cost<held.risk.cost||best.guns.overrun<held.guns.overrun||
         best.guns.concentration<held.guns.concentration);
      const q=best.next;
      if(improve&&q.mode==='heading'&&finite(q.heading)&&best.guns.late>0&&best.guns.tailGun>0){
        info.relay={due:relay?.due??obs.now+first,end:relay?.end??obs.now+first+s.helm,
          heading:q.heading,gear:q.gear,holdScore:held?.score??null};
      }
    }
    return best;
  }
  const reference=finish(path,base);
  if(!reference){info.reason='no_checked_reference_exit';return null;}
  info.baseline=describe(reference);
  // Without a late outlet and without combined pressure at the current
  // station, let the route planner connect the next battery position.
  // Steering back to an empty sector just defers the next turn.
  if(!reference.outlets&&!reference.guns.late&&reference.guns.concentration<.5&&
     reference.risk.low<.15&&reference.risk.cross<.05&&reference.risk.aimedPeak<1&&
     !reference.guns.overrun&&reference.guns.light<.15){
    info.reason='seek_firing_position';
    return null;
  }
  // Leave a viable approach alone unless the projected exchange
  // loses mobility, a firing exit or protection. A marginal gain on an
  // already isolated lane is not worth cancelling a working manoeuvre.
  if(!prior&&!relay&&reference.outlets&&reference.guns.concentration<.5&&
     reference.guns.overrun<=.02&&reference.risk.low<.15&&
     reference.risk.cross<.05&&reference.guns.light<.15&&
     reference.risk.aimedPeak<1&&reference.guns.late>0){
    delete info.relay;
    info.reason='mobile_outlet';
    return null;
  }
  // A station is a geographical commitment, independent of the previous
  // weapon subject. A changed bearing may interrupt a leg, but it cannot
  // renew its clock. The continuation was only a forecast until this pass.
  const due=relay&&relay.due<=obs.now+.5;
  const desired=prior?(obs.now>=prior.handoff?prior.follow:prior.order):due?relay:null;
  const tries=offers(s,base,desired),starts=[];
  const choiceCost=q=>Math.abs(signed(q.heading-obs.own.h))/180+.2*Math.abs(obs.applied.gear-q.gear);
  for(const order of tries){
    if(director.intentBlocked?.(order,obs.now))continue;
    const start=propagate(s,null,order,first);
    const leg=review(s,start);
    if(!leg||leg.risk.aimedPeak>control.risk.aimedPeak+.01||leg.risk.soon>control.risk.soon+.01||
       leg.risk.burst>control.risk.burst+.015||leg.guns.overrun>control.guns.overrun+.02)continue;
    const same=desired&&Math.abs(signed(order.heading-desired.heading))<4&&
      (!due||order.gear===desired.gear);
    starts.push({...leg,order,same,rank:leg.score-.05*choiceCost(order)+(same?.18:0)});
  }
  info.starts=starts.length;info.offers=tries.length;
  starts.sort((a,b)=>b.rank-a.rank);
  const pool=[];
  for(const start of starts.filter((v,i)=>i<4||v.same)){
    const {order}=start;
    const aligned=start.same;
    const option=finish(start.path,order,reference,aligned);
    if(!option||reference.outlets&&!option.outlets)continue;
    const freedom=Math.log1p(option.outlets)-Math.log1p(reference.outlets);
    const gain=option.score-reference.score-.06*choiceCost(order)+.12*freedom;
    if(gain>(aligned?-.04:.075))pool.push({...option,order,gain:gain+(aligned?.095:0),aligned});
  }
  info.viable=pool.length;
  pool.sort((a,b)=>b.gain-a.gain);
  let baseline;
  for(const v of pool.slice(0,2)){
    if(!immediate(s,v.order,base,waypoint,target)||!immediate(s,v.order,base,waypoint,target,delayed))continue;
    const later=propagate(s,null,base,first,delayed);
    if(!later)break;
    baseline??=review(s,propagate(s,later,reference.next,span));
    if(!baseline)break;
    const shifted=propagate(s,null,v.order,first,delayed);
    if(!shifted||!acceptable(s,baseline,review(s,propagate(s,shifted,v.next,span)),v.aligned))continue;
    info.winner=describe(v);
    info.outlets=[reference.outlets,v.outlets];
    info.follow={heading:v.next.heading,gear:v.next.gear};
    info.sameLeg=!!v.aligned;
    info.relative=v.gain;
    return v.order;
  }
  info.reason=pool.length?'recheck':'no_better_exchange';
  return null;
}

function stationOrder(obs,decision,director,router,waypoint){
  const s=decision.strategy,c=decision.combo;
  const prior=director.station;
  director.station=null;
  if(obs.combatProfile?.solver!=='secondary_surface'||!obs.battleId||!finite(obs.now)||
     !obs.salvoReview||!obs.lineOfFire?.arc||!obs.incomingAtImpact||!obs.secondaryRangeKnown||
     !obs.bank?.length||!router?.field?.capsule||!router.trackingKm||!waypoint||!director.planner.secondaryAllocator||
     !obs.engagementLine||obs.engagementLine.homeDefense?.returning||obs.terminalDestination||
     obs.terminalThreat||s.openingDeparture?.active||s.withholdMainForEmergency||s.torpedoPostureHull||
     s.terrainBreak?.due||obs.grounded||obs.own.obstructed||obs.torpedoViewTarget||
     director.clearanceRecovery||director.shoreRelease?.active?.length||obs.evasionCommitted||
     interruptsManeuver(obs)||unresolvedNearby(obs)||obs.executionFeedback?.collision||
     !c?.target||c.releaseRudder!=null||c.reloadHull||!['track','heading'].includes(c.mode))return null;
  const target=obs.enemies.find(e=>e.id===c.target&&live(e));
  if(!target||obs.lineReview?.get(target.id)?.blocked!==false)return null;
  if(!obs.enemies.some(e=>live(e)&&kind(e)==='Battleship'&&distance(obs.own,e)<=18)&&
      !director.gunHistory?.shots.size)return null;
  const old=prior?.battle===obs.battleId&&prior.at<=obs.now&&obs.now-prior.at<=2&&obs.now<prior.end?prior:null;
  const signature=obs.enemies.filter(e=>live(e)&&e.exchangeClock).map(e=>
    e.id+'/'+Number(!!e.exchangeClock.aim?.plausible)+'/'+Number(e.exchangeClock.until>0)).sort().join('|');
  const known=old&&old.signature===signature&&(old.order||old.target===c.target);
  const info=s.firingStation={reason:'assess',weaponReleaseAuthorized:false};
  let order=null;
  const set=(q,detail)=>{
    const o={...q,target:c.target,side:c.side};
    const p=detail.winner;
    s.engagementCourse={active:true,goal:'sustained_exchange',reason:'retain_mobile_station',
      quarter:true,subject:c.target,weaponReleaseAuthorized:false,horizon:detail.horizon,
      reference:detail.baseline,selected:{...p,heading:o.heading,gear:o.gear},
      follow:detail.follow,light:detail.light};
    return o;
  };
  if(known&&obs.now<old.reviewAt&&obs.now<old.handoff){
    director.station={...old,at:obs.now};
    if(!old.order){info.reason='retain_plan';return null;}
    const sceneNow={obs,director,router,hull:director.planner.torpedoHull,
      helm:1/director.model.motion.rudder_rate_per_second};
    const q={...old.order,target:c.target,side:c.side};
    if(!director.intentBlocked?.(q,obs.now)&&immediate(sceneNow,q,c,waypoint,target)&&
       immediate(sceneNow,q,c,waypoint,target,.5)){
      info.reason='rechecked';
      return set(q,old.detail);
    }
    director.station=null;
  }
  const e=scene(obs,director,router,director.gunHistory);
  if(!e)return null;
  const relay=continuationClock(old,obs.now,obs.battleId);
  if(relay){
    const left=relay.due-obs.now;
    info.handoffIn=left;
    // The first-leg comparison must still cover a wave and rudder
    // response. Inside it the complete 16 s admission remains mandatory.
    e.first=Math.min(e.first,Math.max(8,Math.ceil(left/2)*2));
  }
  const refresh=clamp(e.helm*.5,1,3);
  info.horizon=e.span;info.followAt=e.first;
  info.light=e.light.map(q=>({id:q.e.id,evidence:q.gun.evidence}));
  if(e.heavy.length>=2||e.light.length||old?.order||
      e.heavy.some(q=>q.c.aim?.plausible&&q.range<e.range&&q.c.until>0)){
    order=chooseStation(e,c,waypoint,target,old?.order?old:null,info,relay);
  }else info.reason='uncontested';
  const chain=old?.order&&info.sameLeg;
  const handoff=chain?(obs.now<old.handoff?old.handoff:old.end):obs.now+e.first;
  const pending=order?null:info.relay;
  const reviewAt=pending?.due>obs.now?Math.min(obs.now+refresh,pending.due):obs.now+refresh;
  director.station={at:obs.now,battle:obs.battleId,reviewAt,relay:pending,target:c.target,signature,order,detail:info,
    handoff,end:chain?old.end:obs.now+e.span,
    follow:chain&&old.follow?old.follow:info.follow};
  if(!order)return null;
  info.reason='selected';
  return set(order,info);
}

// A brief manoeuvre must pay for its deviation on the same firing station.
// Compare the impact AND the continuation. The proposed second phase is
// only a hypothesis: a new observation and a new lease are required to act.
function contactResponse(obs,director,router,decision,base,waypoint,events,old){
  const strategy=decision.strategy,w=strategy.engagementWindow;
  if(obs.combatProfile?.solver!=='secondary_surface'||!w||!base?.target||
      !obs.battleId||!obs.salvoReview||!obs.incomingAtImpact||!obs.secondaryRangeKnown||
      !obs.lineOfFire?.arc||!obs.bank?.length||!router?.trackingKm||
      !['heading','track'].includes(base.mode)||base.gear<1||base.reloadHull||base.releaseRudder!=null||
      strategy.terrainBreak?.due||strategy.withholdMainForEmergency||strategy.torpedoPostureHull||
      strategy.openingDeparture?.active||strategy.urgentContact||obs.torpedoViewTarget||
      obs.grounded||obs.own.obstructed||obs.evasionCommitted||interruptsManeuver(obs)||
      unresolvedNearby(obs)||director.clearanceRecovery||obs.executionFeedback?.collision||
      obs.lastSeenBattleships?.length||!director.planner.secondaryAllocator)return null;
  const target=obs.enemies.find(e=>live(e)&&e.id===base.target);
  if(!target)return null;
  const incoming=[...(events||new Map()).values()].flat();
  const rounds=incoming.filter(p=>p.profile?.type==='AP'||p.profile?.type==='CS');
  if(incoming.some(p=>!p.descending||!finite(p.eta)||p.eta<=.5||p.eta>15.75))return null;
  const airborne=rounds.filter(p=>!p.light);
  const potential=obs.enemies.some(e=>live(e)&&e.exchangeClock?.aim?.plausible&&
    !e.incomingBlocked&&e.exchangeClock.until+e.exchangeClock.flight<16);
  if(!potential&&!airborne.length&&!director.gunHistory?.shots.size)return null;
  const s=scene(obs,director,router,director.gunHistory);
  if(!s)return null;
  const {salvoRisk,continuationSafe,retainsShoreRoom}=require('./engagement_maneuver');
  const {impactHull}=require('./impact_hull');
  const hull=impactHull(s.model.ownParameterId,s.hull);
  if(!hull.armor)return null;
  // Evaluate the most immediate threatened quarter first. A gun aimed
  // at a nearby ally is never assigned a reload or an assumed launch.
  const risks=[];
  for(const q of s.heavy){
    const c=q.c,due=airborne.filter(p=>p.source===q.e.id);
    if(!due.length&&(!c.aim?.plausible||c.until+c.flight>=16||q.e.incomingBlocked))continue;
    const at=due.length?Math.max(...due.map(p=>p.eta)):c.until+c.flight;
    const angle=axis(bearing(obs.own,q.e)-obs.own.h);
    risks.push({q,at,rank:c.power*(.25+angle/90)/(at+.5),measured:!!due.length});
  }
  if(!risks.length&&airborne.length)return null;
  if(!risks.length)for(const q of s.light){
    if(q.range>s.range||!obs.lineOfFire.mainClear(q.e,obs.own))continue;
    const at=director.gunHistory.shots.get(q.e.id)?.arrival-obs.now;
    risks.push({q,at:clamp(at>0?at:s.helm+q.range*.4,1,10),
      rank:q.gun.weight*axis(bearing(obs.own,q.e)-obs.own.h)/q.range});
  }
  if(!risks.length)return null;
  risks.sort((a,b)=>Number(!!b.measured)-Number(!!a.measured)||b.rank-a.rank);
  const {q,at,measured}=risks[0],aim=bearing(obs.own,q.e);
  const skew=signed(aim-obs.own.h);
  const off=signed(skew+(Math.abs(skew)>90?180:0));
  const ability=s.helm+Math.max(0,Math.abs(off)-30)*rad*s.radius/(K*Math.max(1,obs.own.speed));
  if(!measured&&q.c?.until>ability+s.swing*.5)return null;
  const holding=old?.battle===obs.battleId&&old.at<=obs.now&&obs.now-old.at<1.5&&
    old.gun===q.e.id&&old.release>obs.now&&old.measured===!!measured;
  const end=holding?old.release-obs.now:Math.max(1,Math.min(10,Math.round(2*at)*.5));
  if(end<.5)return null;
  const control=(order,delay=0)=>{
    const v=director.navigationRollout(obs,order,waypoint,null,true,
      order===base?null:{after:end,combo:base},null,{points:[],delay});
    if(!v||v.collision||v.newTerrainCollision||v.shipCollision||v.torpedoRisk||v.nearTorpedo||
       v.marginConflict||v.minClear<router.trackingKm||v.freedom!=='free'||v.points?.length!==33)return null;
    const score=incoming.length?salvoRisk(incoming,v.points,hull):null;
    if(incoming.length&&!score)return null;
    const heavy=airborne.length?salvoRisk(airborne,v.points,hull):null;
    const gun=batteryWindow(obs,s.model,target,v.points.map(x=>[x.x,x.n,x.h]));
    if(!gun)return null;
    return {v,score,heavy,gun};
  };
  const ref=control(base);
  if(!ref)return null;
  const baseline=pressure(s,ref.v),abilityAt=ref.v.points[Math.min(32,Math.round(2*at))];
  const before=prospects(s,ref.v);
  if(!measured&&(!q.c&&!before.light||q.c&&axis(bearing(abilityAt,q.pos(at))-abilityAt.h)<=24&&
     Math.abs(off)<=24&&abilityAt.speed>=.5*s.top))return null;
  const options=[];
  const add=(heading,gear,preserve=false)=>{
    if(!(finite(heading)&&gear>=1&&gear<=4)||options.some(p=>p.gear===gear&&Math.abs(signed(p.heading-heading))<2))return;
    options.push({mode:'heading',target:base.target,side:base.side,heading:wrap(heading),gear,preserve});
  };
  if(holding)add(old.heading,old.gear,true);
  const desired=obs.own.h+off-Math.sign(off)*Math.min(Math.abs(off),director.planner.salvoPostures.bow);
  const course=obs.own.h+off;
  for(const g of new Set([base.gear,4])){
    add(desired,g);add(obs.own.h,g);add(course,g);
  }
  if(measured||!q.c||q.c.until>0){
    add(desired,Math.max(1,base.gear-1));add(course,Math.max(1,base.gear-1));
  }
  const issue=c=>director.planner.command(obs.own,obs.enemies,c,obs.now,obs.applied);
  const requested=issue(base);
  const evaluate=(baseView,trial,basePressure,baseGuns)=>{
    if(!trial||!baseView)return null;
    const a=baseView.v,b=trial.v;
    if(b.maxDualRun>a.maxDualRun||b.maxDualRun>=2||b.armedOverlap>a.armedOverlap||
       !retainsWindow(baseView.gun,trial.gun)||!retainsShoreRoom(a,b,s.radius,s.helm,router.trackingKm))return null;
    if(incoming.length&&!continuationSafe(baseView.score,trial.score))return null;
    if(airborne.length&&!continuationSafe(baseView.heavy,trial.heavy))return null;
    if(distance(a.terminalPosition,b.terminalPosition)>.55*s.radius||
       b.remaining>a.remaining+.4*s.radius||b.terminalSpeed<a.terminalSpeed-s.radius/(16*K)*.45)return null;
    const angle=Math.abs(signed(b.terminalHeading-a.terminalHeading));
    const turn=signed(a.terminalHeading-obs.own.h),changed=signed(b.terminalHeading-obs.own.h);
    if(Math.abs(turn)>10&&turn*changed<0)return null;
    // Can the gained angle be recovered in the available water after
    // contact? A low speed cannot borrow full-speed return authority.
    const swing=Math.max(0,Math.min(a.terminalSpeed,b.terminalSpeed))*K*s.helm/s.radius/rad;
    if(angle>swing)return null;
    const next=pressure(s,b);
    if(next.aimedPeak>basePressure.aimedPeak+.001||next.burst>basePressure.burst+.001||
       next.worst>basePressure.worst+.001||next.soon>basePressure.soon+.001||
       next.cost>basePressure.cost+.001||next.low>basePressure.low+.001||next.cross>basePressure.cross+.001)return null;
    const shots=prospects(s,b);
    if(shots.quality<baseGuns.quality-.01||shots.sec<baseGuns.sec-.001||
       shots.overrun>baseGuns.overrun+.001||shots.light>baseGuns.light+.01||
       shots.concentration>baseGuns.concentration+.025)return null;
    const actual=(baseView.heavy?.total||0)-(trial.heavy?.total||0);
    const cover=(basePressure.aimedPeak-next.aimedPeak)+(basePressure.cost-next.cost);
    const value=measured?actual:q.c?cover:baseGuns.light-shots.light;
    const extra=(baseView.score?.total||0)-(trial.score?.total||0);
    if(!(value>0))return null;
    return {value:value+.15*extra-.05*angle/Math.max(swing,1),actual,cover,angle,light:shots.light,
      speed:b.points[Math.min(32,Math.round(at*2))].speed,secondary:shots.sec};
  };
  let best,later;
  for(const {preserve,...action}of options){
    if(director.intentBlocked?.(action,obs.now))continue;
    const order=issue(action);
    if(['gear','rudder'].every(k=>Math.sign(order[k]-obs.applied[k])===Math.sign(requested[k]-obs.applied[k])))continue;
    const trial=control(action),a=evaluate(ref,trial,baseline,before);
    const charge=.025*Math.abs(action.gear-obs.applied.gear);
    const floor=preserve?.01:.075+charge;
    if(!a||a.value<=floor)continue;
    later??=control(base,.5);
    if(!later)break;
    const b=evaluate(later,control(action,.5),pressure(s,later.v),prospects(s,later.v));
    if(!b||b.value<=floor)continue;
    const gain=Math.min(a.value,b.value)-charge+(preserve?.075:0);
    if(!best||gain>best.gain)best={action,gain,trial,a};
  }
  if(!best)return null;
  const {action,gain,trial,a}=best;
  const event=measured?'measured_volley':q.c?'battery_window':q.gun.evidence;
  return {action,points:trial.v.points,program:{battle:obs.battleId,at:obs.now,release:obs.now+end,
    gun:q.e.id,heading:action.heading,gear:action.gear,measured:!!measured},
    note:{reason:'protect_firing_station',selected:true,source:q.e.id,event,plannedReturnS:end,
      gain,originalTarget:base.target,heading:action.heading,gear:action.gear,priorSpeed:abilityAt.speed,
      speed:a.speed,secondary:a.secondary,airborneGain:a.actual,coverGain:a.cover,lightBefore:before.light,
      lightAfter:a.light,returnAngle:a.angle,weaponReleaseAuthorized:false}};
}
module.exports={isolatedForecast,observeBatteries,lightPressure,contactTrack,scene,propagate,routeFits,continuationClock,
  launchPrior,launchWindow,pressure,convergingFire,prospects,stationOrder,contactResponse};
