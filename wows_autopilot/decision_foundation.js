/* Passive strategic/tactical proposal interface. No native input or client IO. */
// Every posture the planner can emit must be accepted here (live battle 9 stopped at 476 s: 'route' was emitted by
// the planner but rejected as an invalid commitment). tests/test_commitment_modes.cjs checks the two stay in step.
const fleet=require('./fleet_weapons.js');
const COMMITMENT_MODES=['track','heading','escape','route'];
const {SustainedPlanner,clone,bearing,signed,inCommittedSector}=require('./sustained_tactics.js');
const finite=(v,name)=>{if(typeof v!=='number'||!Number.isFinite(v))throw Error('finite '+name+' required');return v;};
const positive=(v,name)=>{finite(v,name);if(v<=0)throw Error('positive '+name+' required');return v;};
function bindProfile(catalog,parameterId,policy,referenceId=4074714928){
  const facts=catalog.ships[String(parameterId)],reference=catalog.ships[String(referenceId)];
  if(!facts||!reference)throw Error('unsupported ship model');
  if(facts.build!==catalog.build||reference.build!==catalog.build)throw Error('catalog build mismatch');
  if(!['Battleship','Cruiser','Destroyer','AirCarrier'].includes(facts.kind))throw Error('unsupported non-surface ship model');
  if(!policy?.source||!policy?.version)throw Error('named tactical policy assumptions required');
  const range=positive(policy.effectiveRangeKm,'effective or assumed range');
  const close=positive(policy.advantageRangeKm,'advantage range');
  const mainMultiplier=positive(policy.mainMultiplier??1,'main pressure multiplier');
  const brawl=finite(policy.closePressure,'close pressure');if(brawl<0)throw Error('negative close pressure');
  if(facts.batteries.torpedoes.length&&!policy.torpedoThreatBoundDeclared)throw Error('torpedo threat policy unresolved');
  // GameParams maxDist in native units. 450 on Schlieffen matches the live 13.5 km
  // circle at .03 km/unit. Enemy loadouts are unknown: take the longest listed variant.
  const torpedoRangeKm=Math.max(0,...facts.batteries.torpedoes.flatMap(b=>(b.mounts||[])
    .flatMap(m=>(m.ammo||[]).map(a=>Number.isFinite(a.range_raw)?a.range_raw*.03:0))));
  const mainAmmo=facts.batteries.artillery.flatMap(c=>c.mounts.flatMap(m=>m.ammo));
  const hulls=facts.hull_variants||[];
  const deckHeightM=hulls.length&&hulls.every(h=>Number.isFinite(h.deck_height_m)&&h.deck_height_m>0)?
    Math.min(...hulls.map(h=>h.deck_height_m)):null;
  const hasMainBattery=mainAmmo.length>0;
  const nominal=finite(facts.nominal_alpha_capacity_per_second_interval[1],'nominal alpha capacity')/
    positive(reference.nominal_alpha_capacity_per_second_interval[1],'reference alpha capacity');
  if(nominal<0)throw Error('negative nominal alpha capacity');
  return {main:hasMainBattery?Math.max(.1,Math.min(3,nominal*mainMultiplier)):0,brawl,closeRange:close,range,
    // The observation envelope also admits noisy measurements. It is not a cruise speed.
    baseSpeedKnots:Number.isFinite(facts.base_speed_knots)&&facts.base_speed_knots>0?facts.base_speed_knots:null,
    maxSpeed:positive(policy.speedUpperKnots,'speed upper bound'),maxTurn:positive(policy.turnRateUpperDegS,'turn-rate bound'),
    maxAcceleration:positive(policy.accelerationUpperKnotsS,'acceleration bound'),opportunity:1,
    torpedoCapable:facts.batteries.torpedoes.length>0,torpedoRangeKm:torpedoRangeKm||null,
    binding:{parameterId,build:catalog.build,sourceHash:facts.source_sha256,policySource:policy.source,policyVersion:policy.version,
      kind:facts.kind,deckHeightM,baseHealth:facts.base_health,
      maximumMainCaliberMm:Math.max(0,...mainAmmo.map(a=>(a.caliber_m||0)*1000)),
      mainBatteryAvailable:hasMainBattery,airThreatModelled:false,
      rangeRole:hasMainBattery?'main_battery_policy_bound':'secondary_or_declared_defensive_bound',
      nominalAlphaRatio:nominal,expectedDamageModelled:false,effectiveLoadoutKnown:facts.effective_loadout_known,
      torpedoVariantUnresolved:facts.torpedo_configuration_ambiguous}};
}
class DecisionFoundation{
  constructor(model,catalog){
    if(!require('./client_revision').calibrated(String(catalog.build),String(model.build)))throw Error('own model/catalog build mismatch');
    this.model=model;this.catalog=catalog;this.context=null;this.sequence=null;this.lastClock=null;this.memory=new Map();this.planner=null;this.mapSignature=null;
  }
  validateShipIdentity(packet){
    if(typeof packet.battleId!=='string'||!packet.battleId)throw Error('battle identity required');
    const ownId=packet.ownParameterId;
    if(!fleet.reviewed(ownId) && (this.model.ownParameterId!==ownId||
       this.model.sharedMotion?.identity?.ship_parameter_id!==ownId||
       this.model.mounts.length!==fleet.battery(ownId).main.length))
      throw Error('own Schlieffen model identity mismatch: missing bound fleet model');
    if(this.model.ownParameterId!=null&&this.model.ownParameterId!==ownId)
      throw Error('bound own ship identity mismatch');
    if(this.context===packet.battleId && this.ownParameterId!==packet.ownParameterId)
      throw Error('own ship identity changed within battle');
  }
  prepare(packet,now){
    finite(now,'now');if(packet.schema!==1||String(packet.build)!==String(this.catalog.build))throw Error('packet schema/build mismatch');
    this.validateShipIdentity(packet);
    if(!Number.isInteger(packet.sequence)||packet.sequence<0)throw Error('ordered sequence required');
    const clock=finite(packet.gameClock,'game clock');
    if(now-clock<0||now-clock>.75)throw Error('observation expired or future');
    if(packet.map?.frame!=='centered_east_north_km'||!packet.map.calibrationId)throw Error('calibrated map frame required');
    if(packet.units!=='km_degrees_knots_game_seconds')throw Error('explicit units required');
    const width=positive(packet.map.widthKm,'map width'),height=positive(packet.map.heightKm,'map height');
    const own=clone(packet.own);if(!own)throw Error('own observation required');
    if(this.model.sharedMotion){
      for(const key of ['enginePreviousGear','courseSlip','turnDrag'])finite(own[key],'shared own '+key);
      if(!Number.isInteger(own.enginePreviousGear)||own.enginePreviousGear< -1||own.enginePreviousGear>4||typeof own.cruising!=='boolean'||typeof own.down!=='boolean')throw Error('complete shared engine state required');
    }
    for(const key of ['x','n','h','speed','rudder','yaw','power'])finite(own[key],'own '+key);
    if(!Number.isInteger(own.gear)||own.gear< -1||own.gear>4)throw Error('own telegraph invalid');
    const yawLimit=this.model.combatProfile?.solver==='open_water_gunnery'?
        Math.max(10,1.25*180/Math.PI*.0026854*this.model.motion.propulsion.max_forward/this.model.motion.turning_radius_km):10;
    if(typeof own.down!=='boolean'||Math.abs(own.rudder)>1||Math.abs(own.yaw)>yawLimit||own.h<0||own.h>=360||Math.abs(own.speed)>70)throw Error('own motion state outside model envelope');
    if(Math.abs(own.x)>=width/2||Math.abs(own.n)>=height/2)throw Error('own ship outside calibrated map');
    const health=finite(packet.healthFraction,'own health fraction');if(health<=0||health>1)throw Error('living own ship required');
    if(!Array.isArray(packet.bank)||packet.bank.length!==this.model.mounts.length)throw Error('complete own mount state required');
    packet.bank.forEach(b=>{finite(b.yaw,'mount yaw');finite(b.readyAt,'mount ready clock');positive(b.reloadSeconds,'mount reload duration');if(typeof b.available!=='boolean')throw Error('mount availability required');});
    finite(packet.bankObservedAt,'mount observation clock');
    if(now-packet.bankObservedAt<0||now-packet.bankObservedAt>.75)throw Error('mount observation expired');
    const mainRange=positive(packet.mainRangeKm,'effective own main range');
    const openWater=this.model.combatProfile?.solver==='open_water_gunnery';
    const secondaryRange=openWater?0:positive(packet.secondaryRangeKm??12.5,'effective or assumed secondary range');
    if(!packet.applied||!Number.isInteger(packet.applied.rudder)||Math.abs(packet.applied.rudder)>2||packet.applied.gear!==own.gear)throw Error('confirmed applied controls required');
    if(!Array.isArray(packet.visibleEnemies)||packet.visibleEnemies.length>64)throw Error('bounded enemy collection required');
    const ids=new Set(),visible=[];
    for(const e of packet.visibleEnemies){
      if(typeof e.id!=='string'||!e.id||ids.has(e.id))throw Error('unique enemy identities required');ids.add(e.id);
      for(const key of ['x','n','h','speed','yaw','observedAt'])finite(e[key],'enemy '+key);
      if(now-e.observedAt<0||now-e.observedAt>.75)throw Error('enemy observation expired');
      if(e.healthFraction!==null&&e.healthFraction!==undefined&&(e.healthFraction<=0||e.healthFraction>1||!Number.isFinite(e.healthFraction)))throw Error('enemy health fraction invalid');
      if(e.hpAbsolute!==null&&e.hpAbsolute!==undefined){
        if(!Number.isFinite(e.hpAbsolute)||e.hpAbsolute<=0||!Number.isFinite(e.maxHpObserved)||e.maxHpObserved<e.hpAbsolute)
          throw Error('observed enemy health invalid');
        if(e.healthFraction!=null&&Math.abs(e.hpAbsolute/e.maxHpObserved-e.healthFraction)>1e-6)
          throw Error('observed enemy health fraction disagrees');
      }
      const profile=bindProfile(this.catalog,e.parameterId,e.policy);
      visible.push({...clone(e),kind:profile.binding.kind,visible:true,active:true,hp:e.healthFraction==null?undefined:e.healthFraction*100,profile,seenAt:now});
    }
    const retired=packet.confirmedRemovedIds||[];
    if(!Array.isArray(retired)||retired.some(id=>typeof id!=='string'||ids.has(id)))throw Error('removed contacts conflict with visible observations');
    const changed=this.context!==packet.battleId;
    if(!changed&&(packet.sequence<=this.sequence||clock<=this.lastClock))throw Error('observation must advance');
    const mapSignature=JSON.stringify([packet.map.calibrationId,width,height]);
    if(!changed&&this.mapSignature!==mapSignature)throw Error('map calibration changed within battle');
    const memory=changed?new Map():new Map([...this.memory].map(([k,v])=>[k,clone(v)]));
    for(const id of retired)memory.delete(id);
    for(const e of visible){
      if(memory.has(e.id)&&memory.get(e.id).parameterId!==e.parameterId)throw Error('enemy model identity changed within battle');
      memory.set(e.id,clone(e));
    }
    const enemies=[...visible];
    for(const [id,e] of memory)if(!ids.has(id))enemies.push({...clone(e),visible:false,speed:0,yaw:0,
      lastSpeed:e.speed,lastSeenAge:now-e.seenAt,uncertainty:.05+e.profile.maxSpeed*.0026854*(now-e.seenAt)});
    const planner=changed?new SustainedPlanner(this.model):this.planner;
    const commitment=packet.commitment?clone(packet.commitment):null;
    if(commitment){
      if(commitment.battleId!==packet.battleId||![-1,1].includes(commitment.side)||!COMMITMENT_MODES.includes(commitment.mode)||
        !Number.isInteger(commitment.gear)||commitment.gear< -1||commitment.gear>4)throw Error('commitment identity or controls invalid');
      if(commitment.mode==='track'){positive(commitment.angle,'attack angle');if(commitment.angle>=180)throw Error('attack angle invalid');}
      else {finite(commitment.heading,'planned heading');if(commitment.heading<0||commitment.heading>=360)throw Error('planned heading invalid');}
      if(commitment.target!==null&&!enemies.some(e=>e.id===commitment.target)&&!retired.includes(commitment.target))throw Error('commitment target unknown in this battle');
    }
    const observedBank=packet.trainedBattery;
    const trainedTarget=observedBank?.sourceSequence===packet.sequence&&typeof observedBank.target==='string'&&
      Array.isArray(observedBank.alignedMounts)&&observedBank.alignedMounts.some(id=>Number.isInteger(id)&&id>=0&&id%256===0&&id/256<this.model.mounts.length)?observedBank.target:null;
    const launchers=packet.readyTorpedoLaunchers;
    const torpedoMounts=this.model.torpedoMounts;
    const rackCount=torpedoMounts?.length??4;
    const validLaunchers=Array.isArray(launchers) && launchers.length>0 && launchers.length<=rackCount &&
      (!torpedoMounts||torpedoMounts.every(m=>m.projectile.id===packet.torpedoAmmoId)) &&
      new Set(launchers).size===launchers.length && launchers.every(i=>Number.isInteger(i)&&i>=0&&i<rackCount);
    const armament=fleet.battery(packet.ownParameterId);
    const instruction=armament.instruction;
    const observedInstruction=packet.combatInstruction;
    const active=!!instruction&&observedInstruction?.name===instruction.rageModeName&&
      observedInstruction.active===true&&observedInstruction.state===3;
    // A temporary increase in secondary range can open fire immediately.
    // Matching speed and planning a turn back need the sustained range.
    const priorRange=changed?null:this.normalSecondaryRange;
    const knownRange=packet.ownWeaponRanges?.secondaryKnown===true;
    const planningRange=active?Math.min(secondaryRange,
      priorRange??secondaryRange/Math.max(1,instruction.modifiers.GSMaxDist??1)):secondaryRange;
    const fitted=fleet.fitBattery(this.model,packet.armament);
    const nominalScale=active?{...fitted,
      secondary:(fitted?.secondary??1)*(instruction.modifiers.GSAlphaFactor??1)/instruction.modifiers.GSShotDelay}
      :fitted;
    const obs={now,own,readyTorpedoLaunchers:validLaunchers?launchers:[],torpedoModuleOrigins:packet.torpedoModuleOrigins,torpedoAmmoId:packet.torpedoAmmoId,torpedoPostureAuthorized:packet.torpedoPostureAuthorized===true,ownTorpedoes:Array.isArray(packet.ownTorpedoes)?packet.ownTorpedoes:[],lineLayout:packet.lineLayout,carrierSearch:packet.carrierSearch,executionFeedback:packet.executionFeedback,trainedTarget,confirmedRemovedIds:retired,bank:clone(packet.bank),applied:clone(packet.applied),enemies,commitment,healthFraction:health,
      battleId:packet.battleId,combatProfile:this.model.combatProfile,salvoObservation:packet.salvoObservation,
      torpedoViewTarget:packet.torpedoViewTarget??null,torpedoFit:packet.armament?.torpedo,
      encounterOffer:openWater&&validLaunchers&&packet.torpedoPostureAuthorized?packet.encounterOffer:null,
      duelStrength:positive(packet.duelStrength??1,'own duel strength'),bounds:Math.min(width,height)/2,
      mainRangeKm:mainRange,secondaryRangeKm:secondaryRange,
      mainDispersion:packet.armament?.mainDispersion??1,
      sustainedSecondaryRangeKm:planningRange,
      secondaryInstruction:instruction?{name:instruction.rageModeName,active,
        ready:observedInstruction?.ready===true&&observedInstruction?.state===2,
        fastestReloadSeconds:Math.min(...armament.secondary.mounts.map(m=>m.reloadSeconds))*
          (packet.armament?.secondaryPeriodScale??1)*instruction.modifiers.GSShotDelay,
        prospectiveRangeKm:secondaryRange*(active?1:(instruction.modifiers.GSMaxDist??1))}:null,
      secondaryRangeKnown:!openWater&&packet.ownWeaponRanges?.secondaryKnown!==false,
      damageAssumptions:{mainRangeKm:mainRange,secondaryRangeKm:secondaryRange,
        mainReloadSeconds:Math.max(...packet.bank.map(b=>b.reloadSeconds)),nominalScale},
      mainAmmo:['AP','HE','CS'].includes(packet.mainAmmo)?packet.mainAmmo:'unknown',
      mapBounds:{xmin:-width/2,xmax:width/2,nmin:-height/2,nmax:height/2}};
    if(packet.navigationObjective){finite(packet.navigationObjective.x,'objective east');finite(packet.navigationObjective.n,'objective north');obs.navigationObjective=clone(packet.navigationObjective);}
    const decision=planner.decide(obs);
    const goals={transit:decision.combo.target?'move_to_next_engagement':'travel_to_contact_line',sustain_duel:'engage_or_pursue',
      control_distance:'control_approach_and_engage',prevent_intervention:'remove_or_avoid_intervening_threat',
      survival_first:'preserve_survival',hold_engagement_relation:'maintain_pressure_on_last_engagement',
      control_uncertain_contact:'control_last_seen_threat',reassess_contacts:'reassess_reacquired_opponent',
      find_productive_engagement:'move_to_next_engagement',choose_duel:commitment&&retired.includes(commitment.target)?'select_after_confirmed_removal':'select_engagement',
      no_contact:'await_strategic_destination',emergency_small_craft:'respond_to_immediate_small_craft',emergency_evade:'evade_immediate_threat_without_late_main_response',
      contain_torpedo_approach:'engage_approaching_torpedo_threat_with_exit_reserve',evade_torpedo_approach:'create_distance_before_main_can_respond',
      pursue_small_craft:'pursue_withdrawing_opponent_in_advantage',finish_manageable_approach:'finish_manageable_approaching_opponent',
      sustain_kiting_engagement:'sustain_advantageous_kiting_fire',reorganize_engagement:'reestablish_viable_engagement_relationship',
      preserve_engagement_while_reorganizing:'preserve_joint_engagement_while_addressing_external_threat'};
    decision.strategy.goal=goals[decision.strategy.mode]||decision.strategy.mode;
    // The next movement commitment must keep its own steering reference.
    const line=decision.strategy.engagementLine;
    const firing=line?.fireOnCourse;
    if(firing&&(firing.steeringReference!==decision.combo.target||firing.side!==decision.combo.side||
       firing.target!==line.principalTargetId||firing.target!==line.targetPriority?.selected||
       !line.allowedTargetIds?.includes(firing.target)))throw Error('invalid firing reference on admitted course');
    const opening=decision.strategy.openingOpportunity;
    const pretraining=!!opening&&!firing&&opening.alternative===decision.combo.target;
    const shotTarget=pretraining?null:firing?.target??decision.combo.target;
    decision.strategy.target=shotTarget;
    decision.strategy.destination=packet.navigationObjective||null;
    decision.strategy.goalOwner='strategy';decision.strategy.tacticalFeasibilityConsidered=true;
    this.normalSecondaryRange=knownRange&&!active?secondaryRange:priorRange;
    this.context=packet.battleId;this.ownParameterId=packet.ownParameterId;this.sequence=packet.sequence;this.lastClock=clock;this.memory=memory;this.planner=planner;this.mapSignature=mapSignature;
    const selected=enemies.find(e=>e.id===shotTarget&&e.visible&&e.active);
    const observedSectorFits=selected?inCommittedSector(signed(bearing(own,selected)-own.h),decision.combo.side):null;
    const trainedOnPrincipal=!!selected&&selected.id===decision.strategy.engagementLine?.principalTargetId&&
      trainedTarget===selected.id;
    const emergencySectorException=decision.strategy.mainResponseFeasible===true&&decision.strategy.forcedTarget===selected?.id;
    const selectedDistance=selected?Math.hypot(selected.x-own.x,selected.n-own.n):null;
    const outsideMainRange=selectedDistance!==null&&selectedDistance>mainRange;
    const strategicPrincipal=!!selected&&line?.principalTargetId===selected.id&&line.allowedTargetIds.includes(selected.id);
    // An approved target must remain available to the camera while the hull
    // turns. Actual mounted-gun alignment is checked by the fire executor.
    const sectorTransition=observedSectorFits===false&&(strategicPrincipal||openWater);
    const sectorHold=!openWater&&observedSectorFits===false&&!emergencySectorException&&!trainedOnPrincipal&&!strategicPrincipal;
    const obstructedShot=!!decision.strategy.fireLaneHold&&(!selected||decision.strategy.fireLaneHold.target===selected.id);
    const ammoHold=openWater&&(!Number.isInteger(packet.mainAmmoId)||packet.armament?.modeConfirmed===false||
      !Object.values(armament.shells).some(s=>s.id===packet.mainAmmoId&&s.ammoType===packet.mainAmmo));
    const target=ammoHold||outsideMainRange||obstructedShot||decision.strategy.withholdMainForEmergency||sectorHold?null:selected;
    const vetoes=[];
    if(packet.navigationClearanceKnown!==true)vetoes.push('trajectory_navigation_clearance_unknown');
    if(packet.mountBindingVerified!==true)vetoes.push('mount_identity_or_yaw_binding_unverified');
    if(packet.modelScopeValidated!==true)vetoes.push('motion_and_threat_model_scope_unvalidated');
    if(!Object.hasOwn(packet,'commitment'))vetoes.push('attack_sector_commitment_not_declared');
    return {schema:1,battleId:packet.battleId,sourceSequence:packet.sequence,issuedAt:now,expiresAt:now+2,
      status:'planning_proposal',strategy:decision.strategy,tactical:decision.combo,
      execution:{fireTarget:target?.id||null,steeringProposal:planner.command(own,enemies,decision.steeringCombo||decision.combo,now,obs.applied),
        additionalRequirements:['fresh target lock and projection','actual turret readiness','projectile clearance','current maneuver lease','foreground and emergency gates']},
      diagnostics:{alternatives:decision.alternativeCount,forecastPressure:decision.forecast?.peak??null,
        enemyMotionQuality:visible.map(e=>({id:e.id,...e.motionEstimate})),
        ownWeaponRanges:packet.ownWeaponRanges?clone(packet.ownWeaponRanges):null,
        targetSearch:decision.searchScope||null,
        decisionReason:decision.reason,commitmentChanged:decision.changed,observedTargetInCommittedSector:observedSectorFits,
        emergencySectorException,trainedOnPrincipal,sectorTransition,
        selectedDistanceKm:selectedDistance,mainRangeKm:mainRange,
        mainHoldReason:ammoHold?'awaiting_confirmed_main_round':pretraining?opening.reason:obstructedShot?'persistent_target_obstruction':outsideMainRange?'outside_main_range':decision.strategy.withholdMainForEmergency?'main_cannot_respond_in_time':sectorHold?'target_outside_committed_sector':null,
        forecast:decision.forecast?{firstDanger:decision.forecast.firstDanger,firstIntervention:decision.forecast.firstIntervention,
          firstUseful:decision.forecast.firstUseful,opportunity:decision.forecast.opportunity,risk:decision.forecast.risk,
          offSectorSeconds:decision.forecast.offSectorSeconds,processing:decision.forecast.processing}:null,
        missingContacts:enemies.filter(e=>!e.visible).map(e=>e.id),visibleContactBindings:visible.map(e=>e.profile.binding)},
      integrationVetoes:vetoes,execute:false,weaponReleaseAuthorized:false};
  }
  requireCurrent(proposal,{battleId,sequence,now}){
    finite(now,'consumer clock');
    if(proposal.battleId!==battleId||proposal.sourceSequence!==sequence||now<proposal.issuedAt||now>proposal.expiresAt)throw Error('proposal lease/context invalid');
    if(proposal.integrationVetoes.length)throw Error('proposal lacks verified integration prerequisites');
    return {current:true,execute:false,weaponReleaseAuthorized:false};
  }
}
module.exports={bindProfile,DecisionFoundation,COMMITMENT_MODES};
