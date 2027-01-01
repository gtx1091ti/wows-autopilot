'use strict';
// A water route has a steering reference. Its label alone says nothing
// about which loaded guns can bear during the next firing opportunity.
const {bearing,distance,signed,wrap,axis,trackBank,salvoReadiness,RolloutMemo}=require('./sustained_tactics.js');
const {searchPrograms,forecast,pulseOrder,effort,remainingResponse,remember}=require('./short_maneuver');
const {FiringLineReview}=require('./firing_position.js');
const {impactExposure}=require('./salvo_cycle.js');
const {interruptsManeuver,unresolvedNearby}=require('./torpedo_course.js');
const {axisSegmentDistance}=require('./torpedo_evasion.js');
const {prepareExchange,pathPressure,coversPass,broadside}=require('./exchange_clock.js');
const {poseAt}=require('./arrival_defense.js');
const {impactHull,sectionGap}=require('./impact_hull.js');
const {plateContact}=require('./armor_exposure.js');
const clamp=(x,a,b)=>Math.max(a,Math.min(b,x));

function projectCourse(planner,obs,program,predict,seconds){
  const helmTarget=obs.enemies.find(e=>e.id===program.target&&e.visible!==false&&e.active);
  const forecast=helmTarget&&predict(helmTarget);
  if(program.mode==='track'&&!forecast)return null;
  const controls={...obs.applied},points=[obs.own];
  for(let i=0;i<2*seconds;i++){
    const t=i/2;
    const contacts=forecast?[{...helmTarget,...forecast.positionAt(t)}]:[];
    points.push(planner.advance(points[i],controls,contacts,program,.5,planner.motion,obs.now+t));
  }
  return points;
}

// Recheck both the traverse and the projected projectile arc along the
// admitted motion. These are planning opportunities, never firing permits.
function firstShot(planner,obs,points,enemy,predict,history=null,after=null){
  const track=predict(enemy);
  if(!track)return null;
  const begin=after?.index??0;
  const bank=(after?.bank||obs.bank).map(g=>({...g}));
  const acquired=after?begin/2+2.5:obs.trainedTarget===enemy.id?0:2;
  let previous;
  for(let i=begin;i<points.length;i++){
    const wait=i/2,own=points[i],point=track.positionAt(wait);
    if(!point||![point.x,point.n].every(Number.isFinite))return null;
    const distanceNow=distance(own,point);
    let aim=point;
    for(let j=0;j<2;j++){
      const flight=obs.lineOfFire.flightSeconds?.(distance(own,aim))??distance(own,aim)*.75;
      aim=track.positionAt(wait+flight);
      if(!aim||![aim.x,aim.n].every(Number.isFinite))return null;
    }
    const rel=signed(bearing(own,aim)-own.h);
    if(i>begin)trackBank(planner.model,bank,previous,rel,.5);
    previous=rel;
    if(wait<acquired||distanceNow>obs.mainRangeKm)continue;
    const guns=salvoReadiness(planner.model,bank,rel,obs.now+wait,2,distanceNow<4);
    if(!guns.canFire)continue;
    const forecast=new FiringLineReview();
    forecast.update(obs.now,obs.own,[enemy],obs.lineOfFire,obs.mainRangeKm,predict,
      ()=>({origin:own,wait}),obs);
    const check=forecast.current.get(enemy.id);
    if(!check||check.blocked||check.rangeAtReviewKm>obs.mainRangeKm)return null;
    if(history){
      history.bank=bank;
      history.index=i;
      for(const j of guns.ready){
        const period=bank[j].reloadSeconds||planner.model.mounts[j].reloadSeconds;
        if(!(period>0)){history.bank=null;break;}
        bank[j].readyAt=obs.now+wait+period;
      }
    }
    return {wait,arrival:check.seconds,guns:guns.ready.length,barrels:guns.barrels,range:check.rangeAtReviewKm};
  }
  return null;
}

function fireOnCourse(planner,obs,decision,predict){
  const s=decision.strategy,line=s.engagementLine,alternative=line?.sameFlankReview;
  if(obs.combatProfile?.solver!=='secondary_surface'||!alternative||
     !['no_productive_course','only_admissible_alternative','better_protected_output',
       'all_productive_courses_exposed'].includes(alternative.reason)||
     !obs.lineOfFire?.arc||!obs.bank?.length||s.withholdMainForEmergency||s.urgentContact||
     s.fireLaneHold||line.exception||line.homeDefense?.returning||
     (s.torpedoPostureHull&&s.torpedoPostureHull.target!==alternative.nominated)||
     obs.torpedoViewTarget||obs.own.obstructed)return null;
  const id=alternative.nominated,other=alternative.selected;
  if(!id||id===other||line.targetPriority?.selected!==id||decision.combo.target!==other||
     !line.allowedTargetIds?.includes(id)||!line.fireCandidates?.includes(id))return null;
  const row=obs.lineReview?.get(id);
  if(row?.blocked!==false||row.requiredCourse||row.window?.currentClear===false)return null;
  const find=k=>obs.enemies.find(e=>e.id===k&&e.visible!==false&&e.active&&distance(obs.own,e)<=obs.mainRangeKm);
  const target=find(id),reference=find(other);
  if(!target||!reference)return null;
  const turn=decision.steeringCombo||decision.combo;
  // A terrain break already converted to an absolute heading can be
  // checked on that exact heading. Never replace its steering reference.
  if(s.terrainBreak?.due&&turn.mode!=='heading')return null;
  if(!['heading','track'].includes(turn.mode)||turn.releaseRudder!=null||turn.reloadHull||
     (turn.mode==='track'&&turn.target!==other))return null;
  const side=Math.sign(signed(bearing(obs.own,target)-obs.own.h));
  if(side!==decision.combo.side)return null;
  const points=projectCourse(planner,obs,turn,predict,16);
  if(!points)return null;
  const shot=firstShot(planner,obs,points,target,predict);
  if(!shot)return null;
  const spent={};
  const fallback=firstShot(planner,obs,points,reference,predict,spent);
  // A small, earlier group is useful if we can still use the main group.
  // Continue the turn from the simulated turret positions at that shot.
  // Never transfer the speculative bank or change the protected course.
  if(fallback&&fallback.arrival<shot.arrival){
    // A wave can be credited twice only if re-aiming survives the
    // next observed half-step. An already available shot remains live.
    if(!spent.bank||fallback.wait===0||fallback.barrels>=shot.barrels||
       shot.arrival>fallback.arrival+2)return null;
    const horizon=Math.floor(2*shot.wait)+1;
    const second=firstShot(planner,obs,points.slice(0,horizon),target,predict,null,spent);
    if(second&&second.barrels>=shot.barrels&&second.arrival<=shot.arrival)return null;
  }
  // The safer course can retain a larger *future* salvo on the other
  // contact. Do not keep re-aiming the guns at that later opportunity.
  if(fallback&&alternative.reason==='better_protected_output'&&shot.arrival===fallback.arrival&&
     shot.barrels<fallback.barrels)return null;
  const heading=turn.mode==='heading'?turn.heading:wrap(bearing(obs.own,reference)-turn.side*turn.angle);
  if(!Number.isFinite(heading))return null;
  return {target:id,side,heading,shot,fallback,steeringReference:other,
    basis:'strategic_shot_on_admitted_course',weaponReleaseAuthorized:false};
}

// Follow the last height samples of this specific round. The water
// crossing can be hundreds of metres beyond a bridge/upper-belt hit.
function sweepRay(p,points,hull,offset=0){
  const knots=p.descending,span=(points.length-1)*.5;
  const top=hull.shape?Math.max(hull.shape.columns,hull.shape.deck*3):30;
  let gap=Infinity,time=p.eta;
  const body=(t,d)=>{
    const ship=poseAt(points,clamp(t+offset,0,span)),a=ship.h*Math.PI/180;
    const x=p.x+p.ux*d-ship.x,n=p.n+p.un*d-ship.n;
    return [x*Math.sin(a)+n*Math.cos(a),x*Math.cos(a)-n*Math.sin(a)];
  };
  for(let i=1;i<=knots.length;i++){
    const [t0,d0,y0]=knots[i-1];
    const wet=Math.min(.18,.005/p.slope);
    const [t1,d1,y1]=knots[i]??[wet/p.horizontalKmS,wet,-5];
    if(y0>top&&y1>top||p.eta+t1<=0||p.eta+t0>span)continue;
    const low=y0>top?(y0-top)/(y0-y1):0,high=y1>top?(top-y0)/(y1-y0):1;
    const a=Math.max(low,(-p.eta-t0)/(t1-t0)),b=Math.min(high,(span-p.eta-t0)/(t1-t0));
    if(b<=a)continue;
    const steps=Math.max(1,Math.ceil((b-a)*(t1-t0)/.1));
    let last,prev;
    for(let j=0;j<=steps;j++){
      const u=a+(b-a)*j/steps,clock=p.eta+t0+u*(t1-t0),q=body(clock,d0+u*(d1-d0));
      if(last){
        let d=axisSegmentDistance(last[0],last[1],q[0],q[1],hull.axis)-hull.beam;
        if(hull.shape&&d<.12&&y1>=0)
          d=sectionGap(hull.shape,last[0],last[1],y0+prev*(y1-y0),q[0],q[1],y0+u*(y1-y0));
        if(d<gap){gap=d;time=clock-.5*(b-a)*(t1-t0)/steps;}
      }
      last=q;prev=u;
    }
  }
  return {gap,time};
}

// The reported reference vector can end well above or below the sea.
// Project the descending tangent through the same height band as the
// exposure model. Distances are km horizontally and metres vertically.
// This second test is a near-impact envelope, not a server hit verdict.
function passingGap(p,points,hull){
  if(p.descending)return sweepRay(p,points,hull).gap;
  if(!(p.horizontalKmS>0&&p.slope>0&&hull?.beam>0&&hull.axis>0)||
     ![p.heightM,p.eta,p.slope,p.horizontalKmS].every(Number.isFinite))return null;
  const point=poseAt(points,p.eta);
  if(!point)return null;
  const centre=(point.x-p.x)*p.ux+(point.n-p.n)*p.un;
  const reach=hull.axis+hull.beam;
  const from=Math.max((p.heightM-30)/(1000*p.slope),-p.eta*p.horizontalKmS,centre-2*reach);
  const to=Math.min((p.heightM+5)/(1000*p.slope),((points.length-1)/2-p.eta)*p.horizontalKmS,centre+2*reach);
  if(from>to)return Infinity;
  let best=Infinity,l0,u0;
  const steps=Math.max(1,Math.ceil((to-from)/(.125*p.horizontalKmS)));
  for(let j=0;j<=steps;j++){
    const d=from+(to-from)*j/steps;
    const o=poseAt(points,clamp(p.eta+d/p.horizontalKmS,0,(points.length-1)/2));
    const dx=p.x+d*p.ux-o.x,dn=p.n+d*p.un-o.n,h=o.h*Math.PI/180;
    const l=dx*Math.sin(h)+dn*Math.cos(h),u=dx*Math.cos(h)-dn*Math.sin(h);
    if(j)best=Math.min(best,axisSegmentDistance(l0,u0,l,u,hull.axis)-hull.beam);
    l0=l;u0=u;
  }
  return best;
}

// Substitute the projected outer plate for the vertical-belt prior only
// where the projected surface is supported. A thin end can be overmatched
// despite the same heading that protects the middle of the side.
function aspectSensitive(p){
  return p.profile?.type==='AP'||p.profile?.type==='CS'&&
    p.profile.ricochet>0&&p.profile.guaranteed>p.profile.ricochet;
}
function presentedSide(p,aspect,patch=null){
  const start=p.profile?.ricochet??45,end=p.profile?.guaranteed??60;
  const horizontal=Math.sin(aspect*Math.PI/180)/Math.hypot(1,p.slope||0);
  const impact=Math.acos(clamp(horizontal,0,1))*180/Math.PI;
  const square=clamp((end-impact)/Math.max(1,end-start),0,1);
  const exposed=patch?(1-patch.known)*square+patch.known-patch.deflection:square;
  return .25+.27*horizontal*horizontal+.67*exposed+.25*broadside(aspect);
}

function sectionExposure(gap,sigma){
  // The geometric boundary is the middle of the uncertainty interval.
  // The old curve assigned the same maximum cost to a grazing miss as
  // to a ray through the centre and could reverse a useful manoeuvre.
  const tail=.5*Math.exp(-Math.min(40,Math.abs(gap)/sigma*1.4));
  return gap<=0?1-tail:tail;
}

// Relative risk only. Even an end-on ship can take AP damage. Do not
// infer a guaranteed ricochet, a target lock, or a hit from a reference point.
function salvoRisk(rounds,points,hull){
  let total=0,peak=0;
  let clear=true;
  const bySource=new Map(),hits=[],contact=[],aspects=[],arrivals=[],plates=[];
  for(const p of rounds){
    const scale=(p.profile?.alpha||10000)/10000;
    let risk=0,hit;
    for(const dt of [-.25,0,.25]){
      const crossing=p.descending?sweepRay(p,points,hull,dt):null;
      if(!dt)hit=crossing;
      if(!crossing||!(crossing.gap>0))clear=false;
      const ship=poseAt(points,Math.max(0,(crossing?.time??p.eta)+dt));
      if(!ship)return null;
      const aspect=axis(Math.atan2(p.ux,p.un)*180/Math.PI-ship.h);
      const surface=hull.armor&&crossing?.gap<=0?plateContact(hull.armor,p,ship):null;
      if(!dt)plates.push(surface);
      // CS is the client's semi-armour-piercing round. Its own angle
      // limits apply. Do not pretend to know AP penetration for a CS hit.
      const side=aspectSensitive(p)?.6+presentedSide(p,aspect,surface):1;
      if(crossing){
        const width=Math.min(hull.beam,.006+.002*p.eta);
        // Same nominal clock for the whole volley. The two surrounding
        // poses provide uncertainty, not an independent worst clock for
        // each incoming shell. The input delay is checked separately.
        risk+=scale*side*sectionExposure(crossing.gap,width)*(dt===0 ? .6 : .2);
      }else risk=Math.max(risk,scale*side*impactExposure([p],ship,hull));
    }
    total+=risk;peak=Math.max(peak,risk);
    hits.push(risk);
    const gap=hit?.gap??passingGap(p,points,hull);
    const t=hit?.time??p.eta;
    arrivals.push(t);
    const angle=axis(Math.atan2(p.ux,p.un)*180/Math.PI-poseAt(points,t).h);
    aspects.push(angle);
    contact.push(gap==null?null:gap>0?0:p.profile?.type==='AP'&&angle>=60?2:1);
    bySource.set(p.source,(bySource.get(p.source)||0)+risk);
  }
  return {total,peak,bySource,hits,contact,aspects,arrivals,plates,clear};
}

// A hit is not an all-or-nothing cost. Estimate the change in presented
// side for the actual intersecting AP rays, independently of misses.
function contactChange(rounds,ref,v){
  const corrected=changedContact(ref,v);
  if(corrected<0)return null;
  let before=0,after=0,mass=0,drop=0,shieldGain=0;
  for(let i=0;i<rounds.length;i++){
    if(!ref.contact[i]||!v.contact[i]||!aspectSensitive(rounds[i]))continue;
    const w=ref.hits[i],a=ref.aspects[i],b=v.aspects[i];
    if(b>Math.max(35,a+2)&&w>.1)return null;
    before+=w*a;after+=w*b;
    const x=ref.plates?.[i],y=v.plates?.[i];
    drop+=w*(presentedSide(rounds[i],a,x)-presentedSide(rounds[i],b,y));mass+=w;
    if(x&&y)shieldGain+=w*(y.deflection-x.deflection);
  }
  if(!corrected&&!(mass>.15&&(before-after>=mass*2||shieldGain>.15*mass)&&drop>.085*mass))return null;
  return {corrected,apBefore:mass?before/mass:null,apAfter:mass?after/mass:null,drop,
    ...(mass&&shieldGain?{shieldGain:shieldGain/mass}:{})};
}

function changedContact(before,after){
  let gain=0;
  for(let k=0;k<before.contact.length;k++){
    const a=before.contact[k],b=after.contact[k];
    if(a==null||b==null)continue;
    if(b>a)return -1;
    if(a>b)gain++;
  }
  return gain;
}

function betterPass(ref,next){
  if(!ref||!next||next.total>=ref.total||next.peak>ref.peak+.02)return false;
  for(const [id,cost]of next.bySource)
    if(cost>(ref.bySource.get(id)??0)+.02)return false;
  return true;
}

// On an inbound shore leg, spending the last turning radius to avoid a
// light salvo can strand the attack after the 16 s pulse. Compare usable
// clearance after the rudder response, both now and with command lag.
function retainsShoreRoom(ref,v,radius,helm,room){
  if(!(helm>0&&radius>0&&room>0)||!Number.isFinite(ref.terminalClear+v.terminalClear))return true;
  const reserve=p=>Math.min(radius,p.minClear-room,
    p.terminalClear-room-Math.abs(p.terminalSpeed)*.0026854*helm);
  return reserve(v)>=reserve(ref)-1e-6;
}

// The route, timing and hull corridor are invariants shared by the strict
// per-source comparison and by the time-indexed crossing comparison.
function fitsCourse(ref,v,room,radius,returnHeading=null,stationHeading=null){
  if(v.collision||v.newTerrainCollision||v.shipCollision||v.torpedoRisk||v.marginConflict||
     v.minClear<room||v.nearTorpedo>ref.nearTorpedo+1e-6||
     v.freedom==='pinned'||v.freedom==='dead_end')return false;
  const a=ref.points[0],b=ref.terminalPosition,c=v.terminalPosition;
  // Preserve the direction of a strategic turn, its waterway and the
  // ability to rejoin it. A contact change alone never reverses the turn.
  const turn=signed(ref.terminalHeading-a.h),trial=signed(v.terminalHeading-a.h);
  if(Math.abs(turn)>10&&turn*trial<0)return false;
  // A still live cover leg may rejoin the original (already checked)
  // course rather than chase a freshly enumerated angle every half
  // second. Timing, direction, progress and every safety check remain.
  const endError=Math.min(Math.abs(signed(v.terminalHeading-ref.terminalHeading)),
    Number.isFinite(returnHeading)&&turn*trial>=0?
      Math.abs(signed(v.terminalHeading-returnHeading)):Infinity);
  const restoresStation=Number.isFinite(stationHeading)&&v.terminalSpeed>=ref.terminalSpeed&&
    Math.abs(signed(v.terminalHeading-stationHeading))<Math.abs(signed(ref.terminalHeading-stationHeading));
  if(ref.terminalSpeed<0&&v.terminalSpeed>0||endError>9&&!restoresStation||distance(b,c)>radius*.55||
     v.remaining>ref.remaining+radius*.4||v.terminalSpeed<ref.terminalSpeed-radius/(16*.0026854)*.45)return false;
  return true;
}

function physicalPass(ref,v,room,radius,clock=null,returnHeading=null,stationHeading=null){
  if(!fitsCourse(ref,v,room,radius,returnHeading,stationHeading))return false;
  if(clock&&(!clock.obs.lastSeenBattleships?.length||clock.shadows?.length)){
    if(clock.shadows?.length&&v.maxDualRun>ref.maxDualRun)return false;
    ref.batteryCost??=pathPressure(clock,ref.points);
    v.batteryCost??=pathPressure(clock,v.points);
    return coversPass(ref.batteryCost,v.batteryCost);
  }
  return !(v.overlapLoad>ref.overlapLoad+.02||v.maxDualRun>ref.maxDualRun||
    v.armedOverlap>ref.armedOverlap||v.peakCloseAngle>Math.max(45,ref.peakCloseAngle)+.01||
    v.bbExposure>ref.bbExposure+.05||v.rangedExposure>ref.rangedExposure+.05||
    v.exposedSeconds>ref.exposedSeconds+.5||v.flightExposure>ref.flightExposure+.03);
}

function passOrders(ref,base,horizon,planner){
  const ship=ref.points[0],sense=signed(ref.terminalHeading-ship.h);
  const response=planner.motion.yawRateLimit(Math.max(1,Math.abs(ship.speed)));
  const delta=clamp(response*horizon,5,22);
  // Include coasting, cutting toward the planned turn and opening away.
  // The same hull dynamics compute both the impulse and the recapture.
  const shifts=Math.abs(sense)>10?[0,Math.sign(sense)*delta,-Math.sign(sense)*delta]:[0,delta,-delta];
  const orders=[];
  const speeds=new Set([base.gear,4,ship.speed>0?Math.max(1,base.gear-2):2]);
  if(Math.abs(base.gear-3)>0&&ship.speed>0)speeds.add(3);
  for(const shift of shifts)for(const gear of speeds){
    if(!shift&&gear===base.gear)continue;
    const action=shift?{target:base.target,mode:'heading',side:base.side,heading:wrap(ship.h+shift),gear}:
      {...base,gear};
    orders.push(action);
  }
  // A distant salvo and a second loaded flank can require an inner
  // solution. A full excursion in either direction may expose the other
  // flank, whereas a shorter pulse plus a gear change may cover both.
  if(horizon>=3.5)for(const sign of [-1,1]){
    for(const gear of new Set([base.gear,4]))orders.push({
      target:base.target,mode:'heading',side:base.side,heading:wrap(ship.h+sign*delta*.45),gear});
  }
  return orders;
}

function passesShot(planner,obs,points,goal,predict,ref){
  if(!ref)return true;
  const next=firstShot(planner,obs,points,goal,predict);
  return !!next&&next.wait<=ref.wait+.5&&next.barrels>=ref.barrels;
}

// A discretionary response to secondary threats must earn its place
// without consuming the firing station. Check the actual array of mounts
// in the action and again while returning to the planned heading.
function keepsBattery(planner,obs,base,trial,goal,predict){
  if(!goal||!planner.secondaryAllocator||!obs.secondaryRangeKnown||!obs.lineOfFire?.secondaryClear)return true;
  const track=predict(goal);
  if(!track)return false;
  let retained=0,original=0;
  for(let i=4;i<base.length;i+=4){
    const point=track.positionAt(i/2);
    if(!point||!trial[i])return false;
    const enemy={...goal,...point};
    const yieldAt=own=>{
      if(distance(own,enemy)>obs.secondaryRangeKm||!obs.lineOfFire.secondaryClear(own,enemy))return 0;
      const result=planner.secondaryAllocator(own,[enemy],goal.id,[],obs.lineOfFire.secondaryClear);
      return result?.allocations?.reduce((sum,p)=>sum+p.fraction,0)??0;
    };
    original+=yieldAt(base[i]);
    retained+=yieldAt(trial[i]);
  }
  return retained+1.e-6>=original;
}

function waveKeys(rounds){
  return new Set(rounds.map(p=>String(p.source)+'/'+String(p.group)+'/'+String(p.shotId??'')));
}

function sameWave(previous,rounds,now){
  if(!previous||!(now>previous.at&&now-previous.at<=1.5))return false;
  const keyRounds=rounds.some(p=>!p.light)?rounds.filter(p=>!p.light):rounds;
  const keys=waveKeys(keyRounds);
  // Additional turrets of a ripple-fired broadside are evidence to
  // re-evaluate the current action, not an entirely new helm programme.
  if(now<previous.release&&[...keys].some(k=>previous.waves.has(k)))return true;
  return keyRounds.every(p=>previous.waves.has(String(p.source)+'/'+String(p.group)+'/'+String(p.shotId??''))||
    previous.arrivals?.some(a=>a.id===p.source&&Math.abs(a.at-now-p.eta)<=1.5));
}

function continuationSafe(before,after){
  if(!before||!after||after.total>before.total+.01||changedContact(before,after)<0||
     after.peak>before.peak+.02)return false;
  for(const [id,value]of after.bySource)if(value>before.bySource.get(id)+.01)return false;
  return true;
}

// Compare the complete measured flight, including lighter fire arriving
// at the same time. No new contact, worse peak or worse heavy broadside
// may be bought with the improvement on a different line.
function measuredRelief(rounds,before,after){
  if(!before||!after||after.peak>before.peak||after.total>=before.total||
     !rounds.length||rounds.length!==before.contact.length||rounds.length!==after.contact.length)return null;
  const corrected=changedContact(before,after);
  if(corrected<0)return null;
  const batteries=new Map();
  let saved=0,cost=0,contacts=0,weight=0,apBefore=0,apAfter=0;
  for(let i=0;i<rounds.length;i++){
    const p=rounds[i],a=before.hits[i],b=after.hits[i];
    if(!p.descending||!Number.isInteger(p.shotId)||p.source==null||
       !(p.profile?.alpha>0&&p.profile?.caliber>0)||!Number.isFinite(a+b))return null;
    const heavy=!p.light&&p.profile.type==='AP';
    const key=String(p.source)+'/'+p.group;
    const group=batteries.get(key)||{heavy:false,delta:0};
    group.heavy||=heavy;group.delta+=a-b;batteries.set(key,group);
    if(!before.contact[i]||!heavy)continue;
    const u=before.aspects[i],v=after.aspects[i];
    if(!Number.isFinite(u+v)||after.contact[i]===2&&b>a+.02)return null;
    if(after.contact[i]){
      if(v>Math.max(35,u+2)&&b>a+.01)return null;
      if(a>.1){apBefore+=a*u;apAfter+=a*v;weight+=a;}
    }
    contacts+=a-b;
  }
  for(const group of batteries.values()){
    if(group.heavy){
      if(group.delta<-.01)return null;
      saved+=group.delta;
    }else cost+=Math.max(0,-group.delta);
  }
  // Even if contact counts stay equal, a change of plate or intercepted
  // area can materially reduce damage. Require a threefold margin over
  // any added burden and a gain relative to the strongest recorded ray.
  if(!(saved>0&&contacts>0&&cost*3<saved&&
       before.total-after.total>=Math.max(.12,.1*before.peak)))return null;
  return {corrected,apBefore:weight?apBefore/weight:null,apAfter:weight?apAfter/weight:null,
    heavySaving:saved,otherCost:cost,weightedPass:true};
}


// Only a few candidates need the full armor, terrain, future battery,
// torpedo and gunnery audit. Rank the reachable poses first, using the
// same short programs and the current hull that gunnery destroyers use.
function physicalPrograms(planner,obs,base,normal,rounds,shape,remaining){
  if(!planner.motion?.step||typeof planner.advance!=='function'||!obs.battleId||
      !rounds.some(s=>s.descending)||!Number.isFinite(planner.model.motion.rudder_rate_per_second))return [];
  const length=Math.ceil(2*Math.max(...rounds.map(s=>s.eta)))*.5+.5;
  const env={response:Math.max(1,1/planner.model.motion.rudder_rate_per_second)};
  if(!(env.response>0&&Number.isFinite(env.response)))return [];
  const memo=new RolloutMemo(.5);
  const options=[];
  const signatures=new Set();
  const maximum=Math.min(remaining??Infinity,Math.max(.5,Math.floor(2*(16-env.response))*.5),length);
  const inspect=phase=>{
    if(phase.duration>maximum)return;
    const path=forecast(planner,obs,base,phase,length,memo);
    let risk=0;
    for(const p of rounds){
      const gap=passingGap(p,path,shape);
      const scale=(p.profile?.alpha||10000)/10000;
      const sigma=Math.min(shape.beam,.006+.002*p.eta);
      risk+=scale*(gap==null?1:sectionExposure(gap,sigma));
    }
    const at=poseAt(path,phase.duration);
    const key=[phase.gear,phase.rudder,Math.round(at.h*2),Math.round(at.speed||0),
        Math.round(at.x*500),Math.round(at.n*500)].join('/');
    if(signatures.has(key))return;
    signatures.add(key);
    options.push({phase,rank:risk+.04*effort(phase,normal),heading:at.h});
  };
  searchPrograms(obs,env,normal,rounds,inspect,{maximum});
  options.sort((a,b)=>a.rank-b.rank);
  const shortlist=[],sectors=new Set();
  for(const q of options){
    const a=q.phase;
    const side=[Math.sign(a.rudder-obs.applied.rudder),Math.sign(a.gear-obs.applied.gear),
      Math.sign((a.change?.rudder??a.rudder)-a.rudder)].join('/');
    if(shortlist.length>=3&&sectors.has(side))continue;
    sectors.add(side);
    shortlist.push(q);
    if(shortlist.length===10)break;
  }
  return shortlist;
}

function incomingResponse(planner,obs,base,rollout,room,predict,denied,previous=null,continuation=null){
  if(obs.combatProfile?.solver!=='secondary_surface'||!obs.impacts?.size||
     obs.own.obstructed||obs.grounded||obs.evasionCommitted||interruptsManeuver(obs)||
     unresolvedNearby(obs)||obs.torpedoViewTarget||!base||base.releaseRudder!=null||
     !['track','heading','route'].includes(base.mode))return null;
  const rounds=[...obs.impacts.values()].flat();
  if(!rounds.length)return null;
  const ap=rounds.filter(p=>p.profile?.type==='AP');
  const hidden=ap.filter(p=>p.sourceVisible===false);
  const note={rounds:rounds.length,ap:ap.length,unseenAP:hidden.length,ownBurning:obs.salvoReview?.ownBurning??null,
    trigger:hidden.length&&obs.salvoReview?.ownBurning===false?'unseen_ap_while_not_burning':
      ap.length?'observed_ap':'observed_artillery',
    sources:new Set(rounds.map(r=>r.source)).size,checked:0,reason:'outside_horizon',selected:false};
  const lightOnly=rounds.every(p=>p.light);
  const primary=lightOnly?rounds:rounds.filter(p=>!p.light);
  note.sap=rounds.filter(p=>p.profile?.type==='CS').length;
  const waves=waveKeys(primary);
  const continuing=sameWave(previous,rounds,obs.now);
  note.sameWave=!!continuing;
  const fail=reason=>({note:{...note,reason}});
  if(rounds.some(p=>!(p.eta>0&&p.eta<=15.75)))return {note};
  // Returning to the original course is part of the same pass. Waiting
  // for these rounds to disappear must not keep moving the release time.
  if(continuing&&previous.release<=obs.now)
    return {...fail('rejoin_original_course'),program:{...previous,at:obs.now}};
  const radius=planner.model.motion.turning_radius_km;
  const clock=prepareExchange(obs,planner.torpedoHull,16,true);
  if(clock?.shadows?.length){
    note.timedSources=clock.sources.map(s=>s.e.id);
    note.uncertainSources=clock.shadows.map(s=>s.e.id);
  }
  if(!(radius>0)||!Number.isFinite(room))return fail('unbound_motion');
  const ref=rollout(base,null,0);
  if(ref.collision||ref.torpedoRisk||ref.newTerrainCollision||ref.shipCollision||
     ref.marginConflict||ref.minClear<room)return fail('navigation_first');
  const shape=rounds.some(p=>p.descending)?impactHull(planner.model.ownParameterId,planner.torpedoHull):planner.torpedoHull;
  const hazard=salvoRisk(rounds,ref.points,shape);
  if(!hazard)return fail('insufficient_horizon');
  note.before=hazard.total;
  let driver=-1;
  for(let k=0;k<rounds.length;k++)if(hazard.arrivals[k]>.5&&
    (driver<0||hazard.hits[k]>hazard.hits[driver]))driver=k;
  // Never centre the impulse on an HE splash while a dangerous large
  // AP salvo needs the same controls. All rays still enter both checks.
  let priority=-1;
  for(let k=0;k<rounds.length;k++)if(!rounds[k].light&&rounds[k].profile?.type==='AP'&&
    hazard.arrivals[k]>.5&&hazard.hits[k]>=.08&&(priority<0||hazard.hits[k]>hazard.hits[priority]))priority=k;
  if(priority>=0)driver=priority;
  const eta=hazard.arrivals[driver<0?hazard.hits.indexOf(hazard.peak):driver];
  note.eta=eta;
  note.reconstructed=rounds.filter(p=>p.descending).length;
  note.geometry=shape.shape?'sections_and_envelope':'envelope';
  note.lateBindings=rounds.filter(p=>p.confirmedLate).length;
  note.lightRounds=rounds.filter(p=>p.light).length;
  note.batteries=rounds.flatMap((p,k)=>rounds.findIndex(q=>q.source===p.source&&q.group===p.group)===k?
    [{id:p.source,group:p.group,ammo:p.ammo,type:p.profile?.type,eta:hazard.arrivals[k]}]:[]);
  if(hazard.total<.08)return fail('clear_on_course');
  if(driver<0||hazard.hits[driver]<.01)return fail('no_control_interval');
  if(rounds.every(p=>p.light)&&hazard.total<.25)return fail('limited_light_fire');
  const goal=obs.enemies.find(e=>e.id===base.target&&e.active&&e.visible!==false);
  const checkGun=goal&&obs.bank?.length&&obs.lineOfFire?.arc&&distance(obs.own,goal)<=obs.mainRangeKm;
  const fire=checkGun?firstShot(planner,obs,ref.points,goal,predict):null;
  const issue=combo=>planner.command(obs.own,obs.enemies,combo,obs.now,obs.applied);
  const present=issue(base);
  const after=continuing?previous.release-obs.now:Math.min(6,Math.max(1,Math.round(eta*1.5)/2));
  const resume={after,combo:base};
  let delayedRef,delayedRisk,delayedShot,choice=null,held=null;
  const finalists=continuation?[]:null;
  const rejected=note.rejected={};
  const reject=key=>{rejected[key]=(rejected[key]||0)+1;};
  const orders=passOrders(ref,base,eta,planner);
  if(eta>=5&&obs.own.speed>0){
    // At beam aspect most of the attainable offset is along our track.
    // Compare coasting with both accelerative and braking helm pulses.
    const strongest=rounds[driver];
    if(axis(Math.atan2(strongest.ux,strongest.un)*180/Math.PI-obs.own.h)>48){
      for(const shift of [-12,0,12]){
        orders.push(shift?{side:base.side,target:base.target,mode:'heading',heading:wrap(obs.own.h+shift),gear:0}:
          {...base,gear:0});
      }
    }
  }
  const remnant=continuing&&remainingResponse(previous?.pulse,obs,rounds);
  const carried=remnant?pulseOrder(base,remnant,obs.own.h):
    previous?.pulse?null:continuing&&previous.action?.mode==='heading'?
    {...previous.action,target:base.target,side:base.side}:
    continuing&&previous.action?{...base,gear:previous.action.gear}:null;
  if(carried)orders.unshift(carried);
  const steer={...base,gear:obs.applied.gear};
  if(obs.applied.gear!==base.gear&&obs.applied.gear>0)orders.push(steer);
  const seen=new Set(),candidates=orders.map(action=>action===carried&&remnant?
    {action,until:remnant.duration,phase:remnant}:{action,until:after});
  const combinations=physicalPrograms(planner,obs,base,present,rounds,shape,continuing?after:null);
  note.poseCandidates=combinations.length;
  for(const {phase,heading} of combinations)
    candidates.push({action:pulseOrder(base,phase,heading),until:phase.duration,phase});
  if(!continuing&&ap.some(p=>!p.light&&p.descending)&&eta>=1.5){
    const through=Math.min(6,Math.ceil(eta*2)/2),short=Math.min(5,Math.max(1,Math.floor(eta)/2));
    // Include a short pulse and holding through arrival when returning
    // early would put the hull back on the measured line.
    for(const action of orders){
      if(action.gear<=0||action.mode!=='heading'||
         action.gear!==base.gear&&action.gear!==4&&action.gear!==3)continue;
      candidates.push({action,until:short},{action,until:through});
    }
  }
  for(const {action,until,phase} of candidates){
    if(denied(action))continue;
    const signature=phase?['pulse',phase.gear,phase.rudder,until,phase.change?.after,
      phase.change?.gear,phase.change?.rudder].join('/'):
      [action.mode,action.gear,action.heading,action.angle,until].join('/');
    if(seen.has(signature))continue;
    seen.add(signature);
    const now=issue(action);
    const same=action===carried;
    if(!same&&!phase&&['gear','rudder'].every(k=>
      Math.sign(now[k]-obs.applied[k])===Math.sign(present[k]-obs.applied[k])))continue;
    note.checked++;
    const pass={...resume,after:until};
    if(phase?.change){
      const second=pulseOrder(base,phase.change,action.heading);
      if(denied(second))continue;
      pass.shift={at:phase.change.after,combo:second};
    }
    const v=rollout(action,pass,0);
    if(v.collision||v.minClear<room||v.torpedoRisk||v.marginConflict){reject('navigation');continue;}
    const risk=salvoRisk(rounds,v.points,shape);
    const stable=same&&continuationSafe(hazard,risk);
    const strict=betterPass(hazard,risk);
    const change=strict&&contactChange(rounds,hazard,risk)||measuredRelief(rounds,hazard,risk)||
      (stable?{corrected:0,retainedOnly:true}:null);
    if(!change&&!strict){reject('salvo');continue;}
    if(!change){reject('same_or_worse_contact');continue;}
    if(!physicalPass(ref,v,room,radius,clock)){reject('course');continue;}
    if(!passesShot(planner,obs,v.points,goal,predict,fire)){reject('gun');continue;}
    if(!delayedRef){
      delayedRef=rollout(base,null,.5);
      delayedRisk=salvoRisk(rounds,delayedRef.points,shape);
      delayedShot=checkGun?firstShot(planner,obs,delayedRef.points,goal,predict):null;
    }
    const later=rollout(action,pass,.5);
    if(!physicalPass(delayedRef,later,room,radius,clock)){reject('lateCourse');continue;}
    const alternative=salvoRisk(rounds,later.points,shape);
    const lateChange=betterPass(delayedRisk,alternative)&&contactChange(rounds,delayedRisk,alternative)||
      measuredRelief(rounds,delayedRisk,alternative);
    const delayedStable=same&&continuationSafe(delayedRisk,alternative);
    if(!delayedStable&&!lateChange||
       !passesShot(planner,obs,later.points,goal,predict,delayedShot)){
      reject('lateWindow');continue;
    }
    const saved=Math.min(hazard.total-risk.total,delayedRisk.total-alternative.total);
    const early=poseAt(v.points,eta),direct=poseAt(ref.points,eta);
    const shift=distance(early,direct);
    const lever=shape.axis*Math.abs(Math.sin(signed(early.h-direct.h)*Math.PI/180));
    // A pulse that cannot move a relevant part of the hull beyond
    // measurement noise should not consume a gear change or lose aim.
    if(!same&&rounds[driver].light&&
       ((!aspectSensitive(rounds[driver])&&saved<.15)||shift+lever<.006+.002*eta)){
      reject('limited_authority');continue;
    }
    if(lightOnly&&clock?.sources?.length){
      const helm=1/planner.model.motion.rudder_rate_per_second;
      if(!retainsShoreRoom(ref,v,radius,helm,room)||
         !retainsShoreRoom(delayedRef,later,radius,helm,room)){
        reject('lost_turn_room');continue;
      }
    }
    if(lightOnly&&(!keepsBattery(planner,obs,ref.points,v.points,goal,predict)||
       !keepsBattery(planner,obs,delayedRef.points,later.points,goal,predict))){
      reject('lost_secondary_arc');continue;
    }
    const cost=distance(ref.terminalPosition,v.terminalPosition)/radius+
      Math.abs(signed(v.terminalHeading-ref.terminalHeading))/45;
    // Changing the telegraph has to buy more than the range of the two
    // arrival estimates. Steering and speed remain independent commands.
    const reverses=continuing&&Math.sign(action.gear-obs.applied.gear)*Math.sign(previous.action.gear-obs.applied.gear)<0;
    const handling=.1*cost+.032*Math.abs(action.gear-obs.applied.gear)+(reverses?.08:0)+
      Math.max(0,(v.batteryCost?.value??0)-(ref.batteryCost?.value??0));
    const gain=saved-handling;
    if(gain<=.025&&!(stable&&delayedStable)){reject('marginal');continue;}
    const clear=!!(risk.clear&&alternative.clear);
    const option={action,gain,clear,phase,points:v.points,upper:Math.max(hazard.total-risk.total,delayedRisk.total-alternative.total)-handling,
      note:{...note,selected:true,reason:'reduce_observed_salvo',after:risk.total,...change,
      clearInTimingSamples:clear,...(phase?{input:phase}:{}),
      effect:change.retainedOnly?'continue_pass':change.corrected?'contact_or_beam':
        change.shieldGain>.15?'improve_plate_contact':'reduce_ap_aspect',delayedAP:lateChange?.apAfter,
      ...(hazard.plates[driver]||risk.plates[driver]?{plate:{source:rounds[driver].source,
        shot:rounds[driver].shotId,before:hazard.plates[driver],after:risk.plates[driver]}}:{}),
      nextBatteryCost:v.batteryCost?.value,baseBatteryCost:ref.batteryCost?.value,
      speedAtPass:v.points[Math.round(eta*2)].speed,
      displacementM:1000*shift,rotationShiftM:lever*1000,
      delayedBefore:delayedRisk.total,delayedAfter:alternative.total,plannedReturnS:pass.after,
      heading:action.heading,gear:action.gear,angle:action.angle,originalTarget:base.target,
      originalMode:base.mode,originalGear:base.gear,courseErrorKm:distance(v.terminalPosition,ref.terminalPosition),
      clearKm:v.minClear,helmErrorDeg:signed(v.terminalHeading-ref.terminalHeading),nextShot:fire?.wait??null}};
    if(finalists)finalists.push({option,v,later,risk,alternative});
    if(!choice||(!choice.clear&&clear)||choice.clear===clear&&gain>choice.gain)choice=option;
    if(same)held=option;
  }
  if(!choice)return fail('no_robust_gain');
  // Never trade a proven avoidance for a possible future opportunity.
  // Among equally safe replies compare the complete continuation from
  // the actual end pose, including late control and the next exchange.
  if(finalists){
    const lead=finalists.find(f=>f.option===choice);
    const group=finalists.filter(f=>f.option.clear===choice.clear&&
      f.risk.peak<=lead.risk.peak+1e-6&&f.alternative.peak<=lead.alternative.peak+1e-6&&
      f.risk.total<=lead.risk.total+1e-6&&f.alternative.total<=lead.alternative.total+1e-6)
      .sort((a,b)=>b.option.gain-a.option.gain).slice(0,3);
    let best=-Infinity;
    for(const {option,v,later} of group){
      const now=continuation.compare(ref,v),late=continuation.compare(delayedRef,later);
      const credit=now&&late?Math.min(now.change,late.change):0;
      option.gain+=credit;option.upper+=credit;
      if(now&&late)option.note.outlet={usable:now.exit&&late.exit,change:+credit.toFixed(3)};
      if(option.gain>best){choice=option;best=option.gain;}
    }
    if(held&&held!==choice&&!group.some(g=>g.option===held))held=null;
  }
  // A different command must dominate the previous one across the two
  // input timings. A newly unsafe command was already filtered out.
  if(held&&(!choice.clear||held.clear)&&held.upper>=choice.gain)choice=held;
  if(continuation)continuation.result=choice.note.outlet;
  choice.note.checked=note.checked;
  choice.note.retained=choice===held;
  choice.program={at:obs.now,waves:continuing?previous.waves:waves,target:base.target,side:base.side,action:choice.action,
    arrivals:continuing?previous.arrivals:primary.map(p=>({id:p.source,at:obs.now+p.eta})),
    pulse:choice.phase?remember(choice.phase,obs,rounds):null,
    release:obs.now+choice.note.plannedReturnS};
  return choice;
}

module.exports={retainsShoreRoom,fireOnCourse,firstShot,projectCourse,poseAt,sweepRay,passingGap,changedContact,contactChange,salvoRisk,betterPass,continuationSafe,measuredRelief,fitsCourse,physicalPass,passOrders,sameWave,incomingResponse};
