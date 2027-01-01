const {interruptsManeuver}=require('./torpedo_course.js');
/* Strategic flank assignment, using observed spawn and public objectives. */
const km=(a,b)=>Math.hypot(a.x-b.x,a.n-b.n);
const K=.0026854;
const {rankTargets,rankingBattery,chooseFocus,threatOf,sustainedLossTime,contestFinish}=require('./target_priority.js');
const {fireBlocked,windowChoice}=require('./firing_position.js');
const FINISH_REENTRY_SECONDS=6;  // policy assumptions (battle 12)
const SUBJECT_LOSS_GRACE_SECONDS=4;  // policy assumption: a frame or two of lost spotting, not a real disappearance
const valid=p=>p&&Number.isFinite(p.x)&&Number.isFinite(p.n);
// A shot on another line is useful on the way to a local firing
// position only if the battery can get there in time. No blocked
// contact is promoted to a gun target by the opening forecast.
function openingOpportunity(obs,line,opening){
  if(obs?.combatProfile?.solver!=='secondary_surface'||!obs.secondaryRangeKnown||
     !line?.fireWhileTransiting||line.courseSubject||line.homeDefense||
     line.exception||line.finishingTarget||!line.fireCandidates?.length||
     !line.blockedApproach||line.blockedApproach!==opening?.target||
     !opening.projectedClear||!opening.secondary||opening.path!=='direct'||
     !Number.isFinite(opening.openingBearing)||!(opening.arrivalSeconds>0)||
     !obs.lineReview||interruptsManeuver(obs)||obs.torpedoViewTarget)return null;
  const local=obs.enemies.find(e=>e.id===opening.target&&e.active&&e.visible!==false);
  const near=local&&obs.lineReview.get(local.id);
  if(!near?.blocked||!(near.range<=obs.secondaryRangeKm)||
     !Number.isFinite(near.readySeconds))return null;
  const localAt=Math.max(near.readySeconds,opening.arrivalSeconds);
  let earliest=Infinity;
  for(const id of line.fireCandidates){
    const distant=obs.lineReview.get(id);
    if(!distant||distant.blocked||distant.requiredCourse||obs.trainedTarget===id||
       !(distant.range>obs.secondaryRangeKm&&distant.readySeconds>localAt)||
       !Number.isFinite(distant.readySeconds))return null;
    earliest=Math.min(earliest,distant.readySeconds);
  }
  return {reason:'opening_before_opportunistic_aim',contact:local.id,
    next:localAt,other:earliest,heading:opening.openingBearing,
    alternative:line.engagementSubject,weaponReleaseAuthorized:false};
}
function unit(x,n){const length=Math.hypot(x,n);return length>1e-6?{x:x/length,n:n/length}:null;}
function nearest(point,items){return items.reduce((a,b)=>km(point,a)<=km(point,b)?a:b);}

// An estimate can move the next firing station, never a weapon lock or
// the observed roster. Even the outgoing ship keeps its full threat model.
function planNextEngagement(obs,available,subject,yields,tracks,previous,removed){
  if(obs.combatProfile?.solver!=='secondary_surface'||!obs.secondaryRangeKnown||
     !(obs.secondaryRangeKm>0)||!obs.lineOfFire?.secondaryClear||!Number.isFinite(obs.now)||
     obs.terminalDestination||obs.terminalThreat||obs.own.obstructed||obs.grounded)return null;
  const now=obs.now,r=obs.secondaryRangeKm;
  const current=available.filter(e=>e.active&&e.visible!==false&&e.hpAbsolute>0&&
    km(obs.own,e)<=obs.mainRangeKm&&!obs.lineReview?.get(e.id)?.blocked);
  const old=previous&&previous.battle===obs.battleId&&previous.at<=now&&now-previous.at<=2&&
    now<=previous.until?previous:null;
  const cards=new Map(yields.map(q=>[q.id,q]));
  const reload=Math.max(1,...(obs.bank||[]).map(b=>b.reloadSeconds||27));
  const horizon=Math.min(24,Math.max(10,reload*.8));
  const project=(e,s)=>{
    const m=e.motionEstimate;
    if(m?.speedIsMeasured&&Number.isFinite(m.eastKmPerSecond)&&Number.isFinite(m.northKmPerSecond))
      return {x:e.x+s*m.eastKmPerSecond,n:e.n+s*m.northKmPerSecond};
    const step=K*(e.speed||0)*s,h=((e.h||0)-(e.courseSlip||0))*Math.PI/180;
    return {x:e.x+step*Math.sin(h),n:e.n+step*Math.cos(h)};
  };
  const along=project(obs.own,horizon);
  const driver=current.find(e=>e.id===subject?.id);
  const finish=e=>{
    const card=cards.get(e.id),history=tracks.get(e.id);
    if(!card||card.terrainBlocked||!history?.length||km(obs.own,e)>r*1.15)return null;
    const last=history.at(-1);
    if(last.at!==now||history.some((p,i)=>i>0&&p.at-history[i-1].at>2))return null;
    let lastLoss=-Infinity;
    for(let i=1;i<history.length;i++){
      if(history[i].hp<history[i-1].hp)lastLoss=history[i].at;
      if(history[i].hp>history[i-1].hp+1)lastLoss=-Infinity;
    }
    if(now-lastLoss>Math.min(6,horizon*.4))return null;
    const when=card.observedHealthFinishSeconds;
    if(!(when>0&&when<=horizon))return null;
    const sustained=card.sustainedLossSeconds;
    const supporting=Number.isFinite(sustained)&&sustained<=horizon*1.5;
    const own=card.removal||e.hpAbsolute<=card.ownWindowDamage;
    const burst=when<=horizon*.4&&e.hpAbsolute<=1.5*card.ownWindowDamage;
    if(!supporting&&!own&&!burst)return null;
    return {seconds:Math.max(1,Math.min(horizon,supporting?sustained:when)),supporting,own:!!own};
  };
  const eta=driver&&finish(driver);
  if(!eta&&old&&(removed.has(old.from)||old.phase==='handoff')&&
     !obs.enemies.some(e=>e.id===old.from&&e.active&&e.visible!==false)){
    // A confirmed handoff is bounded from the first confirmation, not
    // renewed by every tick. A closer productive contact supersedes it.
    const next=current.find(e=>e.id===old.to);
    if(next&&!obs.lineReview?.get(next.id)?.courseUncertain&&
       !current.some(e=>e.id!==next.id&&km(obs.own,e)<r*.8&&obs.lineOfFire.secondaryClear(obs.own,e))){
      const until=old.phase==='handoff'?old.until:now+horizon;
      const end=project(next,horizon),afterKm=km(along,end);
      return {...old,phase:'handoff',at:now,until,seconds:0,horizon,afterKm,
        direct:obs.lineOfFire.secondaryClear(obs.own,next),
        open:afterKm<=r&&obs.lineOfFire.secondaryClear(along,end),toKm:km(obs.own,next)};
    }
  }
  if(!eta||current.length<2)return null;
  const others=[];
  for(const e of current){
    if(e===driver||removed.has(e.id)||cards.get(e.id)?.terrainBlocked||obs.lineReview?.get(e.id)?.courseUncertain)continue;
    const small=finish(e);
    if(small&&small.seconds<=eta.seconds+2)continue;
    const d=km(obs.own,e),dest=project(e,horizon),end=km(along,dest);
    const direct=obs.lineOfFire.secondaryClear(obs.own,e);
    const open=end<=r&&obs.lineOfFire.secondaryClear(along,dest);
    const targetBearing=Math.atan2(e.x-obs.own.x,e.n-obs.own.n)*180/Math.PI;
    const same=obs.commitment?.side*Math.sin((targetBearing-obs.own.h)*Math.PI/180)>0;
    // Prefer a sustainable second contact over an isolated, marginal
    // opening. The chosen steering leg will still need a water route.
    const score=Math.min(d,end)*.4+end*.6+(open?0:direct?r*.12:r*.32)-
      (same?r*.08:0)-(old?.to===e.id&&old.from===driver.id?r*.14:0);
    others.push({e,d,end,score,open,direct});
  }
  const next=others.sort((a,b)=>a.score-b.score||String(a.e.id).localeCompare(String(b.e.id)))[0];
  if(!next)return null;
  return {battle:obs.battleId,at:now,until:now+horizon,phase:'prepare',from:driver.id,to:next.e.id,
    seconds:eta.seconds,toKm:next.d,afterKm:next.end,horizon,open:next.open,direct:next.direct,
    observedLoss:true,ownWindow:eta.own,killGuaranteed:false,weaponReleaseAuthorized:false};
}

const DISTANT_PROBES=[-.2,-.1,-.05,-.025,.025,.05,.1,.2].map(cross=>[0,cross]);
for(const along of [-.2,-.1,.1,.2]){
  DISTANT_PROBES.push([along,0]);
  for(const sign of [-1,1])DISTANT_PROBES.push([along*Math.SQRT1_2,sign*along*Math.SQRT1_2]);
}
// Compare distant alternatives only during the first half of a long reload.
// Four compact replays: 25-30 s projections had a 196 m median cross-track
// error. Probe that scale and narrower offsets using only this frame's map.
function stableDistantView(choice,obs,reload){
  const a=choice.current,b=choice.top;
  if(!choice.switch||!['higher_threat_priority','faster_removal_priority'].includes(choice.reason)||
     !obs.lineOfFire?.arc||!(obs.secondaryRangeKm>0)||!(reload>0))return null;
  const rows=[];
  for(const rank of [a,b]){
    if(!rank?.shootable||rank.kind!=='Battleship'||!(rank.salvosToKill>1)||
       !(rank.rangeKm>obs.secondaryRangeKm)||rank.tier!==a.tier)return null;
    const row=obs.lineReview?.get(rank.id);
    if(row?.blocked!==false||!row.projected||row.requiredCourse||row.courseUncertain||
       !(row.readySeconds>=reload/2)||!(row.seconds>=25)||!valid(row.origin)||!valid(row.point))return null;
    rows.push(row);
  }
  function sensitivity(row){
    const {origin:o,point:p}=row,dx=p.x-o.x,dn=p.n-o.n,d=Math.hypot(dx,dn);
    if(!(d>0))return null;
    let blocked=0;
    // At a sloping ridge a shorter lead also lowers the shell over
    // the crest. Include radial and diagonal errors at the same radii.
    for(const [along,cross] of DISTANT_PROBES){
      const result=obs.lineOfFire.arc(o,{x:p.x+(along*dx+cross*dn)/d,
        n:p.n+(along*dn-cross*dx)/d},row.endM);
      if(typeof result?.clear!=='boolean')return null;
      if(!result.clear)blocked++;
    }
    return blocked;
  }
  const challenger=sensitivity(rows[1]);
  if(!challenger)return null;
  const held=sensitivity(rows[0]);
  if(held===null||held>challenger||held===challenger&&
      !((rows[0].clearanceM??Infinity)>(rows[1].clearanceM??Infinity)))return null;
  return {held,challenger,probes:DISTANT_PROBES.length};
}

// An approaching battleship may change the defensive heading immediately.
// Spending the already prepared salvo is a different decision. Restrict
// it to the first impact plus a short period of supporting secondary fire.
function closingSalvo(held,intervening,reload){
  if(!held||!intervening||!held.damage?.mainEnabled||
     held.terrainBlocked||held.secondaryTerrainUncertain||intervening.closeTorpedoThreat)return false;
  const impact=held.damage.mainFirstImpactSeconds,finish=held.processingTime?.nominal;
  if(!(impact>=0&&Number.isFinite(impact)&&finish>0&&finish<=reload&&
       finish<=impact+Math.min(4,.17*reload)))return false;
  return finish+8<Math.min(held.timeToDangerSeconds??Infinity,intervening.timeToDangerSeconds??Infinity);
}

class EngagementLine{
  constructor(layout,map){
    const {spawn,teamOrigin,objectives}=layout;
    if(!valid(spawn)||!valid(teamOrigin)||!Array.isArray(objectives)||objectives.length>16||!objectives.every(valid))
      throw Error('bounded observed spawn and objective coordinates required');
    this.scale=Math.min(map.widthKm,map.heightKm);
    this.origin={x:0,n:0};
    let advance=unit(-teamOrigin.x,-teamOrigin.n)||unit(-spawn.x,-spawn.n)||{x:0,n:1};
    let across={x:advance.n,n:-advance.x};
    if(objectives.length===2){
      const home=nearest(teamOrigin,objectives),away=objectives.find(o=>o!==home);
      this.home={x:home.x,n:home.n};
      advance=unit(away.x-home.x,away.n-home.n)||advance;
      across={x:advance.n,n:-advance.x};
      this.origin={x:(home.x+away.x)/2,n:(home.n+away.n)/2};
    }
    if(objectives.length>=3){
      let ends=[objectives[0],objectives[0]];
      for(const a of objectives)for(const b of objectives)if(km(a,b)>km(...ends))ends=[a,b];
      const axis=unit(ends[1].x-ends[0].x,ends[1].n-ends[0].n);
      if(axis&&km(...ends)>this.scale*.18){
        const sign=axis.x*across.x+axis.n*across.n<0?-1:1;
        across={x:sign*axis.x,n:sign*axis.n};
      }
    }
    this.roster=new Set(layout.enemyRoster||[]);this.seen=new Set();this.sunk=new Set();
    this.progress=null;this.recovery=null;this.healthTracks=new Map();this.finishing=null;this.subjectSince=-Infinity;this.priorityReview=null;
    this.across=across;
    const forward={x:-across.n,n:across.x};
    const sign=forward.x*advance.x+forward.n*advance.n<0?-1:1;
    this.forward={x:sign*forward.x,n:sign*forward.n};
    const ordered=objectives.slice().sort((a,b)=>this.offset(a)-this.offset(b));
    const distinct=ordered.length>=3&&ordered.every((o,i)=>i===0||this.offset(o)-this.offset(ordered[i-1])>this.scale*.08);
    this.source=distinct?'observed_capture_points':'spawn_and_map_width';
    this.lanes=distinct?ordered.map((o,i)=>({x:o.x,n:o.n,label:o.label||String(i+1)})):
      [-1,0,1].map((side,i)=>({x:this.origin.x+side*this.scale*.26*across.x,
        n:this.origin.n+side*this.scale*.26*across.n,label:['左线','中线','右线'][i]}));
    this.approaches=new Map();this.current=this.index(spawn);this.visited=false;this.cleared=false;this.engaged=new Set();
  }
  offset(p){return (p.x-this.origin.x)*this.across.x+(p.n-this.origin.n)*this.across.n;}
  index(p){
    const x=this.offset(p);let best=0;
    for(let i=1;i<this.lanes.length;i++)if(Math.abs(x-this.offset(this.lanes[i]))<Math.abs(x-this.offset(this.lanes[best])))best=i;
    return best;
  }
  belongs(e){
    if(this.index(e)===this.current)return true;
    if(e.visible===false||!Number.isFinite(e.speed)||!Number.isFinite(e.h))return false;
    const travel=e.speed*K*15,a=e.h*Math.PI/180;
    return this.index({x:e.x+travel*Math.sin(a),n:e.n+travel*Math.cos(a)})===this.current;
  }
  reachedFront(point,anchor){
    return (point.x-anchor.x)*this.forward.x+(point.n-anchor.n)*this.forward.n>=-this.scale*.05;
  }
  approach(own,resolve){
    const anchor=this.lanes[this.current];
    if(!resolve)return anchor;
    if(!this.approaches.has(this.current))this.approaches.set(this.current,resolve(own,anchor,this.current));
    return this.approaches.get(this.current);
  }
  // While turning out of a bay the remaining water distance can grow.
  // Credit a shorter checked continuation only after a real displacement
  // on the same search. Replacing a plan never advances a stopped ship.
  observeSearchTurn(own,goal,review,now){
    const p=this.progress;
    if(p?.searchId==null||review?.reason!=='search_turn_exit'||!Number.isFinite(review.remainingKm))return;
    const q=p.exit;
    if(!q||km(goal,q.goal)>.01||review.lookaheadSeconds!==q.span){
      p.exit={goal:{x:goal.x,n:goal.n},origin:{x:own.x,n:own.n},span:review.lookaheadSeconds,best:review.remainingKm};
      return;
    }
    if(q.best-review.remainingKm>=.3&&km(q.origin,own)>=.3){
      q.best=review.remainingKm;q.origin={x:own.x,n:own.n};
      p.since=now;p.changes=0;p.evidence='confirmed_search_turn_progress';
    }
  }
  reviewProgress(obs,subject,destination,transfer,account,alternative,searching=false){
    const phase=subject?'battle':'transit';
    const searchId=searching&&this.waterKm?(destination.id??null):null;
    const waypoint=phase==='transit'&&searchId==null&&obs.previousWaypoint&&!transfer?obs.previousWaypoint:destination;
    const window=Math.max(15,...(obs.bank||[]).map(b=>b.reloadSeconds||0))+(subject?km(obs.own,subject)*.75:0);
    // Live battle 7: creeping into an island closed the straight-line distance and reset the stall clock
    // forever. Progress toward the committed point is measured along water (terrain-field geodesic) when known.
    const water=(a,b)=>{
      const v=this.waterKm?.(a,b);
      // An unavailable water cost during a search is not evidence of
      // closing range. Comparing it with a straight line would fake progress.
      return Number.isFinite(v)?v:(searchId==null?km(a,b):NaN);
    };
    if(!this.progress||transfer){
      this.recovery=null;this.progress={enteredAt:obs.now,since:obs.now,point:{x:waypoint.x,n:waypoint.n},best:water(obs.own,waypoint),
        commitment:null,changes:0,evidence:'entered_line',localSubjects:new Set(),lastReview:-Infinity,lastShot:-Infinity,lastSecondary:-Infinity,
        targetHealth:new Map()};
    }
    const p=this.progress,combo=obs.commitment;
    // Tierra del Fuego: the old firing station was on the other side of the
    // bow. Once contact is lost, measure the approach to a fixed search fix.
    // A new objective is not, by itself, progress or a fresh time allowance.
    if((p.searchId??null)!==searchId){
      this.recovery=null;
      p.searchId=searchId;p.exit=null;
      p.point={x:waypoint.x,n:waypoint.n};
      p.best=water(obs.own,p.point);
    }
    if(!Number.isFinite(p.best))p.best=water(obs.own,p.point);
    const removedLocal=[...p.localSubjects].filter(id=>this.sunk.has(id));
    for(const id of removedLocal)p.localSubjects.delete(id);
    for(const e of obs.enemies)if(e.active&&e.visible!==false&&this.belongs(e))p.localSubjects.add(e.id);
    const key=combo?[combo.target,combo.side,combo.mode].join('/'):null;
    if(p.commitment!==null&&key!==p.commitment)p.changes++;
    p.commitment=key;
    const shot=obs.executionFeedback?.mainShot,secondary=obs.executionFeedback?.secondaryHitAt;
    const evading=['sustain_kiting_engagement','emergency_evade','evade_torpedo_approach'].includes(obs.previousStrategyMode);
    if(subject&&p.rangeTarget!==subject.id){p.rangeTarget=subject.id;p.range=km(obs.own,subject);}
    let evidence=null;
    let healthReduced=false;
    for(const e of obs.enemies){
      if(!e.active||e.visible===false||!Number.isFinite(e.hpAbsolute))continue;
      const old=p.targetHealth.get(e.id);
      if(e.id===subject?.id&&Number.isFinite(old)&&e.hpAbsolute<old-1)healthReduced=true;
      p.targetHealth.set(e.id,e.hpAbsolute);
    }
    if(healthReduced){
      evidence='selected_target_health_reduced';this.recovery=null;
    }else if(shot&&Number.isFinite(shot.at)&&shot.at>=p.enteredAt&&shot.at<=obs.now&&shot.at>p.lastShot){
      const firstShot=p.lastShot===-Infinity;
      p.lastShot=shot.at;
      if(firstShot){evidence='first_main_shot_pending_outcome';this.recovery=null;}
    }else if(Number.isFinite(secondary)&&secondary>=p.enteredAt&&secondary<=obs.now&&secondary>p.lastSecondary){
      p.lastSecondary=secondary;evidence='observed_secondary_hit';this.recovery=null;
    }else if(evading&&subject&&km(obs.own,subject)>=p.range+.3){p.range=km(obs.own,subject);evidence='opened_range_under_pressure';}
    else if(removedLocal.length){evidence='local_enemy_removal_observed';this.recovery=null;}
    else if(p.best-water(obs.own,p.point)>=.3)evidence='closed_on_committed_waypoint';
    if(this.recovery&&km(obs.own,this.recovery.point)<1.){evidence='reposition_completed';this.recovery=null;}
    if(evidence){p.since=obs.now;p.evidence=evidence;p.changes=0;
      p.point=this.recovery?.point||{x:waypoint.x,n:waypoint.n};p.best=water(obs.own,p.point);}
    const waiting=obs.awaitingDeparture===true&&!subject&&!this.visited&&
      obs.applied?.gear===0&&!this.recovery&&!obs.enemies.some(e=>e.active&&e.visible!==false);
    if(waiting){
      p.awaitingDeparture=true;
      p.since=obs.now;p.changes=0;p.evidence='awaiting_first_helm_response';
    }else if(p.awaitingDeparture){
      p.awaitingDeparture=false;
      p.since=obs.now;p.changes=0;p.evidence='departure_or_contact_observed';
      p.point={x:waypoint.x,n:waypoint.n};p.best=water(obs.own,p.point);
    }
    const idle=obs.now-p.since,stalled=idle>=window;
    if(stalled&&alternative&&obs.now-p.lastReview>=window){
      p.lastReview=obs.now;
      const point=alternative(obs.own,destination,this.current,this.recovery?.point,searchId!=null);
      if(point){this.recovery={point,at:obs.now,reason:p.changes>=2?'repeated_choices_without_progress':'no_observed_progress',
        priorChanges:p.changes,priorIdleSeconds:idle};p.point=point;p.best=water(obs.own,point);}
      else if(!this.recovery)p.evidence='no_reachable_alternative_in_current_line';
    }
    return {phase,progress:{lastEvidence:p.evidence,lastEvidenceAt:p.since,secondsWithoutProgress:idle,
      evaluationWindowSeconds:window,decisionChanges:p.changes,stalled,recovery:this.recovery},recovery:this.recovery};
  }
  // The final proposed gun subject can differ both from the initial
  // nomination and from the protected helm reference. Retain an identity
  // for the next comparison, never an instruction, lock, or shot receipt.
  recordFireChoice(now,id,review){
    if(!Number.isFinite(now)||!id||!review?.fireCandidates?.includes(id)||
       !review.allowedTargetIds?.includes(id)||review.exception)return;
    const last=this.fireChoice;
    const since=last?.id===id&&last.at<=now?last.since:now;
    this.fireChoice={id,at:now,since};
    this.lastFiringSubject=id;
    this.lastSubject=id;
    this.subjectSeenAt=now;
    this.subjectSince=since;
  }
  reviewHome(obs,visible){
    const bases=obs.executionFeedback?.basePressure;
    if(!this.home||bases?.length!==2||!bases.every(valid))return null;
    const home=nearest(this.home,bases);
    if(km(home,this.home)>.1)return null;
    const radius=Math.min(8,this.scale*.18);
    const near=visible.filter(e=>km(home,e)<=radius);
    const incoming=near.filter(e=>{
      if(!Number.isFinite(e.speed)||!Number.isFinite(e.h))return false;
      const a=e.h*Math.PI/180;
      const next={x:e.x+Math.sin(a)*e.speed*K*20,n:e.n+Math.cos(a)*e.speed*K*20};
      return km(next,home)<km(e,home)-.25;
    });
    const occupied=home.enemy===true;
    if(occupied||incoming.length>=2){
      const prior=this.homeAlert;
      // Destruction and capture status are separate observations. Preserve
      // the last identity only across the short reporting skew, without
      // refreshing its timestamp from repeated empty occupancy samples.
      const recent=occupied&&!near.length&&prior?.reason==='enemy_capturing'&&
        prior.ids.length&&obs.now>=prior.at&&obs.now-prior.seenAt<=1.5;
      const ids=recent?prior.ids:near.map(e=>e.id);
      this.homeAlert={at:obs.now,ids,seenAt:recent?prior.seenAt:obs.now,
        reason:occupied?'enemy_capturing':'multiple_approaching'};
    }
    const alert=this.homeAlert;
    if(!alert||obs.now<alert.at||obs.now-alert.at>12)return null;
    const resolved=alert.reason!=='enemy_capturing'||
      (home.enemy===false&&home.contested===false&&!near.length&&obs.now-alert.seenAt<=1.5);
    if(!occupied&&resolved&&alert.ids.length&&alert.ids.every(id=>this.sunk.has(id))){
      this.homeAlert=null;
      return null;
    }
    return {home:this.home,reason:alert.reason,contacts:near.map(e=>e.id),
      ageSeconds:obs.now-alert.at,returning:km(obs.own,home)>radius};
  }
  crossfireFocus(obs,reachable,previous,estimates){
    const kind=e=>e?.kind||e?.profile?.binding?.kind;
    const close=obs.enemies.filter(e=>e.active&&e.visible!==false&&!e.incomingBlocked&&kind(e)==='Battleship'&&km(obs.own,e)<=10);
    const current=new Map();
    for(const e of close){
      const a=estimates.get(e.id);
      if(a)current.set(e.id,{range:Number.isFinite(e.observedRangeKm)?e.observedRangeKm:a.rangeKm,
        bow:a.enemyBowAngleDeg,heading:e.h});
    }
    const history=this.closeContacts||new Map();
    this.closeContacts=current;
    if(kind(previous)!=='Battleship'||!current.has(previous.id))return null;
    const prior=estimates.get(previous.id);
    if(!prior)return null;
    const other=close.filter(e=>e.id!==previous.id).map(e=>estimates.get(e.id)).filter(a=>{
      if(!a||!Number.isFinite(a.ownRelativeBearingDeg))return false;
      const gap=Math.abs((a.ownRelativeBearingDeg-prior.ownRelativeBearingDeg+540)%360-180);
      return a.ownRelativeBearingDeg*prior.ownRelativeBearingDeg<0&&gap>=70&&gap<=150;
    }).sort((a,b)=>a.rangeKm-b.rangeKm)[0];
    if(!other)return null;
    const approaching=a=>a.enemyApproachKmPerSecond>.005&&a.closingKmPerSecond>.005&&a.enemyBowAngleDeg<=60;
    const before=history.get(other.id);
    const next=current.get(other.id);
    const turned=before&&Math.abs((next.heading-before.heading+540)%360-180)>=25;
    const closingIn=before&&before.range-next.range>=1;
    const revisit=this.pendingCrossfire?.held===previous.id&&this.pendingCrossfire.threat===other.id;
    const newThreat=!before||turned||closingIn||revisit;
    if(!newThreat)current.set(other.id,before);
    const incoming=newThreat&&next.bow<=60&&reachable.some(e=>e.id===other.id)&&
      (next.bow<=30&&(prior.enemyBowAngleDeg>=120||next.range<=current.get(previous.id).range+1)||
       approaching(other)&&next.range<=prior.rangeKm&&other.closingKmPerSecond>prior.closingKmPerSecond+.005);
    const formerly=history.get(previous.id);
    const withdrawing=formerly&&formerly.bow<120&&prior.enemyBowAngleDeg>=120&&prior.closingKmPerSecond<=0&&
      other.rangeKm<prior.rangeKm&&approaching(other);
    return {id:incoming||withdrawing?other.id:previous.id,
      reason:withdrawing?'principal_withdrawing':incoming?(!before?'new_close_crossfire':'close_battleship_maneuver'):'crossfire_relation_unchanged'};
  }
  carrierSearchPoint(obs,account,visible,remembered){
    const h=obs.carrierSearch;
    if(!h||h.searchOnly!==true||h.source!=='visible_flight_origins'||!this.roster.has(h.owner)||
       this.sunk.has(h.owner)||!valid(h)||!Number.isFinite(h.at)||h.at>obs.now||obs.now-h.at>180||
       !Number.isInteger(h.waves)||h.waves<1||h.waves>6||!Number.isFinite(h.radiusKm)||h.radiusKm<=0||
       !obs.mapBounds||h.x<=obs.mapBounds.xmin||h.x>=obs.mapBounds.xmax||
       h.n<=obs.mapBounds.nmin||h.n>=obs.mapBounds.nmax)return null;
    // A flight suggests a search region only. Don't turn away from a
    // current sighting, recent ship fix, base defense or confirmed threat.
    if(visible.length||remembered.some(e=>(e.lastSeenAge??0)<45)||
       interruptsManeuver(obs)||obs.grounded||obs.own.obstructed||
       !(account.notConfirmedSunk===1||this.cleared||this.visited&&account.confirmedSunk>0))return null;
    const token=h.owner+'/'+h.at;
    if(this.searchedFlight===token)return null;
    if(km(obs.own,h)<Math.min(h.radiusKm*.5,this.scale*.05)){
      this.searchedFlight=token;
      return null;
    }
    return h;
  }
  review(obs,searched,resolve,alternative){
    const visible=obs.enemies.filter(e=>e.active&&e.visible!==false);
    for(const e of visible){
      if(!Number.isFinite(e.hpAbsolute))continue;
      const samples=this.healthTracks.get(e.id)||[];
      if(!samples.length||samples.at(-1).at!==obs.now)samples.push({at:obs.now,hp:e.hpAbsolute});
      while(samples.length>1&&obs.now-samples[0].at>12)samples.shift();
      this.healthTracks.set(e.id,samples);
    }
    const remembered=obs.enemies.filter(e=>e.active&&e.visible===false&&!searched.has(e.id));
    for(const e of visible)this.seen.add(e.id);
    for(const id of obs.confirmedRemovedIds||[])this.sunk.add(id);
    for(const e of obs.enemies)if(!e.active)this.sunk.add(e.id);
    const defense=this.reviewHome(obs,visible);
    const unconfirmed=[...this.roster].filter(id=>!this.sunk.has(id));
    const visibleIds=new Set(visible.map(e=>e.id));
    const account={rosterTotal:this.roster.size||null,confirmedSunk:this.sunk.size,
      notConfirmedSunk:this.roster.size?unconfirmed.length:null,currentlyVisible:visible.length,
      lastSeen:unconfirmed.filter(id=>this.seen.has(id)&&!visibleIds.has(id)).length,
      neverObserved:unconfirmed.filter(id=>!this.seen.has(id)).length};
    const range=obs.mainRangeKm||16;
    this.visited||=this.reachedFront(obs.own,this.lanes[this.current])&&km(obs.own,this.approach(obs.own,resolve))<=this.scale*.10;
    let local=visible.filter(e=>this.belongs(e)),lastSeen=remembered.filter(e=>this.index(e)===this.current);
    const removed=new Set(obs.confirmedRemovedIds||[]);
    for(const e of obs.enemies)if(!e.active)removed.add(e.id);
    if(this.engaged.size>0&&[...this.engaged].every(id=>removed.has(id)))this.cleared=true;
    const cleared=this.cleared;
    // When every remaining opponent has been located after confirmed losses,
    // an empty opening lane no longer needs to be searched. Never equate one
    // visible contact with a fully resolved roster.
    const resolved=unconfirmed.length>0&&unconfirmed.length<this.roster.size&&
      unconfirmed.length===visible.length&&unconfirmed.every(id=>visibleIds.has(id))&&
      !obs.enemies.some(e=>e.active&&e.visible===false&&!this.sunk.has(e.id));
    let transfer=null;
    if(!local.length&&!lastSeen.length&&visible.length&&(cleared||this.visited||resolved)){
      const next=nearest(obs.own,visible);transfer={from:this.lanes[this.current].label,
        reason:cleared?'local_opponents_confirmed_removed':this.visited?'local_contact_line_searched':
          'remaining_contacts_located',toward:next.id};
      this.current=this.index(next);this.engaged.clear();this.visited=false;this.cleared=false;
      local=visible.filter(e=>this.belongs(e));lastSeen=remembered.filter(e=>this.index(e)===this.current);
    }
    // Late search is by remaining evidence, not by the opening lane.
    // Keep one unsearched fix until it is visited, superseded or confirmed sunk.
    const knownRemainder=!visible.length&&unconfirmed.length>0&&unconfirmed.length<this.roster.size&&
      unconfirmed.every(id=>this.seen.has(id));
    const recent=!visible.length&&!defense&&remembered.find(e=>e.id===this.lastFiringSubject&&
      !this.sunk.has(e.id)&&e.lastSeenAge<=Math.max(1,...(obs.bank||[]).map(g=>g.reloadSeconds||0)));
    const searchPool=knownRemainder&&!defense?remembered.filter(e=>unconfirmed.includes(e.id)&&!this.sunk.has(e.id)):
      recent?[recent]:[];
    if(searchPool.length){
      // Canada 1134: a local cruiser unseen for 263 s displaced the
      // battleship just lost from view. Compare the water distance plus
      // the area that must be searched, not just the nearest stale fix.
      const score=e=>{
        const age=Math.max(0,e.lastSeenAge||0);
        const uncertainty=Number.isFinite(e.uncertainty)?Math.max(0,e.uncertainty):
          age*K*(e.profile?.maxSpeed||e.policy?.speedUpperKnots||0);
        const fix=obs.searchFixes?.get(e.id)||e;
        const cost=this.waterKm?.(obs.own,fix);
        const water=Number.isFinite(cost)?cost:km(obs.own,fix);
        return water+Math.min(this.scale,Math.max(.02*age,uncertainty))*.8;
      };
      const prior=searchPool.find(e=>e.id===this.searchContact);
      const next=searchPool.reduce((a,b)=>score(a)<=score(b)?a:b);
      const best=prior&&score(prior)<=score(next)+Math.max(.5,this.scale*.04)?prior:next;
      if(best.id!==this.searchContact){
        this.progress=null;this.recovery=null;
        transfer={from:this.lanes[this.current].label,reason:'remaining_last_observation',toward:best.id};
        this.current=this.index(best);this.visited=false;this.cleared=false;this.engaged.clear();
      }
      this.searchContact=best.id;
      lastSeen=[best,...searchPool.filter(e=>e.id!==best.id)];
    }else this.searchContact=null;
    // Remember confirmed losses across updates, including staggered kills.
    for(const id of removed)this.engaged.delete(id);
    const inLocal=new Set(local.map(e=>e.id));
    const radius=Math.min(range,obs.secondaryRangeKm||0);
    // Visibility, range and the projected firing line determine access.
    // An adjacent contact can be shot even if it cannot threaten us.
    const inRange=visible.filter(e=>km(obs.own,e)<=range);
    const neighbors=inRange.filter(e=>!inLocal.has(e.id));
    const affectsCourse=e=>inLocal.has(e.id)||km(obs.own,e)<=radius||threatOf(obs.own,e)>0;
    if(inRange.some(e=>inLocal.has(e.id)))this.cleared=false;
    for(const e of inRange)if(inLocal.has(e.id))this.engaged.add(e.id);
    const estimates=new Map((obs.contactAssessments||[]).map(a=>[a.id,a]));
    const blocked=e=>fireBlocked(obs,e,estimates.get(e.id));
    const reachable=[],obscured=[];
    for(const e of inRange)(blocked(e)?obscured:reachable).push(e);
    // A momentary opening on a different course is a weak reason to
    // abandon an existing unobstructed contact. Never suppress the only option.
    // The hull can still be completing a turn around A after the guns
    // have moved to B. Pair the dwell clock with the same observed
    // firing subject that started it, never with A's steering order.
    const retained=obs.combatProfile?.solver==='secondary_surface'&&
      this.lastSubject!=null&&this.lastSubject===this.lastFiringSubject&&
      obs.now>=this.subjectSince&&reachable.find(e=>e.id===this.lastSubject);
    const held=retained||reachable.find(e=>e.id===obs.commitment?.target);
    if(held&&!obs.lineReview?.get(held.id)?.courseUncertain){
      for(let j=reachable.length-1;j>=0;j--){
        const e=reachable[j];
        if(e!==held&&obs.lineReview?.get(e.id)?.courseUncertain&&
            (e.kind||e.profile?.binding?.kind)==='Battleship'&&km(obs.own,e)>7)reachable.splice(j,1);
      }
    }
    const anchor=this.lanes[this.current];
    const owner=inRange.find(e=>e.id===this.crossfireOwner);
    const ownerBearing=estimates.get(owner?.id)?.ownRelativeBearingDeg;
    const activePair=owner&&km(obs.own,owner)<=10&&inRange.some(e=>e.id!==owner.id&&
      (e.kind||e.profile?.binding?.kind)==='Battleship'&&km(obs.own,e)<=10&&
      ownerBearing*estimates.get(e.id)?.ownRelativeBearingDeg<0);
    if(!activePair||defense?.returning||blocked(owner))this.crossfireOwner=null;
    const previous=reachable.find(e=>e.id===(this.crossfireOwner??held?.id));
    const reload=Math.max(1,...(obs.bank||[]).map(b=>b.reloadSeconds||27)),window=reload*1.5;
    const yields=reachable.map(e=>{
      const a=estimates.get(e.id),d=a?.damage;
      const impact=d?.mainFirstImpactSeconds;
      // A continuous comparison avoids target flips when a second salvo
      // moves across the review-window boundary by a fraction of a second.
      const salvos=Number.isFinite(impact)&&impact<=window?1+(window-impact)/reload:0;
      const main=salvos*(d?.nominalMainSalvoDamage||0);
      const secondary=window*(d?.nominalSecondaryDps||0);
      const finish=a?.processingTime?.nominal;
      const removal=Number.isFinite(finish)&&finish<=window;
      const damage=Math.min(d?.targetHealth??Infinity,main+secondary);
      const health=this.healthTracks.get(e.id)||[],span=health.length?obs.now-health[0].at:0;
      const reductions=health.slice(1).filter((p,i)=>p.hp<health[i].hp).length;
      const rate=span>=4&&reductions>=2?(health[0].hp-e.hpAbsolute)/span:0;
      const observedFinish=rate>0?e.hpAbsolute/rate:null;
      // Fractional reloads smooth the ranking, but cannot finish a ship.
      const ownWindowDamage=Math.floor(salvos)*(d?.nominalMainSalvoDamage||0)+secondary;
      return {id:e.id,rangeKm:km(obs.own,e),main,secondary,ownWindowDamage,firstImpactSeconds:impact,removal,
        observedHealthFinishSeconds:observedFinish,sustainedLossSeconds:sustainedLossTime(health,obs.now),
        healthTrendIncludesAllDamageSources:true,
        terrainBlocked:blocked(e),
        secondaryTerrainUncertain:a?.secondaryTerrainUncertain===true,
        score:damage+(removal?Math.max(damage*.5,(d.nominalMainSalvoDamage||0)*.5):0)};
    }).sort((a,b)=>b.score-a.score||a.rangeKm-b.rangeKm);
    const best=yields[0],prior=yields.find(y=>y.id===previous?.id);
    // Finishing the current local opponent is a strategic objective. A larger
    // full-health damage total elsewhere must not silently cancel that task.
    // HP deltas include allied salvos and repairs. Only our own predicted
    // opportunity can justify a finish commitment. A sustained loss may
    // only devalue a switch that we would be too late to exploit.
    const canFinish=(ship,card)=>ship&&card&&card.score>0&&Number.isFinite(ship.hpAbsolute)&&
      ship.hpAbsolute>0&&(card.removal||ship.hpAbsolute<=card.ownWindowDamage);
    const enterFinishing=canFinish(previous,prior);
    let finishingShip=this.finishing&&reachable.find(e=>e.id===this.finishing.id);
    let finishingCard=finishingShip&&yields.find(e=>e.id===finishingShip.id);
    if(finishingShip&&Number.isFinite(finishingShip.hpAbsolute)&&finishingShip.hpAbsolute<this.finishing.lowestHp-1){
      this.finishing.lowestHp=finishingShip.hpAbsolute;this.finishing.progressAt=obs.now;
    }
    // A transient arc loss may keep the last supported estimate, never
    // through a heal beyond that estimate, or a fresh contrary forecast.
    const supported=canFinish(finishingShip,finishingCard);
    if(supported){
      this.finishing.capacity=Math.max(finishingShip.hpAbsolute,finishingCard.ownWindowDamage);
      this.finishing.supportedAt=obs.now;
    }
    const arcGap=finishingShip&&finishingCard.main===0&&finishingCard.rangeKm<=obs.secondaryRangeKm&&
      finishingShip.hpAbsolute<=this.finishing.capacity&&obs.now-this.finishing.supportedAt<=reload;
    // A lost line cancels finishing immediately. Keep re-entry hysteresis to avoid oscillation.
    const hysteresis=!globalThis.__WP14_NO_FINISH_HYSTERESIS;
    if(this.finishing&&(!supported&&!arcGap||
        obs.now-this.finishing.progressAt>window*2)){
      this.finishExit={id:this.finishing.id,at:obs.now};
      this.finishing=null;finishingShip=null;finishingCard=null;
    }else if(!finishingShip){this.finishing=null;finishingShip=null;finishingCard=null;}
    const recentlyLeft=id=>hysteresis&&this.finishExit?.id===id&&obs.now-this.finishExit.at<FINISH_REENTRY_SECONDS;
    if(!this.finishing&&enterFinishing&&!recentlyLeft(previous.id)){
      this.finishing={id:previous.id,progressAt:obs.now,lowestHp:previous.hpAbsolute,
        capacity:Math.max(previous.hpAbsolute,prior.ownWindowDamage),supportedAt:obs.now};
      finishingShip=previous;finishingCard=prior;
    }
    let finishing=!!this.finishing;
    // Rank potential threats first, then compare current access and near-term progress.
    const defenders=defense?reachable.filter(e=>defense.contacts.includes(e.id)):[];
    const ranked=rankTargets(obs.own,defenders.length?defenders:reachable,{mainRangeKm:range,blocked,...rankingBattery(obs),
      firingWindow:!defenders.length&&obs.combatProfile?.solver==='secondary_surface'?obs.lineReview:null});
    const localBattery=obs.combatProfile?.solver==='secondary_surface'&&obs.secondaryRangeKnown?
      {rangeKm:obs.secondaryRangeKm,yields,fullAtReload:obs.fullAtReload}:null;
    const available=obs.lineReview&&!defenders.length?
      windowChoice(ranked,obs.lineReview,previous?.id,localBattery):ranked;
    const ranking=defenders.length?available:contestFinish(available,previous?.id,yields,obs.secondaryRangeKm);
    // Live battle 9 (381 s): the subject dropped out of view for one frame and the lock jumped to another ship
    // without any hysteresis. A subject unseen for under SUBJECT_LOSS_GRACE_SECONDS (and not removed) is kept.
    if(previous)this.subjectSeenAt=obs.now;
    const brieflyLost=!previous&&!visibleIds.has(this.lastSubject)&&this.lastSubject!=null&&this.lastSubject===obs.commitment?.target&&!removed.has(this.lastSubject)&&
      obs.now-(this.subjectSeenAt??-Infinity)<=SUBJECT_LOSS_GRACE_SECONDS&&!globalThis.__WP14_NO_SUBJECT_GRACE;  // switch: SIM A/B only
    const since=obs.combatProfile?.solver!=='secondary_surface'||previous?.id===this.lastSubject?
      this.subjectSince:-Infinity;
    const choice=brieflyLost?{focus:this.lastSubject,switch:false,reason:'subject_briefly_unobserved_retained'}:
      chooseFocus(ranking,previous?.id??null,obs.now,since,{
        yields,secondaryRangeKm:obs.secondaryRangeKm,
        productive:prior?.score>0&&prior.rangeKm<=obs.secondaryRangeKm,
        currentYield:prior?.score,challengerYield:yields.find(y=>y.id===ranking[0]?.id)?.score});
    const stability=!defense&&!finishing&&previous&&stableDistantView(choice,obs,reload);
    let selected=stability?previous.id:choice.focus??previous?.id;
    if(finishing)selected=this.finishing.id;
    const relation=this.crossfireFocus(obs,reachable,previous,estimates);
    const pending=this.pendingCrossfire;
    this.pendingCrossfire=null;
    const priorContact=estimates.get(previous?.id);
    const crossfire=relation&&!defenders.length&&ranking.some(r=>r.id===relation.id)&&
      ranking.some(r=>r.id===selected&&r.kind==='Battleship');
    if(crossfire&&previous&&relation.id!==previous.id&&finishing&&enterFinishing&&selected===previous.id&&
       !interruptsManeuver(obs)&&
       closingSalvo(priorContact,estimates.get(relation.id),reload)){
      const expiry=pending?.held===selected&&pending.threat===relation.id?pending.until:
        obs.now+priorContact.processingTime.nominal;
      if(obs.now<expiry)this.pendingCrossfire={held:selected,threat:relation.id,until:expiry};
    }
    if(crossfire&&!this.pendingCrossfire){
      selected=relation.id;
      if(relation.reason!=='crossfire_relation_unchanged')this.crossfireOwner=selected;
      if(finishing&&this.finishing.id!==selected){
        this.finishExit={id:this.finishing.id,at:obs.now};
        this.finishing=null;
        finishing=false;
      }
    }
    if(selected!==this.lastSubject)this.subjectSince=obs.now;
    this.lastSubject=selected;
    this.priorityReview={selected,reason:relation&&selected===relation.id?relation.reason:
      finishing?'finishing_current_target':stability?'steadier_distant_view_during_reload':choice.reason,
      ratio:choice.ratio??null,ranking:ranking.slice(0,6)};
    if(this.pendingCrossfire)this.priorityReview.closeOut={...this.pendingCrossfire,
      expectedSeconds:priorContact.processingTime.nominal,killGuaranteed:false};
    if(stability&&selected===previous.id)this.priorityReview.viewSensitivity=stability;
    if(available[0]?.id!==ranking[0]?.id&&selected===previous?.id&&!finishing&&!relation){
      const skipped=ranking.find(r=>r.id===available[0].id);
      this.priorityReview.opportunity={id:skipped.id,...skipped.finishDeferred};
      this.priorityReview.reason='retain_productive_target_before_late_finish';
    }
    const subject=reachable.find(e=>e.id===selected)||(brieflyLost?obs.enemies.find(e=>e.id===selected&&e.active):null)||
      (reachable.length?nearest(obs.own,reachable):null);
    if(subject?.visible!==false&&subject)this.lastFiringSubject=subject.id;
    const missing=this.searchContact?lastSeen[0]:lastSeen.length?nearest(obs.own,lastSeen):null;
    const fix=missing&&obs.searchFixes?.get(missing.id);
    let search=fix?{id:missing.id,x:fix.x,n:fix.n,reason:fix.reason}:missing;
    // The HUD proves a contested area, not the identity of its occupant.
    // Do not abandon first contact, a nearer fix or a viable weapon lane.
    if(!defense&&!visible.length&&search&&this.sunk.size&&this.source==='observed_capture_points'&&
       obs.searchAreas?.length&&obs.combatProfile?.solver==='secondary_surface'){
      const water=p=>this.waterKm?.(obs.own,p)??km(obs.own,p);
      const zones=obs.searchAreas.filter(p=>this.lanes.some(q=>km(p,q)<.01)&&
        km(obs.own,p)>1.5&&Number.isFinite(water(p)));
      const next=zones.sort((a,b)=>water(a)-water(b))[0];
      if(next?.reason==='later_enemy_capture'){
        const covered=knownRemainder&&missing&&missing.uncertainty>=km(obs.own,missing)&&
          (obs.allies||[]).some(a=>a.active!==false&&km(a,missing)<Math.min(km(obs.own,missing),next.radius*1.5));
        if(covered)search=next;
      }else if(next&&water(next)<water(search))search=next;
    }
    const advanceTarget=(this.visited||resolved)&&local.length?nearest(obs.own,local):null;
    const approach=this.approach(obs.own,resolve);
    const courseContacts=reachable.filter(affectsCourse);
    const courseSubject=subject&&affectsCourse(subject)?subject:
      courseContacts.length?nearest(obs.own,courseContacts):null;
    this.nextEngagement=planNextEngagement(obs,reachable,subject,yields,this.healthTracks,
      this.nextEngagement,new Set(obs.confirmedRemovedIds||[]));
    const seekCoverExit=obscured.filter(affectsCourse);
    const blockedApproach=!courseSubject&&seekCoverExit.length?nearest(obs.own,seekCoverExit):null;
    const returning=defense?.returning;
    if(!!returning!==!!this.returningHome){
      this.progress=null;
      this.recovery=null;
      this.returningHome=!!returning;
    }
    const hint=defense?null:this.carrierSearchPoint(obs,account,visible,remembered);
    const nextSearch=hint?hint.owner+'/'+hint.at:null;
    if(this.flightSearch!==nextSearch){
      this.progress=null;this.recovery=null;this.flightSearch=nextSearch;
    }
    const destination=returning?defense.home:courseSubject||blockedApproach||hint||search||advanceTarget||approach;
    const objective=this.reviewProgress(hint||this.searchContact?{...obs,previousWaypoint:null}:obs,courseSubject,destination,transfer,account,alternative,
      !!search&&destination===search);
    const goal=returning?'return_to_home_base':objective.recovery?(courseSubject?'establish_firing_position':'change_approach_waypoint'):courseSubject?'engage_current_line':hint?'search_carrier_flights':blockedApproach?'establish_firing_position':search?'search_current_line':transfer?'transfer_to_remaining_line':'advance_current_line';
    return {phase:objective.phase,task:goal,account,progress:objective.progress,goal,label:anchor.label,source:this.source,anchor:{...anchor},approach:{x:approach.x,n:approach.n},transfer,
      ...(search?.reason&&destination===search&&!objective.recovery?
        {searchEvidence:{reason:search.reason,weaponReleaseAuthorized:false}}:{}),
      searchContact:destination===search&&search?.weaponReleaseAuthorized===false&&search.id==null?null:this.searchContact,carrierSearch:hint,courseSubject:courseSubject?.id??null,fireWhileTransiting:!!subject&&!courseSubject,
      localIds:local.map(e=>e.id),neighborContacts:neighbors.map(e=>e.id),engagementSubject:subject?.id??null,targetPriority:this.priorityReview,
      yieldWindowSeconds:window,estimatedTargetYields:yields,
      ...(this.nextEngagement?{nextEngagement:{...this.nextEngagement}}:{}),
      finishingTarget:finishing?{id:this.finishing.id,reason:arcGap&&!supported?'temporary_arc_gap':'remaining_health_within_output_window',
        ownWindowCapacity:this.finishing.capacity,
        killGuaranteed:false,ownDamageAttribution:false,
        temporary_arc_loss_does_not_cancel:true,stalledAfterSeconds:window*2,
        interruptedBy:'confirmed_removal_lost_effective_access_or_urgent_relationship_threat'}:null,
      blockedContacts:obscured.map(e=>e.id),blockedApproach:blockedApproach?.id??null,
      rememberedIds:lastSeen.map(e=>e.id),fireCandidates:reachable.map(e=>e.id),
      homeDefense:defense,
      destination:{point:!returning&&objective.recovery?.point||{x:destination.x,n:destination.n},goal,sourceTarget:destination.id??null}};
  }
}
module.exports={EngagementLine,stableDistantView,closingSalvo,planNextEngagement,SUBJECT_LOSS_GRACE_SECONDS,openingOpportunity};
