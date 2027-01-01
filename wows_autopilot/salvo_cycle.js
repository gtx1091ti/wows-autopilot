'use strict';
const revision=require('./client_revision');
const {interruptsManeuver}=require('./torpedo_course.js');
// Times are local game seconds. A received shot proves that one tube group
// discharged, not that the rest of a ship or flank is unable to fire.
const finite=Number.isFinite,rad=Math.PI/180,K=.0026854;
const {flight,sectorGap,batteryProfile,projectileProfile,referenceRate}=require('./gunnery.js');
const {setupBattery,protectedThrough}=require('./exchange_clock.js');
const clamp=(x,a,b)=>Math.max(a,Math.min(b,x));
const signed=x=>(x%360+540)%360-180;
const range=(p,q)=>Math.hypot(p.x-q.x,p.n-q.n);
const bb=e=>e.active&&e.visible!==false&&(e.kind||e.profile?.binding?.kind)==='Battleship';
const incoming=e=>bb(e)&&!e.incomingBlocked&&e.profile?.binding?.mainBatteryAvailable!==false;
const timeFactor=(r,t=0)=>{
  if(!r)return 1;
  let charge=0;
  for(const until of r.until)charge+=clamp((until-t)/r.ramp,0,1);
  // Account for unobserved boosts, skills, dispersion and shot timing.
  // Never reduce torpedo, contact, terrain or non-firing turret risk.
  return 1-.75*charge/r.mounts;
};
// Align a numerical arc once, before distributing it into time buckets.
// Keep the original reported reference separately for lossless replay.
function interceptRay(p){
  const q=p.terminal;
  if(!q)return p;
  if(![q.ux,q.un,q.dt,q.dk,q.slope,q.horizontalKmS].every(finite)||
     Math.abs(Math.hypot(q.ux,q.un)-1)>.001||!(q.slope>0&&q.horizontalKmS>0)||
     !Array.isArray(q.knots)||![5,9].includes(q.knots.length)||
     !q.knots.every((a,i)=>Array.isArray(a)&&a.length===3&&a.every(finite)&&
       a[0]<=0&&a[1]<=0&&(!i||a[0]>q.knots[i-1][0]&&a[1]>q.knots[i-1][1]))||
     q.knots.at(-1)[0]!==0||q.knots.at(-1)[1]!==0)return p;
  return {...p,eta:p.eta+q.dt,x:p.x+q.dk*q.ux,n:p.n+q.dk*q.un,ux:q.ux,un:q.un,
    heightM:0,slope:q.slope,horizontalKmS:q.horizontalKmS,descending:q.knots};
}
function bindSalvos(obs){
  const log=obs.salvoObservation;
  if(!log||log.state!=='observed'||!finite(log.clock)||Math.abs(log.clock-obs.now)>.001||
     !(log.lag>=0&&log.lag<=1.5)||!Array.isArray(log.sources)||log.sources.length>64||
     !Array.isArray(log.shells)||log.shells.length>256)return obs;
  const clocks=new Map(),byId=new Map();
  // A full volley seen from a previously bound but now missing ship is
  // useful for a brief defensive manoeuvre only. Keep it out of the
  // visible gun clocks, target selection and long crossing permissions.
  const shadow=[];
  const absent=Array.isArray(log.unseenBatteries)&&log.unseenBatteries.length<=32?log.unseenBatteries:[];
  for(const row of absent){
    const e=obs.enemies.find(q=>q.active&&q.visible===false&&q.id===row?.id&&
      q.parameterId===row.parameterId&&(q.kind||q.profile?.binding?.kind)==='Battleship');
    if(!e||!(e.lastSeenAge>=0&&e.lastSeenAge<=60)||!Number.isInteger(row.sourceVehicle)||row.sourceVehicle<=0||
       absent.some(q=>q!==row&&(q?.id===row.id||q?.sourceVehicle===row.sourceVehicle)))continue;
    const gun=batteryProfile(e.parameterId);
    if(!gun||gun.mounts!==row.mounts||!Array.isArray(row.fired)||row.fired.length!==gun.mounts||
       !row.fired.every((p,i)=>p?.index===i&&finite(p.age)&&p.age>=.75&&p.age<=e.lastSeenAge+log.lag+1.5&&
         finite(p.interval)&&p.interval>2&&p.interval<=gun.reload))continue;
    const ages=row.fired.map(p=>p.age);
    if(Math.max(...ages)-Math.min(...ages)>Math.min(gun.reload/2,8))continue;
    const until=Math.min(...row.fired.map(p=>.82*p.interval-p.age-.6-log.lag));
    if(until>0)shadow.push({...row,until});
  }
  const openWater=obs.combatProfile?.solver==='open_water_gunnery';
  for(const row of log.sources){
    const light=openWater&&row?.light===true;
    const e=obs.enemies.find(e=>e.id===row?.id&&e.parameterId===row.parameterId&&
      (light?e.active&&e.visible!==false&&['Cruiser','Destroyer'].includes(e.kind||e.profile?.binding?.kind):bb(e)));
    if(!e||clocks.has(e.id)||!Number.isInteger(row.mounts)||row.mounts<1||row.mounts>16||
       !(row.baseReload>=(light?1:3)&&row.baseReload<=120)||!Array.isArray(row.fired)||!row.fired.length)continue;
    if(light){
      const entry=revision.fleet('fire-profiles').ships[e.parameterId];
      const banks=entry?.groups.filter(g=>g.role==='main');
      if(!banks||entry.kind!==(e.kind||e.profile?.binding?.kind)||banks.length!==1||
         !banks[0].indexed||banks[0].mounts.length!==row.mounts||
         banks[0].mounts.some(m=>m.reload<row.baseReload))continue;
    }
    const indices=new Set();
    let good=true;
    const until=[];
    for(const gun of row.fired){
      if(!Number.isInteger(gun?.index)||gun.index<0||gun.index>=row.mounts||indices.has(gun.index)||
          !finite(gun.age)||gun.age<0||gun.age>=row.baseReload||!finite(gun.interval)||
          gun.interval>row.baseReload||gun.interval<=(light?0:2)){good=false;break;}
      indices.add(gun.index);
      // Full pressure comes back before the base timer. Measured faster
      // cycling can only shorten the estimated quiet interval.
      until.push(Math.max(0,.82*gun.interval-gun.age-.6-log.lag));
    }
    if(!good)continue;
    const fired=until.length;
    // A retreating BB may only have its aft mounts available. Do not
    // confuse a hidden forward battery with one that was seen firing.
    const masked=[];
    if(!openWater&&fired<row.mounts&&e.motionEstimate?.speedIsMeasured&&finite(e.h)&&finite(e.yaw)){
      const bearing=Math.atan2(obs.own.x-e.x,obs.own.n-e.n)/rad;
      const lateral=Math.abs((e.speed||0)*Math.sin((e.h-bearing)*rad)-
        obs.own.speed*Math.sin((obs.own.h-bearing)*rad))*K/Math.max(.5,range(e,obs.own))/rad;
      for(let i=0;i<row.mounts;i++)if(!indices.has(i)){
        const gap=sectorGap(row.parameterId,i,row.mounts,bearing-e.h);
        const enter=Math.min(12,(gap-4)/(Math.max(1.6,Math.abs(e.yaw)+.8)+lateral));
        if(enter>0){until.push(enter);masked.push(i);}
      }
    }
    const clock={mounts:row.mounts,until,ramp:Math.max(2,.18*row.baseReload),
      allFired:fired===row.mounts,
      // A currently masked turret can unmask earlier than one we saw
      // discharge. Never turn that geometric limit into a reload timer.
      batteryIn:Math.min(...until.slice(0,fired)),
      guardIn:until.length===row.mounts?Math.min(...until):0};
    clocks.set(e.id,clock);
    byId.set(e.id,{id:e.id,observed:fired,masked,total:row.mounts,guardIn:clock.guardIn,
      weight:timeFactor(clock),fired:row.fired});
  }
  const anchor=log.nativeOwnKm;
  if(anchor!=null&&(!Array.isArray(anchor)||anchor.length!==2||!anchor.every(finite)))return obs;
  const dx=anchor?obs.own.x-anchor[0]:0,dn=anchor?obs.own.n-anchor[1]:0;
  const shells=log.shells.filter(p=>p&&[p.eta,p.x,p.n,p.ux,p.un].every(finite)&&
    Math.abs(Math.hypot(p.ux,p.un)-1)<.001).map(p=>({...p,x:p.x+dx,n:p.n+dn}));
  const impacts=new Map(),otherGunfire=new Map();
  const nearby=[];
  for(const s of shells){
    const ray=interceptRay(s);
    const along=ray.descending?clamp((obs.own.x-ray.x)*ray.ux+(obs.own.n-ray.n)*ray.un,
      ray.descending[0][1],0):0;
    if(!(ray.eta>0&&ray.eta<=18)||
       Math.hypot(ray.x+ray.ux*along-obs.own.x,ray.n+ray.un*along-obs.own.n)>.9+.16*ray.eta)continue;
    nearby.push(s);
    const i=Math.max(1,Math.round(ray.eta*2));
    // Preserve the gun and station clocks while small-calibre salvos
    // are in flight. They enter the same short-term comparison without
    // suspending the entire approach or creating a BB threat.
    const pool=s.light?otherGunfire:impacts;
    if(!pool.has(i))pool.set(i,[]);
    const curve=flight(s.ammo,s.travelKm);
    const profile=projectileProfile(s.ammo);
    pool.get(i).push({...ray,profile,...(!ray.descending&&curve&&finite(s.heightM)?{slope:Math.tan(curve.fall*rad),
      horizontalKmS:curve.velocity*.00275*Math.cos(curve.fall*rad)}:{})});
  }
  const batteries=[];
  const hints=Array.isArray(log.aimHints)&&log.aimHints.length<=64?log.aimHints:[];
  const sync=Array.isArray(log.turretHints)&&log.turretHints.length<=256?log.turretHints:[];
  const enemies=obs.enemies.map(e=>{
    if(!bb(e))return openWater&&clocks.has(e.id)?{...e,fireCycle:clocks.get(e.id)}:e;
    const cycle=clocks.get(e.id),capacity=batteryProfile(e.parameterId);
    const exchangeClock=setupBattery(obs,e,cycle,capacity);
    if(exchangeClock?.slew&&finite(e.h)){
      const seen=new Set();
      const sample=sync.filter(s=>s?.id===e.id&&s.parameterId===e.parameterId&&
        Number.isInteger(s.index)&&s.index>=0&&s.index<capacity.mounts&&
        finite(s.yaw)&&Math.abs(s.yaw)<=360&&finite(s.age)&&s.age>=0&&s.age<=1.5&&
        finite(exchangeClock.base[s.index]));
      if(sample.length&&sample.every(s=>!seen.has(s.index)&&seen.add(s.index))){
        exchangeClock.sync=sample.map(s=>({index:s.index,age:s.age,
          bearing:(e.h+exchangeClock.base[s.index]+s.yaw+720)%360}));
      }
    }
    const hint=hints.find(h=>h?.id===e.id&&h.parameterId===e.parameterId&&finite(h.age)&&
      h.age>=0&&h.age<=2.5&&finite(h.bearing)&&h.bearing>=0&&h.bearing<=360&&
      finite(h.distance)&&h.distance>0&&h.distance<=45);
    if(hint&&exchangeClock){
      const a=(obs.own.h-(obs.own.courseSlip||0))*rad;
      const lead=K*obs.own.speed*exchangeClock.flight;
      const x=obs.own.x+lead*Math.sin(a)-e.x,n=obs.own.n+lead*Math.cos(a)-e.n;
      const error=Math.abs(signed(hint.bearing-Math.atan2(x,n)/rad));
      const difference=Math.abs(Math.hypot(x,n)-hint.distance);
      exchangeClock.aim={...hint,error,rangeError:difference,
        plausible:error<=5&&difference<=.65+hint.age*.16};
    }
    batteries.push({id:e.id,nominalAlpha:capacity?.alpha??null,reload:capacity?.reload??null,
      observed:byId.get(e.id)?.observed??0,mounts:capacity?.mounts??null,
      allFired:cycle?.allFired??false,flightS:exchangeClock?.flight??null,
      aimHint:exchangeClock?.aim,
      turretHints:exchangeClock?.sync,
      earliestNewArrivalS:exchangeClock?protectedThrough(exchangeClock,exchangeClock.d):null,
      guardIn:cycle?.guardIn??0,unobstructedRange:incoming(e)&&range(e,obs.own)<=e.profile?.range,
      readinessWeight:timeFactor(cycle)});
    return cycle||exchangeClock?{...e,...(cycle?{fireCycle:cycle,fireWeight:timeFactor(cycle)}:{}),
      ...(exchangeClock?{exchangeClock}:{})}:e;
  });
  return {...obs,enemies,impacts,otherGunfire,salvoReview:{lag:log.lag,sources:[...byId.values()],shells:nearby,batteries,
    ...(shadow.length?{unseenBatteries:shadow}:{}),
    ownBurning:typeof log.ownBurning==='boolean'?log.ownBurning:null,serverTimersKnown:false}};
}

// Compare a shell's actual dispersed ray with the swept projected hull,
// not with the centre of an assumed circular blast. Longitudinal uncertainty
// accounts for waterline vs superstructure interception and travel time.
function impactExposure(shells,own,hull){
  if(!shells?.length)return 0;
  const sx=Math.sin(own.h*rad),sn=Math.cos(own.h*rad);
  const axis=hull?.axis||.25,beam=hull?.beam||.035;
  let loss=0;
  for(const p of shells){
    const x=own.x-p.x,n=own.n-p.n;
    const side=Math.max(0,Math.abs(x*p.un-n*p.ux)-Math.abs(sx*p.un-sn*p.ux)*axis-beam);
    const along=Math.max(0,Math.abs(x*p.ux+n*p.un+.060)-Math.abs(sx*p.ux+sn*p.un)*axis-beam);
    // Only a relative exposure score; these are not calibrated hit odds.
    let heightRisk=1;
    if(finite(p.slope)){
      const centre=p.heightM-1000*(x*p.ux+n*p.un)*p.slope;
      const half=1000*(Math.abs(sx*p.ux+sn*p.un)*axis+beam)*p.slope;
      const outside=Math.max(0,-5-centre-half,centre-half-30);
      heightRisk=Math.exp(-.5*(outside/12)**2);
    }
    loss+=heightRisk*Math.exp(-.5*((side/.050)**2+(along/.14)**2));
  }
  return loss;
}

function movementReserve(own,rows,cruise,radius,rudderTime){
  if(!rows.length||!(cruise>0&&radius>0))return 0;
  const speed=Math.max(0,own.speed),pace=clamp(speed/cruise,0,1);
  const horizon=clamp(rudderTime+radius/(K*cruise)*.65,10,26);
  let near=0,spread=0;
  for(const r of rows){
    if(r.distance>14)continue;
    const closing=Math.max(0,r.closingKmS||0);
    // Space for a turn plus travel during the rudder and yaw response.
    const inner=.65+radius*2+closing*horizon;
    const room=clamp((inner+2-r.distance)/2,0,1);
    const loss=clamp((inner-r.distance+1)/2,0,1);
    // If two sources will straddle us, losing way before either presents
    // a firing window is a debt even if the instantaneous angle is small.
    for(const s of rows){
      if(r===s||s.distance>14)continue;
      const gap=Math.abs(signed(r.bearing-s.bearing));
      const crossing=Math.max(0,Math.min(gap,180-gap)-35)/55;
      const distance=Math.max(r.distance,s.distance);
      spread=Math.max(spread,crossing*clamp((13-distance)/6,0,1));
    }
    near=Math.max(near,room*.6+loss+.45*clamp((9-r.distance)/4,0,1));
  }
  return near*(1+.7*(1-pace))+spread*(.55+1.5*(1-pace)**2);
}

// Distance consumed before a new order can build speed and turn out.
// Use relative velocities (including the hull's slip), not a range veto.
function projectedRoom(own,foes,radius,seconds){
  const route=(own.h-(own.courseSlip||0))*rad;
  const vx=K*own.speed*Math.sin(route),vn=K*own.speed*Math.cos(route);
  let worst=Infinity;
  for(const e of foes){
    if(!incoming(e))continue;
    const x=e.x-own.x,n=e.n-own.n;
    const dx=K*(e.speed||0)*Math.sin(e.h*rad)-vx,dn=K*(e.speed||0)*Math.cos(e.h*rad)-vn;
    const rate=dx*dx+dn*dn,closing=-(x*dx+n*dn);
    const t=rate>1e-10?clamp(closing/rate,0,seconds):0;
    const closest=Math.hypot(x+dx*t,n+dn*t);
    const buffer=.65+2*radius+Math.max(0,closing/Math.max(.1,Math.hypot(x,n)))*6;
    worst=Math.min(worst,closest-buffer);
  }
  return worst;
}

// A head-on group has little angular spread until very late. Evaluate
// how many weapons can still bear when we have used up a turn's worth
// of sea room. This is a loss of options, not a fixed distance limit.
// The caller supplies the same terrain-screened batteries for every
// firing target on this pose. No estimated kill removes a source.
function approachExposure(ship,rows,smallCraftRisk,window){
  if(!rows.length||!(window.radius>0&&window.cruise>0))return 0;
  const turn=window.radius,scale=window.cruise*K;
  const response=clamp(window.helm+turn/scale,9,28);
  let sum=0,driving=0,closest=Infinity,spread=0;
  for(const r of rows){
    const towards=Math.max(0,r.closingKmS||0);
    const atResponse=r.distance-towards*response;
    const load=clamp((13-atResponse)/5,0,1)*clamp(r.fireWeight??1,.15,1);
    sum+=load;
    if(!load||towards<.01)continue;
    const gap=atResponse-(.65+2*turn);
    if(gap<closest){driving=load;closest=gap;}
    for(const other of rows)if(other!==r&&other.distance<14){
      const delta=Math.abs(signed(other.bearing-r.bearing));
      spread=Math.max(spread,clamp((Math.min(delta,180-delta)-30)/40,0,1));
    }
  }
  const crowd=clamp(sum-driving+.6*clamp(smallCraftRisk||0,0,1),0,1.7);
  if(!crowd||!driving)return 0;
  const limited=clamp((3*turn-closest)/(3*turn),0,1.5);
  const stalled=clamp(1-Math.max(0,ship.speed)/(window.cruise*.5),0,1);
  return limited*driving*crowd*(1+.5*spread+.6*stalled);
}

// The reference is physical, never the opponent we want to shoot. A gun
// with no reliable discharge time remains potentially available. Keep the
// current terrain mask separate: a projected pose can leave the shadow.
function batterySchedule(obs,window,hull){
  if(obs.combatProfile?.solver!=='secondary_surface'||!obs.secondaryRangeKnown||
     !obs.incomingForecast||!window||!(hull?.beam>0))return null;
  const sources=new Map();
  for(const e of obs.enemies){
    if(!bb(e)||!e.incomingReviewed||e.profile?.binding?.mainBatteryAvailable===false)continue;
    const profile=batteryProfile(e.parameterId);
    if(!profile)continue;
    const d=range(obs.own,e),flightTime=flight(profile.ammo,d)?.seconds;
    if(!flightTime)continue;
    const until=e.fireCycle?.guardIn||0;
    sources.set(e.id,{id:e.id,until,flightTime,distance:d,rate:profile.rate,alpha:profile.alpha,
      masked:e.incomingBlocked===true,observed:!!e.fireCycle,
      usable:!e.incomingBlocked&&d<=Math.min(e.profile.range,obs.combatProfile.role==='secondary_cruiser'?18:16)});
  }
  if(sources.size<2)return null;
  // The estimate is a relative cost over one response horizon. Direct
  // in-flight events use their own ray, direction and remaining time.
  const horizon=clamp(window.helm+2*window.radius/(K*window.cruise),12,32);
  return {sources,referenceRate:referenceRate(),horizon,helm:window.helm,radius:window.radius,
    reach:obs.sustainedSecondaryRangeKm||obs.secondaryRangeKm,beam:hull.beam};
}

function overlappingFire(schedule,ship,rows,t){
  if(!schedule||rows.length<2||t>schedule.horizon)return 0;
  let total=0,largest=0;
  for(const row of rows){
    const s=schedule.sources.get(row.id);
    if(!s||s.until>t||!(row.fireWeight>0))continue;
    // Use the projected speed, including power-up and turn drag. At short
    // ranges a moving hull has little lateral travel before impact. A long
    // flight only helps if there is steerage to exploit it.
    const dt=Math.max(0,(s.flightTime*row.distance/s.distance)-.5);
    const arc=K*Math.abs(ship.speed)*dt/schedule.radius;
    const lateral=schedule.radius*(1-Math.cos(Math.min(Math.PI/2,arc)))*
      Math.min(1,dt/(2*schedule.helm));
    const unavailable=schedule.beam/(schedule.beam+lateral);
    const prox=2/(1+(row.distance/schedule.reach)**2);
    const mass=s.rate/schedule.referenceRate*row.fireWeight*prox*unavailable;
    largest=Math.max(largest,mass);total+=mass;
  }
  return Math.max(0,total-largest);
}


// A narrowing safe cone is a different constraint from a distant
// observer on the other side. Project the whole enemy flow through one
// steering response before deciding how much room can be spent.
function closingFork(own,foes,helm){
  const dt=clamp(helm+8,12,22);
  const ahead=(s,a)=>({x:s.x+dt*K*(s.speed||0)*Math.sin(a*rad),n:s.n+dt*K*(s.speed||0)*Math.cos(a*rad)});
  const point=ahead(own,own.h-(own.courseSlip||0));
  const projected=[];
  for(const e of foes){
    const b=Math.atan2(own.x-e.x,own.n-e.n)/rad;
    const closing=(e.speed||0)*Math.cos((e.h-b)*rad);
    if(closing<=4)continue;
    const future=ahead(e,e.h);
    if(range(point,future)>=Math.min(range(own,e),12))continue;
    const next=Math.atan2(point.x-future.x,point.n-future.n)/rad;
    for(const other of projected){
      const gap=Math.abs(signed(next-other.next));
      if(Math.min(gap,180-gap)>60)return [other.id,e.id];
    }
    projected.push({id:e.id,next});
  }
  return [];
}

// A controlled approach between two bow bearings can support both
// batteries. A target already past our beam is not that relationship.
// This is computed from the whole group, before selecting any one of them.
function splitApproach(own,rivals,reach){
  let left=false,right=false;
  for(const e of rivals){
    if(range(own,e)>reach)continue;
    const b=signed(Math.atan2(e.x-own.x,e.n-own.n)/rad-own.h);
    if(Math.abs(b)>=60)continue;
    if(b<0)left=true;
    if(b>0)right=true;
  }
  return left&&right;
}

// Compare both endpoints against the same forecast contact and time.
// Turn-back duration schedules the decision, independent of the length
// of a tactical rollout (which depends on the battery reload).
function rejoinGain(own,course,enemy,seconds){
  const track=(own.h-(own.courseSlip||0))*rad,move=own.speed*K*seconds;
  const straight=Math.hypot(enemy.x-own.x-Math.sin(track)*move,enemy.n-own.n-Math.cos(track)*move);
  return straight-range(course,enemy);
}

// Compare recovery before pruning solely on exposure angle. If every
// low-aspect course leads into a pass that cannot be escaped, a moving
// single-beam transit at range can be preferable. Collision/torpedo/dual
// beam exclusions remain in force. The analysis never needs a gun target.
function controlFrontier(pool,obs,window,covered=[]){
  if(window?.returnDue&&!interruptsManeuver(obs)&&!window.converging){
    // Keep a protected firing leg if a full turn would run through
    // another loaded battery before we can recover the angle. Evaluate
    // the same physical envelope for every subject.
    const current=pool.filter(v=>v.combo.target===window.target);
    const rejoin=current.filter(v=>v.combo.gear>=3&&v.combo.side===window.side&&
      !v.collision&&!v.torpedoHits&&!v.maxDualBeamRun&&v.minimumBeamDistance>=8&&
      !v.deadEnd&&!v.pinned&&v.escapeRoom>=0&&v.combo.mode==='track'&&v.combo.angle<90&&
      !(v.armedBeamSeconds>0)&&
      v.rejoinGainKm>0&&
      v.flightExposure<=Math.min(...current.map(q=>q.flightExposure))+.25);
    if(rejoin.length){
      window.reserved={before:pool.length,after:rejoin.length,reason:'reenter_before_secondary_exit'};
      return rejoin;
    }
  }
  if(!window?.converging||obs.lineSearch?.urgent||interruptsManeuver(obs)||obs.grounded||obs.own.obstructed||
     obs.engagementLine?.homeDefense?.returning||!pool.length)return pool;
  const free=pool.filter(v=>!v.collision&&!v.torpedoHits&&v.maxDualBeamRun<2&&
    v.closeTorpedoExposureSeconds<.5&&v.earlyMinTorpedoKm>=5&&!v.deadEnd&&!v.pinned);
  if(!free.length)return pool;
  // Compare the room purchased by a turn with the time actually spent
  // exposed to loaded guns. A blind ban on every 60-degree transit often
  // selects the last few seconds of safety before an unavoidable crossing.
  const sweep=60*rad*window.radius/(window.cruise*.80*K);
  const exposes=v=>v.minimumBeamDistance<5.5||
    v.armedPass>Math.max(8,sweep)&&v.escapeRoom<2;
  const exits=free.filter(v=>v.combo.gear>=3&&v.escapeRoom>0&&v.exitSpeed>=window.cruise*.50&&!exposes(v));
  const best=Math.max(...exits.map(v=>v.escapeRoom));
  const low=Math.min(...free.map(v=>v.flightExposure));
  const protectedMotion=v=>v.combo.gear>=2&&v.exitSpeed>=window.cruise*.46&&
    v.flightExposure<=low+.25&&v.earlyBeamSeconds<2&&v.minimumBeamDistance>=6;
  // Before all fast exits disappear, keep the protected positive-room
  // alternatives. Falling back to unrestricted angle ranking here can
  // select a perfectly bow-on line that will run out of water.
  if(window.rivals.length>1&&best<window.radius&&free.some(v=>v.escapeRoom<0)){
    const routes=free.filter(v=>protectedMotion(v)&&v.escapeRoom>0&&v.armedPass<=.75);
    if(routes.length){
      const floor=Math.min(window.radius,.8*Math.max(...routes.map(v=>v.escapeRoom)));
      const retained=routes.filter(v=>v.escapeRoom>=floor);
      window.reserved={before:pool.length,after:retained.length,margin:floor,reason:'last_protected_exit'};
      return retained;
    }
  }
  // Preserve the best working ranges. A practicable way out is enough;
  // no bonus for sailing far beyond the secondary battery.
  const reserve=Math.min(2.25,best*.72);
  if(!exits.length||!free.some(v=>v.escapeRoom<.8))return pool;
  const nearby=exits.filter(v=>v.escapeRoom>=reserve);
  if(window.rivals.length===1&&window.window===0&&window.rivalDistance>6.5)return pool;
  const options=nearby.filter(v=>v.flightExposure<=low+.5);
  if(!options.length)return pool;
  // Reserve is preferred room after two turning radii and closure.
  // Keep moving, well-protected lines which still have positive room.
  // Do not force a beam transit just to buy a larger numerical margin.
  const limit=Math.min(...options.map(v=>v.armedPass));
  // A third sustained threat can cover a turn out of the bow pair.
  // Retain positive extended room in that case, not only room until the
  // next steering response. Remote and masked observers are not rivals.
  const protectedPaths=window.fork?.length?[]:free.filter(v=>protectedMotion(v)&&
    (v.escapeRoom>=Math.min(reserve,window.radius)||window.paired&&v.responseRoom>0&&
       (window.rivals.length===2||v.escapeRoom>0))&&
    v.armedPass<=Math.min(limit+.15,.75));
  // For two enemies actually closing into a fork, keep the high-speed
  // exit and separately report any protected firing leg. Every opponent
  // stays alive in both forecasts, even if a salvo could be lethal.
  if(window.paired&&window.fork?.length)for(const v of free){
    if(protectedMotion(v)&&v.responseRoom>0&&v.escapeRoom>0&&!v.maxDualBeamRun&&
       v.armedPass<=.75&&!options.includes(v))covered.push(v);
  }
  for(const p of protectedPaths)if(!options.includes(p))options.push(p);
  // The same path is unsafe regardless of who we aim at. A contact
  // with no surviving course must not restore a rejected movement.
  const selected=protectedPaths.length?options.filter(v=>v.armedPass<=Math.max(.75,Math.min(limit,1.5))):options;
  window.reserved={before:pool.length,after:selected.length,margin:reserve,protected:protectedPaths.length,reason:'retain_maneuver_room'};
  return selected;
}

// Compare holding each available telegraph through an actual engine
// response, then going to full. Computing a fresh FULL-only recovery
// estimate at every tick produces FULL -> HALF -> FULL as the engine
// crosses the threshold, even when the enemy has not fired again.
function powerSchedule(obs,w,physics,interval){
  const base=w.match;
  if(base===4||(!w.loadedSoon&&!(w.window>0)))return {gear:base};
  const supply=w.loadedSoon?0:w.window;
  const duration=Math.max(2,Math.min(24,supply));
  const review=clamp(Math.max(2*interval,w.helm*.6),3,6);
  const desired=w.cruise*clamp(.68+.07*(w.front?1:0)+.04*clamp(w.closure/10,-1,1),.61,.81);
  const from=obs.applied.gear;
  const forecast=order=>{
    let ship=obs.own,gear=from,rudder=obs.applied.rudder||0;
    for(let at=0;at<duration;at+=.5){
      const target=at<review?order:4;
      gear+=Math.sign(target-gear);
      rudder-=Math.sign(rudder);
      ship=physics.step(ship,gear,rudder,.5);
    }
    return ship.speed;
  };
  const best=forecast(4);
  const needed=Math.min(desired,best);
  const choices=[{gear:4,speed:best}];
  let gear=4;
  for(let g=base;g<4;g++){
    const speed=forecast(g);
    choices.push({gear:g,speed});
    const loss=g<from?.10:.55;
    if(speed>=needed-loss){gear=g;break;}
  }
  return {gear,choices,needed,desired,review,deadline:supply};
}

// Holding an existing shot for a few seconds and leaving on the
// subsequent leg can beat both an immediate turn and a permanent chase.
// Schedule from the battery's observed ready timestamp. No fresh interval
// is granted on each replan, and no assumed kill removes any enemy.
function firingPasses(obs,w,paths){
  if(!w?.converging||obs.lineSearch?.urgent||interruptsManeuver(obs)||
     obs.grounded||obs.own.obstructed||obs.engagementLine?.homeDefense?.returning||
     obs.openingDeparture?.active||obs.own.speed<.55*w.cruise)return [];
  const active=w.rivals.map(id=>obs.enemies.find(e=>e.id===id&&incoming(e))).filter(Boolean);
  if(active.length<2||!active.some(e=>range(obs.own,e)<11))return [];
  const earliest=Math.min(...obs.bank.filter(b=>b.available!==false).map(b=>b.readyAt-obs.now));
  if(!(earliest>=.5&&earliest<=clamp(w.helm+2,5,10)))return [];
  // Qualifying first legs need useful guns, positive way, and must be
  // pointing at their current sector. Future legs get no early exclusions
  // based on the shooting value of a different target.
  const prior=obs.commitment;
  if(prior?.mode!=='track'||prior.gear<3||prior.reloadHull)return [];
  // A two-leg option may extend an existing firing line. Reversing a
  // committed exit in order to invent a new first leg is not an extension.
  const start=paths.filter(v=>v.combo.mode==='track'&&v.combo.gear>=3&&!v.combo.reloadHull&&
    v.combo.target===prior.target&&v.combo.side===prior.side&&v.combo.angle===prior.angle&&
    v.firstUseful!=null&&v.firstUseful<=earliest+1&&!v.earlyBeamSeconds&&v.earlyMinTorpedoKm>=5&&
    v.firstLandContact==null&&!v.torpedoHits&&v.initialTargetDistance<=obs.secondaryRangeKm&&
    v.escapeRoom<2.25&&v.combo.angle<90&&v.combo.angle<=45);
  start.sort((a,b)=>a.firstUseful-b.firstUseful||b.earlyFullArc-a.earlyFullArc||b.score-a.score);
  if(!start.length)return [];
  const source=start[0];
  const exits=paths.filter(v=>v.combo.gear>=3&&v.escapeRoom>source.escapeRoom&&v.minimumBeamDistance>=5.5&&
    v.combo.mode!=='route'&&!v.combo.reloadHull&&!v.collision&&!v.torpedoHits&&v.maxDualBeamRun<2&&!v.deadEnd&&!v.pinned);
  const result=[];
  for(const side of [-1,1]){
    const options=exits.filter(v=>v.combo.side===side).sort((a,b)=>
      (b.score-.18*b.armedPass)-(a.score-.18*a.armedPass));
    if(options.length)result.push({approach:source.combo,
      turn:{after:source.firstUseful,follow:options[0].combo,reason:'fire_before_turn'}});
  }
  return result;
}

// Determine the protection deadline before evaluating an offensive target.
// Estimate the time to recover steerage way by stepping the bound propulsion
// model, not by assuming that ordering FULL instantly creates speed.
function opportunity(obs,model,physics,postures){
  const own=obs.own,cruise=model.motion?.propulsion?.max_forward;
  const radius=model.motion?.turning_radius_km;
  if(!(cruise>0&&radius>0)||!obs.engagementLine||!obs.combatProfile||!physics?.step)return null;
  const radiusKm=obs.secondaryRangeKm,light=obs.combatProfile.role==='secondary_cruiser';
  const watched=obs.enemies.filter(e=>{
    if(!incoming(e))return false;
    const approach=Math.cos(Math.atan2(own.x-e.x,own.n-e.n)-e.h*rad)*(e.speed||0);
    return range(own,e)<=Math.min(light?18:14+Math.max(0,approach)*K*16,e.profile.range);
  });
  // Re-evaluate the return route even if the last battleship has sunk.
  // A withdrawing small target is no reason to drift out of secondary range.
  const subject=obs.enemies.find(e=>e.id===obs.lineSearch?.chosen&&e.active&&e.visible!==false);
  if(!watched.length&&(!subject||Math.abs(signed(Math.atan2(subject.x-own.x,subject.n-own.n)/rad-own.h))<90))return null;
  // A distant broadside at steady or increasing separation remains in
  // the incoming fire calculation, but does not own the local chase.
  const lasting=watched.filter(e=>range(own,e)<=radiusKm+1||
    projectedRoom(own,[e],radius,32)<radiusKm-3);
  const rivals=lasting.length?lasting:watched;
  const distant=watched.filter(e=>!rivals.includes(e)).map(e=>e.id);
  let recover=0,s=own;
  while(s.speed<.74*cruise&&recover<22){
    s=physics.step(s,4,0,.5);recover+=.5;
  }
  const rate=Math.max(.2,cruise*.75*K/radius/rad);
  const helm=1/Math.max(.01,model.motion.rudder_rate_per_second||.1);
  const turn=2*Math.sqrt(6*helm/rate)+Math.max(1,model.motion.yaw_tau||0);
  const restore=Math.max(recover,turn)+1;
  const window=rivals.length?Math.min(...rivals.map(e=>e.fireCycle?.guardIn||0)):0;
  const loadedSoon=rivals.some(e=>e.fireCycle?.batteryIn===0);
  const present=obs.enemies.filter(e=>incoming(e)&&range(own,e)<Math.min(12,e.profile.range));
  const focused=subject;
  const look=clamp(helm+120/rate+16,35,65);
  // A momentary slowdown must not erase the danger of resuming the
  // original line. Also evaluate continued propulsion along that bearing.
  const free=Math.min(projectedRoom(own,rivals,radius,look),
    projectedRoom({...own,speed:Math.max(own.speed,.8*cruise)},rivals,radius,look));
  const approaching=rivals.some(e=>{
    const toward=Math.atan2(own.x-e.x,own.n-e.n);
    return range(own,e)<=10&&Math.cos(toward-e.h*rad)*(e.speed||0)-
      Math.cos(toward-own.h*rad)*own.speed>6;
  });
  const converging=(free<2.25||approaching)&&rivals.some(e=>range(own,e)<12)&&
    (rivals.length>=2||rivals.some(e=>Math.cos((Math.atan2(own.x-e.x,own.n-e.n)-e.h*rad))*(e.speed||0)>4));
  const fork=converging?closingFork(own,rivals,helm):[];
  const rivalDistance=rivals.length?Math.min(...rivals.map(e=>range(own,e))):null;
  const paired=converging&&obs.secondaryRangeKnown&&radiusKm>0&&splitApproach(own,rivals,radiusKm);
  const data={rivals:rivals.map(e=>e.id),paired,rivalDistance,distant,fork,pressing:present.length,window,loadedSoon,restore,recover,turn,cruise,radius,helm,look,free,converging,
    phase:window>restore+2?'reloading':window>0?'recover':'guard'};
  if(!focused||!(radiusKm>0)||!obs.secondaryRangeKnown||obs.lineSearch.urgent||
      interruptsManeuver(obs)||obs.crossfireCourse||own.obstructed||
      obs.engagementLine.homeDefense?.returning)return data;
  const d=range(own,focused),b=Math.atan2(focused.x-own.x,focused.n-own.n)/rad;
  const rel=signed(b-own.h),side=Math.sign(rel)||obs.commitment?.side||1;
  const front=Math.abs(rel)<90,angle=front?postures.bow:postures.stern;
  // Position updates can repeat between ticks. For a stern chase use the
  // fitted ground track already available on the observation. Reject stale
  // motion after a stop or reversal. Forward pursuit keeps its own timing.
  const motion=focused.motionEstimate,drift=motion?.localDrift;
  const tracked=!front&&motion?.speedIsMeasured&&!motion.stationaryConfirmed&&drift?.span>=2&&
    drift.east*motion.eastKmPerSecond+drift.north*motion.northKmPerSecond>0&&
    Math.hypot(drift.east,drift.north)<=K*(motion.speedBoundKnots??focused.policy?.speedUpperKnots??45);
  const axial=tracked?(drift.east*Math.sin(b*rad)+drift.north*Math.cos(b*rad))/K:
    (focused.speed||0)*Math.cos((focused.h-b)*rad);
  const component=Math.cos(angle*rad);
  const closure=own.speed*Math.cos((rel+(tracked?own.courseSlip||0:0))*rad)-axial;
  const sustained=obs.sustainedSecondaryRangeKm>0?Math.min(radiusKm,obs.sustainedSecondaryRangeKm):radiusKm;
  const centre=clamp(sustained*.62,Math.min(sustained*.65,2*radius+4.5),sustained*.75);
  // Match radial speed, gradually spending distance above the useful band.
  const aimSpeed=(axial+(d-centre)/(K*35))/component;
  const demand=4*aimSpeed/cruise,prior=obs.commitment?.gear;
  const match=prior>=2&&Math.abs(prior-demand)<.65?prior:clamp(Math.round(demand),2,4);
  const turnBack=helm+Math.max(0,Math.abs(rel)-postures.bow)/rate;
  // An approaching ship may still be falling behind. Compare the relative
  // radial velocity at the paced order too, before commanding a reversal.
  const pacedClosure=cruise*match/4*component-axial;
  const separation=d-Math.max(closure,pacedClosure)*K*turnBack;
  // A marginally positive range rate is not a recovery if even the
  // better of the held and paced orders stays outside for a full turn.
  const stranded=d>sustained&&separation>sustained;
  const returnDue=!front&&d>=centre&&(stranded||
    closure<0&&separation>=sustained-.25&&(axial>=-2||pacedClosure<0))&&
    rivals.every(e=>e.id===focused.id||e.battleshipTrend?.trend==='declining'&&range(own,e)>sustained);
  if((returnDue||d<=Math.min(obs.mainRangeKm||16,radiusKm+4))&&d>2*radius+.65){
    const guardAngle=front?Math.min(angle,light?29:32):Math.max(angle,light?151:148);
    Object.assign(data,{target:focused.id,d,centre,side,front,closure,angle,match,guardAngle,returnDue,turnBack,
      sustainedSecondaryRangeKm:sustained,pacedClosure,separation,groundTrack:!!tracked,
      opening:d-closure*K*(restore+10)>sustained-.5,
      tightening:closure>0&&d-closure*K*(restore+10)<centre});
  }
  return data;
}
module.exports={interceptRay,batterySchedule,overlappingFire,firingPasses,closingFork,splitApproach,powerSchedule,timeFactor,bindSalvos,impactExposure,movementReserve,approachExposure,opportunity,projectedRoom,controlFrontier,rejoinGain};
