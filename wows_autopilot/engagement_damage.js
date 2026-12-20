/* Offline effective-damage assumptions, not measured WoWS damage or kill probabilities.
   No client, filesystem, network or native-input dependencies. Positions are game km;
   speeds are displayed knots and times are game seconds, using the project's map scale. */
const K=.0026854;
const rad=x=>x*Math.PI/180,deg=x=>x*180/Math.PI;
const clamp=(x,a,b)=>Math.max(a,Math.min(b,x));
const signed=x=>((x+180)%360+360)%360-180;
const velocity=s=>({x:Math.sin(rad(s.h))*s.speed*K,n:Math.cos(rad(s.h))*s.speed*K});
const DEFAULT_ASSUMPTIONS=Object.freeze({
  id:'offline_effective_damage_v1',calibrated:false,referenceRangeKm:7,
  torpedoConcernRangeKm:7,closeDangerRangeKm:3,secondaryRangeKm:12.5,mainRangeKm:16,
  mainReloadSeconds:27,assumedFlightSecondsPerKm:.7,horizonSeconds:240,reactionReserveSeconds:8,
  uncertaintyFactors:{optimistic:1.6,nominal:1,conservative:.4},
  /* Effective HP loss after all accuracy/penetration effects, per side, one allocated
     secondary target. Fire/flooding, heals, saturation and torpedo launches omitted. */
  secondaryDps:{Destroyer:140,Cruiser:170,Battleship:200,AirCarrier:180,Submarine:60},
  /* Expected effective HP per eight-barrel salvo at 7 km. Class/aspect preferences
     are deliberately broad; these numbers are experimental knobs, never ship facts. */
  mainSalvo:{
    Destroyer:{AP:{end:1500,side:2000},HE:{end:4500,side:6000}},
    Cruiser:{AP:{end:4500,side:11000},HE:{end:4000,side:6500}},
    Battleship:{AP:{end:3500,side:14000},HE:{end:5000,side:7500}},
    AirCarrier:{AP:{end:5000,side:13000},HE:{end:6000,side:9000}},
    Submarine:{AP:{end:300,side:600},HE:{end:1500,side:2200}}
  }
});
function assumptionSet(override={}){
  const a={...DEFAULT_ASSUMPTIONS,...override,
    uncertaintyFactors:{...DEFAULT_ASSUMPTIONS.uncertaintyFactors,...override.uncertaintyFactors},
    secondaryDps:{...DEFAULT_ASSUMPTIONS.secondaryDps,...override.secondaryDps},
    mainSalvo:{...DEFAULT_ASSUMPTIONS.mainSalvo,...override.mainSalvo}};
  for(const key of ['referenceRangeKm','torpedoConcernRangeKm','closeDangerRangeKm','secondaryRangeKm','mainRangeKm','mainReloadSeconds','horizonSeconds'])
    if(!Number.isFinite(a[key])||a[key]<=0)throw Error('positive assumption '+key+' required');
  if(!Number.isFinite(a.reactionReserveSeconds)||a.reactionReserveSeconds<0)throw Error('nonnegative reaction reserve required');
  if(!Number.isFinite(a.assumedFlightSecondsPerKm)||a.assumedFlightSecondsPerKm<0)throw Error('nonnegative assumed projectile flight coefficient required');
  for(const value of Object.values(a.uncertaintyFactors))if(!Number.isFinite(value)||value<=0)throw Error('positive uncertainty factors required');
  if(a.uncertaintyFactors.conservative>a.uncertaintyFactors.nominal||a.uncertaintyFactors.nominal>a.uncertaintyFactors.optimistic)throw Error('ordered damage uncertainty factors required');
  return a;
}
function absoluteHealth(enemy){
  // An explicitly present unknown/nonpositive observation must not fall back to
  // an older percentage. Zero is not itself a confirmed-removal event here.
  if(Object.hasOwn(enemy,'hpAbsolute'))return Number.isFinite(enemy.hpAbsolute)&&enemy.hpAbsolute>0?enemy.hpAbsolute:null;
  const base=enemy.profile?.binding?.baseHealth??enemy.baseHealth;
  const fraction=Object.hasOwn(enemy,'healthFraction')?enemy.healthFraction:(Number.isFinite(enemy.hp)?enemy.hp/100:null);
  return Number.isFinite(base)&&base>0&&Number.isFinite(fraction)&&fraction>0&&fraction<=1?base*fraction:null;
}
function motionGeometry(own,enemy,dangerRangeKm=3){
  for(const [label,ship]of [['own',own],['enemy',enemy]])for(const key of ['x','n','h','speed'])
    if(!Number.isFinite(ship[key]))throw Error('finite '+label+' '+key+' required');
  const r={x:enemy.x-own.x,n:enemy.n-own.n},range=Math.hypot(r.x,r.n);
  const vo=velocity(own),ve=velocity(enemy),v={x:ve.x-vo.x,n:ve.n-vo.n};
  const dot=r.x*v.x+r.n*v.n,v2=v.x*v.x+v.n*v.n;
  const closing=range>1e-9?-dot/range:0;
  const enemyToward=range>1e-9?-(r.x*ve.x+r.n*ve.n)/range:0;
  const ownToward=range>1e-9?(r.x*vo.x+r.n*vo.n)/range:0;
  const enemyBowAngle=Math.abs(signed(deg(Math.atan2(-r.x,-r.n))-enemy.h));
  const ownBearing=signed(deg(Math.atan2(r.x,r.n))-own.h);
  const cpaTime=v2>1e-12?Math.max(0,-dot/v2):0;
  const cpaRange=Math.hypot(r.x+v.x*cpaTime,r.n+v.n*cpaTime);
  let entry=null;
  if(range<=dangerRangeKm)entry=0;
  else if(v2>1e-12){
    const disc=dot*dot-v2*(range*range-dangerRangeKm*dangerRangeKm);
    if(disc>=0){const t=(-dot-Math.sqrt(disc))/v2;if(t>=0)entry=t;}
  }
  const moving=Math.abs(enemy.speed)>=2;
  let orientation=enemyBowAngle<45?'bow_toward':enemyBowAngle>135?'stern_toward':'crossing';
  if(moving&&enemyToward<-.005)orientation=closing<-.003?'withdrawing_and_separating':'withdrawing_but_being_pursued';
  else if(moving&&enemyToward>.005)orientation='approaching_course';
  return {rangeKm:range,closingKmPerSecond:closing,enemyApproachKmPerSecond:enemyToward,
    ownApproachKmPerSecond:ownToward,enemyBowAngleDeg:enemyBowAngle,ownRelativeBearingDeg:ownBearing,
    orientation,timeToDangerSeconds:entry,closestApproachSeconds:cpaTime,closestApproachKm:cpaRange,
    forecast:'constant_current_velocity_only',torpedoArrivalModelled:false};
}
function relationshipForecast(own,enemy,options={},geometry=null){
  const g=geometry||motionGeometry(own,enemy);
  const known=enemy.visible!==false&&enemy.active!==false&&g.rangeKm>1e-6;
  const initialRelative=g.ownRelativeBearingDeg;
  const side=[-1,1].includes(options.committedSide)?options.committedSide:
    Math.abs(initialRelative)>5&&Math.abs(initialRelative)<175?Math.sign(initialRelative):null;
  const sideFits=relative=>side===null||Math.abs(relative)<=5||Math.abs(relative)>=175||Math.sign(relative)===side;
  const ownAway=g.ownApproachKmPerSecond<-.005,ownToward=g.ownApproachKmPerSecond>.005;
  const enemyToward=g.enemyApproachKmPerSecond>.005,enemyAway=g.enemyApproachKmPerSecond<-.005;
  const kiting=known&&Math.abs(initialRelative)>=115&&Math.abs(initialRelative)<=165&&ownAway&&enemyToward&&sideFits(initialRelative);
  const pursuing=known&&Math.abs(initialRelative)<=65&&ownToward&&enemyAway&&sideFits(initialRelative);
  const engagementRelation=!known?'uncertain':kiting?'own_kiting_target_pursuing':pursuing?'own_pursuing_withdrawing_target':
    ownToward&&enemyToward&&Math.abs(initialRelative)<=65&&g.enemyBowAngleDeg<=65?'head_on_closure':'flank_crossing';
  const horizon=Number.isFinite(options.relationshipForecastHorizonSeconds)?clamp(options.relationshipForecastHorizonSeconds,1,180):90;
  const exposureAngle=Number.isFinite(options.broadsideExposureAxisDeg)?clamp(options.broadsideExposureAxisDeg,45,89):65;
  const collisionRange=Number.isFinite(options.relationshipCollisionRangeKm)?Math.max(.05,options.relationshipCollisionRangeKm):.65;
  const minArc=options.mainArcMinDeg??options.mainFiringArc?.minAbsDeg;
  const maxArc=options.mainArcMaxDeg??options.mainFiringArc?.maxAbsDeg;
  const explicitArc=Number.isFinite(minArc)&&Number.isFinite(maxArc)&&minArc>=0&&maxArc<=180&&minArc<maxArc;
  let time=null,reason=null;
  if(known){
    const vo=velocity(own),ve=velocity(enemy),r={x:enemy.x-own.x,n:enemy.n-own.n},v={x:ve.x-vo.x,n:ve.n-vo.n};
    const invalidAt=t=>{
      const x=r.x+v.x*t,n=r.n+v.n*t,range=Math.hypot(x,n);
      if(range<=collisionRange)return 'near_collision_on_current_courses';
      const relative=signed(deg(Math.atan2(x,n))-own.h),abs=Math.abs(relative),axis=Math.min(abs,180-abs);
      if(!sideFits(relative))return 'committed_firing_side_crossed';
      if(axis>=exposureAngle)return 'broadside_exposure_on_current_course';
      if(explicitArc&&(abs<minArc||abs>maxArc))return 'configured_main_firing_arc_lost';
      return null;
    };
    let previous=0;
    for(let t=0;t<=horizon+1e-9;t+=.5){
      const at=Math.min(t,horizon),failure=invalidAt(at);
      if(failure){
        let lo=previous,hi=at;
        for(let i=0;i<12&&hi>lo;i++){const mid=(lo+hi)/2;if(invalidAt(mid))hi=mid;else lo=mid;}
        time=hi;reason=invalidAt(hi)||failure;break;
      }
      previous=at;
    }
  }
  return {engagementRelation,kitingCompatible:kiting,pursuitCompatible:pursuing,
    canSustainKiting:kiting&&known&&time===null,canSustainPursuit:pursuing&&known&&time===null,
    committedSide:side,timeToRelationshipBreakSeconds:time,relationshipBreakReason:reason,
    relationshipForecastKnown:known,relationshipForecastHorizonSeconds:horizon,
    relationshipMaintainedWithinHorizon:known?time===null:null,
    relationshipForecastBasis:'current_headings_and_velocities_frozen_no_future_observations',
    relationshipThresholds:{broadsideAxisDeg:exposureAngle,collisionRangeKm:collisionRange,mainFiringArc:explicitArc?{minAbsDeg:minArc,maxAbsDeg:maxArc}:null},
    relationshipIs:'joint_posture_and_sector_continuation_not_torpedo_arrival_or_global_safety'};
}
function distanceMultiplier(range,a){
  // Live 2026-12-09 (battle 3): the former .45 floor froze the accuracy decay beyond 12.7 km, so an
  // Edinburgh at 15.7 km looked as easy to kill as one at 12.7 and outranked the closing ships in
  // front for ~45 s. The linear decay now continues to the edge of main range (16 km -> .29).
  return clamp(1+.55*(a.referenceRangeKm-range)/a.referenceRangeKm,.2,1.5);
}
function killTime(hp,dps,salvo,first,reload,horizon){
  if(hp===null)return null;
  if(!(dps>0)&&!(salvo>0&&first!==null))return null;
  if(!(salvo>0&&first!==null))return hp/dps<=horizon?hp/dps:null;
  let remaining=hp,last=0;
  for(let shot=first;shot<=horizon;shot+=reload){
    if(dps>0&&remaining/dps<=shot-last)return last+remaining/dps;
    remaining-=dps*(shot-last)+salvo;
    if(remaining<=0)return shot;
    last=shot;
  }
  return dps>0&&last+remaining/dps<=horizon?last+remaining/dps:null;
}
// Counterfactual damage arriving before our next maneuvering decision.
// Only fired groups and allocated secondary mounts contribute. This is a
// target preference, never a removal, a reload receipt or a safety waiver.
function finishBudget(enemy,seconds,assumptions={}){
  const hp=absoluteHealth(enemy),kind=enemy.kind??enemy.profile?.binding?.kind;
  if(!(hp>0&&seconds>0)||!enemy.active||enemy.visible===false)return null;
  const dps=(assumptions.secondaryDps?.[kind]??DEFAULT_ASSUMPTIONS.secondaryDps[kind]??0)*
    (assumptions.nominalScale?.secondary??1);
  const rangeModel=assumptions.referenceRangeKm?assumptions:DEFAULT_ASSUMPTIONS;
  const impacts=[],support=[];
  let deadline=seconds;
  return {
    restrict(at){deadline=Math.min(deadline,at);},
    salvo(at,damage){
      if(at<=deadline&&damage>0)impacts.push({at,damage});
    },
    support(at,km,fractionSeconds){
      if(at<=deadline&&fractionSeconds>0)support.push(at,fractionSeconds*dps*distanceMultiplier(km,rangeModel));
    },
    result(){
      // The reserve boundary is the present rollout step. Main salvos
      // can still be in flight at that step, including staggered groups.
      let main=0,secondary=0;
      for(const p of impacts)if(p.at<=deadline)main+=p.damage;
      for(let i=0;i<support.length;i+=2)if(support[i]<=deadline)secondary+=support[i+1];
      return {id:enemy.id,hp,deadline,main,secondary,coverage:(main+secondary)/hp,
        killGuaranteed:false};
    }
  };
}

function damageEstimate(own,enemy,options={},geometry=null){
  const a=assumptionSet(options.assumptions),g=geometry||motionGeometry(own,enemy,a.closeDangerRangeKm);
  const hp=absoluteHealth(enemy),kind=enemy.kind??enemy.profile?.binding?.kind;
  const table=a.mainSalvo[kind],visible=enemy.visible!==false&&enemy.active!==false;
  const secondaryShare=clamp(Number.isFinite(options.secondaryAllocation)?options.secondaryAllocation:0,0,1);
  const fraction=clamp(Number.isFinite(options.mainBarrelFraction)?options.mainBarrelFraction:0,0,1);
  const explicitFlight=Number.isFinite(options.projectileFlightSeconds)&&options.projectileFlightSeconds>=0;
  const flight=explicitFlight?options.projectileFlightSeconds:g.rangeKm*a.assumedFlightSecondsPerKm;
  const first=Number.isFinite(options.mainFirstReadySeconds)&&options.mainFirstReadySeconds>=0?
    options.mainFirstReadySeconds+flight:null;
  const secondaryEnabled=visible&&options.secondaryInArc===true&&g.rangeKm<=a.secondaryRangeKm&&secondaryShare>0;
  const mainEnabled=visible&&options.mainInArc===true&&g.rangeKm<=a.mainRangeKm&&fraction>0&&first!==null&&!!table;
  const rangeFactor=distanceMultiplier(g.rangeKm,a);
  const aspect=clamp((Math.min(g.enemyBowAngleDeg,180-g.enemyBowAngleDeg)-20)/60,0,1);
  const ammo=options.mainAmmo==='AP'||options.mainAmmo==='HE'?options.mainAmmo:'unknown';
  const alpha=type=>table?(table[type].end+(table[type].side-table[type].end)*aspect)*(a.nominalScale?.[type]??1):0;
  const low=ammo==='unknown'?Math.min(alpha('AP'),alpha('HE')):alpha(ammo);
  const high=ammo==='unknown'?Math.max(alpha('AP'),alpha('HE')):alpha(ammo);
  const dps=secondaryEnabled?(a.secondaryDps[kind]||0)*rangeFactor*secondaryShare*(a.nominalScale?.secondary??1):0;
  const main=mainEnabled?(low+high)/2*rangeFactor*fraction:0;
  const time={},cases={};
  for(const key of ['optimistic','nominal','conservative']){
    const factor=a.uncertaintyFactors[key],base=key==='optimistic'?high:key==='conservative'?low:(low+high)/2;
    const salvo=mainEnabled?base*rangeFactor*fraction*factor:0,secondaryDps=dps*factor;
    time[key]=killTime(hp,secondaryDps,salvo,first,a.mainReloadSeconds,a.horizonSeconds);
    cases[key]={secondaryDps,mainSalvoDamage:salvo};
  }
  const reasons=[];
  if(hp===null)reasons.push('absolute_target_health_unknown');
  if(!visible)reasons.push('target_not_currently_visible_and_active');
  if(!mainEnabled)reasons.push('main_unavailable_or_unconfirmed_arc_range_readiness');
  if(!secondaryEnabled)reasons.push('secondary_unallocated_or_unconfirmed_arc_range');
  if(ammo==='unknown')reasons.push('main_ammunition_unknown_interval_spans_AP_and_HE');
  return {assumptionId:a.id,calibrated:false,units:'effective_HP_and_game_seconds',targetHealth:hp,
    rangeMultiplier:rangeFactor,mainAmmo:ammo,mainEnabled,secondaryEnabled,
    secondaryAllocation:secondaryShare,mainFirstImpactSeconds:mainEnabled?first:null,
    projectileFlightSeconds:flight,projectileFlightSource:explicitFlight?'caller_provided':'uncalibrated_distance_scaled_assumption',
    nominalSecondaryDps:dps,nominalMainSalvoDamage:main,nominalMainAverageDps:main/a.mainReloadSeconds,
    processingTime:time,processingTimeStatus:Object.fromEntries(Object.entries(time).map(([k,v])=>[k,v!==null?'conditional_estimate':hp===null?'unknown_health':!mainEnabled&&!secondaryEnabled?'no_confirmed_fire_access':'beyond_model_horizon'])),
    cases,horizonSeconds:a.horizonSeconds,unresolved:reasons,
    conditionalOn:'current_range_aspect_and_fire_access_remaining_available',
    omissions:['enemy_maneuvers','damage_saturation','healing','fire_and_flooding','torpedo_launch_and_travel','terrain_and_smoke'],
    killGuaranteed:false,weaponReleaseAuthorized:false};
}
function threatAssessment(own,enemy,options={}){
  const a=assumptionSet(options.assumptions),g=motionGeometry(own,enemy,a.closeDangerRangeKm);
  const kind=enemy.kind??enemy.profile?.binding?.kind;
  const torpedo=enemy.profile?.torpedoCapable===true||enemy.torpedoCapable===true;
  const small=kind==='Destroyer'||kind==='Cruiser'||kind==='Submarine';
  // Distance marks a potential interaction zone. It does not tell us who is
  // pursuing whom, whether an opponent can be removed, or what speed to use.
  const potential=enemy.active!==false&&torpedo&&small&&g.rangeKm<=a.torpedoConcernRangeKm;
  const screened=potential&&enemy.visible!==false&&options.directTorpedoScreened===true;
  const closeTorpedo=potential&&!screened;
  const knownMotion=enemy.visible!==false&&enemy.active!==false;
  const enemyApproaching=g.enemyApproachKmPerSecond>.005;
  const enemyDeparting=g.enemyApproachKmPerSecond<-.005;
  const ownApproaching=g.ownApproachKmPerSecond>.005;
  const closing=g.closingKmPerSecond>.003;
  let relation='crossing_or_parallel';
  if(!knownMotion)relation='unobserved_motion_uncertain';
  else if(enemyApproaching)relation=closing?'enemy_approaching_and_closing':'enemy_approaching_but_separating';
  else if(enemyDeparting)relation=ownApproaching&&closing?'own_chasing_withdrawing_enemy':'enemy_withdrawing';
  else if(ownApproaching&&closing)relation='own_approach_to_nonclosing_enemy';
  else if(Math.abs(enemy.speed)<2&&Math.abs(own.speed)<2)relation='low_motion_or_stationary';
  const damage=damageEstimate(own,enemy,options,g),conservative=damage.processingTime.conservative;
  const budget=g.timeToDangerSeconds;
  const insideReference=g.rangeKm<=a.closeDangerRangeKm;
  // Once already inside the reference circle, time-to-entry=0 no longer offers
  // a useful processing window. Unknown does not mean impossible or evade.
  let manageable=null;
  if(knownMotion&&budget!==null&&budget>0){
    if(conservative!==null)manageable=conservative+a.reactionReserveSeconds<budget;
    else if(damage.processingTimeStatus.conservative==='beyond_model_horizon'&&budget<=damage.horizonSeconds+a.reactionReserveSeconds)manageable=false;
  }
  const enemyInitiatedApproach=knownMotion&&enemyApproaching&&closing;
  const joint=relationshipForecast(own,enemy,options,g),breakTime=joint.timeToRelationshipBreakSeconds;
  let manageableRelationship=null;
  if(joint.relationshipForecastKnown&&breakTime!==null){
    if(conservative!==null)manageableRelationship=conservative+a.reactionReserveSeconds<breakTime;
    else if(damage.processingTimeStatus.conservative==='beyond_model_horizon'&&breakTime<=damage.horizonSeconds+a.reactionReserveSeconds)manageableRelationship=false;
  }
  const effective=!closeTorpedo?false:!joint.relationshipForecastKnown?null:
    breakTime===null?false:manageableRelationship===null?null:!manageableRelationship;
  let level='normal',priority=0;
  if(closeTorpedo){
    level=effective===true?'extreme':effective===null?'uncertain':'elevated';
    priority=effective===true?3:1;
  }
  const remaining=!knownMotion||budget===null||budget<=0||conservative===null?null:budget-conservative-a.reactionReserveSeconds;
  const uncertainty=[];
  if(!knownMotion)uncertainty.push('current_motion_unobserved');
  if(insideReference)uncertainty.push('already_inside_reference_circle_entry_budget_not_applicable');
  if(damage.targetHealth===null)uncertainty.push('target_health_unknown');
  if(conservative===null)uncertainty.push('processing_duration_not_resolved_within_model');
  if(budget===null)uncertainty.push('no_current_straight_line_reference_circle_entry');
  const implication=joint.canSustainKiting?'continue_kiting_with_committed_sector':
    joint.canSustainPursuit?'pursuit_speed_may_remain_high_subject_to_global_geometry_and_torpedoes':
    effective===true?'adjust_course_sector_or_speed_before_relationship_breaks':
    manageableRelationship===true?'continue_engagement_while_monitoring_processing_margin':
    effective===null?'resolve_approach_uncertainty_without_distance_only_forced_evasion':'continue_contextual_assessment';
  return {...g,kind,torpedoCapable:torpedo,concernRangeKm:a.torpedoConcernRangeKm,
    relation,enemyInitiatedApproach,...joint,
    pursuitIs:'relationship_permission_not_a_safe_route_or_speed_order',
    closeDangerRangeKm:a.closeDangerRangeKm,closeTorpedoThreat:closeTorpedo,potentialTorpedoInteraction:potential,
    ...(screened?{directTorpedoScreened:true}:{}),
    effectiveApproachThreat:effective,manageableBeforeDanger:manageable,
    manageableBeforeRelationshipBreak:manageableRelationship,
    relationshipProcessingMarginSeconds:breakTime===null||conservative===null?null:breakTime-conservative-a.reactionReserveSeconds,
    threatLevel:level,priority,damage,processingTime:damage.processingTime,
    canClearBeforeDanger:manageable,processingMarginSeconds:remaining,uncertainty,
    reactionReserveSeconds:a.reactionReserveSeconds,
    tacticalImplication:implication,automaticEvasionRequired:false,
    dangerIs:'policy_distance_envelope_not_torpedo_launch_or_impact_time',
    killBeforeThreatGuaranteed:false,execute:false};
}
/* A caller allocating one side to multiple enemies must share that side's budget.
   This validator prevents each target from receiving a fictitious full bank. */
function validateSecondaryAllocations(allocations){
  const sums=new Map();
  for(const a of allocations){
    if(![-1,1].includes(a.side)||!Number.isFinite(a.share)||a.share<0||a.share>1)throw Error('valid side and allocation share required');
    sums.set(a.side,(sums.get(a.side)||0)+a.share);
  }
  if([...sums.values()].some(n=>n>1+1e-9))throw Error('secondary bank allocation exceeds one per side');
  return true;
}
module.exports={K,finishBudget,DEFAULT_ASSUMPTIONS,assumptionSet,absoluteHealth,motionGeometry,relationshipForecast,damageEstimate,threatAssessment,validateSecondaryAllocations};
