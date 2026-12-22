'use strict';
// A gun solution answers "can I shoot this contact?". It cannot also
// authorize giving up water from which the next reload can be used.
const {bearing,distance,signed,wrap,axis,K,canBear,opensFiringLine}=require('./sustained_tactics.js');
const {incomingLine,cruiser,CRUISER_REVIEW_KM}=require('./incoming_fire.js');
const {timeFactor}=require('./salvo_cycle.js');
const {interruptsManeuver,courseSegmentBlocked}=require('./torpedo_course.js');
const {possibleBeam}=require('./last_seen_battleships.js');
const {firingPosition}=require('./firing_position.js');
const clamp=(v,a=0,b=1)=>Math.max(a,Math.min(b,v));
const rad=Math.PI/180,visible=e=>e.active&&e.visible!==false;
const big=e=>(e.kind||e.profile?.binding?.kind)==='Battleship'&&e.profile?.binding?.mainBatteryAvailable!==false;
// If the normal outward samples all hit a bank, the next available
// water can be between sample bearings. Look for an outer tangent
// before giving the opening to a position between two lanes.
function outerPass(own,anchor,index,line,router,model,obs){
  if(index!==0&&index!==line.lanes.length-1||!router?.field||!router.segment||!router.clearance||
     model.combatProfile?.solver!=='secondary_surface'||!obs?.secondaryRangeKnown||
     !obs.lineOfFire?.mainClear||!obs.lineOfFire.secondaryClear||line.seen?.size||line.sunk?.size||
     line.visited||line.cleared||obs.enemies?.some(e=>e.active)||obs.offlineTransitGoal||
     obs.terminalDestination||obs.terminalThreat||obs.grounded||own.obstructed||interruptsManeuver(obs))return null;
  const turn=model.motion.turning_radius_km,r=Math.min(obs.sustainedSecondaryRangeKm||obs.secondaryRangeKm,obs.secondaryRangeKm);
  const length=distance(own,anchor),base=bearing(own,anchor),outward=index===0?-1:1;
  if(!(turn>0&&r>0&&length>.8*r&&length<2*r&&Number.isFinite(own.h)))return null;
  const margin=Math.max(router.manoeuvreKm||0,router.margin);
  const centre=line.lanes[index-outward];
  let best=null;
  for(const ratio of [.65,.60,.70,.55,.75]){
    const orbit=ratio*r,offset=Math.asin(orbit/length)/rad;
    for(const sign of [1,-1]){
      const heading=wrap(base+offset*sign),delta=signed(heading-own.h);
      if(Math.abs(delta)>65)continue;
      const dx=Math.sin(heading*rad),dn=Math.cos(heading*rad);
      if((dx*line.across.x+dn*line.across.n)*outward<=0||
         dx*line.forward.x+dn*line.forward.n<=0)continue;
      // Leave three radii before the nearest pass to shape the gun angle
      // or turn off again when the first real contacts appear.
      const km=Math.sqrt(length*length-orbit*orbit)-turn*3;
      if(km<turn*4)continue;
      const point={x:own.x+km*dx,n:own.n+km*dn};
      const beyond={x:point.x+dx*turn*2,n:point.n+dn*turn*2};
      const room=Math.min(router.clearance(point),router.clearance(beyond));
      const entryWidth=margin+turn*(1-Math.cos(delta*rad));
      if(room<turn+margin||line.index(point)!==index||line.index(beyond)!==index||
         !router.segment(own,beyond,entryWidth)||distance(point,anchor)>r||
         distance(point,centre)<=distance(point,anchor))continue;
      const lit=p=>router.clearance(p)>=router.margin&&distance(point,p)<=r&&
        obs.lineOfFire.secondaryClear(point,p)&&obs.lineOfFire.mainClear(point,p);
      if(!lit(anchor))continue;
      const lip={x:anchor.x+line.forward.x*turn*2,n:anchor.n+line.forward.n*turn*2};
      if(!lit(lip))continue;
      const score=2*Math.abs(ratio-.65)+.1*Math.abs(delta)/65-
         .12*clamp((room-margin)/(2*turn));
      if(!best||score<best.score)best={kind:'outer_pass',point,heading,side:Math.sign(signed(base-heading)),
        score,outward:true,lane:index,room,orbit};
    }
  }
  return best;
}

// Before contact the cap marks a sector, not a destination to drive through.
// Select the tangent from which a group arriving on that lane can be kept
// on one bank, with room to turn again. Adjacent caps are possible firing
// directions only. They never create a contact, target or fire permission.
function approachInnerLane(own,anchor,index,line,router,model,obs){
  const r=obs?.sustainedSecondaryRangeKm||obs?.secondaryRangeKm,turn=model.motion?.turning_radius_km;
  if(!router?.field||!router.segment||!router.clearance||!obs?.lineOfFire?.secondaryClear||!obs.lineOfFire.mainClear||
     model.combatProfile?.solver!=='secondary_surface'||!obs.secondaryRangeKnown||!(r>0&&turn>0)||
     !Number.isFinite(own.h)||index<=0||index>=line.lanes.length-1||line.seen?.size||line.sunk?.size||
     line.visited||line.cleared||obs.enemies?.some(e=>e.active)||obs.terminalDestination||
     obs.offlineTransitGoal||obs.terminalThreat||obs.grounded||own.obstructed||interruptsManeuver(obs))return null;
  const d=distance(own,anchor),ahead=(anchor.x-own.x)*line.forward.x+(anchor.n-own.n)*line.forward.n;
  if(ahead<r*.8||ahead<d*.65)return null;
  const entry=bearing(own,anchor),bestRadius=Math.min(r*.68,d*.72);
  const margin=Math.max(router.margin,router.manoeuvreKm||0);
  const choices=[];
  for(const side of [-1,1])for(const scale of [1,.86,1.12,.72]){
    const orbit=bestRadius*scale;
    const bias=Math.asin(orbit/d)/rad;
    const heading=wrap(entry-side*bias),delta=Math.abs(signed(heading-own.h));
    const length=Math.sqrt(d*d-orbit*orbit)-turn*1.5;
    if(delta>65||length<turn*4)continue;
    const ray=k=>({x:own.x+k*Math.sin(heading*rad),n:own.n+k*Math.cos(heading*rad)});
    const point=ray(length);
    if(line.index(point)!==index||router.clearance(point)<turn+margin||
       !router.segment(own,point,margin)||!router.segment(point,ray(length+turn*1.5),margin))continue;
    // The route must support both weapons on at least one water sample in
    // the sector. A target at the exact cap centre may be on a small island.
    let openings=0;
    for(const offset of [0,-turn*1.5,turn*1.5]){
      const aim={x:anchor.x+line.forward.x*offset,n:anchor.n+line.forward.n*offset};
      if(router.clearance(aim)<router.margin||distance(point,aim)>r||
         !obs.lineOfFire.secondaryClear(point,aim)||!obs.lineOfFire.mainClear(point,aim))continue;
      openings++;
    }
    if(!openings)continue;
    // The incoming group approaches from the far lip of the cap. Check
    // that the ship can actually engage there, not just a bare cap centre
    // on this side of a headland.
    const contact={x:anchor.x+line.forward.x*turn*4,n:anchor.n+line.forward.n*turn*4};
    if(router.clearance(contact)<router.margin||distance(point,contact)>r||
       !obs.lineOfFire.secondaryClear(point,contact)||!obs.lineOfFire.mainClear(point,contact))continue;
    let shielding=0;
    for(const other of [line.lanes[index-1],line.lanes[index+1]]){
      if(router.clearance(other)<router.margin)continue;
      shielding+=clamp((distance(point,other)-r)/(r*.45));
      if(!obs.lineOfFire.secondaryClear(point,other))shielding+=.5;
    }
    const room=Math.min(router.clearance(point),router.clearance(ray(length+turn*1.5)));
    if(room<turn*1.5+margin)continue;
    const cost=2*Math.abs(scale-1)+.2*delta/65+.3*(3-openings)-
      .4*clamp((room-margin)/(3*turn))-.15*shielding;
    choices.push({point,side,heading,score:cost,lane:index,kind:'inner_flank',orbit,room,openings});
  }
  return choices.sort((a,b)=>a.score-b.score)[0]||
    coveredEntry(own,anchor,index,line,router,r,turn,obs.lineOfFire);
}

// With an island across the public lane axis there need not be a
// tangent. Compare staging water on the near side of the opening. Check
// the lateral approaches as well as the centre (often a land pixel).
function coveredEntry(own,anchor,index,line,router,r,turn,fire){
  const f=line.forward,a=line.across,edge=Math.max(router.margin,router.manoeuvreKm||0);
  const pointAt=(depth,across)=>({x:anchor.x+depth*f.x+across*a.x,n:anchor.n+depth*f.n+across*a.n});
  if(router.segment(pointAt(-r*.75,0),anchor,edge))return null;
  const choices=[];
  for(const dir of [-1,1]){
    const nearSide=line.lanes[index+dir],farSide=line.lanes[index-dir];
    const extent=Math.min(r*.5,Math.abs(line.offset(nearSide)-line.offset(anchor))/2-edge);
    if(!(extent>turn*2))continue;
    const aimOffset=Math.min(extent*.5,turn*3);
    for(const w of [1,.75,.5])for(const d of [.45,.36,.54]){
      const point=pointAt(-d*r,dir*extent*w),room=router.clearance(point);
      if(line.index(point)!==index||room<turn+edge||distance(own,point)<turn*4)continue;
      const heading=bearing(own,point),rel=signed(bearing(point,anchor)-heading);
      if(Math.abs(signed(heading-own.h))>62)continue;
      const direct=router.segment(own,point,edge);
      if(direct&&(Math.abs(rel)<26||Math.abs(rel)>108))continue;
      // The contour continues through at least one turning radius in the
      // direction of travel. An apparent firing point in a cul-de-sac fails.
      const exit={x:point.x+Math.sin(heading*rad)*turn*1.5,n:point.n+Math.cos(heading*rad)*turn*1.5};
      if(direct&&!router.segment(point,exit,edge))continue;
      const row=depth=>{
        let n=0;
        for(const offset of [-aimOffset,-.5*aimOffset,0,.5*aimOffset,aimOffset]){
          const p=pointAt(depth,offset);
          if(router.clearance(p)>=router.margin&&distance(point,p)<r&&
             fire.secondaryClear(point,p)&&fire.mainClear(point,p))n++;
        }
        return n;
      };
      const front=row(turn*3),middle=row(0);
      if(!front||!middle||front+middle<4)continue;
      // No assumed enemy coordinates. A masked, distant adjacent lane is
      // a useful shield only when the local lane is still accessible.
      const isolation=distance(point,farSide)>r||!fire.secondaryClear(point,farSide);
      const score=Math.abs(Math.abs(rel)-65)/100+.14*(!direct)+.32*(!isolation)-
        .32*w-.15*clamp((room-edge)/(turn*2))-.036*(middle+front);
      choices.push({point,side:Math.sign(rel),heading:wrap(heading),score,lane:index,
        kind:'covered_entry',room,openings:middle,front,direct});
    }
  }
  // Limit graph work at spawn. The normal route and swept controller
  // still verify the chosen leg before it reaches the helm.
  for(const v of choices.sort((p,q)=>p.score-q.score).slice(0,3)){
    if(v.direct)return v;
    const path=router.route?.(own,v.point);
    if(!path?.reachable||path.clearanceRecovery||path.projectedDestination||!path.points.length||path.points.length>2)continue;
    const p=path.points[0];
    if(Math.abs(signed(bearing(own,p)-own.h))>65)continue;
    const heading=path.points.length===1?bearing(own,v.point):bearing(p,v.point);
    if(Math.abs(signed(heading-bearing(own,p)))>70)continue;
    const rel=signed(bearing(v.point,anchor)-heading);
    if(Math.abs(rel)<26||Math.abs(rel)>108)continue;
    const exit={x:v.point.x+Math.sin(heading*rad)*turn*1.5,n:v.point.n+Math.cos(heading*rad)*turn*1.5};
    if(!router.segment(v.point,exit,edge))continue;
    return {...v,heading:wrap(heading),side:Math.sign(rel)};
  }
  return null;
}

function travel(p,t){
  const m=p.motionEstimate;
  if(m?.speedIsMeasured&&Number.isFinite(m.eastKmPerSecond)&&Number.isFinite(m.northKmPerSecond))
    return {x:p.x+t*m.eastKmPerSecond,n:p.n+t*m.northKmPerSecond};
  const h=((p.h||0)-(p.courseSlip||0))*rad,d=K*(p.speed||0)*t;
  return {x:p.x+d*Math.sin(h),n:p.n+d*Math.cos(h)};
}
const headingOf=(own,c,e)=>c.mode==='track'&&e?wrap(bearing(own,e)-c.side*c.angle):c.heading;
function fireContact(obs,enemy,seconds,radius){
  const own=obs.own,d=distance(own,enemy);
  const project=travel(enemy,seconds),future=distance(travel(own,seconds),project);
  const sight=obs.lineOfFire.secondaryClear(own,enemy);
  const bearingNow=bearing(own,enemy),rel=signed(bearingNow-own.h);
  return {enemy,d,project,future,rel,bearing:bearingNow,sight,inRange:d<=radius&&sight};
}
// Do not value a boost which will expire before we can swing back.
// Full broadside and obstacles are checked along the actual turn below.
function needCourse(obs,decision,model,previous){
  const line=obs.engagementLine,c=decision.combo,s=decision.strategy,r=obs.secondaryRangeKm;
  if(!line||!obs.combatProfile||!obs.secondaryRangeKnown||!(r>0)||!obs.lineOfFire?.secondaryClear||
      !c||!s||obs.own.obstructed||obs.grounded||obs.torpedoViewTarget||interruptsManeuver(obs)||
      obs.terminalDestination||obs.terminalThreat||obs.executionFeedback?.collision||
      obs.executionFeedback?.ownConstraint?.collision||line.homeDefense?.returning||
      s.urgentContact||s.withholdMainForEmergency||s.crossfireCourse?.controlled||
      s.engagementWindow?.converging||s.engagementWindow?.reserved?.reason==='last_protected_exit'||
      s.openingDeparture?.active||obs.openingDeparture?.active||obs.impacts?.size)return null;
  const top=model.motion.propulsion.max_forward,radius=model.motion.turning_radius_km;
  if(!(radius>0&&top>0))return null;
  const own=obs.own,helm=1/Math.max(.01,model.motion.rudder_rate_per_second);
  const horizon=clamp(helm+2*radius/(top*K*.78),24,44);
  const sustained=Math.min(r,obs.sustainedSecondaryRangeKm>0?obs.sustainedSecondaryRangeKm:r);
  const seen=obs.enemies.filter(visible);
  const contacts=seen.filter(e=>distance(own,e)<=(obs.mainRangeKm||r)+radius*2)
    .map(e=>fireContact(obs,e,horizon,sustained));
  if(!contacts.length)return null;
  const productive=contacts.filter(q=>q.inRange);
  // The local fight can change identity without terminating the return.
  // The firing target and the destination may be different opponents.
  let subject=contacts.find(q=>q.enemy.id===line.courseSubject)||
    contacts.find(q=>q.enemy.id===c.target)||contacts.find(q=>q.enemy.id===line.blockedApproach);
  if(!subject)return null;
  const held=contacts.find(q=>q.enemy.id===previous?.id);
  if(held&&held.d<=subject.d+radius*2&&held.sight)subject=held;
  const clear=contacts.filter(q=>q.sight).sort((a,b)=>a.d-b.d);
  if(clear[0]&&(!subject.sight||clear[0].d+radius*2<subject.d))subject=clear[0];
  // Greece 366: a briefly unspotted group behind the headland
  // must not give a distant fallback target control of the bow.
  const nearMissing=obs.enemies.some(e=>e.active&&e.visible===false&&Number.isFinite(e.lastSeenAge)&&
    e.lastSeenAge>=0&&e.lastSeenAge<=horizon&&distance(own,e)<sustained-radius&&
    distance(own,e)+2*radius<subject.d);
  if(subject.d>sustained&&(nearMissing||contacts.some(q=>q.d<sustained*.8)))return null;
  const close=contacts.some(q=>q.d<Math.max(6,2*radius+3)&&q.sight);
  if(close)return null;
  const {rel,d,future,enemy}=subject;
  const opening=future>d+.1,stern=Math.abs(rel)>90;
  const nextEnd=decision.forecast?.terminalTargetDistance;
  const losing=Number.isFinite(nextEnd)&&c.target===enemy.id&&nextEnd>=Math.max(d+.1,sustained-.25);
  const working=productive.some(q=>q.future<=sustained-.2&&q.future<=q.d+radius);
  const screened=!subject.sight&&!productive.length&&d<=sustained;
  const goal=headingOf(own,c,seen.find(e=>e.id===c.target));
  const receding=Number.isFinite(goal)&&Math.abs(signed(goal-subject.bearing))>92;
  const riskShips=seen.filter(e=>big(e)&&distance(own,e)<=(cruiser(obs)?CRUISER_REVIEW_KM:16)+top*K*horizon);
  const recover=(stern||d>sustained&&Math.abs(rel)>60)&&opening&&future>=sustained-.2&&d>=sustained*.62;
  const driveOut=(losing||receding)&&d>=sustained*.82;
  const underway=previous&&previous.battle===obs.battleId&&previous.now<=obs.now&&
    previous.id===enemy.id&&Math.abs(rel)>58&&d>sustained*.8;
  const fork=riskShips.length>=2&&d>Math.max(7,sustained*.64)&&
    !working&&Math.abs(rel)<105&&d>=sustained*.85;
  if(!screened&&!recover&&!driveOut&&!underway&&!fork)return null;
  if(working&&!screened&&!driveOut)return null;
  if(productive.some(q=>q.enemy.id!==enemy.id&&q.future<=sustained&&Math.abs(q.rel)<145))return null;
  // A fresh unmasked threat owns the approach if no timely turn out is possible.
  const reason=screened?'open_secondary_route':recover||driveOut||underway?'return_to_battery_range':'isolate_flank';
  return {reason,subject,contacts,ships:seen,top,horizon,helm,sustained,radius,riskShips,working,underway:!!underway};
}

function contactsAt(obs,intent,sec){
  const forecast=new Map();
  for(const e of intent.ships){
    const q=travel(e,sec);
    const p=obs.waterGap&&obs.waterGap(q)<0?e:q;
    forecast.set(e.id,{...e,x:p.x,n:p.n});
  }
  return forecast;
}
// Independent of our selected target. A gun which was masked can come
// into play when either ship passes the island. A single observed shot
// never turns off unobserved enemy mounts.
function flankExposure(obs,ship,rows,t){
  let worst=0,focused=0,beam=0,live=0,near=0,reach=0;
  const bearings=[];
  for(const e of rows){
    if(!visible(e)||!big(e))continue;
    const d=distance(ship,e),limit=cruiser(obs)?CRUISER_REVIEW_KM:16;
    if(d>Math.min(limit,e.profile?.range??limit)||!incomingLine(obs,e,ship,e))continue;
    const w=timeFactor(e.fireCycle,t),closeness=clamp((limit+1-d)/(limit-9),.14,1);
    const weight=w*closeness;
    const h=bearing(ship,e),aspect=axis(h-ship.h);
    const armed=(e.fireCycle?.guardIn||0)<=t+.5;
    if(armed)live++;
    reach+=weight;
    if(armed&&aspect>=60&&d<=12)beam++;
    if(armed&&d<=12)near=Math.max(near,aspect);
    worst=Math.max(worst,weight*clamp((aspect-34)/30,0,1.4));
    for(const q of bearings)focused=Math.max(focused,Math.min(weight,q.weight)*clamp((axis(q.h-h)-28)/35));
    bearings.push({weight,h});
  }
  return {worst,focused,beam,near,live,reach};
}

// Inspect one fully moving hull. Samples of fire opportunity are sparse,
// but land, vessel, shell and torpedo safety retain the normal cadence.
function preview(obs,director,intent,router,combo,waypoint,samples,next=null){
  const step=director.planner,field=router.field;
  const start=obs.own,applied={...obs.applied},horizon=intent.horizon;
  const bank=director.model.mounts.filter((m,i)=>obs.bank?.[i]?.available!==false);
  const poses=[[start.x,start.n,start.h]];
  let own=start,gun=0,sec=0,risk=0,excess=0,overlap=0,near=0,beam=0,stack=0;
  let lateGun=0,lateSide=0,lateN=0,lateSpan=0,openRun=0,lateRange=null;
  let minShip=Infinity,dead=false,count=0,first=null,firstGun=null,dist=intent.subject.d,unknown=false;
  const foe=intent.subject.enemy;
  const steer=combo.mode==='track'?obs.enemies.find(x=>x.id===combo.target&&visible(x)):null;
  const moving=steer?[{...steer}]:obs.enemies;
  for(let tick=1;tick<=Math.ceil(horizon*2);tick++){
    const t=tick*.5,last=own;
    if(steer)Object.assign(moving[0],travel(steer,t-.5));
    const order=next&&t>next.after?next.combo:combo;
    own=step.advance(own,applied,moving,order,.5,step.motion,obs.now+t-.5);
    if(!Number.isFinite(own.x+own.n+own.h))return null;
    poses.push([own.x,own.n,own.h]);
    if(courseSegmentBlocked(obs.torpedoGuard,last,own,t-.5,.5))dead=true;
    if(tick%8&&tick<Math.ceil(horizon*2))continue;
    let enemies=samples.get(t);
    if(!enemies){enemies=contactsAt(obs,intent,t);samples.set(t,enemies)}
    const main=enemies.get(foe.id);
    if(!main)return null;
    dist=distance(own,main);
    const h=flankExposure(obs,own,enemies.values(),t);
    // A turn through a recently seen, still reachable battery cannot
    // borrow certainty from a brief loss of vision.
    if(t<=16&&obs.lastSeenBattleships?.length&&possibleBeam(own,obs.lastSeenBattleships,t,obs.lineOfFire))unknown=true;
    risk+=h.worst;overlap+=h.focused;stack+=Math.max(0,h.reach-2);
    if(t<=Math.max(16,horizon*.65))excess=Math.max(excess,h.worst);
    near=Math.max(near,h.near);beam+=h.beam;
    let available=0,side=0;
    for(const q of intent.contacts){
      const target=enemies.get(q.enemy.id),d=distance(own,target);
      minShip=Math.min(minShip,d);
      const angle=signed(bearing(own,target)-own.h);
      if(d<=intent.sustained&&obs.lineOfFire.secondaryClear(own,target)){
        // Use the current ship's real independent mounts when available.
        const a=step.secondaryAllocator?.(own,[target],target.id,[],obs.lineOfFire.secondaryClear);
        const use=a?.allocations?.reduce((s,x)=>s+x.fraction,0)??clamp((axis(angle)-10)/20);
        side=Math.max(side,use);
        if(use>.15&&first===null)first=t;
      }
      if(d<=(obs.mainRangeKm??16)&&obs.lineOfFire.mainClear(own,target))
        available=Math.max(available,bank.filter(m=>canBear(m,angle)).length/Math.max(1,bank.length));
    }
    if(t>=horizon*.65){
      if(lateRange===null)lateRange=dist;
      lateGun+=available;lateSide+=side;lateN++;
      openRun=available||side?openRun+1:0;
      lateSpan=Math.max(lateSpan,openRun);
    }
    if(available>0&&firstGun===null)firstGun=t;
    gun+=available;sec+=side;count++;
  }
  const gap=Math.min(...field.capsule(poses)),margin=router.trackingKm??.3;
  const head=signed(bearing(own,travel(foe,horizon))-own.h);
  const away=clamp(-Math.cos(head*rad));
  const gain=intent.subject.d-dist;
  const open=Math.max(0,dist-intent.sustained*.88);
  const tail=clamp(open/Math.max(1,intent.radius*2.5));
  const steering=clamp((own.speed||0)/intent.top);
  const late=steering*Math.cos(head*rad);
  const cost=1.2*risk/count+1.05*excess+.75*overlap/count+.65*stack/count+.21*beam;
  const score=.66*gun/count+1.25*sec/count+.29*clamp(gain,-3,3)+
    tail*(.52*late-.75*away)+.15*steering-cost;
  return {combo,gap,margin,dead,unknown,minShip,poses:intent.inspectGuns?poses:null,gun:gun/count,sec:sec/count,first,firstGun,gain,dist,away,
    lateGun:lateGun/lateN,lateSide:lateSide/lateN,lateSpan,closing:lateRange>dist,
    finalRangeGain:lateRange-dist,
    stack:stack/count,overlap:overlap/count,risk:risk/count,peak:excess,beam,near,score,cost,
    end:{x:own.x,n:own.n,h:own.h,speed:own.speed}};
}
function comparable(v){
  return v&&!v.dead&&!v.unknown&&v.gap>=v.margin&&v.minShip>1&&Number.isFinite(v.score);
}
// A stern-on target can be overtaking us. If the full hull forecast
// already carries the original posture into sustained fire, closing
// faster is not itself a reason to take over the rudder or throttle.
function productiveIntercept(row,intent){
  return comparable(row)&&row.dist<=intent.sustained-.5*intent.radius&&row.gain>0&&
    row.lateSide>.15&&row.lateSpan>=2&&row.beam===0&&row.near<=45&&row.stack===0&&row.overlap<.20;
}
function permitted(candidate,ref,mode){
  if(!comparable(candidate)||candidate.beam>ref.beam||candidate.near>Math.max(ref.near+1,45))return false;
  // We can cross a distant firing fan once, with way on, when the
  // projected bearing closes again. Do not relax the close or simultaneous
  // exposure guards to gain a particular gun target.
  const passage=mode==='return_to_battery_range'&&candidate.beam===0&&
    candidate.near<=45&&!candidate.stack&&candidate.overlap<.15&&candidate.away<.16&&
    candidate.gain>ref.gain+.6&&candidate.end.speed>0;
  if(candidate.peak>Math.max(passage?.78:.55,ref.peak+.10)||candidate.overlap>Math.max(.55,ref.overlap+.14))return false;
  if(candidate.stack>ref.stack+.18)return false;
  // No crossing a loaded broadside simply to gain ground. A distant
  // pass is weighed at its actual range; close exposure has its own veto.
  if(mode==='isolate_flank')return candidate.cost+.2<ref.cost&&candidate.gain>=ref.gain-.45&&
    candidate.sec>=ref.sec-.1&&candidate.gun>=ref.gun-.25;
  if(mode==='open_secondary_route')return candidate.first!==null&&
    (ref.first===null||candidate.first+3<ref.first)&&candidate.sec>ref.sec+.08||
    candidate.waterGain>ref.waterGain+.35&&candidate.gun>=ref.gun-.2&&ref.first===null;
  return (candidate.gain>ref.gain+.22||candidate.away+.35<ref.away||candidate.sec>ref.sec+.12)&&
    candidate.sec>=ref.sec-.10;
}
function physicalHold(path,baseline,mode,returning=false){
  const brief=returning&&mode==='return_to_battery_range'&&path?.closestArmedPass>12&&
    path.armedOverlap===0&&path.maxDualRun===0&&path.terminalSpeed>0;
  if(!path||!baseline)return 'missing_path';
  if(path.newTerrainCollision)return 'terrain';
  if(path.shipCollision)return 'ship';
  if(path.torpedoRisk)return 'torpedo';
  if(path.collision)return 'collision';
  if(path.freedom==='pinned'||path.freedom==='dead_end')return path.freedom;
  if(path.marginConflict)return 'clearance';
  if(path.maxDualRun>baseline.maxDualRun||path.maxDualRun>=2)return 'crossfire';
  if(!brief&&path.bbExposure>baseline.bbExposure+.04)return 'broadside';
  if(path.peakCloseAngle>Math.max(43,baseline.peakCloseAngle+1))return 'close_angle';
  if(path.flightExposure>baseline.flightExposure+.001)return 'incoming';
  // Greece 458: maintaining a stationary bearing won on excess over
  // 30 degrees from distant batteries, even though the forward route
  // never exposed a broadside and kept the close BB below 22 degrees.
  if(mode==='regain_sea_room'&&path.peakCloseAngle<=40&&path.bbExposure<=baseline.bbExposure+.04&&
     !path.maxDualRun&&path.rangedExposure<=baseline.rangedExposure+.02&&
     path.terminalSpeed>Math.max(0,baseline.terminalSpeed))return null;
  const budget=mode==='return_to_battery_range'?4:1;
  return (brief||path.exposedSeconds<=baseline.exposedSeconds+budget)?null:'exposure_time';
}
function physical(path,baseline,mode,returning=false){
  return physicalHold(path,baseline,mode,returning)===null;
}
function summary(row){
  return {heading:row.combo.heading,gear:row.combo.gear,score:row.score,endRange:row.dist,rangeGained:row.gain,
    firstSecondary:row.first,firstMain:row.firstGun,secondary:row.sec,main:row.gun,overlap:row.overlap,stack:row.stack,near:row.near,
    beam:row.beam,turnPeak:row.peak,gap:row.gap,clear:comparable(row)};
}
// A ship can stop clear of the bank but in a pocket with no speed left
// to turn. Compare the entire acceleration through the mouth of the
// pocket, rather than treating the next few metres of clearance as progress.
function pocketExit(obs,decision,director,router,waypoint,last){
  const own=obs.own,c=decision.combo,s=decision.strategy,model=director.model;
  if(!obs.combatProfile||!obs.engagementLine||!obs.secondaryRangeKnown||!(obs.secondaryRangeKm>0)||
    !obs.lineOfFire||obs.torpedoViewTarget||interruptsManeuver(obs)||obs.grounded||own.obstructed||
    obs.terminalDestination||obs.terminalThreat||obs.executionFeedback?.collision||
    obs.executionFeedback?.ownConstraint?.collision||obs.engagementLine.homeDefense?.returning||
    s.withholdMainForEmergency||s.urgentContact||s.crossfireCourse?.controlled||
    s.openingDeparture?.active||obs.openingDeparture?.active||!router.clearance)return null;
  const radius=model.motion.turning_radius_km,top=model.motion.propulsion.max_forward;
  const continuing=last?.reason==='regain_sea_room'&&last.battle===obs.battleId&&obs.now>=last.now&&
    obs.now<last.until&&distance(own,last.origin)<radius*3&&Math.abs(signed(own.h-last.heading))<85;
  const relief=router.clearance(own);
  if(!continuing&&(c.gear>1||Math.abs(own.speed)>top*.35||relief>radius*1.6))return null;
  if(continuing&&(relief>radius*1.65&&own.speed>top*.55))return null;
  const contacts=obs.enemies.filter(visible);
  const local=contacts.filter(e=>distance(own,e)<=obs.secondaryRangeKm&&
    (obs.lineOfFire.secondaryClear(own,e)||obs.lineOfFire.mainClear(own,e)));
  // When a close ship passes behind an island the water ahead still
  // needs to be cleared. Do not let a distant camera target cancel a
  // viable exit. No weapon is authorized against a screened contact.
  const group=continuing?contacts.filter(e=>distance(own,e)<=obs.secondaryRangeKm+radius):local;
  if(!group.length||group.some(e=>distance(own,e)<2.5))return null;
  const focus=group.reduce((a,b)=>distance(own,a)<distance(own,b)?a:b);
  const subject={enemy:focus,d:distance(own,focus)};
  const intent={top,radius,horizon:clamp(2*radius/(top*K)+1/model.motion.rudder_rate_per_second+
    model.motion.propulsion.spool_forward+2*radius/(top*K),40,52),ships:contacts,subject,
    contacts:contacts.map(enemy=>({enemy})),sustained:obs.sustainedSecondaryRangeKm||obs.secondaryRangeKm};
  if(continuing)intent.horizon=Math.max(16,last.until-obs.now);
  const samples=new Map(),simulate=v=>preview(obs,director,intent,router,v,waypoint,samples);
  const current=simulate(c);
  if(!current)return null;
  const info=s.engagementCourse={active:false,goal:'regain_sea_room',subject:focus.id,rangeKm:subject.d,
    horizon:intent.horizon,reference:summary(current),reason:'no_protected_exit',weaponReleaseAuthorized:false};
  const base=director.navigationRollout(obs,c,waypoint,null,true);
  const offers=[],seen=[];
  const line=bearing(own,focus);
  const candidates=[own.h,own.h-20,own.h+20,own.h-30,own.h+30,own.h-40,own.h+40,own.h-65,own.h+65,
    line+director.planner.salvoPostures.stern,line-director.planner.salvoPostures.stern];
  if(continuing)candidates.unshift(last.heading);
  for(const h of candidates){
    if(seen.some(a=>Math.abs(signed(a-h))<3))continue;
    seen.push(h);
    const opt={target:c.target,side:c.side,gear:4,mode:'heading',heading:wrap(h)};
    if(!opensFiringLine(obs.lineReview,opt)||director.intentBlocked(opt,obs.now))continue;
    const v=simulate(opt);
    const held=continuing&&Math.abs(signed(last.heading-h))<3;
    if(!comparable(v)||v.gap<router.trackingKm+.06||v.minShip<2.1||
       v.beam>current.beam||v.near>Math.max(current.near+2,44)||v.peak>Math.max(.6,current.peak+.08)||
       v.end.speed<top*.48||v.dist>intent.sustained+radius&&v.sec===0||
       v.overlap>Math.max(current.overlap,held?last.overlap:0)+.15||
       v.stack>Math.max(current.stack,held?last.stack:0)+.25||v.sec+v.gun<.5)continue;
    const clear=router.clearance(v.end);
    if(!continuing&&clear<=relief+.10)continue;
    if(continuing&&clear<=Math.min(router.manoeuvreKm||.34,relief))continue;
    v.rank=.6*v.sec+.4*v.gun-v.cost+Math.min(1,(clear-relief)/radius)*.55+
      Math.min(1,v.gap/radius*.8)+Number(held)*.42;
    offers.push(v);
  }
  info.eligible=offers.length;
  for(const v of offers.sort((a,b)=>b.rank-a.rank).slice(0,4)){
    const n=director.navigationRollout(obs,v.combo,waypoint,null,true);
    if(!physical(n,base,info.goal))continue;
    // Check the same escape under a late input as well. A course that
    // only threads the mouth assuming instant controls cannot own the helm.
    const late=preview({...obs,applied:{...obs.applied,navigationWait:.5}},director,intent,router,v.combo,waypoint,samples);
    if(!comparable(late)||late.gap<router.trackingKm+.06||late.beam>current.beam||
      late.minShip<2.1||late.near>Math.max(45,current.near+2)||late.end.speed<top*.45||
      router.clearance(late.end)<Math.min(router.manoeuvreKm||.34,relief))continue;
    const heading=v.combo.heading;
    director.attackLeg={battle:obs.battleId,id:focus.id,origin:continuing?last.origin:{x:own.x,n:own.n},
      heading,gear:v.combo.gear,now:obs.now,reason:info.goal,sector:{x:focus.x,n:focus.n},
      until:continuing?last.until:obs.now+intent.horizon,
      overlap:continuing?last.overlap:v.overlap,stack:continuing?last.stack:v.stack};
    Object.assign(info,{active:true,selected:summary(v),kept:!!continuing,reason:info.goal,
      continuationChecked:true,delayedClearanceKm:late.gap,
      destination:{x:v.end.x,n:v.end.n}});
    return v.combo;
  }
  return null;
}

// A course on the far side of the stern has two approaches. Keep the
// direction established by a safe swing even when the preferred gun
// bearing crosses 180 degrees. Do not carry a steering command through
// an interruption. Both approaches must be swept again against the new state.
function returnTurn(obs,intent,prior){
  if(intent.reason!=='return_to_battery_range'||Math.abs(intent.subject.rel)<72)return null;
  const own=obs.own,applied=obs.applied||{};
  const bearingToTarget=signed(bearing(own,intent.subject.project)-own.h);
  const bodySign=Math.abs(own.yaw||0)>.45?Math.sign(own.yaw):
    Math.abs(own.rudder||0)>.25?Math.sign(own.rudder):Math.sign(applied.rudder||0);
  const bias=prior?.direction||bodySign||Math.sign(bearingToTarget)||Math.sign(intent.subject.rel);
  const required=Math.abs(bearingToTarget);
  if(!bias||required<55)return null;
  // The first leg aims ahead of the rudder's residual swing. Addressing
  // the final bearing directly can order the opposite rudder mid-turn.
  const limit=clamp(required,65,110);
  return {direction:bias,heading:wrap(own.h+bias*limit),opposite:wrap(own.h-bias*limit),
    established:!!(bodySign||prior?.direction),required};
}
// Compare the completed turn, including the first useful closing leg.
// Across the stern, continuing on the established rudder can involve
// more than the unsigned shortest arc. Evaluate both directions over
// the same horizon. The nearer exposure and collision checks do not move.
function returnHorizon(own,intent,turn,forward){
  const {top,radius,helm,horizon}=intent;
  const rel=signed(bearing(own,intent.subject.project)-own.h);
  const sweep=turn.established&&rel*turn.direction<0?360-Math.abs(rel):Math.abs(rel);
  const speed=.5*(clamp(own.speed,top*.45,top*.85)+top*.8);
  const secondsPerRadius=radius/(speed*K);
  const toPosture=Math.max(0,sweep-forward)*rad;
  return Math.max(horizon,Math.min(45,helm+secondsPerRadius*(toPosture+1)));
}

function checkedRoute(router,own,proposals){
  for(const candidate of proposals){
    if(!candidate||!Number.isFinite(candidate.x+candidate.n)||distance(own,candidate)<.12)continue;
    const route=router.route(own,candidate);
    if(route?.reachable&&!route.clearanceRecovery&&route.points?.length)
      return {...route,aim:candidate};
  }
  return null;
}

// Estimate the two sides of one pursuit without knowing where the last
// opponent will turn. Test a straight line and symmetric yaw bounds.
// Never let an extrapolated position cross a headland.
function pursuitTracks(obs,e,horizon){
  const m=e.motionEstimate;
  if(!m?.speedIsMeasured||!Number.isFinite(m.eastKmPerSecond+m.northKmPerSecond))return null;
  const speed=Math.hypot(m.eastKmPerSecond,m.northKmPerSecond);
  if(!(speed>K*2&&speed<=K*(e.profile?.maxSpeed||45)))return null;
  const course=Math.atan2(m.eastKmPerSecond,m.northKmPerSecond);
  const rate=Math.min(3,e.profile?.maxTurn||2)*rad;
  const paths=[];
  for(const side of [0,-1,1]){
    let h=course,p={x:e.x,n:e.n};
    const track=[p];
    for(let t=1;t<=horizon+20;t++){
      const turn=side*Math.min(rate,Math.max(0,Math.PI/2-Math.abs(h-course)));
      const mid=h+turn/2;
      const next={x:p.x+speed*Math.sin(mid),n:p.n+speed*Math.cos(mid)};
      if(obs.waterGap(next)<speed*.5)break;
      h+=turn;p=next;track.push(p);
    }
    if(track.length<=horizon)return null;
    paths.push(track);
  }
  return paths;
}
function corridorScore(obs,v,tracks,model){
  const line=obs.lineOfFire,scope=obs.mainRangeKm;
  const guns=model.mounts.filter((m,k)=>obs.bank?.[k]?.available!==false);
  let worst=Infinity,mean=0,open=0;
  for(const track of tracks){
    let usable=0,through=0,count=0;
    for(let i=8;i<v.poses.length;i+=8){
      const [x,n,h]=v.poses[i],a={x,n,h},t=i/2,target=track[t];
      const d=distance(a,target);
      const end=track[Math.round(t+line.flightSeconds(d))];
      if(!end)continue;
      count++;
      if(d>scope||distance(a,end)>scope||!line.mainClear(a,end))continue;
      const rel=signed(bearing(a,end)-h);
      const fraction=guns.filter(m=>canBear(m,rel)).length/Math.max(guns.length,1);
      through++;
      usable+=fraction;
    }
    if(count<4)return null;
    const value=usable/count;
    worst=Math.min(worst,value);mean+=value;open+=through/count;
  }
  return {worst,mean:mean/tracks.length,open:open/tracks.length};
}

function chaseCorridor(obs,decision,director,router,waypoint){
  const line=obs.engagementLine,c=decision.combo,s=decision.strategy,own=obs.own;
  const previous=director.corridor;
  director.corridor=null;
  if(line?.account?.notConfirmedSunk!==1||line.account.currentlyVisible!==1||
     line.homeDefense?.returning||obs.combatProfile?.solver!=='secondary_surface'||
     !obs.lineOfFire?.flightSeconds||!obs.waterGap||!obs.secondaryRangeKnown||
     obs.terminalDestination||obs.terminalThreat||obs.grounded||own.obstructed||obs.torpedoViewTarget||
     interruptsManeuver(obs)||obs.impacts?.size||s.urgentContact||s.withholdMainForEmergency||
     s.engagementWindow?.converging||s.engagementWindow?.reserved||s.engagementWindow?.control||
     obs.openingDeparture?.active||!c||c.gear<2)return null;
  const live=obs.enemies.filter(visible);
  if(live.length!==1)return null;
  const foe=live[0],d=distance(own,foe),toward=bearing(own,foe);
  const motion=director.model.motion,radius=motion.turning_radius_km,top=motion.propulsion.max_forward;
  const sustained=Math.min(obs.secondaryRangeKm,obs.sustainedSecondaryRangeKm||obs.secondaryRangeKm);
  if(!(radius>0&&top>0&&sustained>0&&d<=obs.mainRangeKm&&d>sustained&&
       own.speed>=top*.35&&Math.abs(signed(toward-own.h))<70&&router.clearance(own)<=4*radius))return null;
  const reload=Math.max(...obs.bank.map(b=>b.reloadSeconds||0));
  const horizon=4*Math.ceil(clamp(reload+2*radius/(top*K)+obs.lineOfFire.flightSeconds(d),32,52)/4);
  const tracks=pursuitTracks(obs,foe,horizon);
  if(!tracks)return null;
  const intent={top,radius,horizon,subject:{enemy:foe,d},contacts:[{enemy:foe}],ships:live,sustained,inspectGuns:true};
  const samples=new Map();
  const assess=(b,a=obs)=>{
    const v=preview(a,director,intent,router,b,waypoint,samples);
    if(!v)return null;
    v.sight=corridorScore(obs,v,tracks,director.model);
    if(!v.sight)return null;
    v.rank=.55*v.sight.worst+.45*v.sight.mean+.22*v.sec+.12*clamp(v.gap/(radius*2))-v.cost;
    return v;
  };
  const ref=assess(c);
  if(!ref)return null;
  const bound=previous?.target===foe.id&&previous.battle===obs.battleId&&obs.now>=previous.at&&
    obs.now-previous.at<=1.2&&Math.abs(signed(previous.heading-toward))<=60;
  if(!bound&&ref.sight.open>.9&&ref.sight.worst>.66&&comparable(ref))return null;
  const bow=director.planner.salvoPostures?.bow||35;
  const options=[];
  const admission=v=>comparable(v)&&v.gap>=router.manoeuvreKm&&v.minShip>=Math.max(4,radius*2)&&
    v.gain>=Math.max(radius,ref.gain-radius)&&v.near<=Math.max(42,ref.near)&&
    v.beam<=ref.beam&&v.peak<=Math.max(.4,ref.peak)&&v.end.speed>=top*.45;
  for(const shift of [bow,-bow,bow+8,-bow-8,bow-6,6-bow]){
    const heading=wrap(toward+shift),side=-Math.sign(shift);
    if(Math.abs(signed(heading-own.h))>80)continue;
    const b={mode:'heading',heading,gear:4,target:c.target,side};
    if(!opensFiringLine(obs.lineReview,b)||director.intentBlocked(b,obs.now))continue;
    const v=assess(b);
    if(!admission(v))continue;
    const keep=bound&&previous.side===side;
    if(!keep&&(v.sight.open<ref.sight.open+.05||v.sight.mean<ref.sight.mean+.07||
        v.sight.worst<ref.sight.worst||v.rank<=ref.rank+.06))continue;
    if(keep&&(v.rank<ref.rank-.06||v.sight.mean<ref.sight.mean-.07))continue;
    v.kept=!!keep;
    options.push(v);
  }
  if(!options.length)return null;
  const base=director.navigationRollout(obs,c,waypoint,null,true);
  for(const q of options.sort((a,b)=>b.rank-a.rank).slice(0,2)){
    const path=director.navigationRollout(obs,q.combo,waypoint,null,true);
    if(!physical(path,base,'preserve_firing_corridor')||path.nearTorpedo||path.minClear<router.manoeuvreKm)continue;
    const late=assess(q.combo,{...obs,applied:{...obs.applied,navigationWait:Math.max(.5,obs.applied.navigationWait||0)}});
    if(!admission(late)||late.sight.mean<ref.sight.mean-.07)continue;
    director.corridor={at:obs.now,battle:obs.battleId,heading:q.combo.heading,side:q.combo.side,target:foe.id};
    s.engagementCourse={active:true,goal:'preserve_firing_corridor',reason:'preserve_firing_corridor',kept:q.kept,
      subject:foe.id,horizon,rangeKm:d,reference:summary(ref),selected:summary(q),
      priorCoverage:ref.sight,coverage:q.sight,delayedClearanceKm:late.gap,weaponReleaseAuthorized:false};
    return q.combo;
  }
  return null;
}

// A firing position behind the stern can be close in water distance
// but impossible to reach on a single constant heading. Compare an
// approach and a subsequent turn against the actual proposed transit.
// The plan owns no target. Only the current, revalidated leg is returned.
function roundHeadland(obs,decision,director,router,waypoint){
  const c=decision.combo,s=decision.strategy,own=obs.own,line=obs.engagementLine;
  const prior=director.around;
  director.around=null;
  if(!line?.blockedApproach||line.homeDefense?.returning||line.courseSubject||
     !obs.secondaryRangeKnown||obs.combatProfile?.solver!=='secondary_surface'||
     !obs.lineOfFire?.mainClear||!obs.lineOfFire?.secondaryClear||!c||obs.own.obstructed||obs.grounded||
     obs.terminalDestination||obs.terminalThreat||obs.torpedoViewTarget||interruptsManeuver(obs)||
     obs.executionFeedback?.collision||obs.executionFeedback?.ownConstraint?.collision||
     s.withholdMainForEmergency||s.urgentContact||s.crossfireCourse?.controlled||
     s.engagementWindow?.converging||s.engagementWindow?.reserved?.reason==='last_protected_exit'||
     s.openingDeparture?.active||obs.openingDeparture?.active||obs.impacts?.size)return null;
  const motion=director.model.motion,top=motion.propulsion.max_forward,radius=motion.turning_radius_km;
  const sustained=Math.min(obs.sustainedSecondaryRangeKm||obs.secondaryRangeKm,obs.secondaryRangeKm);
  const enemy=obs.enemies.find(e=>visible(e)&&e.id===line.blockedApproach);
  if(!enemy||!Number.isFinite(radius+top+own.speed+sustained)||!(radius>0&&top>0&&sustained>0)||
     own.speed<top*.27||obs.lineOfFire.mainClear(own,enemy))return null;
  const d=distance(own,enemy),to=bearing(own,enemy),rel=signed(to-own.h);
  const ships=obs.enemies.filter(visible);
  if(d>sustained+3*radius||ships.some(e=>distance(e,own)<Math.max(6,sustained*.55)||
     distance(e,own)<=(obs.mainRangeKm||sustained)&&obs.lineOfFire.mainClear(own,e)))return null;
  const continuing=prior&&prior.id===enemy.id&&prior.battle===obs.battleId&&obs.now>=prior.now&&
    obs.now<prior.until&&obs.now-prior.now<1.5&&Math.abs(signed(to-prior.bearing))<45;
  if(!continuing&&(Math.abs(rel)<105||router.clearance(own)>radius*4))return null;
  const helm=1/Math.max(.01,motion.rudder_rate_per_second);
  const cruise=K*top,rate=cruise*.74/radius/rad;
  const horizon=clamp(helm+170/rate+10,36,50);
  const intent={subject:{enemy,d},radius,top,helm,ships,sustained,
    contacts:ships.map(enemy=>({enemy})),horizon:continuing?Math.max(20,prior.until-obs.now):horizon};
  const samples=new Map();
  const ref=preview(obs,director,intent,router,c,waypoint,samples);
  if(!ref||comparable(ref)&&ref.firstGun!==null&&ref.firstGun<=helm+4&&ref.gun>=.45&&ref.gain>0)return null;
  const step=(h,gear=4)=>({mode:'heading',heading:wrap(h),gear,target:c.target,side:c.side});
  const options=[];
  function usable(v){
    return comparable(v)&&v.gap>=(router.manoeuvreKm||v.margin)&&v.end.speed>top*.4&&
      v.beam===0&&v.near<=Math.max(45,ref.near)&&v.minShip>1.6&&v.peak<=Math.max(.55,ref.peak)&&
      v.stack<=ref.stack+.08&&v.overlap<=ref.overlap+.12&&v.dist<Math.max(d+.5,sustained+.1)&&v.away<.25;
  }
  function offer(first,next,keep=false){
    if(!opensFiringLine(obs.lineReview,first)||director.intentBlocked(first,obs.now))return;
    const v=preview(obs,director,intent,router,first,waypoint,samples,next);
    if(!usable(v))return;
    const fire=v.gun*1.1+v.sec,reference=ref.gun*1.1+ref.sec;
    // A transient window on the way out is not a reason to keep
    // turning into the back of the very island we intended to round.
    if(!v.lateGun&&!v.lateSide||!keep&&v.lateSpan<2)return;
    if(!keep&&comparable(ref)&&fire<reference+.10&&
       !(v.gain>ref.gain+.65&&v.gun>=ref.gun-.05&&v.sec>=ref.sec-.05))return;
    const reserve=Math.min(1,(v.gap-v.margin)/radius);
    const rank=fire+.45*v.lateGun+.28*v.lateSide+.2*clamp(v.gain,-2,2)+.14*reserve-v.cost+(keep?.20:0);
    options.push({v,first,next,rank,keep});
  }
  if(continuing){
    const remaining=prior.changeAt-obs.now;
    offer(step(remaining>0?prior.enter:prior.exit,remaining>0?prior.gear:4),
      remaining>0?{after:remaining,combo:step(prior.exit)}:null,true);
  }
  const stable=continuing&&options.length;
  if(!stable){
    // Replacing an expired trajectory never restarts its approach timer.
    // A new leg has to fit the turn time left by the current opening.
    const lead=continuing?Math.max(0,prior.changeAt-obs.now):
      clamp(Math.round(helm+radius/cruise*.8),6,16);
    const approach=bearing(own,travel(enemy,Math.min(horizon,24)));
    const angle=director.planner.salvoPostures?.bow||35;
    const swings=[approach,approach+angle,approach-angle];
    for(const h of swings)offer(step(h),null);
    if(lead>.5)for(const direction of [-1,1]){
      for(const adjust of [18,65]){
        const first=own.h+direction*adjust;
        for(const gear of [4,2]){
          for(const h of swings)offer(step(first,gear),{after:lead,combo:step(h)});
        }
      }
    }
  }
  if(!options.length)return null;
  const baseline=director.navigationRollout(obs,c,waypoint,null,true);
  for(const q of options.sort((a,b)=>b.rank-a.rank).slice(0,3)){
    const {v,first,next,keep}=q;
    const safe=director.navigationRollout(obs,first,waypoint,null,true);
    if(!physical(safe,baseline,'round_headland')||safe.nearTorpedo||safe.minClear<(router.manoeuvreKm||.34))continue;
    const delayed={...obs,applied:{...obs.applied,navigationWait:Math.max(.5,obs.applied.navigationWait||0)}};
    const lagged=preview(delayed,director,intent,router,first,waypoint,samples,
      next&&{after:next.after+.5,combo:next.combo});
    if(!usable(lagged)||!lagged.lateGun&&!lagged.lateSide||!keep&&lagged.lateSpan<2)continue;
    const changeAt=next?obs.now+next.after:obs.now;
    const exit=next?.combo.heading??first.heading;
    director.around={id:enemy.id,battle:obs.battleId,now:obs.now,bearing:to,enter:first.heading,gear:first.gear,
      exit,changeAt,until:continuing?prior.until:obs.now+horizon};
    s.engagementCourse={active:true,goal:'round_headland',reason:'round_headland',subject:enemy.id,
      kept:keep,horizon:intent.horizon,rangeKm:d,reference:summary(ref),selected:summary(v),turnTo:exit,
      turnIn:changeAt-obs.now,delayedClearanceKm:lagged.gap,weaponReleaseAuthorized:false};
    return first;
  }
  return null;
}

// A fresh turn through the stern needs a path back. Allow a temporary
// loss of range if the final part of the trajectory is closing fast enough
// to recover it over one more interval of the same length.
function futileReversal(v,ref,range,advance){
  return advance>90&&!v.continuation&&v.dist>range&&v.sec<=ref.sec&&
    v.gain+Math.max(0,v.finalRangeGain)<=0;
}

// The three top final headings can all demand the same full helm
// throughout the execution window. If none is safe, spend one more
// review on the other quarter. Do not start a second withdrawal.
function returnOptions(ranked,turn,range){
  const checks=ranked.slice(0,3);
  if(!turn||!checks.length)return checks;
  const opposite=ranked.find(v=>v.direction&&!checks.some(c=>c.direction===v.direction)&&
     (v.gain>0 || v.dist<=range&&v.lateSide>.15 || v.closing&&v.away<.16&&
      v.gain+v.finalRangeGain>=0));
  if(opposite)checks.push(opposite);
  return checks;
}

function reviewCourse(obs,decision,director,router,waypoint){
  const last=director.attackLeg;
  director.attackLeg=null;
  // Only remember an azimuth preference, not the old decision, when the
  // first turn is temporarily stopped by a shot or a torpedo wave.
  const hint=director.turnHint;
  if(hint&&(hint.battle!==obs.battleId||obs.now<hint.at||obs.now>hint.until||
     obs.own.obstructed||obs.grounded))director.turnHint=null;
  if(!router?.field?.capsule||!director.planner.advance||!director.navigationRollout||
      director.clearanceRecovery||director.shoreRelease?.active?.length||
      decision.strategy.crossfireCourse?.controlled||decision.combo.mode==='escape'||
      Number.isInteger(decision.combo.releaseRudder))return null;
  // terrainBreak concerns the new gun target's proposal, not the
  // independently simulated exit inherited from the last accepted leg.
  if(decision.strategy.terrainBreak?.due&&last?.reason!=='regain_sea_room')return null;
  const exit=pocketExit(obs,decision,director,router,waypoint,last);
  if(exit)return exit;
  // A short defensive interruption keeps the selected outlet, never a stale order.
  if(last?.reason==='regain_sea_room'&&obs.now<last.until&&obs.now>=last.now&&last.battle===obs.battleId&&
     distance(last.origin,obs.own)<3*director.model.motion.turning_radius_km&&
     router.clearance(obs.own)<1.65*director.model.motion.turning_radius_km)director.attackLeg=last;
  if(decision.strategy.terrainBreak?.due)return null;
  const approach=chaseCorridor(obs,decision,director,router,waypoint);
  if(approach)return approach;
  const turnIn=roundHeadland(obs,decision,director,router,waypoint);
  if(turnIn)return turnIn;
  const intent=needCourse(obs,decision,director.model,last);
  if(!intent)return null;
  const {subject,reason,top,radius,sustained}=intent;
  const own=obs.own,id=subject.enemy.id,combo=decision.combo;
  const chosen=intent.ships.find(e=>e.id===combo.target);
  const prior=last&&last.reason!=='regain_sea_room'&&last.battle===obs.battleId&&last.now<=obs.now&&
    (id===last.id||distance(subject.enemy,last.sector)<radius*3)?last:null;
  const momentum=director.turnHint;
  const sameArc=momentum&&Math.abs(signed(momentum.bearing-subject.bearing))<=45;
  const turn=returnTurn(obs,intent,prior||(sameArc?momentum:null));
  if(turn)intent.horizon=returnHorizon(own,intent,turn,director.planner.salvoPostures?.bow||35);
  const samples=new Map(),simulate=c=>preview(obs,director,intent,router,c,waypoint,samples);
  const ref=simulate(combo);
  if(!ref)return null;
  const forecast=decision.strategy.engagementCourse={active:false,goal:reason,subject:id,horizon:intent.horizon,
    rangeKm:subject.d,straightKm:subject.future,reference:summary(ref),weaponReleaseAuthorized:false};
  const aiming=headingOf(own,combo,chosen);
  if(reason==='return_to_battery_range'&&productiveIntercept(ref,intent)){
    forecast.reason='productive_intercept';return null;
  }
  if(reason==='return_to_battery_range'&&comparable(ref)&&ref.away<.08&&
    ref.gain>.15&&combo.gear>=3&&ref.near<=45&&ref.stack===0&&ref.overlap<.20){
    forecast.reason='already_closing';return null;
  }
  if(reason==='isolate_flank'&&ref.stack===0&&ref.overlap<.13&&ref.peak<.45){
    forecast.reason='already_on_flank';return null;
  }
  if(reason==='open_secondary_route'&&ref.first!=null&&ref.first<=intent.horizon*.5){
    forecast.reason='already_opening';return null;
  }
  let exitPoint=null;
  if(reason==='open_secondary_route'){
    const old=director.secondaryWaypoint;
    const keep=old?.target===id&&distance(own,old.point)>radius*.4&&
      distance(old.point,subject.enemy)<sustained&&obs.lineOfFire.mainClear(old.point,subject.enemy)&&
      obs.lineOfFire.secondaryClear(old.point,subject.enemy)&&router.route(own,old.point).reachable;
    const found=keep?old:firingPosition(own,subject.enemy,router,obs.lineOfFire,sustained,{
      model:director.model,requireSecondary:true,
      forecast:{positionAt:t=>travel(subject.enemy,t)}});
    if(found?.secondary){
      director.secondaryWaypoint={...found,target:id};
      exitPoint=found.point;
      forecast.firingPosition={...exitPoint,path:found.path};
    }else director.secondaryWaypoint=null;
  }else director.secondaryWaypoint=null;
  // Canada 441: the contact's extrapolated centre was not reachable,
  // but an independently checked firing position on this side was.
  const path=checkedRoute(router,own,[exitPoint,subject.project,subject.enemy,waypoint]);
  if(!path){
    forecast.reason='water_route_unavailable';return null;
  }
  // Approach a corridor on either side of the group, without transferring
  // a route's endpoint to a weapon or steering into an occupied island.
  const course=bearing(own,path.points[0]),line=bearing(own,path.aim);
  if(turn)forecast.turn=turn;
  const forward=director.planner.salvoPostures?.bow||35;
  const returning=reason==='return_to_battery_range'&&obs.combatProfile?.solver==='secondary_surface';
  const wishes=[],options=[];
  const waterToward=exitPoint&&path.points[0];
  const progress=v=>waterToward?distance(own,waterToward)-distance(v.end,waterToward):0;
  ref.waterGain=progress(ref);
  function add(h,g=4,continueLeg=false){
    if(!Number.isFinite(h)||g<Math.max(2,decision.strategy.gearFloor||0))return;
    h=wrap(h);
    if(wishes.some(w=>w.g===g&&Math.abs(signed(w.h-h))<3))return;
    wishes.push({h,g,continueLeg});
  }
  if(prior)add(prior.heading,prior.gear,true);
  if(turn){
    add(turn.heading);add(turn.opposite);
    add(turn.heading,3);
    // If the loaded enemy owns the short crossing, pace on the usable
    // quarter instead of maintaining an indefinite full-speed escape.
    if(ref.dist>sustained&&ref.gain<0){
      const side=Math.sign(subject.rel)||combo.side||1;
      const stern=director.planner.salvoPostures?.stern||140;
      add(line-side*stern,2);add(line-side*stern,3);
    }
  }
  add(course);
  add(line-forward);add(line+forward);
  if(path.points.length>1||reason==='open_secondary_route'){
    const corner=path.points[0],exit=path.points[1];
    if(exit&&distance(own,corner)<radius*2+top*K*8)add(bearing(corner,exit));
    add(course-18);add(course+18);
    add(course,3);
    if(Number.isFinite(aiming))add(aiming,3);
  }else{
    add(line-56);add(line+56);
    if(intent.riskShips.length>1||subject.d<sustained){
      add(line-forward,3);add(line+forward,3);
    }
  }
  // Evaluate the motion of the vessel, not the current angular label:
  // once through the turn, do not let a target switch undo its progress.
  for(const w of wishes){
    if(!w.continueLeg&&combo.mode==='heading'&&combo.gear===w.g&&Math.abs(signed(w.h-combo.heading))<2)continue;
    const c={mode:'heading',heading:w.h,gear:w.g,side:combo.side,target:combo.target};
    if(!opensFiringLine(obs.lineReview,c)||director.intentBlocked?.(c,obs.now))continue;
    const v=simulate(c);
    if(!v)continue;
    v.waterGain=progress(v);
    if(!permitted(v,ref,reason))continue;
    v.continuation=w.continueLeg;
    const advance=Math.abs(signed(w.h-own.h));
    if(returning&&futileReversal(v,ref,sustained,advance)){
      forecast.skippedReversals=(forecast.skippedReversals||0)+1;
      continue;
    }
    const steering=prior?Math.abs(signed(w.h-prior.heading)):advance;
    const direction=Math.sign(signed(w.h-own.h));
    const reversal=!!turn?.established&&direction!==turn.direction&&advance>20;
    const rotation=turn&&advance>20&&direction===turn.direction;
    const changePenalty=reversal?Math.min(.85,.25+Math.abs(own.yaw||0)*intent.helm*.04):0;
    v.direction=turn&&advance>20?direction:0;
    const waterValue=exitPoint?clamp((v.waterGain-ref.waterGain)/radius,-1,1):0;
    v.rank=v.score-.12*clamp(steering/85)+(w.continueLeg?.26:0)+waterValue-changePenalty;
    if(rotation&&v.gain>=ref.gain-.05&&v.peak<=Math.max(.45,ref.peak+.05))v.rank+=.2;
    const productive=reason==='return_to_battery_range'&&ref.dist>sustained&&ref.away>.2&&
      v.gain>ref.gain+radius*.7&&v.peak<=Math.max(.35,ref.peak+.04)&&v.cost<=ref.cost+.4;
    if(v.rank>=ref.score+(prior?-.05:.05)||productive&&!reversal)options.push(v);
  }
  forecast.examined=wishes.length;forecast.eligible=options.length;
  if(!options.length){forecast.reason='no_better_route';return null}
  options.sort((a,b)=>b.rank-a.rank);
  const base=director.navigationRollout(obs,combo,waypoint,null,true);
  const candidates=returnOptions(options,returning&&turn,sustained);
  forecast.checked=[];
  for(const best of candidates){
    const n=director.navigationRollout(obs,best.combo,waypoint,null,true);
    const crossing=best.beam===0&&best.near<=45&&best.stack===0&&best.overlap<.15&&best.away<.16&&
      best.gain>ref.gain+.6&&best.end.speed>=.58*top&&n.terminalSpeed>=.50*top;
    const hold=physicalHold(n,base,reason,crossing),allowed=hold===null;
    forecast.checked.push({heading:best.combo.heading,gear:best.combo.gear,direction:best.direction,
      rangeGained:best.gain,finalRangeGain:best.finalRangeGain,allowed,hold,
      armedOverlap:n.armedOverlap,closestArmedPass:n.closestArmedPass,
      angleExposure:n.exposedSeconds,referenceExposure:base.exposedSeconds,
      beam:n.bbExposure,dual:n.maxDualRun,near:n.peakCloseAngle,
      collision:!!n.collision,torpedo:!!n.torpedoRisk,flight:n.flightExposure});
    if(!allowed)continue;
    const goal={x:best.end.x,n:best.end.n};
    const record={battle:obs.battleId,now:obs.now,id,heading:best.combo.heading,gear:best.combo.gear,
      sector:{x:subject.enemy.x,n:subject.enemy.n},point:goal,direction:best.direction,
      response:intent.helm+radius/(K*top),reason};
    director.attackLeg=record;
    director.turnHint=best.direction?{direction:best.direction,bearing:subject.bearing,
      at:obs.now,until:obs.now+record.response,battle:obs.battleId}:null;
    Object.assign(forecast,{active:true,reason:best.continuation?'continue_checked_course':reason,
      kept:best.continuation,selected:summary(best),destination:goal,direction:best.direction});
    return best.combo;
  }
  forecast.reason='short_term_safety';return null;
}
module.exports={physicalHold,futileReversal,returnOptions,chaseCorridor,pursuitTracks,productiveIntercept,outerPass,returnHorizon,roundHeadland,approachInnerLane,returnTurn,checkedRoute,pocketExit,reviewCourse,needCourse,flankExposure,permitted,physical};
