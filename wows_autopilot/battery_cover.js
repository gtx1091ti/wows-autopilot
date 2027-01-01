'use strict';
// A visible battery may already be aimed near the ship when its reload
// finishes. Compare the vulnerable area of the moving hull before the
// discharge. Do not grant a turn, a shot or a target change here.
const {bearing,distance,axis,wrap,signed,K}=require('./sustained_tactics.js');
const {prepareExchange,directionalLoad,pathPressure,coversPass}=require('./exchange_clock.js');
const {batteryWindow,retainsWindow,batteryOutput}=require('./engagement_course.js');
const {salvoRisk,continuationSafe,physicalPass,fitsCourse}=require('./engagement_maneuver.js');
const {impactHull}=require('./impact_hull.js');
const {salvoPattern,silhouette}=require('./armor_exposure.js');
const {interruptsManeuver,unresolvedNearby}=require('./torpedo_course.js');
const {forecast,firingWindows,improvesWindows}=require('./arrival_defense.js');
const {fastestMuzzle}=require('./gunnery.js');
const rad=Math.PI/180,finite=Number.isFinite;
const clamp=(v,lo,hi)=>Math.min(hi,Math.max(lo,v));

// An unobserved forward group is allowed to be ready. No other ship
// inherits the quiet interval of the observed aft group.
function prospective(plan,program,w,prior,shots){
  const {obs}=plan,rows=[];
  for(const source of plan.sources){
    const {e,c}=source;
    if(e.incomingBlocked||c.d>source.limit)continue;
    const bound=prior?.source===e.id&&prior.parameter===e.parameterId&&
      prior.battle===obs.battleId&&obs.now>=prior.at&&obs.now-prior.at<=1.5;
    const inAir=shots.filter(p=>!p.light&&p.source===e.id);
    const held=bound&&(prior.airborne?inAir.length>0:obs.now<prior.release);
    const cue=program.batteries?.find(t=>t.id===e.id);
    const closeAim=cue?.aimedNear||(!c.aim&&cue?.measuredSalvoNear);
    if(!closeAim&&!held||prior?.airborne&&bound&&!inAir.length)continue;
    const eta=inAir.length?Math.max(...inAir.map(p=>p.eta)):0;
    const ready=eta?0:c.until;
    // A new turn of aim away from us can release a provisional order.
    // It cannot remove an existing projectile from the comparison.
    if(!eta&&held&&c.aim&&!c.aim.plausible&&c.aim.rangeError>.8&&
       directionalLoad(c,bearing(e,obs.own),c.d,ready)<.5)continue;
    const to= signed(bearing(obs.own,e)-obs.own.h);
    const off=signed(to+(Math.abs(to)>90?180:0));
    const end=obs.combatProfile.role==='secondary_cruiser'?28:31;
    const direction=Math.sign(off);
    const rate=Math.max(.1,Math.abs(obs.own.speed)*K/w.radius/rad);
    const helm=w.helm*clamp(1-direction*(obs.own.rudder||0),.35,2);
    const correction=Math.max(0,Math.abs(off)-end)/rate;
    const effort=helm+correction+.5+obs.salvoReview.lag;
    if(!held&&ready>effort)continue;
    if(!held&&ready+c.flight>15.5)continue;
    // The enemy can hold fire. A genuinely newer aim sample can move
    // the predicted arrival, polling the same sample cannot. This is
    // independent of the scheduled change of power.
    const duration=ready+c.flight+.5*Math.min(w.helm,c.flight);
    const aimedAt=cue?.aimedNear&&finite(c.aim?.age)?obs.now-c.aim.age:null;
    const refreshed=held&&aimedAt!=null&&aimedAt>(prior.aimedAt??prior.at)+.05;
    const previous=held?prior.release-obs.now:0;
    const remaining=eta?Math.min(eta,held&&prior.airborne?previous:12):
      held?Math.max(previous,refreshed?Math.min(12,duration)-c.aim.age:0):Math.min(12,duration);
    if(!(remaining>.5))continue;
    const score=c.power*(1+Math.abs(off)/45)/(ready+c.flight);
    rows.push({source,held:!!held,ready,eta,off,end,effort,remaining,score,
      aimedAt:refreshed||!held?aimedAt:prior.aimedAt,
      evidence:eta?'airborne':cue?.aimedNear?'aim':closeAim?'prior_wave':'continuation'});
  }
  rows.sort((a,b)=>Number(b.held)-Number(a.held)||b.score-a.score);
  return rows;
}

function exposure(plan,threat,path,armor){
  const {source,ready}=threat;
  const poses=[];
  const start=Math.max(0,Math.floor(ready*2)*.5);
  // Also account for a battery that holds fire while the ship continues
  // to open its angle. No single future trigger time is assumed certain.
  const later=Math.min(6,Math.floor(2*threat.effort)*.5);
  const times=new Set([start,start+Math.round(later)*.5,start+later]);
  // Reload completion is a lower bound on release. While aimed, include
  // the remainder of the turn visible in the current dynamics horizon.
  if(source.c.aim?.plausible){
    const last=Math.floor(2*(16-source.c.flight))*.5;
    for(let t=start+later+2;t<=last;t+=2)times.add(t);
  }
  for(const t of times){
    const prediction=forecast(path,source,t);
    if(!prediction){
      if(t===start)return null;
      continue;
    }
    const {arrival,km,line,pose,angle,origin}=prediction;
    const clear=plan.obs.incomingAtImpact?.(source.e,pose,origin)!==false;
    const pattern=salvoPattern(armor,source.e.parameterId,source.c.ammo,km);
    const patch=silhouette(pattern,pose,line);
    if(!patch)return null;
    poses.push({release:t,arrival,clear,angle,cost:clear?patch.cost:0,area:patch.area,
      deflection:patch.deflection,overmatch:patch.overmatch,
      belt:patch.belt,upper:patch.upper,shiftM:1000*distance(line,pose)});
  }
  const worst=poses.reduce((a,b)=>b.cost>a.cost?b:a);
  return {worst,poses,cost:.5*(worst.cost+poses.reduce((v,p)=>v+p.cost,0)/poses.length)};
}

// A gun that can discharge now is not obliged to wait for the worst
// future aspect. Price the actual loss of steerage at EACH possible
// reception, including the interval before a planned power recovery.
function receptionReserve(reference,trial,windows,changed,w){
  if(!(w.cruise>0&&w.helm>0)||!windows?.poses?.length)return 0;
  let debit=0;
  for(let i=0;i<windows.poses.length;i++){
    const a=windows.poses[i],b=changed?.poses?.[i];
    if(!a?.clear||!b?.clear||!(b.cost>0)||b.release!==a.release)continue;
    const j=Math.round(2*a.arrival),k=Math.round(2*b.arrival);
    const v=reference.points[j]?.speed,u=trial.points[k]?.speed;
    if(!finite(v)||!finite(u))continue;
    const fraction=clamp((v-u)/w.cruise,0,1);
    const exposure=clamp(b.cost/Math.max(.001,windows.worst.cost),0,1);
    const urgent=clamp((w.helm+.5)/(a.arrival-a.release),0,1);
    debit=Math.max(debit,fraction*exposure*urgent);
  }
  return debit;
}
function offers(own,base,threat,w,prior,now){
  const steer=threat.off-Math.sign(threat.off)*threat.end;
  const orders=[],seen=new Set();
  const add=(heading,gear,at=null,next=null,retained=false)=>{
    const h=wrap(heading);
    if(at!==null&&at<=0){gear=next;at=null;}
    if(at!==null&&(at>=threat.remaining-.5||gear===next))at=null;
    if(at===null)next=null;
    const key=[h,gear,at,next].join('/');
    if(seen.has(key))return;
    seen.add(key);
    const action={target:base.target,side:base.side,mode:'heading',heading:h,gear};
    orders.push({action,shift:at===null?null:{at,combo:{...action,gear:next}},retained});
  };
  const fixed=threat.held&&prior.shiftAt!=null;
  if(threat.held&&!prior.pulse)add(prior.action.heading,prior.action.gear,
    fixed?prior.shiftAt-now:null,prior.nextGear,true);
  const d=clamp(steer,-18,18);
  const trim=Math.sign(threat.off)*2;
  // Coast through the current heading, arrest an opening swing, or
  // actively close to the working quarter. Power is an independent axis.
  const headings=[own.h,own.h+d,own.h+trim,own.h-trim];
  const lower=Math.max(1,base.gear-2);
  const gears=new Set([base.gear,4,lower]);
  for(const h of headings){
    for(const g of gears)add(h,g);
    // Speed and yaw have different response times. Compare retaining
    // power into the turn then easing it, and braking before powering out.
    if(fixed||threat.held&&prior.shifted||threat.remaining<3)continue;
    const change=Math.min(threat.remaining*.5,w.helm);
    const tick=t=>Math.max(1,Math.round(2*t)/2);
    for(const g of new Set([base.gear,4])){
      add(h,g,tick(change),lower);
      add(h,g,tick(change*.55),lower);
    }
    add(h,lower,tick(change),4);
  }
  // Starting the return helm early is different from reducing power
  // while keeping the same angle. A short tuck can clear the dangerous
  // window without opening the far side as the rudder winds back.
  if(!threat.eta&&!fixed&&threat.source?.c.aim?.plausible&&
      Math.abs(threat.off)>threat.end&&Math.abs(d)>2&&base.gear>0){
    const until=Math.floor(2*Math.min(threat.remaining-.5,
      .5*(threat.ready+threat.source.c.flight),w.helm))/2;
    if(until>=1){
      const times=threat.held&&prior?.pulse?[Math.min(until,prior.release-now)]:[until];
      for(const after of times)for(const gear of new Set([base.gear,3,4])){
        if(after<.5)continue;
        for(const d0 of [d,d*.55]){
          const action={mode:'heading',heading:wrap(own.h+d0),gear,target:base.target,side:base.side};
          orders.push({action,until:after,shift:null,retained:false});
        }
      }
    }
  }
  return orders;
}

function station(planner,obs,path,target,urgent,predict){
  const aim=predict(target);
  const backup=urgent&&urgent!==target?predict(urgent):aim;
  const guns=batteryWindow(obs,planner.model,target,path.points.map(p=>[p.x,p.n,p.h]));
  if(!guns)return null;
  let secondary=0,min=Infinity,end,close=Infinity,angle=0;
  const limit=obs.sustainedSecondaryRangeKm||obs.secondaryRangeKm;
  for(const t of [2,4,6,8,10,12,14,16]){
    const own=path.points[2*t],pos=aim?.positionAt(t);
    if(!pos&&obs.now-target.seenAt>0)return null;
    const foe=pos?{...target,...pos}:target;
    end=distance(own,foe);
    min=Math.min(min,end);
    if(end<=limit&&obs.lineOfFire.secondaryClear(own,foe)){
      const a=planner.secondaryAllocator(own,[foe],foe.id,[],obs.lineOfFire.secondaryClear);
      secondary+=a.allocations.reduce((n,g)=>n+g.fraction,0);
    }
    if(urgent){
      const u=backup?.positionAt(t)||urgent;
      close=Math.min(close,distance(own,u));
      angle=Math.max(angle,axis(bearing(own,u)-own.h));
    }
  }
  return {guns,secondary:secondary/8,min,end,close,angle};
}

// Compare realised mount opportunities on the proposed path. A
// second contact may keep the same battery in action during a pulse.
// The primary shot, range and collision constraints stay independent.
function jointBattery(planner,obs,path,subject,predict){
  if(!planner.secondaryAllocator?.poseDeterministic||!obs.secondaryRangeKnown||
      !obs.lineOfFire?.secondaryClear||!predict||!subject||path.points?.length!==33)return null;
  const range=obs.sustainedSecondaryRangeKm||obs.secondaryRangeKm;
  const contacts=obs.enemies.filter(e=>e.active&&e.visible===true&&
    (e.id===subject.id||e.motionEstimate?.speedIsMeasured))
    .map(e=>[e,predict(e)]).filter(([e,track])=>track);
  if(contacts.length<=1||!contacts.some(([e])=>e.id===subject.id))return null;
  let total=0,active=0,through=0,weighted=0;
  for(let t=2;t<=16;t+=2){
    const own=path.points[t*2],targets=[];
    for(const [e,track]of contacts){
      const p=track.positionAt(t);
      if(!p||!Number.isFinite(p.x+p.n)||distance(own,p)>range)continue;
      const projected={...e,...p};
      if(obs.lineOfFire.secondaryClear(own,projected))targets.push(projected);
    }
    if(!targets.length)continue;
    const v=batteryOutput(planner,own,targets,subject.id,obs.lineOfFire.secondaryClear,
      e=>clamp((range/Math.max(.1,distance(own,e)))**1.25,1,2));
    if(!v||!finite(v.weighted))return null;
    const n=v.total;
    weighted+=v.weighted;
    if(!Number.isFinite(n)||n<0)return null;
    if(n>0){total+=n;active++;if(t>=12)through+=n;}
  }
  return {total,active,through,weighted};
}
function preservesGroup(before,after){
  return !!before&&!!after&&after.through>0&&after.total>=before.total&&
    after.active>=before.active&&after.through>=before.through&&after.weighted>=before.weighted;
}
function sharedCover(from,to,reference,trial){
  if(!from||!to||from.lines.length!==to.lines.length||!(to.value<from.value)||
     !(trial.cost<reference.cost)||to.squeeze>from.squeeze||to.peak>from.peak)return false;
  // Never trade an independently critical aimed line for a cheap
  // improvement against a different ship, or spend a fresh battery.
  for(let i=0;i<from.lines.length;i++){
    const a=from.lines[i],b=to.lines[i];
    if(a.id!==b.id||a.aimed!==b.aimed||a.first==null&&b.first!=null||
       b.critical>a.critical||a.aimed&&b.peak>a.peak)return false;
  }
  return true;
}
function retainsExchange(before,after,range,radius,risk){
  if(!before||!after||!retainsWindow(before.guns,after.guns)||
     before.end<=range&&after.end>range||after.min<Math.min(before.min,.65+2*radius)||
     after.close<before.close||!(after.secondary>0)||!(risk.before>risk.after))return false;
  // A temporary sector change can cost a small part of the secondary
  // window. Require more usable output per unit of remaining threat
  // on the *same* course, including the measured return.
  return after.secondary/(1+risk.after)>before.secondary/(1+risk.before);
}
function retainsPosture(before,after,range,radius){
  return !!before&&!!after&&retainsWindow(before.guns,after.guns)&&
    (before.end>range||after.end<=range)&&after.min>=Math.min(before.min,.65+2*radius)&&
    after.close>=before.close-.001&&after.angle<=Math.max(45,before.angle+1);
}
function safeStation(before,after,range,radius,earlierShot=false){
  if(!retainsPosture(before,after,range,radius))return false;
  if(after.secondary<before.secondary-.001){
    // Compare service time, never exchange an actual shot for a possible
    // later one. A fraction of a broadside buys at most the same fraction
    // of one side's secondary time. Require continued secondary coverage.
    const a=before.guns,b=after.guns;
    if(!earlierShot||a.first==null||b.first==null||!(a.best>0&&after.secondary>0)||
       (a.first-b.first)*Math.min(b.count,a.best)/a.best<16*(before.secondary-after.secondary))return false;
  }
  return true;
}

// The time until a centred order actually stops the current swing can
// be longer than the incoming flight. Include that achievable heading
// and the heading reached part-way through the original turn. The
// ordinary heading controller still issues and verifies every step.
function coverPulses(planner,obs,base,threat,ref,prior){
  if(!planner.releaseSwing||!obs.applied||!Number.isInteger(obs.applied.rudder))return [];
  const own=obs.own,options=[],seen=new Set();
  const life=threat.held&&prior?.pulse?
    Math.min(threat.remaining,prior.release-obs.now):threat.remaining;
  if(life<.5)return [];
  const add=(heading,gear,until,retained=false)=>{
    if(!finite(heading)||!(until>=.5&&until<=life))return;
    const key=[Math.round(wrap(heading)*2),gear,Math.round(until*2)].join('/');
    if(seen.has(key))return;
    seen.add(key);
    const action={mode:'heading',heading:wrap(heading),side:base.side,target:base.target,gear};
    options.push({action,until,retained});
  };
  if(threat.held&&prior?.pulse)add(prior.action.heading,prior.action.gear,prior.release-obs.now,true);
  const lag=obs.applied.navigationWait||0;
  const span=Math.min(life,Math.ceil(2*threat.source.c.flight)/2);
  for(const gear of new Set([base.gear,obs.applied.gear,4])){
    if(!(gear>0))continue;
    const neutral=planner.releaseSwing(own,gear,obs.applied.rudder,lag,0,new Map(),obs.applied.gear);
    if(!finite(neutral.turned))continue;
    const course=own.h+neutral.turned;
    const step=ref.points[Math.min(32,Math.round(2*span))];
    if(threat.source?.e&&threat.source.c.aim?.plausible){
      const q=threat.source,at=Math.min(16,Math.max(0,q.c.until));
      const line=bearing(own,{x:q.e.x+q.vx*at,n:q.e.n+q.vn*at});
      const close=wrap(line+(Math.abs(signed(line-own.h))>90?180:0));
      const end=Math.floor(2*Math.min(life,at+span*.5))/2;
      add(close,gear,end);
      add(course+.5*signed(close-course),gear,end);
    }
    for(const after of new Set([Math.floor(span),Math.max(1,Math.round(span*.8)),Math.ceil(span*.5),Math.min(life,Math.ceil(neutral.seconds))])){
      add(course,gear,after);
      add(course+.5*signed(step.h-course),gear,after);
    }
  }
  return options;
}

// If the previous victim's sector is pointing across an urgent contact,
// the strategic goal is still to engage the latter. Compare a return to
// its current quarter, without commanding a weapon change or an about-face.
function workingQuarter(planner,obs,s,base,target,threat){
  if(s.urgentContact!==target.id||threat.source.e.id===target.id||
     s.engagementCourse?.active||s.crossfireCourse?.controlled||s.engagementLine?.homeDefense?.returning||
     distance(obs.own,target)>obs.secondaryRangeKm||!obs.lineOfFire.secondaryClear(obs.own,target))return null;
  const relative=signed(bearing(obs.own,target)-obs.own.h);
  const preset=planner.salvoPostures;
  if(!preset||axis(relative)<15||axis(relative)>60||Math.sign(relative)===Math.sign(threat.off))return null;
  const angle=Math.abs(relative)>90?preset.stern:preset.bow;
  const heading=wrap(bearing(obs.own,target)-Math.sign(relative)*angle);
  if(!finite(heading)||Math.abs(signed(heading-obs.own.h))>20)return null;
  return {target:base.target,side:base.side,mode:'heading',heading,gear:base.gear};
}

function prepareCover(planner,obs,s,base,program,rollout,room,predict,denied,prior,nearby,stance,continuation=null){
  const w=s.engagementWindow;
  if(!program||!w||!(room>0&&w.helm>0&&w.radius>0&&w.cruise>0)||
     obs.combatProfile?.solver!=='secondary_surface'||!obs.battleId||
     !obs.salvoReview||!obs.lineOfFire?.arc||!obs.lineOfFire.secondaryClear||
     !planner.secondaryAllocator||!obs.bank?.length||!obs.secondaryRangeKnown||
     s.withholdMainForEmergency||s.terrainBreak?.due||s.torpedoPostureHull||
     s.openingDeparture?.active||obs.torpedoViewTarget||obs.grounded||obs.own.obstructed||
     obs.evasionCommitted||interruptsManeuver(obs)||unresolvedNearby(obs)||
     base.gear<=0||base.releaseRudder!=null||!['heading','track'].includes(base.mode)||
     !base.target||obs.own.speed<=0||!program.batteries?.length)return null;
  if(!prior&&!program.batteries.some(c=>c.aimedNear||c.measuredSalvoNear))return null;
  const active=id=>obs.enemies.find(e=>e.id===id&&e.active&&e.visible!==false);
  const target=active(base.target),urgent=s.urgentContact&&active(s.urgentContact);
  if(!target||s.urgentContact&&!urgent)return null;
  const plan=prepareExchange(obs,planner.torpedoHull,16,true);
  if(!plan||obs.lastSeenBattleships?.length&&!plan.shadows.length)return null;
  // This comparison always uses pathPressure and per-round hull sweeps.
  // Do not ask for a second approximate broadside or salvo cost.
  const project=(c,next,lag)=>rollout(c,next,lag,true);
  for(const row of plan.shadows){
    const volley=obs.salvoReview.unseenBatteries?.find(q=>q.id===row.e.id&&q.parameterId===row.e.parameterId);
    if(volley&&!row.disk){
      row.muzzle=fastestMuzzle(row.e.parameterId);
      if(row.muzzle)row.until=volley.until;
    }
  }
  const shots=nearby?[...nearby.values()].flat():[];
  // A coarse target reference cannot identify an armour contact.
  // Keep the existing salvo response when only that evidence is available.
  if(shots.some(q=>!q.descending||!Number.isInteger(q.shotId)||!(q.eta>0&&q.eta<=15.75)))return null;
  const threats=prospective(plan,program,w,prior,shots);
  if(!threats.length)return null;
  const hull=impactHull(planner.model.ownParameterId,planner.torpedoHull);
  if(!hull.armor)return null;
  const note={reason:'pre_fire_review',checked:0,rejected:{}};
  if(plan.shadows.some(r=>r.until))note.unseenReload=plan.shadows.filter(r=>r.until).map(r=>({id:r.e.id,until:r.until}));
  const refuse=key=>{note.rejected[key]=(note.rejected[key]||0)+1;};
  const done=why=>({review:{...note,reason:why}});
  const radius=w.radius,range=obs.sustainedSecondaryRangeKm||obs.secondaryRangeKm;
  // Comparison is against what would be executed, including a good
  // pre-existing reload or speed cycle. Both use the same launch clock.
  const reference=lag=>stance?.action?
    project(stance.action,{after:stance.program.release-obs.now,combo:base,shift:stance.shift},lag):project(base,null,lag);
  const first=reference(0);
  if(stance?.action)note.comparedWith=stance.note.reason;
  const clear=p=>!p.collision&&!p.torpedoRisk&&!p.shipCollision&&!p.newTerrainCollision&&
    !p.marginConflict&&p.minClear>=room&&p.freedom==='free'&&p.points?.length===33;
  if(!clear(first))return done('navigation_first');
  const evaluate=(candidate,path,risk)=>{
    const {source,eta}=candidate;
    if(!eta)return exposure(plan,candidate,path,hull.armor);
    // Once the guns fired, the projected aim is obsolete. Compare only
    // the measured flight and the patches the moving hull would present.
    if(!risk)return null;
    let weight=0,before=0,deflected=0;
    for(let i=0;i<shots.length;i++){
      if(shots[i].source!==source.e.id)continue;
      const v=risk.hits[i];weight+=v;
      before+=risk.aspects[i]*v;
      deflected+=(risk.plates[i]?.deflection||0)*v;
    }
    const row={arrival:eta,angle:weight?before/weight:null,cost:weight,deflection:weight?deflected/weight:0};
    return {worst:row,cost:weight,poses:[row]};
  };
  const initial=shots.length?salvoRisk(shots,first.points,hull):null;
  // An unmodelled or already covered line is not a reason to skip the
  // next ship. All remain in the joint course and in-air safety checks.
  let threat,nominal,skip;
  for(const candidate of threats){
    const a=evaluate(candidate,first,initial);
    const why=!a?'unavailable_contact_model':!(a.cost>0)?(candidate.eta?
      'no_intersection':'no_open_gun_line'):!candidate.held&&a.poses.every(q=>
        !q.clear&&q.clear!=null||q.angle<=candidate.end&&q.angle<=Math.abs(candidate.off))?'already_angled':null;
    if(!why){threat=candidate;nominal=a;break;}
    (note.considered??=[]).push({id:candidate.source.e.id,reason:why,ammo:candidate.source.c.ammo});
    skip??=why;
  }
  if(!threat)return done(skip);
  const {source,remaining,ready,held,eta}=threat;
  const sameLeg=held&&prior.action.target===base.target&&prior.action.side===base.side&&
    prior.urgent===s.urgentContact&&!s.engagementCourse?.active&&!s.crossfireCourse?.controlled&&
    !s.engagementLine?.homeDefense?.returning;
  const anchor=sameLeg?prior.returnHeading:null;
  const quarter=workingQuarter(planner,obs,s,base,target,threat);
  const evaluated=(path,risk)=>evaluate(threat,path,risk);
  const angle=nominal.worst.angle;
  Object.assign(note,{source:source.e.id,evidence:threat.evidence,before:nominal.worst,
    readyIn:ready,flight:source.c.flight,turnResponse:threat.effort,
    earliestArrival:eta||ready+source.c.flight,remaining,...(!eta?{trialAmmo:source.c.ammo}:{})});
  const before=[first],hazards=[nominal],ledger=[initial],stations=[];
  const timelines=[],allCredits=[];
  const unseen=plan.shadows.length?{...plan,sources:[]}:null,shadowReference=[];
  const measure=(trial,lag,windowed=false)=>{
    const i=lag?1:0,basePath=before[i]??=reference(lag);
    if(!clear(basePath)||!clear(trial))return 'navigation';
    // For a live urgent contact a recovered firing quarter is also a
    // valid endpoint. It must be closer to that quarter than the original
    // heading and retain speed. The turn direction, progress, powers,
    // other shooters, actual weapon windows and hazards still apply.
    const goal=quarter&&Math.abs(signed(trial.terminalHeading-quarter.heading))<=9?quarter.heading:anchor;
    let proveReturn=false;
    if(windowed){
      if(!fitsCourse(basePath,trial,room,radius,goal,quarter?.heading)){
        // An ongoing turn need not have regained the reference heading
        // exactly on second 16. It must have a physically checked outlet.
        if(!continuation||trial.nearTorpedo>basePath.nearTorpedo||
           trial.remaining>basePath.remaining+radius||trial.terminalSpeed*basePath.terminalSpeed<0)
          return 'course';
        proveReturn=true;
      }
    }else if(!physicalPass(basePath,trial,room,radius,plan,goal,quarter?.heading))return 'course';
    let changed;
    if(shots.length){
      const reference=ledger[i]??=salvoRisk(shots,basePath.points,hull);
      changed=salvoRisk(shots,trial.points,hull);
      if(!continuationSafe(reference,changed))return 'airborne';
    }
    const a=hazards[i]??=evaluated(basePath,ledger[i]);
    const b=evaluated(trial,changed);
    if(!a||!b||a.poses.length!==b.poses.length||!(a.cost>0)||
       (!windowed&&(b.worst.cost>=a.worst.cost||b.poses.some((q,j)=>q.cost>a.poses[j].cost+.001))))return 'gun_line';
    let crossing;
    if(windowed){
      if(b.cost>=a.cost||b.poses[0].cost>a.worst.cost)return 'gun_line';
      if(unseen){
        const baseRisk=shadowReference[i]??=pathPressure(unseen,basePath.points);
        const after=pathPressure(unseen,trial.points);
        if(!coversPass(baseRisk,after)||after.value>baseRisk.value||after.peak>baseRisk.peak)return 'unseen';
      }
      const from=timelines[i]??=firingWindows(plan,basePath.points,radius,w.helm);
      const to=firingWindows(plan,trial.points,radius,w.helm);
      if(!from||!to||!(from.value>0))return 'overlap';
      // The possible launch times are alternatives, not separate salvos.
      // One shared hull has to reduce total residual exposure, including
      // every other battery. A later opening cannot be counted twice.
      const joint=sharedCover(from,to,a,b);
      if(!joint&&!improvesWindows(from,to,source.e.id))return 'overlap';
      crossing={before:from.value,after:to.value,peakBefore:from.peak,peakAfter:to.peak,joint};
    }
    const v=stations[i]??=station(planner,obs,basePath,target,urgent,predict);
    const u=station(planner,obs,trial,target,urgent,predict);
    let group;
    if(!safeStation(v,u,range,radius,windowed)&&
       !(crossing?.joint&&retainsExchange(v,u,range,radius,crossing))){
      if(!source.c.aim?.plausible||!retainsPosture(v,u,range,radius)||
         !(u.secondary<v.secondary))return 'battery_or_approach';
      const same=allCredits[i]??=jointBattery(planner,obs,basePath,target,predict);
      const next=jointBattery(planner,obs,trial,target,predict);
      if(!preservesGroup(same,next))return 'battery_or_approach';
      group={prior:same.total/8,secondary:next.total/8};
    }
    if(proveReturn){
      const next=continuation.compare(basePath,trial);
      if(!next?.returned)return 'return_path';
      crossing.returnGapKm=next.gap;
    }
    const gain=(a.cost-b.cost)/a.cost;
    const reserve=eta?0:receptionReserve(basePath,trial,a,b,w);
    return {gain,after:b.worst,comparison:b.poses[a.poses.indexOf(a.worst)],reserve,secondary:u.secondary,first:u.guns.first,
      range:u.end,pressure:trial.batteryCost?.value,crossing,group};
  };
  let best,committed;
  const choices=offers(obs.own,base,threat,w,prior,obs.now);
  for(const {action,shift,retained:retain,until} of choices){
    if(denied(action)||shift&&denied(shift.combo)||
       s.crossfireCourse?.controlled&&Math.max(action.gear,shift?.combo.gear||0)>base.gear)continue;
    note.checked++;
    const resume={after:until??remaining,combo:base,shift},path=project(action,resume,0);
    const a=measure(path,0);
    if(typeof a==='string'){refuse(a);continue;}
    const floor=retain?.01:.04;
    if(a.gain<floor){refuse('small_change');continue;}
    const b=measure(project(action,resume,.5),.5);
    if(typeof b==='string'||b.gain<floor){refuse('late');continue;}
    const gain=Math.min(a.gain,b.gain);
    const manoeuvre=distance(path.terminalPosition,first.terminalPosition)/radius+
      Math.abs(signed(path.terminalHeading-first.terminalHeading))/45+
      Math.max(0,first.terminalSpeed-path.terminalSpeed)/w.cruise;
    const at=Math.round(a.after.arrival*2);
    const lost=Math.max(0,(first.points[at].speed-path.points[at].speed)/w.cruise,a.reserve,b.reserve);
    const effort=Math.abs(action.gear-obs.applied.gear)+(shift?.combo?
      Math.abs(action.gear-shift.combo.gear)*.5:0);
    // When most of the steering response still fits inside the
    // post-launch flight, prefer saving a power reversal for measured
    // rays over gambling on the exact instant of discharge.
    if(!eta&&!retain&&effort>0&&source.c.flight>=threat.effort*.75&&
       a.comparison.deflection-nominal.worst.deflection<.05){
      refuse('power_available_after_launch');continue;
    }
    const penalty=.05*manoeuvre+.015*effort+.35*lost;
    const improvement=gain+.12*(first.batteryCost.value-a.pressure)-penalty;
    // Continuity can break a tie. It cannot pay for steering power
    // that has been spent before the observed battery's first shot.
    if(!eta&&lost>0&&improvement<=0){refuse('launch_reserve');continue;}
    const continuity=eta||!lost ? .12 : Math.min(.12,improvement);
    const value=improvement+(retain?continuity:0);
    const option={action,value,path,gain,a,retain,shift,until,upper:value+Math.abs(a.gain-b.gain)};
    if(retain)committed=option;
    if(value>0&&(!best||value>best.value))best=option;
  }
  if(committed&&committed.upper>0&&(!best||committed.upper>=best.value))best=committed;
  // A flank can come into view while the closest ship is holding its
  // salvo. Compare short, reversible inputs by their actual shared
  // arrival windows. Unknown tracks never grant authority for a trade.
  if(!best&&!eta&&!stance?.action&&!urgent&&
     source.c.aim?.plausible&&source.c.until<=threat.effort&&
     obs.incomingAtImpact&&plan.sources.length){
    const courseCmd=planner.command(obs.own,obs.enemies,base,obs.now,obs.applied);
    const step=(requested,current)=>Math.sign(requested-current);
    for(const {action,until,retained:retain}of coverPulses(planner,obs,base,threat,first,prior)){
      if(denied(action))continue;
      const cmd=planner.command(obs.own,obs.enemies,action,obs.now,obs.applied);
      const same=['rudder','gear'].every(k=>step(cmd[k],obs.applied[k])===step(courseCmd[k],obs.applied[k]));
      if(same&&!retain)continue;
      note.pulses=(note.pulses||0)+1;
      const resume={after:until,combo:base},path=project(action,resume,0);
      const a=measure(path,0,true);
      if(typeof a==='string'){refuse('swing_'+a);continue;}
      const lag=Math.max(.5,obs.controlLag||0);
      const b=measure(project(action,resume,lag),lag,true);
      if(typeof b==='string'){refuse('swing_late_'+b);continue;}
      const saving=q=>(q.crossing.before-q.crossing.after)/q.crossing.before;
      const gain=Math.min(a.gain,b.gain);
      const value=gain+Math.min(saving(a),saving(b))-.015*Math.abs(action.gear-obs.applied.gear)+
        .05*Math.max(0,(path.points[8].speed-first.points[8].speed)/w.cruise)+
        (retain?.05:0)-.02*Math.abs(signed(path.terminalHeading-first.terminalHeading))/9;
      if(value>(best?.value??.04))best={action,value,path,gain,a,retain,until};
    }
  }
  if(!best)return done('no_safe_improvement');
  const {action,path,a,gain,retain,shift}=best;
  const duration=best.until??remaining;
  // If the same manoeuvre is still sufficient after waiting for an
  // observable launch, save the speed and the change of rudder until then.
  // The ship continues its current programme during the delay.
  if(!held&&!shots.length&&!stance?.action&&!best.until){
    const begin=Math.ceil(2*(ready+obs.salvoReview.lag+.5))/2;
    if(begin<remaining&&(!shift||begin<shift.at)){
      const later={begin,after:remaining,shift,combo:base};
      const wait=measure(project(action,later,0),0);
      if(typeof wait!=='string'&&wait.gain>=gain&&wait.after.cost<=a.after.cost){
        const late=measure(project(action,later,.5),.5);
        if(typeof late!=='string'&&late.gain>=gain&&late.after.cost<=a.after.cost){
          note.deferUntil=begin;
          return done('response_after_launch_sufficient');
        }
      }
    }
  }
  const trigger=eta?'carry_cover_through_arrival':'cover_before_discharge';
  return {review:{...note,reason:trigger,after:a.after,sameLaunch:a.comparison,retained:retain,relativeGain:gain,
    ...(best.until?{crossing:a.crossing,remaining:duration}:{}),
    priorSecondary:stations[0].secondary,secondary:a.secondary,first:a.first,
    powerChangeS:shift?.at,nextGear:shift?.combo.gear,returnQuarter:quarter?.heading,
    receptionReserveDebit:a.reserve,...(a.group?{batteryGroup:a.group}:{})},
    action,points:path.points,
    note:{reason:trigger,selected:true,source:source.e.id,originalTarget:base.target,
      gear:action.gear,heading:action.heading,originalGear:base.gear,apBefore:angle,apAfter:a.comparison.angle,
      plannedReturnS:duration,rounds:shots.length,retained:retain,clearKm:path.minClear,
      ...(best.until?{crossing:a.crossing}:{})},
    program:{battle:obs.battleId,at:obs.now,source:source.e.id,parameter:source.e.parameterId,
      action,release:obs.now+duration,airborne:!!eta,pulse:!!best.until,
      urgent:s.urgentContact,returnHeading:anchor??first.terminalHeading,aimedAt:threat.aimedAt,
      shifted:!!(held&&(prior.shifted||prior.shiftAt!=null&&prior.shiftAt<=obs.now)),
      shiftAt:shift?obs.now+shift.at:null,nextGear:shift?.combo.gear}};
}

// A planned dodge may be released earlier than predicted. The hull is
// still rotating. Carry forward only the opportunity to recheck the
// return, never a steering order or a licence to fire.
function returnWindow(obs,s,base,prior,steered,nearby){
  const w=s.engagementWindow;
  if(!obs.salvoReview||obs.combatProfile?.solver!=='secondary_surface'||!obs.battleId||
     !w||!(w.helm>0&&w.radius>0)||!obs.bank?.length||!base.target||base.mode!=='track'||
     base.gear<=0||base.releaseRudder!=null||obs.own.speed<=0||obs.grounded||
     w.target!==base.target||base.side!==w.side||!finite(base.angle)||
     !obs.enemies.some(e=>e.id===base.target&&e.active&&e.visible!==false)||
     obs.trainedTarget!=null&&obs.trainedTarget!==base.target||
     s.urgentContact||s.terrainBreak?.due||s.crossfireCourse?.controlled||
     s.engagementCourse?.active||s.engagementLine?.homeDefense?.returning||
     s.torpedoPostureHull||s.withholdMainForEmergency||s.openingDeparture?.active||
     s.navigationGuard||obs.own.obstructed||obs.torpedoViewTarget||obs.evasionCommitted||
     interruptsManeuver(obs)||unresolvedNearby(obs))return null;
  if(prior&&obs.executionFeedback?.mainShot?.at>=prior.started)return null;
  if(prior&&prior.battle===obs.battleId&&prior.target===base.target&&prior.side===base.side&&
     obs.now>=prior.at&&obs.now-prior.at<=1.5&&obs.now<=prior.until)return {...prior,at:obs.now};
  if(!steered||!nearby?.size)return null;
  const arrivals=[...nearby.values()].flat().filter(p=>!p.light&&p.descending&&
    Number.isInteger(p.shotId)&&p.eta>0&&p.eta<=15.75);
  if(!arrivals.length)return null;
  const last=Math.max(...arrivals.map(p=>p.eta));
  const first=Math.min(...obs.bank.filter(g=>g.available!==false).map(g=>g.readyAt));
  if(!finite(first)||first<=obs.now||first-obs.now>16)return null;
  return {battle:obs.battleId,at:obs.now,started:obs.now,target:base.target,side:base.side,
    until:Math.max(first,obs.now+last)+w.helm};
}

function settleReturn(planner,obs,s,base,rollout,room,predict,denied,window){
  // A new correction needs a currently aligned mount. While the hull
  // turns that bit may drop. Only the remaining, already checked
  // interval can be reassessed, with fresh geometry and no firing right.
  const aligned=obs.trainedTarget===base.target;
  const left=window?.trimUntil-obs.now;
  if(!aligned&&(obs.trainedTarget!=null||!(left>0))||obs.impacts?.size||obs.otherGunfire?.size||obs.lastSeenBattleships?.length||
    !obs.lineOfFire?.arc||!obs.lineOfFire.secondaryClear||!obs.secondaryRangeKnown||
    !planner.secondaryAllocator||!(room>0))return null;
  const target=obs.enemies.find(e=>e.id===base.target&&e.active&&e.visible!==false);
  if(!target||distance(obs.own,target)>obs.mainRangeKm)return null;
  const clock=prepareExchange(obs,planner.torpedoHull,16,true);
  if(!clock||clock.shadows.length||!clock.sources.length)return null;
  const w=s.engagementWindow,range=obs.sustainedSecondaryRangeKm||obs.secondaryRangeKm;
  const earliest=Math.max(0,Math.min(...obs.bank.filter(g=>g.available!==false).map(g=>g.readyAt))-obs.now);
  if(!(earliest<16))return null;
  const review=(action,after,lag)=>{
    const path=rollout(action,after?{after,combo:base}:null,lag,true);
    if(path.collision||path.torpedoRisk||path.shipCollision||path.newTerrainCollision||
       path.marginConflict||!(path.minClear>=room)||path.freedom!=='free'||path.points?.length!==33)return null;
    const control=station(planner,obs,path,target,null,predict);
    return control&&{path,control};
  };
  const a=review(base,null,0);
  if(!a||a.control.guns.first==null||a.control.guns.first<=earliest+.5)return null;
  const rel=signed(bearing(obs.own,target)-obs.own.h);
  if(Math.sign(rel)!==base.side||(Math.abs(rel)>90)!==(base.angle>90))return null;
  const r=rel-base.side*base.angle;
  if(Math.abs(r)<1)return null;
  const changed=(ref,b)=>{
    if(!b||!ref||b.control.guns.first==null||!physicalPass(ref.path,b.path,room,w.radius,clock)||
       !safeStation(ref.control,b.control,range,w.radius)||
       b.path.batteryCost.value>ref.path.batteryCost.value+.001||
       b.path.batteryCost.peak>ref.path.batteryCost.peak+.001)return -1;
    return (ref.control.guns.first??16.5)-(b.control.guns.first??16.5);
  };
  let late,best;
  // A short pause in the return or a smaller lead can let the bank
  // catch up during the same return. Preserve the current power plan.
  const length=Math.min(a.control.guns.first,w.helm);
  for(const factor of [0,.45]){
    const action={target:base.target,side:base.side,mode:'heading',gear:base.gear,
      heading:wrap(obs.own.h+r*factor)};
    if(denied(action))continue;
    const horizons=[.5,Math.ceil(length)/2,Math.ceil(length*2)/2];
    for(const after of new Set(aligned?horizons:horizons.map(t=>Math.min(t,left)))){
      const b=review(action,after,0),gain=changed(a,b);
      if(gain<=0||best&&gain<=best.gain)continue;
      late??=review(base,null,.5);
      const v=changed(late,review(action,after,.5));
      if(v<0)continue;
      best={gain,action,points:b.path.points,note:{selected:true,reason:'settle_after_salvo',phase:'settle_after_salvo',
        gear:base.gear,heading:action.heading,originalTarget:base.target,plannedReturnS:after,
        continued:!aligned,beforeShot:a.control.guns.first,firstShot:b.control.guns.first,lateGain:v,
        clearKm:b.path.minClear}};
      if(b.control.guns.first<earliest+.5)return best;
    }
  }
  return best;
}

module.exports={returnWindow,settleReturn,prepareCover,prospective,forecast,exposure,offers,station,safeStation,coverPulses,receptionReserve,sharedCover,retainsExchange,jointBattery,preservesGroup};
