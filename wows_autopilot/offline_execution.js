/* Pure offline actuator: no OS, client, filesystem, network or native input.
   It consumes a renewed global intent and current observations, maintains actual
   applied controls and mount state, and emits hypothetical fire events. The
   environment alone owns health changes, projectile impacts and victory. */
const {create}=require('./board_planner.js');
const {seedBank,canBear,destination,bearing,distance,signed,inCommittedSector,salvoReadiness}=require('./sustained_tactics.js');
const {damageEstimate}=require('./engagement_damage.js');
const EPS=1e-8,K=.0026854,clone=x=>structuredClone(x),rad=x=>x*Math.PI/180;
const clamp=(v,a,b)=>Math.max(a,Math.min(b,v));
function finite(v,name){if(!Number.isFinite(v))throw Error('finite '+name+' required');return v;}
function control(value,lo,hi,name){if(!Number.isInteger(value)||value<lo||value>hi)throw Error('invalid '+name);return value;}
function eligible(e){return e&&e.visible===true&&(e.active===true||e.alive===true)&&e.active!==false&&e.alive!==false&&
  !['hpAbsolute','healthFraction','health','hp'].some(k=>Number.isFinite(e[k])&&e[k]<=0)&&
  e.friendly!==true&&e.own!==true&&e.enemy!==false;}
function predictCurrent(e,elapsed){
  const speed=Number.isFinite(e.speed)?e.speed:0,h=Number.isFinite(e.h)?e.h:0;
  return {...e,x:e.x+Math.sin(rad(h))*speed*K*elapsed,n:e.n+Math.cos(rad(h))*speed*K*elapsed};
}

class OfflineExecutor{
  constructor(model,options={}){
    if(!model?.mounts?.length)throw Error('main battery model required');
    if(typeof options.battleId!=='string'||!options.battleId)throw Error('battle identity required');
    this.model=clone(model);this.physics=create(this.model);this.battleId=options.battleId;
    this.clock=finite(options.now??0,'initial clock');
    this.own={...this.physics.initial(options.own),...clone(options.own)};
    for(const key of ['x','n','h','speed','rudder','yaw','power'])finite(this.own[key],'own '+key);
    this.applied=clone(options.applied||{gear:this.own.gear,rudder:Math.round(this.own.rudder*2)});
    control(this.applied.gear,-1,4,'applied gear');control(this.applied.rudder,-2,2,'applied rudder');
    this.own.gear=this.applied.gear;
    this.bank=clone(options.bank||seedBank(this.model,options.initialGunRelativeDegrees??0,this.clock));
    if(this.bank.length!==model.mounts.length)throw Error('complete mount bank required');
    this.bank.forEach((b,i)=>{
      finite(b.yaw,'mount yaw');finite(b.readyAt,'mount readiness');
      b.available=b.available!==false;b.reloadSeconds=b.reloadSeconds||model.mounts[i].reloadSeconds||27;
      if(!(b.reloadSeconds>0))throw Error('positive mount reload duration required');
    });
    this.mainRangeKm=finite(options.mainRangeKm??16,'main range');
    if(this.mainRangeKm<=0)throw Error('positive main range required');
    this.mainAmmo=options.mainAmmo||'AP';if(!['AP','HE'].includes(this.mainAmmo))throw Error('explicit AP or HE model required');
    this.maxLease=options.maxIntentLeaseSeconds??1.5;
    if(!(this.maxLease>0&&this.maxLease<=1.5))throw Error('intent lease must be at most 1.5 seconds');
    this.navigationInterval=finite(options.navigationIntervalSeconds??1,'navigation interval');
    if(this.navigationInterval<1)throw Error('navigation cadence cannot exceed one input per second');
    this.aimCadence=options.aimCadenceSeconds??.8;
    if(!(this.aimCadence>0))throw Error('positive aim cadence required');
    this.maneuverHold=finite(options.maneuverFireHoldSeconds??.65,'maneuver fire hold');
    if(this.maneuverHold<.65)throw Error('maneuver fire hold must be at least 0.65 seconds');
    this.maxSalvoWait=finite(options.maxSalvoWaitSeconds??2,'combined salvo wait');
    if(this.maxSalvoWait<0)throw Error('nonnegative combined salvo wait required');
    this.canFire=options.canFire||(()=>true);
    this.secondaryResolver=options.secondaryResolver||null;
    this.damageAssumptions=options.damageAssumptions;
    this.ammoSwitchPolicy=options.ammoSwitchPolicy||'reject';
    this.lastNavAt=-Infinity;this.lastStepSequence=-1;this.intent=null;this.aim=null;
    this.nextAimAt=this.clock+this.aimCadence;this.fireHoldUntil=this.clock;
    this.alive=true;this.lastHoldReason='no_intent';this.salvoSequence=0;
    this.lastStepMotion=null;
    this.stats={navigationInputs:0,aimUpdates:0,mainSalvos:0,mainBarrels:0,secondaryDamage:0,
      expiredSteps:0,targetChanges:0,ammoChanges:0,environmentConstraints:0,clientInputs:0};
  }
  validateObservation(observation){
    if(!observation||observation.battleId!==this.battleId)throw Error('observation battle identity mismatch');
    if(!Number.isInteger(observation.sequence)||observation.sequence<0)throw Error('ordered observation sequence required');
    finite(observation.now,'observation clock');
    if(Math.abs(observation.now-this.clock)>EPS)throw Error('observation must match actuator current clock');
    if(!Array.isArray(observation.enemies))throw Error('current enemy observations required');
    const ids=new Set();
    for(const e of observation.enemies){
      if(typeof e.id!=='string'||!e.id||ids.has(e.id))throw Error('unique string contact identities required');ids.add(e.id);
      if(e.visible===true){finite(e.x,'enemy east');finite(e.n,'enemy north');}
      if(e.observedAt!==undefined){finite(e.observedAt,'enemy observation clock');if(e.observedAt>observation.now+EPS)throw Error('future enemy observation rejected');}
    }
  }
  setIntent(intent,observation){
    this.validateObservation(observation);
    if(observation.sequence<this.lastStepSequence)throw Error('intent observation moved backwards');
    if(!intent||intent.battleId!==this.battleId||intent.sequence!==observation.sequence)throw Error('intent observation identity mismatch');
    finite(intent.issuedAt,'intent issue clock');finite(intent.expiresAt,'intent expiry');
    if(intent.issuedAt>this.clock+EPS||this.clock-intent.issuedAt>.75||intent.expiresAt<=this.clock||
      intent.expiresAt-intent.issuedAt>this.maxLease+EPS)throw Error('intent lease invalid or expired');
    if(intent.mainTargetId!==null&&(typeof intent.mainTargetId!=='string'||!intent.mainTargetId))throw Error('explicit main target or null required');
    if(intent.mainTargetId!==null&&![-1,1].includes(intent.firingSide))throw Error('committed main firing side required');
    if(intent.mainTargetId!==null&&!observation.enemies.some(e=>e.id===intent.mainTargetId&&eligible(e)))throw Error('main target is not a current visible enemy');
    if(!intent.navigation)throw Error('explicit navigation proposal required');
    control(intent.navigation.gear,-1,4,'desired gear');control(intent.navigation.rudder,-2,2,'desired rudder');
    const ammo=intent.mainAmmo||this.mainAmmo;
    if(!['AP','HE'].includes(ammo))throw Error('explicit AP or HE model required');
    if(ammo!==this.mainAmmo&&this.ammoSwitchPolicy!=='full_reload')throw Error('ammo change requires an explicit offline reload policy');
    const changed=!this.intent||intent.mainTargetId!==this.intent.mainTargetId||intent.firingSide!==this.intent.firingSide||ammo!==this.mainAmmo;
    if(this.intent&&intent.mainTargetId!==this.intent.mainTargetId)this.stats.targetChanges++;
    if(ammo!==this.mainAmmo){
      for(const b of this.bank)if(b.available)b.readyAt=Math.max(b.readyAt,this.clock+b.reloadSeconds);
      this.stats.ammoChanges++;this.mainAmmo=ammo;
    }
    if(changed){this.aim=null;this.nextAimAt=this.clock+this.aimCadence;}
    this.intent=clone({...intent,mainAmmo:ammo,allowMain:intent.allowMain===true});
    return {accepted:true,changed,expiresAt:intent.expiresAt,execute:false,weaponReleaseAuthorized:false};
  }
  validIntent(now){return !!this.intent&&this.alive&&now>=this.intent.issuedAt-EPS&&now<this.intent.expiresAt-EPS;}
  currentEnemies(observation,now){
    return observation.enemies.filter(e=>eligible(e)&&(e.observedAt===undefined||now-e.observedAt<=.75+EPS))
      .map(e=>predictCurrent(e,now-observation.now));
  }
  navigation(now,events){
    if(!this.validIntent(now)||now-this.lastNavAt<this.navigationInterval-EPS)return;
    const desired=this.intent.navigation,previous=clone(this.applied);let channel=null;
    // Same wire order as control_feedback.next_axis (live battle 4).
    const gearDiff=this.applied.gear!==desired.gear,rudderDiff=this.applied.rudder!==desired.rudder;
    const axis=gearDiff&&rudderDiff?(globalThis.__WP14_GEAR_FIRST||desired.gear<=0||this.applied.gear<=1?'gear':'rudder'):gearDiff?'gear':rudderDiff?'rudder':null;
    if(axis==='gear'){this.applied.gear+=Math.sign(desired.gear-this.applied.gear);channel='gear';}
    else if(axis==='rudder'){this.applied.rudder+=Math.sign(desired.rudder-this.applied.rudder);channel='rudder';}
    if(!channel)return;
    this.lastNavAt=now;this.fireHoldUntil=now+this.maneuverHold;this.aim=null;
    this.stats.navigationInputs++;
    events.push({kind:'navigation_applied',at:now,battleId:this.battleId,channel,previous,applied:clone(this.applied),desired:clone(desired),simulated:true});
  }
  train(target,dt){
    if(!target)return;
    const relative=signed(bearing(this.own,target)-this.own.h);
    if(!inCommittedSector(relative,this.intent.firingSide))return;
    this.bank.forEach((b,i)=>{
      if(!b.available)return;
      const goal=destination(this.model.mounts[i],relative,b.yaw),rate=this.model.mounts[i].rotationSpeedDegS||6;
      b.yaw+=clamp(goal-b.yaw,-rate*dt,rate*dt);
    });
  }
  prepareAim(observation,target,now){
    if(!target||!this.validIntent(now)||this.intent.allowMain!==true){this.aim=null;return;}
    if(now<this.nextAimAt-EPS)return;
    this.nextAimAt=now+this.aimCadence;this.stats.aimUpdates++;
    this.aim={battleId:this.battleId,targetId:target.id,sequence:observation.sequence,at:now,
      valid:this.canFire(this.own,target,'main')===true,model:'assumed_geometric_aim_no_camera_or_ballistic_solution_validation'};
  }
  mainFire(observation,target,now,events){
    const hold=reason=>{this.lastHoldReason=reason;};
    if(!this.validIntent(now))return hold('intent_expired_or_missing');
    if(!this.intent.allowMain)return hold('main_not_authorized_in_simulation');
    if(!target)return hold('target_not_currently_visible_and_alive');
    if(now<this.fireHoldUntil-EPS)return hold('maneuver_fire_hold');
    if(!this.aim||!this.aim.valid||this.aim.battleId!==this.battleId||this.aim.targetId!==target.id||now-this.aim.at>this.aimCadence+.15)
      return hold('fresh_geometric_aim_unavailable');
    // All release conditions are rechecked against this tick, independently
    // of the earlier periodic aim sample and the original strategic packet.
    if(!this.canFire(this.own,target,'main'))return hold('current_projectile_path_blocked');
    if(distance(this.own,target)>this.mainRangeKm)return hold('main_out_of_range');
    const relative=signed(bearing(this.own,target)-this.own.h);
    if(!inCommittedSector(relative,this.intent.firingSide))return hold('outside_committed_firing_side');
    const battery=salvoReadiness(this.model,this.bank,relative,now,this.maxSalvoWait);
    const {ready,barrels,arcBarrels}=battery;
    if(!arcBarrels)return hold('no_operational_mount_can_bear');
    if(barrels<Math.min(4,arcBarrels))return hold('insufficient_ready_aligned_barrels');
    if(battery.briefWait)return hold('brief_wait_for_combined_salvo');
    const estimate=damageEstimate(this.own,target,{mainAmmo:this.mainAmmo,mainInArc:true,mainFirstReadySeconds:0,
      mainBarrelFraction:barrels/8,secondaryInArc:false,secondaryAllocation:0,
      assumptions:{...this.damageAssumptions,mainRangeKm:this.mainRangeKm}});
    for(const i of ready)this.bank[i].readyAt=now+this.bank[i].reloadSeconds;
    this.salvoSequence++;this.stats.mainSalvos++;this.stats.mainBarrels+=barrels;this.lastHoldReason=null;
    events.push({kind:'main_salvo',id:this.battleId+'/salvo/'+this.salvoSequence,battleId:this.battleId,
      at:now,sourceSequence:observation.sequence,targetId:target.id,mountIds:ready.map(i=>this.model.mounts[i].id??i),mountIndices:ready,
      barrels,ammo:this.mainAmmo,arrivalAt:now+estimate.projectileFlightSeconds,assumedDamage:estimate.nominalMainSalvoDamage,
      rangeKm:distance(this.own,target),releaseOwn:clone(this.own),releaseTarget:clone(target),
      semantics:'all_current_ready_bearing_mounts_simulated_not_a_native_click',simulated:true,
      damageCalibrated:false,weaponReleaseAuthorized:false});
  }
  secondaryFire(observation,now,dt,events){
    if(!this.alive||!this.secondaryResolver)return;
    const enemies=this.currentEnemies(observation,now),seenMounts=new Set();
    const result=this.secondaryResolver({own:clone(this.own),enemies:clone(enemies),priorityId:this.validIntent(now)?this.intent.secondaryPriorityId:null,
      now,dt,canFire:(own,enemy)=>this.canFire(own,enemy,'secondary')===true});
    if(!Array.isArray(result?.allocations))throw Error('secondary resolver must return allocations');
    let fractionSum=0;
    for(const a of result.allocations){
      if(!Number.isFinite(a.fraction)||a.fraction<0||a.fraction>2+EPS||!Array.isArray(a.mountIds))throw Error('invalid secondary allocation');
      fractionSum+=a.fraction;
      for(const id of a.mountIds){if(seenMounts.has(id))throw Error('secondary physical mount allocated twice');seenMounts.add(id);}
    }
    if(fractionSum>2+EPS)throw Error('secondary allocation exceeds total two-side reference budget');
    for(const a of result.allocations){
      const target=enemies.find(e=>e.id===a.targetId);
      if(!target||!a.fraction||!this.canFire(this.own,target,'secondary'))continue;
      const estimate=damageEstimate(this.own,target,{mainInArc:false,secondaryInArc:true,secondaryAllocation:1,
        assumptions:this.damageAssumptions});
      const dps=estimate.nominalSecondaryDps*a.fraction,amount=dps*dt;if(!(amount>0))continue;
      this.stats.secondaryDamage+=amount;
      events.push({kind:'secondary_damage',at:now,battleId:this.battleId,sourceSequence:observation.sequence,
        targetId:target.id,assumedDamage:amount,dps,dt,fraction:a.fraction,mountIds:clone(a.mountIds),
        simulated:true,damageCalibrated:false,weaponReleaseAuthorized:false});
    }
  }
  step(observation,dt){
    this.validateObservation(observation);finite(dt,'step dt');
    if(!(dt>0&&dt<=.5))throw Error('step must be in (0, 0.5] seconds');
    if(observation.sequence<=this.lastStepSequence)throw Error('each execution step needs an advancing observation');
    this.lastStepSequence=observation.sequence;const events=[];
    if(observation.ownAlive===false){this.alive=false;this.aim=null;this.intent=null;}
    if(!this.validIntent(this.clock))this.stats.expiredSteps++;
    const end=this.clock+dt;this.lastStepMotion=[clone(this.own)];
    while(this.clock<end-EPS){
      const tick=Math.min(.1,end-this.clock),now=this.clock;
      const enemies=this.currentEnemies(observation,now),target=this.validIntent(now)?enemies.find(e=>e.id===this.intent.mainTargetId):null;
      this.navigation(now,events);this.prepareAim(observation,target,now);this.mainFire(observation,target,now,events);
      if(this.alive){this.train(target,tick);this.own=this.physics.step(this.own,this.applied.gear,this.applied.rudder,tick);}
      this.lastStepMotion.push(clone(this.own));
      this.clock=Math.min(end,this.clock+tick);
    }
    this.secondaryFire(observation,this.clock,dt,events);
    if(!this.validIntent(this.clock))this.lastHoldReason='intent_expired_or_missing';
    return {...this.snapshot(),events};
  }
  applyEnvironmentFeedback({ownConstraint=null,ownAlive=true,now=this.clock}={}){
    if(!Number.isFinite(now)||Math.abs(now-this.clock)>EPS)throw Error('environment feedback clock mismatch');
    if(ownAlive===false){this.alive=false;this.intent=null;this.aim=null;}
    if(!ownConstraint)return this.snapshot();
    const pose=ownConstraint.pose;
    if(!pose)throw Error('environment feedback pose required');
    finite(pose.x,'constrained east');finite(pose.n,'constrained north');
    const changed=['x','n','h','speed','yaw','power','rudder','gear'].some(key=>pose[key]!==undefined&&
      (!Number.isFinite(pose[key])||Math.abs(pose[key]-this.own[key])>EPS));
    // The environment may echo the unconstrained result every frame. That is
    // confirmation, not a new maneuver: it must not perpetually cancel aim.
    if(!ownConstraint.collision){
      if(changed)throw Error('noncollision feedback cannot rewrite physical state');
      return this.snapshot();
    }
    if(!changed)return this.snapshot();
    if(!this.lastStepMotion)throw Error('constrained pose requires a completed execution step');
    let closest=Infinity;
    for(let i=1;i<this.lastStepMotion.length;i++){
      const a=this.lastStepMotion[i-1],b=this.lastStepMotion[i],dx=b.x-a.x,dn=b.n-a.n,l2=dx*dx+dn*dn;
      const f=l2>1e-20?clamp(((pose.x-a.x)*dx+(pose.n-a.n)*dn)/l2,0,1):0;
      closest=Math.min(closest,Math.hypot(pose.x-a.x-dx*f,pose.n-a.n-dn*f));
    }
    if(closest>.002+EPS)throw Error('environment constraint cannot teleport outside the latest physical trajectory');
    const first=this.lastStepMotion[0],maxHeading=Math.max(...this.lastStepMotion.map(p=>Math.abs(signed(p.h-first.h))));
    if(pose.h!==undefined&&(finite(pose.h,'constrained heading')<0||pose.h>=360||Math.abs(signed(pose.h-first.h))>maxHeading+.5))
      throw Error('constrained heading outside the latest physical rotation');
    if(pose.speed!==undefined){
      finite(pose.speed,'constrained speed');
      const speeds=this.lastStepMotion.map(p=>p.speed);
      if(pose.speed<Math.min(0,...speeds)-EPS||pose.speed>Math.max(0,...speeds)+EPS)throw Error('environment constraint cannot add speed or reverse direction');
    }
    if(pose.gear!==undefined&&pose.gear!==this.applied.gear)throw Error('environment cannot rewrite applied telegraph');
    for(const key of ['yaw','power','rudder'])if(pose[key]!==undefined){
      finite(pose[key],'constrained '+key);
      const values=this.lastStepMotion.map(p=>p[key]);
      if(pose[key]<Math.min(0,...values)-EPS||pose[key]>Math.max(0,...values)+EPS)throw Error('environment cannot add '+key+' outside the current step envelope');
    }
    if(pose.rudder!==undefined&&Math.abs(pose.rudder)>1)throw Error('constrained rudder outside physical bounds');
    for(const key of ['x','n','h','speed','yaw','power','rudder'])if(pose[key]!==undefined)this.own[key]=pose[key];
    this.aim=null;this.fireHoldUntil=Math.max(this.fireHoldUntil,this.clock+this.maneuverHold);this.stats.environmentConstraints++;
    return this.snapshot();
  }
  snapshot(){
    const navigationWait=Math.max(0,this.lastNavAt+this.navigationInterval-this.clock);
    return {battleId:this.battleId,clock:this.clock,own:clone(this.own),bank:clone(this.bank),
      applied:{...clone(this.applied),navigationWait},navigationWait,
      lastNavigationAt:Number.isFinite(this.lastNavAt)?this.lastNavAt:null,nextNavigationAt:this.clock+navigationWait,
      alive:this.alive,intent:clone(this.intent),aim:clone(this.aim),status:{intentCurrent:this.validIntent(this.clock),
        mainHoldReason:this.lastHoldReason,secondaryBudgetAvailable:!!this.secondaryResolver,
        noFreshIntentKeepsAppliedControls:true},stats:clone(this.stats),execute:false,clientInputs:0,
      limits:['geometric aiming is assumed; no screen projection or mouse accuracy is validated',
        'synthetic salvo is not a claim that one native click fires the same mounts',
        'current target motion is extrapolated for at most one 0.5 second step',
        'damage and projectile impacts belong to the environment; no health is changed here']};
  }
}
module.exports={OfflineExecutor};
