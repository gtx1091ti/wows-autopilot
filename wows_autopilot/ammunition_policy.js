/* Offline ammunition choice under the declared effective-damage hypothesis.
   No live ammo binding, no client input, and no mutation of actual mount state.
   A changed opponent alone never reloads the guns. */
const {damageEstimate,absoluteHealth}=require('./engagement_damage.js');
const {bearing,distance,signed,canBear,destination,salvoReadiness,inCommittedSector}=require('./sustained_tactics.js');
const EPS=1e-7,clone=x=>structuredClone(x),clamp=(v,a,b)=>Math.max(a,Math.min(b,v));
const FACTORS={optimistic:1.6,nominal:1,conservative:.4};
function preferredAmmo(kind){return ['Destroyer','Submarine'].includes(kind)?'HE':['Battleship','Cruiser','AirCarrier','AircraftCarrier'].includes(kind)?'AP':null;}
function liveTarget(target){return target&&target.visible===true&&(target.active===true||target.alive===true)&&target.active!==false&&target.alive!==false&&target.friendly!==true;}
function bankKnown(model,bank){return Array.isArray(bank)&&bank.length===model.mounts.length&&bank.every(b=>
  typeof b.available==='boolean'&&Number.isFinite(b.yaw)&&Number.isFinite(b.readyAt)&&Number.isFinite(b.reloadSeconds)&&b.reloadSeconds>0);}
function nextSalvo(model,bank,relative,now,minimum,deadline,maxWait){
  const candidates=[minimum];
  for(let i=0;i<bank.length;i++){
    if(!bank[i].available||!canBear(model.mounts[i],relative))continue;
    const rate=model.mounts[i].rotationSpeedDegS||6,turn=Math.abs(destination(model.mounts[i],relative,bank[i].yaw)-bank[i].yaw)/rate;
    candidates.push(Math.max(minimum,now+turn,bank[i].readyAt));
  }
  for(const at of [...new Set(candidates)].sort((a,b)=>a-b)){
    if(at>deadline+EPS)continue;
    const projected=clone(bank),elapsed=Math.max(0,at-now);
    projected.forEach((b,i)=>{
      if(!b.available)return;
      const rate=model.mounts[i].rotationSpeedDegS||6,goal=destination(model.mounts[i],relative,b.yaw);
      b.yaw+=clamp(goal-b.yaw,-rate*elapsed,rate*elapsed);
    });
    const readiness=salvoReadiness(model,projected,relative,at,maxWait);
    if(readiness.canFire)return {at,projected,...readiness};
  }
  return null;
}
function processingTime(hp,secondaryDps,impacts,factor,horizon){
  if(!Number.isFinite(hp)||hp<=0)return null;
  let remaining=hp,last=0;
  for(const impact of impacts){
    if(impact.t>horizon)break;
    const continuous=secondaryDps*factor;
    if(continuous>0&&remaining/continuous<=impact.t-last)return last+remaining/continuous;
    remaining-=continuous*(impact.t-last)+impact.damage*factor;last=impact.t;
    if(remaining<=0)return impact.t;
  }
  const continuous=secondaryDps*factor;
  return continuous>0&&last+remaining/continuous<=horizon?last+remaining/continuous:null;
}
function estimateAmmo(input,ammo,model,options,changing){
  const {own,target,now}=input,relative=signed(bearing(own,target)-own.h),bank=clone(input.bank);
  if(changing)for(const b of bank)if(b.available)b.readyAt=Math.max(b.readyAt,now+b.reloadSeconds);
  const assumptions={...options.damageAssumptions,...input.damageAssumptions,
    mainRangeKm:input.mainRangeKm??options.mainRangeKm??16,
    secondaryRangeKm:input.secondaryRangeKm??options.secondaryRangeKm??12.5};
  const share=clamp(input.secondaryFraction??0,0,1);
  const base=damageEstimate(own,target,{mainAmmo:ammo,mainInArc:true,mainBarrelFraction:1,mainFirstReadySeconds:0,
    secondaryInArc:share>0,secondaryAllocation:share,assumptions,
    ...(Number.isFinite(input.projectileFlightSeconds)?{projectileFlightSeconds:input.projectileFlightSeconds}:{})});
  const horizon=base.horizonSeconds,deadline=now+horizon,impacts=[],shots=[];
  const pending=input.lastShot;
  if(pending&&pending.targetId===target.id&&(!pending.battleId||pending.battleId===input.battleId)&&
    Number.isFinite(pending.arrivalAt)&&pending.arrivalAt>now&&Number.isFinite(pending.assumedDamage)&&pending.assumedDamage>0)
    impacts.push({t:pending.arrivalAt-now,damage:pending.assumedDamage,source:'already_fired_hypothetical_salvo'});
  const initialAimWait=Math.max(0,input.aimReadyInSeconds??options.aimPreparationSeconds??.8);
  let cursor=now,earliest=now+initialAimWait;
  while(cursor<=deadline&&shots.length<128){
    const next=nextSalvo(model,bank,relative,cursor,earliest,deadline,options.maxSalvoWaitSeconds??2);
    if(!next)break;
    for(let i=0;i<bank.length;i++)bank[i]=next.projected[i];
    const damage=base.nominalMainSalvoDamage*next.barrels/Math.max(1,model.mounts.reduce((n,m)=>n+m.barrels,0)),arrival=next.at+base.projectileFlightSeconds;
    shots.push({releaseIn:next.at-now,impactIn:arrival-now,barrels:next.barrels,mountIndices:next.ready,assumedDamage:damage});
    if(damage>0)impacts.push({t:arrival-now,damage,source:'future_hypothetical_salvo'});
    for(const i of next.ready)bank[i].readyAt=next.at+bank[i].reloadSeconds;
    cursor=next.at;earliest=cursor+.001;
  }
  impacts.sort((a,b)=>a.t-b.t);
  const factors={...FACTORS,...assumptions.uncertaintyFactors},time={};
  for(const key of ['optimistic','nominal','conservative'])time[key]=processingTime(base.targetHealth,base.nominalSecondaryDps,impacts,factors[key],horizon);
  return {ammo,changing,firstReleaseSeconds:shots[0]?.releaseIn??null,firstImpactSeconds:shots[0]?.impactIn??null,
    processingTime:time,processingTimeStatus:Object.fromEntries(Object.entries(time).map(([k,t])=>[k,t===null?'beyond_model_horizon':'conditional_estimate'])),
    nominalSecondaryDps:base.nominalSecondaryDps,secondaryFraction:share,
    nominalMainDamageAtHorizon:impacts.filter(i=>i.t<=horizon).reduce((n,i)=>n+i.damage,0),
    shots,horizonSeconds:horizon,fullReloadCompleteAt:Math.max(now,...input.bank.filter(b=>b.available).map(b=>Math.max(b.readyAt,now+b.reloadSeconds))),
    calibrated:false,assumptionId:base.assumptionId,
    assumptions:'current target geometry and firing access frozen; future hull motion, accuracy, healing and saturation are not independently modelled'};
}
function gainBetween(keep,change,key){
  const a=keep.processingTime[key],b=change.processingTime[key];
  if(b===null)return null;
  if(a===null)return {seconds:Math.max(0,keep.horizonSeconds-b),relative:Math.max(0,(keep.horizonSeconds-b)/keep.horizonSeconds),lowerBound:true};
  return {seconds:a-b,relative:a>0?(a-b)/a:0,lowerBound:false};
}

function chooseAmmo(input,{model,state=null,...options}={}){
  if(!model?.mounts?.length)throw Error('main battery model required');
  if(!input||typeof input.battleId!=='string'||!input.battleId||!Number.isFinite(input.now))throw Error('current battle identity and clock required');
  const currentAmmo=input.currentAmmo||'AP';if(!['AP','HE'].includes(currentAmmo))throw Error('observed AP or HE ammo required');
  let nextState=state?.battleId===input.battleId?clone(state):{battleId:input.battleId,lastNow:input.now,lastAmmo:currentAmmo,holdUntil:input.now,pending:null};
  if(input.now<nextState.lastNow-EPS)throw Error('ammunition observations must not move backwards');
  const knownBank=bankKnown(model,input.bank);
  if(currentAmmo!==nextState.lastAmmo){
    // Confirm the actual observed switch. A mere suggestion does not pretend
    // that execution occurred or impose a fake reload on the physical bank.
    const observedReady=knownBank?Math.max(input.now,...input.bank.filter(b=>b.available).map(b=>b.readyAt)):input.now;
    const pending=nextState.pending?.ammo===currentAmmo?nextState.pending:null;
    nextState.holdUntil=Math.max(input.now,observedReady,pending?.fullReloadCompleteAt??input.now);
    nextState.pending=null;nextState.lastAmmo=currentAmmo;
  }
  nextState.lastNow=input.now;
  const result={ammo:currentAmmo,shouldSwitch:false,reason:null,holdUntil:nextState.holdUntil,comparison:null,
    nextState,calibrated:false,liveAmmoBindingVerified:false,execute:false,weaponReleaseAuthorized:false};
  const hold=reason=>({...result,reason});
  if(input.now<nextState.holdUntil-EPS)return hold('complete_observed_ammo_change_before_reconsidering');
  if(!liveTarget(input.target))return hold('no_current_visible_enemy_target');
  if(absoluteHealth(input.target)===null)return hold('target_health_unknown_or_nonpositive');
  if(!knownBank)return hold('mount_readiness_or_rotation_unknown');
  const kind=input.target.kind||input.target.profile?.binding?.kind,preferred=preferredAmmo(kind);
  if(!preferred)return hold('target_class_has_no_declared_ammo_policy');
  if(preferred===currentAmmo){nextState.pending=null;return hold('current_ammo_matches_class_preference');}
  for(const key of ['x','n','h','speed'])if(!Number.isFinite(input.own?.[key]))return hold('own_geometry_or_motion_unknown');
  for(const key of ['x','n','h','speed'])if(!Number.isFinite(input.target[key]))return hold('target_geometry_or_motion_unknown');
  if(input.secondaryFraction!==undefined&&(!Number.isFinite(input.secondaryFraction)||input.secondaryFraction<0||input.secondaryFraction>1))throw Error('single target secondary fraction must be in [0,1]');
  const relative=signed(bearing(input.own,input.target)-input.own.h),range=distance(input.own,input.target),mainRange=input.mainRangeKm??options.mainRangeKm??16;
  if(range>mainRange||input.mainPathAvailable===false)return hold('no_current_main_firing_access_for_comparison');
  if(input.firingSide!==undefined&&!inCommittedSector(relative,input.firingSide))return hold('target_outside_current_committed_sector');
  const readiness=salvoReadiness(model,input.bank,relative,input.now,options.maxSalvoWaitSeconds??2);
  if(!readiness.arcBarrels)return hold('no_operational_mount_can_bear');
  if(readiness.canFire||readiness.briefWait)return hold('fire_loaded_current_ammo_before_full_reload_change');
  const last=input.lastShot,hp=absoluteHealth(input.target);
  if(last&&last.targetId===input.target.id&&(!last.battleId||last.battleId===input.battleId)&&
    Number.isFinite(last.arrivalAt)&&last.arrivalAt>input.now&&last.assumedDamage>=hp)
    return hold('pending_current_salvo_may_finish_target');
  const keep=estimateAmmo(input,currentAmmo,model,options,false),change=estimateAmmo(input,preferred,model,options,true);
  const nominalGain=gainBetween(keep,change,'nominal'),conservativeGain=gainBetween(keep,change,'conservative');
  result.comparison={keep,change,nominalGain,conservativeGain,
    addedFirstImpactWaitSeconds:keep.firstImpactSeconds===null||change.firstImpactSeconds===null?null:change.firstImpactSeconds-keep.firstImpactSeconds,
    reloadPolicy:'full_reload_each_available_mount=max(existing_ready_at,now+mount_reload_seconds)'};
  const secondaryTime=Number.isFinite(input.secondaryClearTimeSeconds)&&input.secondaryClearTimeSeconds>=0?input.secondaryClearTimeSeconds:
    keep.nominalSecondaryDps>0?hp/keep.nominalSecondaryDps:null;
  if(secondaryTime!==null&&keep.firstImpactSeconds!==null&&secondaryTime<=keep.firstImpactSeconds)
    return hold('secondary_expected_to_clear_before_next_main_impact');
  const minSeconds=options.minimumGainSeconds??5,minRelative=options.minimumRelativeGain??.15;
  if(!Number.isFinite(minSeconds)||minSeconds<0||!Number.isFinite(minRelative)||minRelative<0||minRelative>1)
    throw Error('valid nonnegative processing-gain thresholds required');
  const gainEnough=nominalGain&&nominalGain.seconds>=minSeconds&&nominalGain.relative>=minRelative;
  // A nominal advantage that reverses under the same declared conservative
  // damage factor is not sufficient to spend another full reload.
  const conservativeHorizonAdvantage=keep.processingTime.conservative===null&&change.processingTime.conservative===null&&
    change.nominalMainDamageAtHorizon>=keep.nominalMainDamageAtHorizon*(1+minRelative)&&
    change.firstImpactSeconds!==null&&change.firstImpactSeconds<=change.horizonSeconds/2;
  result.comparison.conservativeHorizonDamageAdvantage=conservativeHorizonAdvantage;
  const conservativeNotWorse=conservativeGain&&conservativeGain.seconds>=0||conservativeHorizonAdvantage;
  if(!gainEnough||!conservativeNotWorse)return hold('full_reload_cost_not_repaid_by_clear_processing_gain');
  nextState.pending={ammo:preferred,proposedAt:input.now,targetId:input.target.id,fullReloadCompleteAt:change.fullReloadCompleteAt};
  return {...result,ammo:preferred,shouldSwitch:true,reason:'clear_processing_gain_after_full_reload_cost',
    proposedHoldUntil:change.fullReloadCompleteAt};
}
class AmmunitionPolicy{
  constructor(model,options={}){this.model=clone(model);this.options=clone(options);this.state=null;}
  chooseAmmo(input){const result=chooseAmmo(input,{model:this.model,state:this.state,...this.options});this.state=clone(result.nextState);return result;}
  reset(){this.state=null;}
}
module.exports={AmmunitionPolicy,chooseAmmo,estimateAmmo,preferredAmmo};
