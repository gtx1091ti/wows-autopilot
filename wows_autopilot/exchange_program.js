'use strict';
// One tactical reference for a chase, a stern fight or a return leg.
// This layer may borrow power and helm only. It never writes a new
// strategic target, side, route, gun order or input owner.
const {signed,wrap,bearing,distance,axis,usableReload,K}=require('./sustained_tactics.js');
const {interruptsManeuver,unresolvedNearby}=require('./torpedo_course.js');
const {prepareExchange,pathPressure,broadside,coversPass}=require('./exchange_clock.js');
const {firstShot,incomingResponse,physicalPass,salvoRisk,continuationSafe}=require('./engagement_maneuver.js');
const {batteryWindow,retainsWindow}=require('./engagement_course.js');
const {impactHull}=require('./impact_hull.js');
const {batteryArrivals,preservesReception,retainsPower,projectedCourse,forecast}=require('./arrival_defense.js');
const {prepareCover,returnWindow,settleReturn}=require('./battery_cover.js');
const clamp=(x,l=0,h=1)=>Math.max(l,Math.min(h,x));
const finite=Number.isFinite;

// A reload observed on the far flank may have been directed at an ally.
// It can protect our crossing but cannot by itself trigger a dash. Keep
// direction evidence for one observed battery cycle, never a target pose.
function fireAttention(obs,hull,previous){
  const threats=new Map(),now=obs.now;
  const live=!!obs.salvoReview;
  if(live&&previous&&obs.battleId&&previous.battle===obs.battleId&&now>=previous.at&&now-previous.at<=1.5){
    for(const [id,t]of previous.threats)if(t.until>=now&&obs.enemies.some(e=>
      e.id===id&&e.active&&e.parameterId===t.ship))threats.set(id,t);
  }
  if(live&&hull)for(const rounds of obs.impacts?.values()||[])for(const p of rounds){
    const e=obs.enemies.find(e=>e.id===p.source&&e.active&&e.visible!==false&&e.exchangeClock);
    if(!e)continue;
    const dt=p.eta,heading=(obs.own.h-(obs.own.courseSlip||0))*Math.PI/180;
    const d=obs.own.speed*K*dt;
    const x=obs.own.x+Math.sin(heading)*d-p.x,n=obs.own.n+Math.cos(heading)*d-p.n;
    const side=Math.abs(p.un*x-p.ux*n),depth=x*p.ux+n*p.un;
    const width=hull.axis+hull.beam+e.exchangeClock.scatter*2;
    if(side>width||depth>width||depth< -width-(p.descending?-p.descending[0][1]:.35))continue;
    const period=e.exchangeClock.reload;
    if(!(period>0))continue;
    const old=threats.get(e.id);
    const measured=!!p.descending&&Number.isInteger(p.shotId);
    if(old?.group===p.group&&old.until>now){
      if(measured&&!old.measured)threats.set(e.id,{...old,measured:true});
      continue;
    }
    threats.set(e.id,{group:p.group,ship:e.parameterId,measured,
      until:now+Math.max(2,period-Math.max(0,e.exchangeClock.flight-dt))});
  }
  return {battle:obs.battleId,at:now,threats};
}

function schedule(obs,planner,decision,order,attention){
  const w=decision.strategy.engagementWindow,course=decision.strategy.engagementCourse;
  if(obs.combatProfile?.solver!=='secondary_surface'||!order)return null;
  const e=obs.enemies.find(e=>e.id===order.target&&e.active&&e.visible!==false);
  const closingTurn=course?.active&&course.goal==='return_to_battery_range'&&!course.quarter;
  const aspect=e?signed(bearing(obs.own,e)-obs.own.h):null;
  const posture=closingTurn?'reenter':!e?'transit':Math.abs(aspect)>90?'withdraw':'advance';
  const result={posture,reference:order.target,side:order.side,mode:order.mode,
    baseGear:order.gear,baseAngle:order.angle??null,baseHeading:order.heading??null,
    timing:'unobserved',phase:course?.active?course.reason:w?.control?.phase??'hold_station',
    weaponReleaseAuthorized:false};
  if(!obs.salvoReview)return result;
  const known=obs.enemies.filter(q=>q.active&&q.visible!==false&&q.exchangeClock&&
    !q.incomingBlocked&&q.exchangeClock.d<=Math.min(q.profile.range,q.cruiserDefense?18:16));
  result.timing='observed';
  result.batteries=known.map(q=>({id:q.id,readyIn:q.exchangeClock.until,
    flight:q.exchangeClock.flight,allFired:!!q.fireCycle?.allFired,
    aimedNear:!!q.exchangeClock.aim?.plausible,priorSalvoNear:!!attention?.threats.has(q.id),
    measuredSalvoNear:!!attention?.threats.get(q.id)?.measured,
    range:q.exchangeClock.d,angle:axis(bearing(obs.own,q)-obs.own.h)}));
  if(!w||!e||!known.length||!(w.cruise>0&&w.helm>0&&w.radius>0))return result;
  const r=obs.sustainedSecondaryRangeKm||obs.secondaryRangeKm;
  const local=known.filter(q=>q.exchangeClock.d<=r+w.radius*1.5);
  // Partial evidence may call for a power reserve. It cannot justify
  // opening the far side of the ship for an unseen turret.
  const clocks=local.filter(q=>q.fireCycle?.batteryIn>0||q.exchangeClock.aim?.plausible||
    attention?.threats.has(q.id)).map(q=>{
    const c=q.exchangeClock,rel=signed(bearing(obs.own,q)-obs.own.h);
    const ready=c.until||q.fireCycle?.batteryIn||0;
    const aimed=c.aim?.plausible;
    const directed=c.aim?aimed:attention?.threats.has(q.id);
    // Pick the most consequential arrival, not the earliest timer
    // regardless of aspect. The rest are still checked on every course.
    const weight=c.power*broadside(axis(rel))/(ready+c.flight+.5);
    return {id:q.id,ready,flight:c.flight,distance:c.d,directed,rel,aimed,weight};
  });
  clocks.sort((a,b)=>b.weight-a.weight||a.ready-b.ready);
  const first=clocks.find(c=>c.directed)||clocks[0];
  const aim=w.target===e.id&&w.side===order.side?w.angle*order.side:
    order.mode==='track'?order.angle*order.side:null;
  const reload=usableReload(planner.model,obs.bank,obs.now,aspect,aim);
  const range=distance(obs.own,e);
  result.ownReadyIn=finite(reload)?reload:null;
  result.range=range;result.rangeLimit=r;
  result.secondaryBand=w.centre??.65*r;
  if(!first||!r)return result;
  const response=clamp(w.helm+.55*w.radius/(w.cruise*K),4,15);
  const loose=local.every(q=>q.exchangeClock.until>response)&&known.every(q=>
    q.exchangeClock.until>response||q.exchangeClock.flight>response);
  const imminent=!!first.directed&&first.ready<=Math.max(response,w.recover??0);
  const firing=reload<=Math.max(1,w.control?.openSeconds??w.helm);
  const cycle=imminent?'restore_steerage':loose?'pace_and_fire':null;
  const axisError=signed(first.rel+(Math.abs(first.rel)>90?180:0));
  const preferred=obs.combatProfile.role==='secondary_cruiser'?28:31;
  // A heading command aimed between two enemies has no 'angle' member.
  // Correct toward the nearest end of the hull even during that leg.
  const tuck=Math.sign(axisError)*clamp(Math.abs(axisError)-preferred,0,15);
  Object.assign(result,{source:first.id,readyIn:first.ready,impactIn:first.ready+first.flight,
    directed:!!first.directed,priorAngle:Math.abs(axisError),
    coverHeading:Math.abs(tuck)>1?wrap(obs.own.h+tuck):undefined,
    response,cycle,firing,imminent,opening:!!w.opening,tightening:!!w.tightening});
  return result;
}

function exchangeOffers(program,w,order,own){
  if(!program.cycle||!w||order.gear<0)return [];
  if(order.gear<2){
    // Preserve a deliberate stop. Way already on the hull can still
    // buy an oblique posture without undoing the distance decision.
    return program.imminent&&finite(program.coverHeading)&&own.speed>0?
      [{mode:'heading',heading:program.coverHeading,target:order.target,side:order.side,gear:order.gear}]:[];
  }
  const angle=order.angle,match=clamp(w.match??order.gear,2,4);
  const sameBank=w.target===order.target&&w.side===order.side&&order.mode==='track'&&
    (angle<90)===w.front&&finite(w.guardAngle)&&finite(w.angle);
  const options=[];
  const offer=(gear,a=angle)=>{
    if(gear===order.gear&&a===angle||options.some(c=>c.gear===gear&&c.angle===a))return;
    if(a===angle)options.push({...order,gear});
    else if(sameBank)options.push({mode:'track',target:order.target,side:order.side,gear,angle:a});
  };
  if(program.imminent){
    if(own.speed<.86*w.cruise){offer(4);offer(3);}
    if(!program.firing&&sameBank){
      const guard=w.guardAngle;
      offer(4,guard);offer(Math.max(3,match),guard);
    }
    if(finite(program.coverHeading)){
      for(const gear of new Set([order.gear,4])){
        options.push({target:order.target,side:order.side,mode:'heading',heading:program.coverHeading,gear});
      }
    }
  }else if(sameBank){
    offer(match);
    if(!w.reserved&&!w.converging)offer(match,w.angle);
    if(w.opening&&!w.front&&order.gear>2)offer(2);
  }
  return options;
}

// Simulate the choices left when the gun fires. Speed has value through
// the supported lateral displacement and incidence angle, not by itself.
// This measure cannot steer the ship. Every actual response must pass
// the live navigation and trajectory review again.
function responseReserve(planner,obs,program,path,plan){
  const gun=plan.sources.find(q=>q.e.id===program.source);
  const i=Math.round(program.readyIn*2),end=Math.floor(program.impactIn*2);
  if(!gun||!path.states||i<0||end>=path.points.length||end<=i+2)return null;
  const origin=path.states[i],motion=planner.motion,hull=planner.torpedoHull;
  const b=(origin.h-(origin.courseSlip||0))*Math.PI/180;
  const ahead=(end-i)*.5*K*origin.speed;
  const x=origin.x+ahead*Math.sin(b),n=origin.n+ahead*Math.cos(b);
  const dx=x-gun.e.x-i*.5*gun.vx,dn=n-gun.e.n-i*.5*gun.vn,d=Math.hypot(dx,dn);
  if(!(d>0))return null;
  const delay=Math.max(1,Math.ceil(2*(.5+obs.salvoReview.lag)));
  const start=Math.min(end,i+delay);
  const angle=Math.atan2(dx,dn)*180/Math.PI;
  const score=p=>{
    const a=axis(angle-p.h),c=a*Math.PI/180;
    const lateral=Math.abs((p.x-x)*dn-(p.n-n)*dx)/d;
    const depth=Math.abs((p.x-x)*dx+(p.n-n)*dn)/d;
    const beam=hull.beam+hull.axis*Math.sin(c)+gun.c.scatter;
    const length=hull.beam+hull.axis*Math.cos(c)+2.5*gun.c.scatter;
    const miss=Math.hypot(lateral/beam,depth/length);
    return {cost:broadside(a)*Math.exp(-.5*miss*miss),shiftM:lateral*1000,angle:a};
  };
  const original=score(path.states[end]);
  let best=original;
  for(const rudder of [-2,0,2])for(const gear of [1,4]){
    let ship=path.states[start],control=path.points[start],g=control.gear,r=control.rudder;
    let safe=true;
    for(let k=start+1;k<=end;k++){
      g+=Math.sign(gear-g);r+=Math.sign(rudder-r);
      ship=motion.step(ship,g,r,.5);
      if(distance(path.states[k],ship)+hull.axis*Math.abs(signed(path.states[k].h-ship.h))*Math.PI/180>
          path.minClear-obs.trackingKm){safe=false;break;}
    }
    if(!safe)continue;
    const candidate=score(ship);
    if(candidate.cost>=best.cost)continue;
    // One order must leave the other batteries covered too. A source
    // still reloading does not demand a simultaneous counter-turn.
    let covered=true;
    for(const other of plan.sources){
      if(other===gun||other.c.until>program.impactIn)continue;
      const e={x:other.e.x+other.vx*program.impactIn,n:other.e.n+other.vn*program.impactIn};
      if(distance(e,ship)>other.limit)continue;
      const base=path.states[end];
      if(axis(bearing(ship,e)-ship.h)>Math.max(45,axis(bearing(base,e)-base.h)+1)){covered=false;break;}
    }
    if(covered)best=candidate;
  }
  return {original,best};
}

function stationValue(planner,obs,w,program,path,target,predict,plan){
  const points=path.points;
  const track=predict(target);
  if(!track)return null;
  const radius=w.radius,reach=program.rangeLimit,centre=program.secondaryBand;
  const when=clamp(program.readyIn,1,15);
  const speed=points[Math.round(when*2)].speed;
  const speedAtRisk=points[Math.round(clamp(program.impactIn,1,16)*2)].speed;
  let secondary=0,tooNear=0,tooFar=0,minimum=Infinity,last,radial=0;
  for(const t of [4,8,12,16]){
    const own=points[t*2],location=track.positionAt(t);
    if(!location||!finite(location.x+location.n))return null;
    const foe={...target,x:location.x,n:location.n},km=distance(own,foe);
    minimum=Math.min(minimum,km);
    const station=(km-centre)/Math.max(radius,1);
    tooNear+=clamp(-station,0,3);
    tooFar+=clamp((km-reach+.65*radius)/radius,0,3);
    if(km<=reach&&obs.lineOfFire.secondaryClear(own,foe)){
      const a=planner.secondaryAllocator?.(own,[foe],foe.id,[],obs.lineOfFire.secondaryClear);
      secondary+=a?.allocations?.reduce((sum,g)=>sum+g.fraction,0)??0;
    }
    if(last!=null)radial=(last-km)/4;
    last=km;
  }
  const response=program.imminent?responseReserve(planner,obs,program,path,plan):null;
  const reserve=response?1-response.best.cost:0;
  // Non-zero velocity along the line of sight spends distance
  // during the rudder response even after an order to break away.
  const coast=last-radial*w.helm;
  const overrun=clamp((centre-coast)/radius,0,3)+clamp((coast-reach+.65*radius)/radius,0,3);
  return {speed,speedAtRisk,secondary:secondary/4,minimum,last,radial,coast,overrun,
    spacing:(tooNear+1.6*tooFar)/4,reserve,response};
}

// Compare easing through a closing interval with preserving power or
// building it before the next shot. The second phase is part of the
// same rollout and is not an independent order to be queued.
function paceOffers(program,w,base,current,after,prior,now,spent=false){
  const options=[];
  const add=(action,at=null,combo=null)=>{
    const rebuilding=at!=null&&at<=0;
    if(rebuilding){action=combo;at=null;}
    if(at!=null&&at>=after)return;
    if(at==null&&action.mode===base.mode&&action.heading===base.heading&&
       action.angle===base.angle&&action.gear===base.gear)return;
    options.push({action,rebuilding,shift:at==null?null:{at,combo}});
  };
  if(prior?.shiftAt!=null&&prior.next&&program.readyIn>0)add(prior.action,prior.shiftAt-now,prior.next);
  const closing=current.radial>0&&current.coast<program.secondaryBand;
  const leaving=current.radial<0&&current.coast>program.rangeLimit-.65*w.radius;
  const exposed=current.arrival.stranded>0;
  if(!closing&&!leaving&&!exposed)return options;
  if(exposed&&base.gear<4)add({...base,gear:4});
  if((closing||leaving)&&base.gear>1){
    const ease={...base,gear:base.gear-1};
    // Do not borrow a quiet interval from an unconfirmed reload.
    // Compare two handoff times, accounting for stepping through each
    // intermediate gear. The dynamics, firing arcs and clock decide.
    if(program.readyIn>0&&prior?.shiftAt==null&&!spent){
      const lead=program.readyIn-(4-ease.gear)*.5;
      const times=new Set([Math.floor(lead)/2,Math.floor((lead-w.helm/2)*2)/2]);
      const next=finite(program.coverHeading)&&!program.firing?
        {mode:'heading',target:base.target,side:base.side,heading:program.coverHeading,gear:4}:
        {...base,gear:4};
      for(const t of times)if(t>=.5&&t<after-.5)add(ease,t,next);
    }
  }
  return options;
}

function cycleResponse(planner,obs,s,base,program,rollout,room,predict,denied,prior,spent){
  const w=s.engagementWindow;
  if(!program?.source||!finite(program.readyIn)||!w||!finite(room)||!obs.lineOfFire?.arc||!obs.lineOfFire.secondaryClear||
     !obs.bank?.length||!obs.secondaryRangeKnown||s.urgentContact||s.terrainBreak?.due||
     s.torpedoPostureHull||s.navigationGuard&&s.navigationGuard.reason!=='follow_clear_public_route'||
     s.engagementCourse?.active&&!s.engagementCourse.quarter||s.withholdMainForEmergency||
     s.openingDeparture?.active||s.engagementLine?.sameFlankReview?.selected!==s.engagementLine?.sameFlankReview?.nominated||
     s.crossfireCourse?.controlled&&!program.imminent||
     obs.grounded||obs.own.obstructed||obs.evasionCommitted||interruptsManeuver(obs)||unresolvedNearby(obs)||
     obs.torpedoViewTarget||obs.lastSeenBattleships?.length||base.releaseRudder!=null||
     !['heading','track'].includes(base.mode)||!base.target||obs.own.speed<=0||
     program.range>program.rangeLimit+w.radius||program.range<2*w.radius+.65)return null;
  const choices=exchangeOffers(program,w,base,obs.own).filter(action=>
    !s.crossfireCourse?.controlled||action.gear===base.gear);
  const target=obs.enemies.find(e=>e.active&&e.visible!==false&&e.id===base.target);
  const plan=prepareExchange(obs,planner.torpedoHull);
  if(!target||!plan)return null;
  const coupled=!!(base.gear>0&&!s.crossfireCourse?.controlled&&obs.incomingAtImpact&&
    target.motionEstimate?.speedIsMeasured&&program.rangeLimit>0);
  if(!choices.length&&!coupled)return null;
  const held=prior&&prior.target===base.target&&prior.side===base.side&&
    (prior.phase===program.cycle||prior.phase==='balance_approach'&&coupled)&&
    prior.source===program.source&&obs.now>prior.at&&obs.now-prior.at<=1.5&&
    Math.abs(prior.deadline-obs.now-program.readyIn)<1.5;
  const duration=program.imminent?Math.min(9,program.readyIn+Math.min(3,w.helm*.6)):
    Math.min(8,program.readyIn-program.response);
  const after=held&&prior.phase===program.cycle?prior.release-obs.now:Math.max(1.5,duration);
  const inactive=(note)=>({note:{selected:false,reason:note},program:held?{...prior,at:obs.now}:null});
  if(after<=0)return inactive('restore_station');
  const reference=[],note={selected:false,reason:'normal_course_preferred',phase:program.cycle,
    target:base.target,source:program.source,plannedReturnS:after,checked:0,rejected:{}};
  const refuse=reason=>{note.rejected[reason]=(note.rejected[reason]||0)+1;};
  function review(order,delay,until=after,shift=null){
    const path=rollout(order,order===base&&!shift?null:{after:until,combo:base,shift},delay);
    if(path.collision||path.torpedoRisk||path.shipCollision||path.marginConflict||
       path.newTerrainCollision||path.minClear<room||path.freedom!=='free')return null;
    const value=stationValue(planner,obs,w,program,path,target,predict,plan);
    if(!value)return null;
    path.batteryCost=pathPressure(plan,path.points);
    const shot=program.ownReadyIn<=16?firstShot(planner,obs,path.points,target,predict):null;
    return {path,value,shot};
  }
  function compare(a,b,tempo=false,staged=false,rebuilding=false){
    if(!a||!b)return 'navigation';
    const x=a.value,y=b.value;
    if(!physicalPass(a.path,b.path,room,w.radius,plan))return 'exposure';
    if(y.minimum<Math.min(x.minimum-.02,2*w.radius+.65)||
       y.minimum<program.secondaryBand-w.radius&&y.minimum<x.minimum-.08||
       x.last<=program.rangeLimit&&y.last>program.rangeLimit||
       y.spacing>x.spacing+.10||y.secondary<x.secondary-.08)return 'station';
    if(a.shot&&(!b.shot||b.shot.wait>a.shot.wait+.5||b.shot.barrels<a.shot.barrels))return 'salvo';
    if(tempo){
      // A spacing improvement is admissible only on a path that still
      // has a reply at the next launch and preserves the gun window.
      const source=plan.sources.find(q=>q.e.id===program.source);
      if(!source)return 'no_source';
      const trigger=Math.floor(source.c.until*2)/2;
      // Rebuilding power at the end of the simulated route is not
      // evidence of the pose at impact. Both must include the arrival.
      if(!forecast(a.path,source,trigger)||!forecast(b.path,source,trigger))
        return 'incomplete_arrival';
      const before=arrivals(a),next=arrivals(b);
      if(!preservesReception(before,next)||next.worst>before.worst+.02||
         next.load>before.load+.02||y.secondary<x.secondary-.001)return 'reception';
      if(!retainsPower(plan,a.path.points,b.path.points))return 'launch_power';
      // Building power outside a planned pace/acceleration cycle
      // must actually close an exposed interval. Extra knots on the
      // same exposed line are not enough to justify an input reversal.
      if(!staged&&!rebuilding&&next.open>=before.open&&next.stranded>=before.stranded)
        return 'no_recovered_window';
      const roomSaved=x.overrun-y.overrun;
      const reserve=x.response&&y.response?y.reserve-x.reserve:0;
      if(reserve<-.02||roomSaved<-.02||program.imminent&&!y.response)return 'reserve';
      const cover=before.worst-next.worst+(before.load-next.load)/16;
      // The earlier spacing benefit is already in the current pose.
      // The second leg must remain safe; it need not earn it again.
      if(rebuilding)return Math.max(0,cover+reserve);
      if(!(cover>0||roomSaved>0))return 'no_joint_gain';
      return roomSaved+cover+reserve+1.4*(y.secondary-x.secondary)+
        a.path.batteryCost.value-b.path.batteryCost.value+.9*(x.spacing-y.spacing);
    }
    const gain=program.imminent?2.4*(y.reserve-x.reserve):1.8*(x.spacing-y.spacing);
    if(program.imminent&&(!x.response||!y.response||gain<.05))return 'no_added_dodge';
    const ready=b.shot&&!a.shot?1:
      b.shot&&a.shot?.barrels?clamp((a.shot.wait-b.shot.wait)*.17+(b.shot.barrels-a.shot.barrels)*.08):0;
    return gain+1.4*(y.secondary-x.secondary)+ready+
      a.path.batteryCost.value-b.path.batteryCost.value-.9*(y.spacing-x.spacing);
  }
  function arrivals(trial){
    trial.arrival??=batteryArrivals(plan,trial.path.points,w.radius);
    return trial.arrival;
  }
  reference[0]=review(base,0);
  if(!reference[0])return inactive('navigation_first');
  let best=null;
  for(const action of choices){
    if(denied(action))continue;
    note.checked++;
    const trial=review(action,0);
    const gross=compare(reference[0],trial);
    if(typeof gross==='string'){refuse(gross);continue;}
    const keep=held&&prior.action.gear===action.gear&&prior.action.mode===action.mode&&
      (action.mode==='heading'?Math.abs(signed(prior.action.heading-action.heading))<=3:
      prior.action.angle===action.angle);
    const effort=.025*Math.abs(action.gear-obs.applied.gear);
    const floor=keep?.012:.075+effort;
    if(gross<floor){refuse('low_gain');continue;}
    if(reference.length===1)reference.push(review(base,.5));
    const late=review(action,.5),lagged=compare(reference[1],late);
    if(typeof lagged==='string'||lagged<floor){refuse('late');continue;}
    const gain=Math.min(gross,lagged)+(keep?.06:0)-effort;
    if(best&&gain<=best.gain)continue;
    best={action,gain,trial};
  }
  if(coupled){
    // Compare each two-stage option to the best existing complete
    // response, not merely to an unprotected constant heading.
    const nominal=best?.trial||reference[0],protectedPath=arrivals(nominal);
    const same=held&&prior.phase==='balance_approach';
    const until=same?prior.release-obs.now:Math.min(16,Math.max(w.helm,program.impactIn));
    const source=plan.sources.find(q=>q.e.id===program.source);
    if(protectedPath&&until>.5&&source&&forecast(nominal.path,source,Math.floor(source.c.until*2)/2)){
      const clock=source.c;
      const timing={...program,readyIn:Math.min(program.readyIn,clock?.until??0)};
      const trials=paceOffers(timing,w,base,{...nominal.value,arrival:protectedPath},until,same?prior:null,obs.now,spent);
      let lateRef,preferred;
      for(const {action,shift,rebuilding}of trials){
        if(denied(action)||shift&&denied(shift.combo))continue;
        note.checked++;
        const cur=review(action,0,until,shift),gain=compare(nominal,cur,true,!!shift,rebuilding);
        if(typeof gain==='string'){refuse(gain);continue;}
        const retain=rebuilding||same&&prior.action.gear===action.gear&&prior.action.mode===action.mode&&
          (prior.shiftAt??null)===(shift?shift.at+obs.now:null);
        if(shift&&!retain){
          // A brief deceleration must buy usable space before power
          // returns. Ignore a projected difference smaller than the
          // positional budget already reserved for steering.
          const idx=Math.min(32,Math.round(2*timing.readyIn));
          if(distance(cur.path.points[idx],nominal.path.points[idx])<room){
            refuse('unresolved_spacing_change');continue;
          }
        }
        const cost=.025*(Math.abs(action.gear-obs.applied.gear)+
          (shift?Math.abs(shift.combo.gear-action.gear):0));
        const floor=retain?0:.075+cost;
        if(gain<floor){refuse('low_joint_gain');continue;}
        lateRef??=review(best?.action||base,.5);
        const later=compare(lateRef,review(action,.5,until,shift),true,!!shift,rebuilding);
        if(typeof later==='string'||later<floor){refuse('late_joint');continue;}
        const value=Math.min(gain,later)+(retain?.06:0)-cost;
        if(!preferred||value>preferred.gain)preferred={action,shift,rebuilding,gain:value,trial:cur,retain};
      }
      if(preferred){
        const {action,shift,rebuilding,gain,trial,retain}=preferred;
        const describe=v=>({coast:v.value.coast,radial:v.value.radial,secondary:v.value.secondary,
          open:v.arrival.open,stranded:v.arrival.stranded,load:v.arrival.load});
        Object.assign(note,{selected:true,reason:'balance_approach',phase:'balance_approach',
          gear:action.gear,angle:action.angle,heading:action.heading,originalGear:base.gear,
          gain,retained:!!retain,rebuilding,plannedReturnS:until,before:describe(nominal),after:describe(trial),
          powerChangeS:shift?.at,nextGear:shift?.combo.gear,clearKm:trial.path.minClear});
        return {note,action,shift,points:trial.path.points,program:{target:base.target,side:base.side,
          deadline:same?prior.deadline:obs.now+program.readyIn,at:obs.now,phase:note.phase,source:program.source,
          release:obs.now+until,action,shiftAt:rebuilding?prior.shiftAt:shift?obs.now+shift.at:null,
          next:rebuilding?prior.next:shift?.combo}};
      }
    }
  }
  if(!best)return program.cycle?{note}:null;
  const {action,gain,trial}=best;
  Object.assign(note,{selected:true,reason:program.cycle,gain,gear:action.gear,angle:action.angle,heading:action.heading,
    originalGear:base.gear,originalAngle:base.angle,before:reference[0].value,after:trial.value,
    predictedReady:trial.shot,clearKm:trial.path.minClear,retained:!!held});
  return {note,action,points:trial.path.points,program:{target:base.target,side:base.side,
    deadline:obs.now+program.readyIn,at:obs.now,phase:program.cycle,source:program.source,
    release:obs.now+after,action}};
}

function waveComparison(obs,map,model,hull){
  if(obs.combatProfile?.solver!=='secondary_surface'||(!obs.torpedoes?.length&&!obs.evasionCommitted)||
     obs.unresolvedTorpedoCount||!obs.incomingAtImpact||
     !obs.salvoReview||!(map?.widthKm>0&&map.heightKm>0))return null;
  const plan=prepareExchange(obs,hull,16,true);
  const radius=model.motion?.turning_radius_km;
  if(!plan||!(radius>0))return null;
  const rounds=[...(obs.impacts?.values()||[]),...(obs.otherGunfire?.values()||[])].flat();
  if(rounds.some(q=>!q.descending||!q.profile||!(q.eta>0&&q.eta<15.75)))return null;
  const shape=impactHull(model.ownParameterId,hull);
  return (held,proposed,dt,age,rejoin=null)=>{
    const before=projectedCourse(held,dt,map),after=projectedCourse(proposed,dt,map);
    if(!before||!after||!(age>=0))return null;
    const a=batteryArrivals(plan,before,radius,age);
    if(!a)return null;
    const b=batteryArrivals(plan,after,radius,age);
    if(!preservesReception(a,b))return null;
    if(plan.shadows.length){
      // An absent gun stays a constraint, including its alternative
      // water tracks. Its uncertainty cannot justify a new order.
      const hidden={...plan,sources:[]};
      if(!coversPass(pathPressure(hidden,before),pathPressure(hidden,after)))return null;
    }
    let ab=null,bb=null;
    if(rounds.length){
      // Rounds already effectively past are common to both paths. If
      // the timing or geometry is missing, never presume an improvement.
      const flying=rounds.filter(r=>r.eta>age).map(r=>({...r,eta:r.eta-age}));
      if(flying.length){
        ab=salvoRisk(flying,before,shape);
        bb=salvoRisk(flying,after,shape);
        if(!ab||!bb||!continuationSafe(ab,bb))return null;
      }
    }
    // Counts alone miss a gradual improvement. At unchanged exposure
    // count require at least one worst second of relief, in both runs.
    const recovery=a.stranded>0&&a.load-b.load>a.worst&&after.at(-1).speed>before.at(-1).speed;
    // A protected cut may already have zero heavy-gun exposure. It
    // can settle earlier toward a current return leg at the same zero
    // cost. This credit never offsets a shell or an unseen gun.
    const turn=!!rejoin&&obs.enemies.some(e=>e.id===rejoin.id&&e.active&&e.visible!==false)&&a.open===0&&b.open===0&&!a.load&&!b.load&&!rounds.length&&
      after.at(-1).speed>=before.at(-1).speed&&after.at(-1).speed>0&&
      Math.abs(signed(after.at(-1).h-rejoin.heading))+2<Math.abs(signed(before.at(-1).h-rejoin.heading));
    if(!(turn||b.stranded<a.stranded||b.open<a.open||recovery||bb&&ab&&bb.total<ab.total&&
      bb.contact.some((q,j)=>q<ab.contact[j])))return null;
    if(b.load>a.load||b.worst>a.worst+.02)return null;
    // Credit higher speed only when the proposed course has demonstrably
    // improved arrival posture and has not made another gun line worse.
    if(b.lines.some((v,i)=>v.peak>a.lines[i].peak+.02||v.cost>a.lines[i].cost+.02))return null;
    return {...(turn?{turnAlongCourse:true}:{}),openBefore:a.open,openAfter:b.open,unrecoverableBefore:a.stranded,
      unrecoverableAfter:b.stranded,inFlightBefore:ab?.total,inFlightAfter:bb?.total,
      loadBefore:a.load,loadAfter:b.load,exitSpeed:after.at(-1).speed,heldSpeed:before.at(-1).speed};
  };
}
function shortFire(obs,hull){
  if(!obs.otherGunfire?.size||!hull)return obs.impacts;
  const shots=new Map(obs.impacts||[]);
  const ship=obs.own,a=(ship.h-(ship.courseSlip||0))*Math.PI/180;
  for(const [k,group] of obs.otherGunfire){
    const usable=group.filter(p=>{
      if(!(p.eta>.5&&p.eta<=15.75&&p.profile?.alpha>0&&p.descending))return false;
      const d=ship.speed*K*p.eta;
      const dx=ship.x+d*Math.sin(a)-p.x,dn=ship.n+d*Math.cos(a)-p.n;
      const shift=hull.axis+hull.beam+.04+.5*K*Math.abs(ship.speed)*p.eta;
      const range=dx*p.ux+dn*p.un;
      return Math.abs(dx*p.un-dn*p.ux)<shift&&range<shift&&range>p.descending[0][1]-shift;
    });
    if(usable.length)shots.set(k,[...(shots.get(k)||[]),...usable]);
  }
  return shots;
}

// A crossfire detour has already removed the dangerous turn. Compare
// propulsion on that same safe heading before accepting a stop just
// because it is a few metres nearer to a waypoint behind the ship.
function guardedPass(planner,obs,request,stop,options,room,rollout){
  if(request.combo.gear<=0||request.maxDualRun<2||request.collision||request.newTerrainCollision||
     request.torpedoRisk||request.nearTorpedo||request.marginConflict||stop.combo.gear!==0||
     stop.combo.mode!=='heading'||!finite(stop.combo.heading)||!(room>0)||obs.own.speed<=0||
     obs.grounded||obs.evasionCommitted||obs.own.obstructed||obs.torpedoViewTarget||
     interruptsManeuver(obs)||unresolvedNearby(obs)||!obs.impacts?.size||
     !obs.secondaryRangeKnown||!obs.lineOfFire?.secondaryClear||!planner.secondaryAllocator)return null;
  const plan=prepareExchange(obs,planner.torpedoHull,16,true);
  const target=obs.enemies.find(e=>e.id===stop.combo.target&&e.active&&e.visible!==false);
  if(!plan||!target||request.combo.target!==target.id||request.combo.side!==stop.combo.side)return null;
  const clear=p=>p.freedom==='free'&&!p.collision&&!p.shipCollision&&!p.newTerrainCollision&&
    !p.torpedoRisk&&!p.nearTorpedo&&!p.marginConflict&&p.minClear>=room&&p.maxDualRun<2;
  if(!clear(stop))return null;
  const candidates=options.filter(p=>p.combo.target===target.id&&p.combo.side===stop.combo.side&&
    p.combo.gear>0&&p.combo.gear<=request.combo.gear&&p.combo.mode==='heading'&&
    p.combo.heading===stop.combo.heading&&clear(p));
  if(!candidates.length)return null;
  const rounds=[...shortFire(obs,planner.torpedoHull).values()].flat();
  if(!rounds.length||rounds.some(p=>!p.descending||!(p.eta>0&&p.eta<=15.75)))return null;
  const hull=impactHull(planner.model.ownParameterId,planner.torpedoHull);
  const radius=planner.model.motion.turning_radius_km;
  const limit=obs.sustainedSecondaryRangeKm||obs.secondaryRangeKm;
  if(!hull.shape||!(radius>0&&limit>0))return null;
  function test(combo,delay){
    const v=rollout(combo,delay);
    if(!clear(v)||v.points.length!==33)return null;
    const risk=salvoRisk(rounds,v.points,hull);
    if(!risk)return null;
    const guns=batteryWindow(obs,planner.model,target,v.points.map(p=>[p.x,p.n,p.h]));
    if(!guns)return null;
    let secondary=0,last;
    const a=target.h*Math.PI/180;
    for(const t of [4,8,12,16]){
      const ship=v.points[t*2],run=K*t*(target.speed||0);
      const foe={...target,x:target.x+run*Math.sin(a),n:target.n+run*Math.cos(a)};
      last=distance(foe,ship);
      if(!(last>2*radius+.65))return null;
      if(last>limit||!obs.lineOfFire.secondaryClear(ship,foe))continue;
      const alloc=planner.secondaryAllocator(ship,[foe],target.id,[],obs.lineOfFire.secondaryClear);
      secondary+=alloc.allocations.reduce((n,p)=>n+p.fraction,0);
    }
    return {v,risk,guns,secondary,last,pressure:pathPressure(plan,v.points)};
  }
  const at=test(stop.combo,0),late=test(stop.combo,.5);
  if(!at||!late)return null;
  function gain(a,b){
    if(!b||b.v.maxDualRun>a.v.maxDualRun||b.v.bbExposure>a.v.bbExposure||
       b.v.terminalSpeed<=a.v.terminalSpeed||b.v.remaining>a.v.remaining+radius*.4||
       b.secondary<a.secondary||a.last<=limit&&b.last>limit||
       !retainsWindow(a.guns,b.guns)||!continuationSafe(a.risk,b.risk)||
       !coversPass(a.pressure,b.pressure))return 0;
    return a.pressure.value-b.pressure.value;
  }
  let best=null;
  for(const candidate of candidates){
    const normal=test(candidate.combo,0),early=gain(at,normal);
    if(!(early>0))continue;
    const b=test(candidate.combo,.5),benefit=Math.min(early,gain(late,b));
    if(!(benefit>0)||best&&best.note.benefit>=benefit)continue;
    best={candidate,note:{reason:'retain_way_on_cover_course',benefit,heading:candidate.combo.heading,
      selectedGear:candidate.combo.gear,stoppedSpeed:at.v.terminalSpeed,exitSpeed:normal.v.terminalSpeed,
      before:at.risk.total,after:normal.risk.total,priorPressure:at.pressure.value,
      pressure:normal.pressure.value,lateClearance:b.v.minClear,rounds:rounds.length}};
  }
  return best;
}

function exchangeProgram(planner,obs,decision,rollout,room,predict,denied,previous,continuation=null){
  if(!obs.battleId||previous?.attention?.battle!==obs.battleId)previous=null;
  const order=decision.steeringCombo||decision.combo;
  const attention=fireAttention(obs,planner.torpedoHull,previous?.attention);
  const program=schedule(obs,planner,decision,order,attention);
  if(!program)return null;
  const nearby=shortFire(obs,planner.torpedoHull);
  // A stream of light-gun shells can occupy every observation for
  // several reloads. Compare the normal attack cycle and prospective BB
  // cover first in that case. Heavy rounds in flight still go first.
  const respond=()=>incomingResponse(planner,{...obs,impacts:nearby},order,rollout,room,predict,denied,previous?.salvo,continuation);
  const heavy=!!obs.impacts?.size;
  let action=heavy&&nearby?.size?respond():null;
  // A revisited aim flag is not a new reload. Record only that we have
  // already spent time easing for this battery. Never replay an old
  // input when its path or firing opportunity can no longer be proven.
  const paced=new Map();
  for(const [id,end]of previous?.paced||[]){
    const gun=program.batteries?.find(x=>x.id===id);
    if(end>obs.now&&(!gun||gun.readyIn>0&&obs.now+gun.readyIn<=end+1.5))paced.set(id,end);
  }
  const stance=!heavy?
    cycleResponse(planner,obs,decision.strategy,order,program,rollout,room,predict,denied,previous?.cycle,paced.has(program.source)):null;
  const cover=!action?.action&&prepareCover(planner,obs,decision.strategy,order,program,rollout,room,
    predict,denied,previous?.cover,nearby,stance,continuation);
  if(cover?.review)program.cover=cover.review;
  if(!heavy&&nearby?.size&&!cover?.action&&!stance?.action)action=respond();
  let reply=cover?.action?cover:stance?.action?stance:action||stance;
  const rejoin=returnWindow(obs,decision.strategy,order,previous?.rejoin,!!reply?.action,nearby);
  if(rejoin&&(reply?.action||nearby?.size))delete rejoin.trimUntil;
  if(rejoin&&!reply?.action&&!nearby?.size){
    const trim=settleReturn(planner,obs,decision.strategy,order,rollout,room,predict,denied,rejoin);
    if(trim){
      if(!trim.note.continued)rejoin.trimUntil=obs.now+trim.note.plannedReturnS;
      reply=trim;
    }else delete rejoin.trimUntil;
  }
  if(reply?.action)program.phase=reply===action?'evade_and_resume':reply===cover?cover.note.reason:reply.note.phase;
  if(reply===stance&&stance?.shift&&program.readyIn>0&&!paced.has(program.source))
    paced.set(program.source,obs.now+program.readyIn);
  const memory={attention,rejoin,paced,salvo:action?.program,cycle:cover?.action?null:stance?.program,cover:cover?.program};
  return {program,reply,memory};
}
module.exports={paceOffers,waveComparison,fireAttention,schedule,stationValue,responseReserve,exchangeOffers,shortFire,cycleResponse,guardedPass,exchangeProgram};
