'use strict';
const {MAIN_LINE_MIN_P}=require('./line_of_fire.js');
const ACQUIRE_SECONDS=2;
// WP15 (user ruling 2026-12-13): the one obstruction criterion, computed for every visible ship. Our position when
// the battery is ready, the ship's predicted position after ready time + shell flight time, and the shell arc
// between them against the terrain (line.arc). No HUD observation and no comparison between candidates: among
// clear ships the target ranking decides. Without a ballistic terrain model (map not covered) the land-length
// model of line_of_fire.js applies.
// Coarse planning over a reload + flight. This is not the final two-second
// sight solution, nor the torpedo predictor. A measured acceleration is a
// short transient, not a command held until impact. Extrapolate a bounded
// velocity chord with a decaying turn, including stern-first motion.
function fireForecast(e){
  const m=e.motionEstimate;
  if(!m?.speedIsMeasured||![m.eastKmPerSecond,m.northKmPerSecond].every(Number.isFinite))return null;
  const k=.0026854,rad=Math.PI/180;
  const vector=Math.atan2(m.eastKmPerSecond,m.northKmPerSecond)/rad;
  const h=Number.isFinite(m.headingDeg)?m.headingDeg:e.h;
  const relative=((vector-h+540)%360)-180;
  const axis=Number.isFinite(h)?h+(Math.abs(relative)>90?180:0):vector;
  const course=axis+Math.max(-10,Math.min(10,(vector-axis+900)%360-180))*.5;
  const v=Math.hypot(m.eastKmPerSecond,m.northKmPerSecond);
  const upper=Math.min(e.policy?.speedUpperKnots||45,(e.profile?.baseSpeedKnots||45)*1.12)*k;
  const raw=m.course?.turnRateDegS??(m.turnRateSpanSeconds>=4&&m.turnRateResidualDeg<=4?m.turnRateDegS:null);
  const rate=Number.isFinite(raw)&&Math.abs(raw)<=6?raw:0;
  const accel=m.accelerationSpanSeconds>=3&&Number.isFinite(m.accelerationKmS2)?
    Math.max(-.003,Math.min(.003,m.accelerationKmS2)):0;
  return {headingAt:seconds=>h+rate*seconds/(1+seconds/20),positionAt(seconds){
    const dir=(course+.5*rate*seconds/(1+seconds/20))*rad;
    const speed=Math.max(0,Math.min(upper,v+accel*Math.min(seconds/2,2)));
    const travel=seconds*speed;
    return {x:e.x+travel*Math.sin(dir),n:e.n+travel*Math.cos(dir)};
  }};
}

// Use the elevation of the intended impact region on the original lead
// line. Game world units are 30 m; a ship model unit represents 15 m.
// Unknown profiles keep the water-plane estimate. No horizontal retarget.
function impactHeight(e,origin,point,heading,weapon){
  const deck=e.profile?.binding?.deckHeightM,kind=e.kind||e.profile?.binding?.kind;
  if(!(Number.isFinite(deck)&&deck>0&&Number.isFinite(heading))||
     !['HE','AP'].includes(weapon?.mainAmmo))return 0;
  const dx=origin.x-point.x,dn=origin.n-point.n;
  const angle=Math.abs(((Math.atan2(dx,dn)*180/Math.PI-heading+900)%180)-90);
  const aspect=90-angle,d=Math.hypot(dx,dn),ref=Math.min(6,deck);
  if(kind==='Destroyer')return 2*.8*ref;
  if(weapon.mainAmmo==='HE'){
    if(weapon.combatProfile?.role!=='secondary_cruiser')
      return 2*(kind==='Battleship'?deck+4.8:.8*ref);
    const blend=(v,a,b)=>{const t=Math.min(1,Math.max(0,(v-a)/(b-a)));return t*t*(3-2*t);};
    const end=1-blend(aspect,12,55),far=blend(d,5,13);
    return 2*deck*(.82+.06*far+.20*end*far-.04*end*(1-far));
  }
  if(kind==='Battleship'&&aspect<=45)
    return 2*(deck+4.8-3.8*Math.max(0,(aspect-40)/5));
  return 2*ref*(kind==='Battleship'&&d>16?.65:.12);
}

// Only compare already shootable options. A likely transient opening is
// weak evidence for a switch, never evidence to release a blocked shot.
function windowChoice(ranking,current,held,local=null){
  if(ranking.length<2)return ranking;
  const stable=r=>{
    const path=current.get(r.id);
    return path?.window?.stable!==false&&!path?.courseUncertain;
  };
  const keep=r=>stable(r)||r.rangeKm<=6||r.salvosToKill<=1||
    r.kind==='Destroyer'&&r.rangeKm<=8;
  const steady=ranking.filter(keep);
  if(!steady.length)return ranking;
  const incumbent=ranking.find(r=>r.id===held);
  if(incumbent&&!steady.includes(incumbent))steady.push(incumbent);
  // A ridge screening the ship *now* need not cost the next shot.
  // If every stable alternative is outside the top band, keep a local
  // firing position when its reload-time centre, both lateral probes and
  // the neutral-helm continuation are clear. This is a ranking decision
  // only: the present camera and discharge checks still own their gates.
  if(local&&steady.length<ranking.length&&steady.every(r=>r.tier!==0)){
    const opening=ranking.filter(r=>{
      if(r.tier!==0||!r.shootable||!(r.rangeKm<=local.rangeKm)||!local.fullAtReload?.has(r.id))return false;
      const line=current.get(r.id);
      if(line?.blocked!==false||line.courseUncertain!==false||!(line.readySeconds>=6)||
         line.window?.clearSides!==2)return false;
      const reward=local.yields.find(row=>row.id===r.id);
      return reward?.secondary>0&&!reward.secondaryTerrainUncertain&&!reward.terrainBlocked;
    });
    if(opening.length)return [...opening,...steady];
  }
  return steady;
}

// A masked ship may come round a point during our reload. Compare its
// return line on the same approach as our first usable gun group. Use a
// second projection one acquisition later so a single grazing ray cannot
// pre-empt a clear subject. This is a ranking hint only.
function opensOnReload(row,e,ship,estimate,incoming,held){
  const wait=row?.readySeconds;
  if(!e?.active||e.visible===false||!e.incomingReviewed||!e.incomingBlocked||
     e.profile?.binding?.mainBatteryAvailable===false||!(e.profile?.range>0)||
     !Number.isInteger(e.parameterId)||!incoming||!estimate||!ship||ship.obstructed||
     !Number.isFinite(ship.h+ship.speed+ship.x+ship.n)||row?.blocked!==false||!row.projected||
     row.requiredCourse||!Number.isFinite(wait)||wait<0||wait>16)return false;
  // A separately checked mount may retain the existing subject at the
  // edge of cover. To switch, require a viable alternative course and a
  // clear lateral probe as well as the predicted centre.
  if(!held&&(row.courseUncertain||!row.window?.clearSides))return false;
  if(e.fireCycle?.allFired&&e.fireCycle.guardIn>wait+ACQUIRE_SECONDS)return false;
  const h=(ship.h-(ship.courseSlip||0))*Math.PI/180;
  const dx=ship.speed*.0026854*Math.sin(h),dn=ship.speed*.0026854*Math.cos(h);
  const at=t=>({x:ship.x+t*dx,n:ship.n+t*dn});
  const clear=lag=>{
    const from=estimate.positionAt(wait+lag),own=at(lag);
    if(!from||!(Math.hypot(from.x-own.x,from.n-own.n)<=e.profile.range))return false;
    return incoming({parameterId:e.parameterId,x:from.x,n:from.n},own,t=>at(lag+t),true)?.clear===true;
  };
  return clear(ACQUIRE_SECONDS)&&(clear(0)||clear(ACQUIRE_SECONDS/2));
}

// Only reconsider an obstructed centre. A mount outside its sector,
// still reloading or unable to traverse by the projected time cannot help.
// This evidence guides target selection. It never grants a release.
function mountWindow(line,weapon,now,wait,origin,point,endM){
  const mounts=weapon?.mainMounts,bank=weapon?.bank;
  if(!line.mountArc||!mounts?.length||bank?.length!==mounts.length||
     !Number.isFinite(origin.h)||!Number.isFinite(wait)||wait<0)return null;
  const {canBear,destination,signed}=require('./sustained_tactics.js');
  const rel=signed(Math.atan2(point.x-origin.x,point.n-origin.n)*180/Math.PI-origin.h);
  const clear=[];
  for(let i=0;i<mounts.length;i++){
    const m=mounts[i],g=bank[i];
    if(!g||g.available!==true||!Number.isFinite(g.readyAt)||g.readyAt>now+wait||
        !Number.isFinite(g.yaw)||!(m.rotationSpeedDegS>0)||!canBear(m,rel))continue;
    if(Math.abs(destination(m,rel,g.yaw)-g.yaw)>wait*m.rotationSpeedDegS+1)continue;
    if(line.mountArc(origin,point,endM,i,weapon.combatProfile?.ship_parameter_id)?.clear)clear.push(256*i);
  }
  return clear.length?{clear,weaponReleaseAuthorized:false}:null;
}
class FiringLineReview{
  constructor(){this.current=new Map();this.motion=new Map();}
  motionInputs(now,enemies){
    // Smooth noisy motion estimates only; map decisions are never retained.
    const result=new Map(),next=new Map();
    for(const e of enemies){
      const m=e.motionEstimate;
      if(!e.active||e.visible===false||!m?.speedIsMeasured||m.stationaryConfirmed||
         ![m.eastKmPerSecond,m.northKmPerSecond].every(Number.isFinite))continue;
      const last=this.motion.get(e.id),dt=now-last?.now;
      const continuous=dt>0&&dt<=1&&last.parameterId===e.parameterId&&
        Math.abs(((e.h-last.h+540)%360)-180)<8&&Math.hypot(e.x-last.x,e.n-last.n)<.25;
      const filtered={...m};
      if(continuous){
        const w=1-Math.exp(-dt/1.4);
        for(const k of ['eastKmPerSecond','northKmPerSecond','accelerationKmS2']){
          if(Number.isFinite(m[k])&&Number.isFinite(last.m[k]))
            filtered[k]=last.m[k]+w*(m[k]-last.m[k]);
        }
      }
      next.set(e.id,{now,parameterId:e.parameterId,h:e.h,x:e.x,n:e.n,m:filtered});
      result.set(e.id,{...e,motionEstimate:filtered});
    }
    this.motion=next;
    return result;
  }
  update(now,own,enemies,line,mainRange=16,predict=null,readiness=null,weapon=null){
    this.current.clear();
    const flightOf=km=>{const r=Math.min(mainRange,km);return line?.flightSeconds?line.flightSeconds(r):r*.75;};
    for(const e of enemies){
      if(!e.active||e.visible===false)continue;
      const range=Math.hypot(e.x-own.x,e.n-own.n);
      const timing=range<=mainRange?readiness?.(e):null;
      const wait=timing?.wait??0;
      const origin=timing?.origin??own;
      const estimate=range<=mainRange&&predict?predict(e,wait+flightOf(mainRange)+1):null;
      let point=e,flight=flightOf(Math.hypot(e.x-origin.x,e.n-origin.n));
      if(estimate){
        const atReady=estimate.positionAt(wait);
        if(atReady&&Number.isFinite(atReady.x)&&Number.isFinite(atReady.n))point=atReady;
        for(let k=0;k<2;k++){
          flight=flightOf(Math.hypot(point.x-origin.x,point.n-origin.n));
          const p=estimate.positionAt(wait+flight);
          if(p&&Number.isFinite(p.x)&&Number.isFinite(p.n))point=p;
        }
      }
      const endM=impactHeight(e,origin,point,estimate?.headingAt?.(wait+flight)??e.h,weapon);
      const arc=line?.arc?line.arc(origin,point,endM):null;
      const unavailable=!!line?.arc&&!arc;
      const measured=arc||unavailable?null:line?.measure?.(origin,point);
      const groups=arc?.clear===false?mountWindow(line,weapon,now,wait,origin,point,endM):null;
      const pClear=unavailable?0:arc?(arc.clear||groups?1:0):measured?.pClear??(line&&!line.mainClear(origin,point)?0:1);
      let window;
      if(arc?.clear&&wait>0){
        // Cross-track probes approximate the measured forecast uncertainty,
        // not a safety margin. Recompute every ray, retaining no old verdict.
        const dx=point.x-origin.x,dn=point.n-origin.n,d=Math.hypot(dx,dn);
        const width=Math.min(.4,.012*(wait+flight));
        const offset=d>0?width/d:0;
        const clearSides=[-1,1].filter(s=>line.arc(origin,{x:point.x+s*dn*offset,n:point.n-s*dx*offset},endM)?.clear).length;
        const livePoint=estimate?.positionAt(flightOf(range))||e;
        const current=line.arc(own,livePoint,impactHeight(e,own,livePoint,
          estimate?.headingAt?.(flightOf(range))??e.h,weapon));
        window={currentClear:current?.clear??null,clearSides,probeKm:width,
          stable:clearSides===2&&current?.clear!==false};
      }
      this.current.set(e.id,{target:e.id,window,endM,point:{x:point.x,n:point.n},projected:point!==e,
        ...(groups?{mountWindow:groups,courseUncertain:true}:{}),
        origin:{x:origin.x,n:origin.n},seconds:wait+flight,range,pClear,blocked:pClear<MAIN_LINE_MIN_P,
        rangeAtReviewKm:arc?.rangeKm??Math.hypot(point.x-origin.x,point.n-origin.n),
        terrainBox:arc?.clear===false?arc.blockingBox:null,
        clearanceM:Number.isFinite(arc?.clearanceM)?arc.clearanceM:null,blockingKm:arc?.clear===false&&arc.blockingBox?[arc.blockingBox.fromKm,arc.blockingBox.toKm]:null,
        landKm:measured?.landKm??null,readySeconds:timing?.wait??null,flightSeconds:flight,
        source:unavailable?'outside_bound_ballistics':arc?.source??measured?.source??'unknown'});
    }
  }
  cameraPreview(now,own,enemy,line,mainRange,predict,weapon=null){
    // A partial reload may reopen the camera much earlier than the planned
    // group window. Review only the selected view and never mutate its rank.
    const planned=this.current.get(enemy?.id);
    if(!line?.arc||planned?.blocked!==false||!(planned.readySeconds>0))return;
    const immediate=new FiringLineReview();
    immediate.update(now,own,[enemy],line,mainRange,predict,null,weapon);
    const row=immediate.current.get(enemy.id);
    if(row?.source==='shell_arc_terrain_boxes'){
      planned.cameraNow={blocked:row.blocked,seconds:row.seconds,clearanceM:row.clearanceM,
        origin:row.origin,point:row.point};
      if(row.blocked){
        // An island edge across the central ray alone can still leave an
        // aimable bow or stern. Hold new scope entry only for a solid screen.
        const dx=row.point.x-own.x,dn=row.point.n-own.n,d=Math.hypot(dx,dn);
        const radius=d>0?.12/d:0;
        planned.cameraNow.screened=[-1,1].every(s=>line.arc(own,{
          x:row.point.x+s*dn*radius,n:row.point.n-s*dx*radius},row.endM)?.clear===false);
      }
    }
  }
  blocked(id){return this.current.get(id)?.blocked===true;}
}
function firingPosition(own,target,router,line,range,planning=null){
  if(!router||!line||!(range>0))return null;
  if(planning?.model?.motion?.turning_radius_km>0&&Number.isFinite(own.h)&&router.route)
    return approachShot(own,target,router,line,range,planning);
  let best=null;
  for(const d of [1,2,3.5,5])for(let i=0;i<16;i++){
    const a=i*Math.PI/8,q={x:own.x+d*Math.sin(a),n:own.n+d*Math.cos(a)};
    const toTarget=Math.hypot(q.x-target.x,q.n-target.n);
    if(toTarget<5||toTarget>range||!router.segment(own,q)||!line.mainClear(q,target))continue;
    const secondary=line.secondaryClear(q,target);
    const cost=d+(secondary?0:2);
    if(!best||cost<best.cost)best={point:q,cost,secondary,rangeKm:toTarget,path:'direct'};
  }
  if(best||!router.route)return best;
  // A headland can hide every point reachable by one straight segment.
  // Look along the verified water route, stopping at the first useful
  // opening instead of steering towards the enemy centre behind the island.
  const route=router.route(own,target);
  if(!route.reachable||route.clearanceRecovery)return null;
  let a=own,travelled=0;
  for(const b of route.points){
    const d=Math.hypot(b.x-a.x,b.n-a.n),steps=Math.max(1,Math.ceil(d/.4));
    if(!router.segment(a,b))return null;
    for(let i=1;i<=steps;i++){
      const u=i/steps,q={x:a.x+(b.x-a.x)*u,n:a.n+(b.n-a.n)*u};
      const cost=travelled+u*d;
      if(best&&cost>=best.cost)return best;
      const toTarget=Math.hypot(q.x-target.x,q.n-target.n);
      if(toTarget<5||toTarget>range||!line.mainClear(q,target))continue;
      const secondary=line.secondaryClear(q,target);
      const total=cost+(secondary?0:2);
      if(!best||total<best.cost)best={point:q,cost:total,secondary,rangeKm:toTarget,path:'water_route'};
    }
    travelled+=d;
    a=b;
  }
  return best;
}
// Minimum forward arc plus tangent to a point with a free final heading.
// This is an estimate used only to rank reachable firing positions. The
// ship's actual controller and shoreline checks still validate the path.
function turningPath(own,point,radius){
  const rad=Math.PI/180,h=own.h*rad,c=Math.cos(h),s=Math.sin(h);
  const x=point.x-own.x,n=point.n-own.n;
  let best=null;
  for(const sign of [-1,1]){
    const cx=sign*radius*c,cn=-sign*radius*s;
    const dx=x-cx,dn=n-cn,d=Math.hypot(dx,dn);
    if(d<radius-1e-9)continue;
    const bearing=Math.atan2(dx,dn),start=h-sign*Math.PI/2;
    const arc=sign*(bearing-start)-Math.acos(Math.min(1,radius/d));
    const sweep=(arc+Math.PI*4+1e-9)%(Math.PI*2);
    const km=sweep*radius+Math.sqrt(Math.max(0,d*d-radius*radius));
    if(!best||km<best.km)best={km,turn:sign*sweep/rad,exit:(own.h+sign*sweep/rad+720)%360};
  }
  return best;
}
function approachShot(own,target,router,line,range,{model,previous=null,forecast=null,requireSecondary=false}){
  const rad=Math.PI/180;
  const dist=(a,b)=>Math.hypot(a.x-b.x,a.n-b.n);
  const motion=model.motion,radius=motion.turning_radius_km;
  const speed=Math.max(1,motion.propulsion.max_forward)*.0026854;
  const charge=Math.max(0,Math.min(1,own.speed*.0026854/speed));
  // A ship already at speed cannot snap its heading to a grid edge.
  const inertia=charge*speed*.5/motion.rudder_rate_per_second;
  const check=(point,path,water,first,kind)=>{
    const d=dist(point,target);
    if(d<5||d>range||!line.mainClear(point,target))return null;
    const arc=turningPath(own,first,radius);
    if(!arc)return null;
    const turnKm=Math.max(0,arc.km-dist(own,first))+
      inertia*(1-Math.cos(arc.turn*rad));
    const costKm=water+turnKm;
    const seconds=costKm/speed;
    // Short movement is measurable. Do not assume a minute-long course
    // or extrapolate through a headland.
    const aim=forecast?.positionAt(Math.min(32,seconds+(line.flightSeconds?.(d)??.75*d)));
    const motionKnown=aim&&Number.isFinite(aim.x)&&Number.isFinite(aim.n)&&
      (dist(aim,target)<.01||router.segment(target,aim,0));
    const future=motionKnown?aim:target;
    const usable=line.mainClear(point,future)&&dist(point,future)<=range;
    // Count consecutive reachable launch positions through the turn.
    // A single exposed pixel is a poor reason to leave a forward route.
    const arrival=path==='water_route'?Math.atan2(point.x-first.x,point.n-first.n):arc.exit*rad;
    const delta=Math.max(.10,speed*charge*1.25);
    const support=sign=>{
      let last=point;
      for(let i=1;i<=3;i++){
        const p={x:point.x+sign*delta*i*Math.sin(arrival),n:point.n+sign*delta*i*Math.cos(arrival)};
        if(!router.segment(last,p)||!line.mainClear(p,target))return i-1;
        last=p;
      }
      return 3;
    };
    const span=kind==='forward_channel'?support(1)+support(-1):null;
    if(span!==null&&span<3)return null;
    const secondary=d<=range&&line.secondaryClear(point,target)&&
      (!motionKnown||dist(point,future)<=range&&line.secondaryClear(point,future));
    if(requireSecondary&&(!secondary||!usable))return null;
    const room=router.clearance?router.clearance(point):Infinity;
    const penalty=Math.max(0,(router.manoeuvreKm||0)-room)*2;
    const cost=costKm+(usable?0:2*radius)+(secondary?0:Math.min(2,1.5*radius))+
      penalty+(span===null?0:Math.max(0,5-span)*radius*.4);
    return {point:{x:point.x,n:point.n},cost,secondary,rangeKm:d,path,lead:kind,waterKm:water,
      turnKm,turnDeg:arc.turn,arrivalSeconds:seconds,projectedClear:usable,span,
      openingBearing:usable?(Math.atan2(future.x-point.x,future.n-point.n)/rad+360)%360:null};
  };
  let held=null,best=null;
  const consider=v=>{if(v&&(!best||v.cost<best.cost))best=v;};
  if(previous?.point&&previous.target===target.id&&dist(own,previous.point)>.20){
    const old=previous.path==='direct'?null:router.transitGuide?.(own,previous.point);
    if(old||router.segment(own,previous.point))
      held=check(previous.point,previous.path,old?.km??dist(own,previous.point),
        old?.toward??previous.point,previous.lead);
    consider(held);
  }
  const along=h=>({x:Math.sin(h*rad),n:Math.cos(h*rad)});
  const headings=[own.h,own.h-12,own.h+12,...Array.from({length:16},(_,i)=>i*22.5)];
  for(const d of [1,2,3.5,5]){
    if(d>=(best?.cost??Infinity))break;
    for(const h of headings){
      const step=along(h),q={x:own.x+d*step.x,n:own.n+d*step.n};
      if(!router.segment(own,q))continue;
      consider(check(q,'direct',d,q,'approach'));
    }
  }
  // A narrow entrance can lie just beyond the local rings. Once the
  // current best already costs a long turn, scan the forward water
  // lanes as far as the local engagement allows. Stop a lane at land.
  if(!best||best.cost>5&&Math.abs(best.turnDeg)>90&&best.rangeKm>dist(own,target)){
    const limit=Math.min(range*.64,dist(own,target),best?.cost??Infinity);
    const step=Math.max(.3,Math.min(.5,radius*.55));
    for(let a=-75;a<=75;a+=7.5){
      const v=along(own.h+a);
      let last=own;
      for(let d=5.5;d<=limit&&d<(best?.cost??Infinity);d+=step){
        const q={x:own.x+v.x*d,n:own.n+v.n*d};
        if(!router.segment(last,q))break;
        last=q;
        const shot=check(q,'direct',d,q,'forward_channel');
        if(!shot||Math.abs(shot.turnDeg)>90||shot.cost>=(best?.cost??Infinity))continue;
        // Verify the arc as well as the chord. The live controller still
        // checks the moving, finite-size hull and the delayed release.
        const s=Math.sign(shot.turnDeg),c=along(own.h+s*90);
        const centre={x:own.x+radius*c.x,n:own.n+radius*c.n};
        const count=Math.max(1,Math.ceil(Math.abs(shot.turnDeg)/12));
        let p=own,clear=true;
        for(let j=1;j<=count;j++){
          const dir=along(own.h-s*90+shot.turnDeg*j/count);
          const next={x:centre.x+radius*dir.x,n:centre.n+radius*dir.n};
          if(!router.segment(p,next)){clear=false;break;}
          p=next;
        }
        if(clear&&router.segment(p,q))consider(shot);
      }
    }
  }
  // Compare a bend even when a direct point exists behind the hull.
  // The first point of the checked segment is the initial turn goal.
  const route=router.route(own,target);
  if(route.reachable&&!route.clearanceRecovery){
    let a=own,km=0;
    for(const b of route.points){
      if(km>=(best?.cost??Infinity)||!router.segment(a,b))break;
      const d=dist(a,b),count=Math.max(1,Math.ceil(d/.35));
      for(let j=1;j<=count;j++){
        const u=j/count,water=km+d*u;
        if(water>=(best?.cost??Infinity))break;
        const point={x:a.x+u*(b.x-a.x),n:a.n+u*(b.n-a.n)};
        consider(check(point,a===own?'direct':'water_route',water,a===own?point:route.points[0],'coast'));
      }
      km+=d;a=b;
    }
  }
  // Keep continuity only when the existing position was checked again
  // against this frame and gives up less than one sampling interval.
  const winner=held&&held.projectedClear&&held.cost<=best.cost+.35?held:best;
  if(winner&&!winner.secondary&&route.reachable&&route.points.length&&winner.rangeKm>dist(own,target)){
    const forward=turningPath(own,route.points[0],radius);
    // A bow-on approach may already be heading round the correct side
    // of the island. Don't reverse it for a main-only glimpse that also
    // loses the time needed to recover the previous working range.
    const lostGround=winner.rangeKm-dist(own,target);
    if(forward&&Math.abs(forward.turn)<90&&
       (Math.abs(winner.turnDeg)>90||winner.lead==='forward_channel')&&
       winner.cost+lostGround>Math.max(radius,dist(own,target)-5))return null;
  }
  return winner;
}

// Present-frame eligibility only. Forecasts still test geometry at future poses.
function fireBlocked(obs,e,assessment){
  if(obs.lineReview?.has(e.id))return obs.lineReview.get(e.id).blocked;
  return obs.blockedFireIds?.has(e.id)||assessment?.terrainBlocked===true||
    (!!obs.lineOfFire&&!obs.lineOfFire.mainClear(obs.own,e));
}
module.exports={FiringLineReview,impactHeight,firingPosition,fireBlocked,fireForecast,windowChoice,turningPath,approachShot,
  opensOnReload,ACQUIRE_SECONDS};
