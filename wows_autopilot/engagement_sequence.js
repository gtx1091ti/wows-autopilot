'use strict';
// A continuation is a hypothesis for the next comparison, never an input
// lease. Only immutable facts about the installation survive a battle.
const fleet=require('./fleet_weapons');
const {mountCoverage}=require('./secondary_battery');
const {interruptsManeuver}=require('./torpedo_course');
const finite=Number.isFinite,rad=Math.PI/180;
const signed=a=>(a%360+540)%360-180;
const wrap=a=>(a%360+360)%360;
const bearing=(p,q)=>wrap(Math.atan2(q.x-p.x,q.n-p.n)/rad);
const distance=(p,q)=>Math.hypot(q.x-p.x,q.n-p.n);
const clamp=(n,a,b)=>Math.min(b,Math.max(a,n));
const enabled=o=>o.combatProfile?.solver==='secondary_surface'&&!!o.battleId;
const live=e=>e?.active&&e.visible!==false;
const envelopeCache=new WeakMap();
// Local to the exact candidate under review. A copied packet (including
// last tick's commitment) can never replay a manoeuvre or reopen a turret.
const schedules=new WeakMap();
function bind(candidate,cycle,now){
  schedules.set(candidate,{legs:cycle.legs,now});
  return candidate;
}
function scheduled(candidate,now){
  const s=schedules.get(candidate);
  return s&&now>=s.now?stepAt(s.legs,now-s.now):candidate;
}
function transfer(source,destination){
  if(schedules.has(source))schedules.set(destination,schedules.get(source));
  return destination;
}

// Test the whole tracking band, including narrow dead zones. Seek the
// smallest presentation that sustains the battery up to the normal salvo
// posture. The extra exposure of an entire broadside is never assumed free.
function firingBand(model,postures,side,front){
  if(model.combatProfile?.solver!=='secondary_surface'||!model.ownParameterId||
     !postures||![-1,1].includes(side))return null;
  const record=fleet.battery(model.ownParameterId);
  if(record.hulls&&!model.installedHull)return null;
  const bundle=fleet.secondaryFor(record,model.installedHull);
  if(!bundle?.mounts?.length)return null;
  let rows=envelopeCache.get(bundle);
  if(!rows){rows=new Map();envelopeCache.set(bundle,rows);}
  const cruiser=model.combatProfile.role==='secondary_cruiser';
  const salvo=front?postures.bow:postures.stern;
  const guard=front?Math.min(salvo,cruiser?29:32):Math.max(salvo,cruiser?151:148);
  const key=[side,guard,salvo].join('/');
  if(rows.has(key))return rows.get(key);
  const sign=front?1:-1;
  let hold=guard,coverage=-1;
  for(let a=guard;(a-salvo)*sign<=0;a+=sign){
    const axis=front?a:180-a;
    const central=a+sign*(axis===40?0:1);
    const fraction=mountCoverage(bundle,side*central,{angularUncertaintyDegrees:2}).fraction;
    if(fraction>coverage+1e-6){coverage=fraction;hold=a;}
  }
  const result=Object.freeze({guard,hold,salvo,coverage});
  rows.set(key,result);
  return result;
}

// A single, continuously reviewed reload opportunity. Other contacts
// remain in the physical forecast and can make this branch lose. No time
// below is an instruction to press a key or permission to fire.
function firingCycle(o,w,band,timing,until,gear,lag){
  if(!band||!finite(until)||!finite(timing?.openSeconds)||!finite(timing.recoverSeconds)||
      !finite(o.now)||!w?.target||w.returnDue||w.reserved||!enabled(o))return null;
  const open=until-timing.openSeconds-lag;
  const same=band.hold===band.salvo;
  const angle=same||open>0?band.hold:band.salvo;
  const base={mode:'track',target:w.target,side:w.side,gear};
  const legs=[{...base,angle,at:0}];
  if(!same&&open>0)legs.push({...base,angle:band.salvo,at:open});
  // While a due group remains unconfirmed never schedule a closing input
  // in the current frame. The return is a forecast, rebuilt from receipts.
  if(!same)legs.push({...base,angle:band.hold,at:until+lag});
  return {legs,ready:o.now+until,open:o.now+open,restored:o.now+until+lag+timing.recoverSeconds,
    hold:band.hold,salvo:band.salvo,coverage:band.coverage,weaponReleaseAuthorized:false};
}

function stepAt(legs,t){
  for(let i=legs.length-1;i>0;i--)if(t>=legs[i].at)return legs[i];
  return legs[0];
}

// One objective for a whole manoeuvre. Never persist a pulse, firing
// permission, absolute enemy pose or a synthetic reload between samples.
function remaining(previous,o){
  if(!enabled(o)||!previous||o.battleId!==previous.battle||o.now<previous.at||
      o.now-previous.at>2||o.now>=previous.end||o.grounded||o.own.obstructed||
      o.executionFeedback?.collision||o.terminalDestination||(o.engagementLine?.homeDefense?.returning&&!o.homeApproach)||
      !!previous.defending!==!!o.homeApproach)return null;
  const usable=o.enemies.filter(live);
  if(!usable.some(e=>previous.contacts.includes(e.id)))return null;
  return previous;
}
function anchorFor(combo,obs){
  if(combo?.mode==='heading'&&finite(combo.heading))return wrap(combo.heading);
  const ship=obs.enemies.find(e=>e.id===combo?.target&&live(e));
  if(ship&&combo.mode==='track'&&finite(combo.angle)&&[-1,1].includes(combo.side))
    return wrap(bearing(obs.own,ship)-combo.side*combo.angle);
  return null;
}
// A negative station review is specific to the course actually valued.
// Bound reuse by the lateral separation of the two unsteered paths over
// the admission interval. Measure from the reviewed heading, not the last
// tick, so a sequence of small changes cannot accumulate unobserved.
function sameApproach(memo,combo,o,room,top){
  const h=anchorFor(combo,o);
  if(!memo||!finite(h)||!finite(memo.h)||memo.gear!==combo.gear||
      memo.target!==combo.target||memo.side!==combo.side||!finite(o.own.speed)||
      !(room>0&&top>0)||memo.returning!==!!o.reentry?.drifting)return false;
  const separation=2*Math.max(Math.abs(o.own.speed),top*.5)*.0026854*16*
    Math.sin(Math.abs(signed(h-memo.h))*.5*rad);
  return separation<=room;
}
// At first contact, allow the rest of a screened approach to compete
// as a geographic heading. The public lane conveys no weapon target.
function openingOrder(o,stage,subject){
  if(!enabled(o)||!stage||stage.completed||stage.kind!=='firing_approach'||!stage.point||
     stage.battle!==o.battleId||!finite(stage.until)||!(o.now>=stage.at&&o.now<stage.until)||
     !live(subject)||!finite(stage.point.x+stage.point.n)||distance(o.own,stage.point)<=1.5||
     o.terminalDestination||o.terminalThreat||o.engagementLine?.homeDefense?.returning||
     interruptsManeuver(o)||o.grounded||o.own.obstructed)return null;
  const h=bearing(o.own,stage.point);
  if(Math.abs(signed(h-stage.heading))>90)return null;
  return {mode:'heading',heading:h,gear:4,side:Math.sign(signed(bearing(o.own,subject)-h))||stage.side,
    target:subject.id};
}
function continuingOrder(prior,obs,subject){
  if(!prior||!subject||!live(subject)||interruptsManeuver(obs))return null;
  const old=obs.enemies.find(e=>live(e)&&e.id===prior.reference);
  const h=old&&finite(prior.angle)?wrap(bearing(obs.own,old)-prior.side*prior.angle):prior.heading;
  if(!finite(h))return null;
  return {mode:'heading',heading:h,gear:prior.gear,side:Math.sign(signed(bearing(obs.own,subject)-h))||prior.side,
    target:subject.id};
}

function capture(previous,o,d,base,step){
  const s=d.strategy,w=s.engagementWindow,c=s.engagementCourse;
  const prior=remaining(previous,o);
  if(!enabled(o)||o.grounded||o.own.obstructed||s.openingDeparture?.active||
      o.terminalDestination||(s.engagementLine?.homeDefense?.returning&&!o.homeApproach)||o.executionFeedback?.collision)return null;
  const temporary=interruptsManeuver(o)||o.torpedoViewTarget||s.torpedoPostureHull||s.terrainBreak?.due||
    s.navigationGuard&&s.navigationGuard.reason!=='follow_clear_public_route';
  const h=anchorFor(base,o);
  if(temporary||!finite(h)||!base.target||!['track','heading'].includes(base.mode)){
    return prior?{...prior,at:o.now,suspended:true}:null;
  }
  const foe=o.enemies.find(e=>live(e)&&e.id===base.target);
  if(!foe)return null;
  const range=o.sustainedSecondaryRangeKm||o.secondaryRangeKm;
  const radius=step.model.motion.turning_radius_km;
  const near=o.enemies.filter(e=>live(e)&&distance(e,o.own)<=Math.max(range+2*radius,distance(foe,o.own)+radius));
  const contacts=near.map(e=>e.id);
  const helm=1/step.model.motion.rudder_rate_per_second;
  const swing=radius/(Math.max(.5,step.model.motion.propulsion.max_forward)*.0026854);
  const aim=distance(o.own,foe);
  const match=prior&&Math.abs(signed(prior.heading-h))<=Math.max(3,Math.atan2(radius,aim)/rad);
  const duration=clamp(2*helm+2*swing,12,36);
  const phase=c?.active&&!c.superseded?c.goal:Math.abs(signed(bearing(o.own,foe)-o.own.h))>90?'withdraw':'advance';
  const original=prior&&(s.shortManeuver?.selected||s.sequenceChoice?.kept)&&
    (!c?.active||c.superseded)&&!s.urgentContact&&!s.withholdMainForEmergency;
  if(original)return {...prior,at:o.now,suspended:!!s.shortManeuver?.selected};
  return {battle:o.battleId,defending:!!o.homeApproach,at:o.now,since:match?prior.since:o.now,end:match?prior.end:o.now+duration,
    reference:base.target,side:base.side,heading:h,angle:base.mode==='track'?base.angle:null,
    gear:base.gear,phase,contacts,ready:w?.cycle?.ready, suspended:!!s.shortManeuver?.selected};
}

// Score progress over the entire time until the turn can finish. A known
// pursuer can be kept in reach by changing speed instead of a turn.
function returnWindow(o,w){
  if(!enabled(o)||!w?.target||w.front||!finite(w.turnBack)||!finite(w.closure)||
      !finite(w.pacedClosure)||!(w.sustainedSecondaryRangeKm>0)||!(w.turnBack>0))return null;
  const closing=Math.max(w.closure,w.pacedClosure);
  const gap=w.sustainedSecondaryRangeKm-w.d;
  const leave=closing<0?gap/(-closing*.0026854):Infinity;
  const rejoinIn=leave-w.turnBack;
  return {rejoinIn:finite(rejoinIn)?rejoinIn:null,
    urgent:closing<0&&rejoinIn<=Math.max(w.helm||0,w.recover||0),
    drifting:w.closure<0&&gap+w.closure*.0026854*w.turnBack<=0};
}

module.exports={firingBand,firingCycle,stepAt,bind,scheduled,transfer,isScheduled:c=>schedules.has(c),
  remaining,continuingOrder,capture,returnWindow,anchorFor,sameApproach,openingOrder};
