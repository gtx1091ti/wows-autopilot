/* End-to-end offline execution, with public observations as the only policy input. */
const fs=require('node:fs');
const crypto=require('node:crypto');
const {FullBattleEnvironment,scenarios,lineOfSight}=require('../wows_autopilot/full_battle_environment.js');
const {BattleDirector}=require('../wows_autopilot/battle_director.js');
const {OfflineExecutor}=require('../wows_autopilot/offline_execution.js');
const {allocateSecondary}=require('../wows_autopilot/secondary_battery.js');
const {AmmunitionPolicy}=require('../wows_autopilot/ammunition_policy.js');
const {shouldUseRepair}=require('../wows_autopilot/repair_party_model.js');
const {bearing,distance,signed,inCommittedSector}=require('../wows_autopilot/sustained_tactics.js');
const {model}=JSON.parse(fs.readFileSync('output/board-planner-input.json','utf8'));
const secondaryBundle=JSON.parse(fs.readFileSync('output/schlieffen-secondary-mounts.json','utf8'));
const supportProfile=JSON.parse(fs.readFileSync('output/recorded-support-profile.json','utf8'));
const implementationHashes=Object.fromEntries(['sustained_tactics.js','battle_director.js','offline_execution.js',
  'full_battle_environment.js','secondary_battery.js','engagement_damage.js','board_planner.js','repair_party_model.js','ammunition_policy.js']
  .map(name=>'wows_autopilot/'+name).concat(['tools/rehearse_full_battle.cjs'])
  .map(path=>[path,crypto.createHash('sha256').update(fs.readFileSync(path)).digest('hex')]));
const inputHashes=Object.fromEntries(['output/board-planner-input.json','output/schlieffen-secondary-mounts.json','output/recorded-support-profile.json']
  .map(path=>[path,crypto.createHash('sha256').update(fs.readFileSync(path)).digest('hex')]));

function run(scene,{incomingEnabled=false,duration=scene.duration,decisionInterval=5,progress=false,repairEnabled=true,ammoPolicyEnabled=true,
  plannerFactory=null,policyName='current'}={}){
  const env=new FullBattleEnvironment(scene,{incomingEnabled,repair:repairEnabled?supportProfile.repair:null}),battleId='offline-full/'+scene.id;
  const ammoPolicy=new AmmunitionPolicy(model);
  const secondaryAllocator=(own,enemies,priority,obstacles=[])=>allocateSecondary(secondaryBundle,own,enemies,
    {priorityTargetId:priority,rangeKm:12.5,canEngage:(a,b)=>lineOfSight({...scene.map,obstacles},a,b)});
  const plannerOptions={navigationIntervalSeconds:1,secondaryAllocator};
  const director=new BattleDirector(model,scene.map,{...plannerOptions,planner:plannerFactory?.(model,plannerOptions)});
  const executor=new OfflineExecutor(model,{battleId,own:scene.own,mainRangeKm:16,ammoSwitchPolicy:'full_reload',
    canFire:(a,b)=>lineOfSight(scene.map,a,b),
    secondaryResolver:({own,enemies,priorityId,canFire})=>allocateSecondary(secondaryBundle,own,enemies,
      {priorityTargetId:priorityId,rangeKm:12.5,canEngage:canFire})});
  let decision=null,commitment=null,nextPlan=0,signature=null,sequence=0,nextProgress=0,lastTarget=null,targetChanges=0,lastShot=null;
  const rows=[],plans=[],events=[],holds={},start=Date.now();
  for(let tick=0;env.now<duration&&env.battleStatus==='active';tick++){
    const state=executor.snapshot(),observed=env.observe(state.own),now=observed.now;
    const freshSignature=JSON.stringify([observed.enemies.filter(e=>e.visible).map(e=>e.id).sort(),observed.confirmedRemovedIds,
      observed.torpedoes.map(t=>t.id).sort(),Math.floor(observed.ownHealthFraction*10),executor.mainAmmo]);
    const observation={battleId,sequence:sequence++,now,enemies:observed.enemies,ownAlive:observed.ownHealth>0};
    if(now>=nextPlan-1e-8||freshSignature!==signature){
      const obs={now,own:state.own,bank:state.bank,applied:state.applied,enemies:observed.enemies,commitment,
        healthFraction:observed.ownHealthFraction,duelStrength:1,mainRangeKm:16,mainAmmo:executor.mainAmmo,
        torpedoes:observed.torpedoes,battleStatus:observed.battleStatus};
      decision=director.decide(obs);commitment=structuredClone(decision.combo);
      nextPlan=now+decisionInterval;signature=freshSignature;
      plans.push({t:now,combo:commitment,strategy:decision.strategy,forecast:decision.forecast?{
        collision:decision.forecast.collision,firstUseful:decision.forecast.firstUseful,geometryCost:decision.forecast.geometryCost,
        minimumTorpedoDistance:decision.forecast.minimumTorpedoDistance}:null});
    }
    const target=observed.enemies.find(e=>e.id===commitment.target&&e.visible&&e.active);
    const targetInSide=target&&inCommittedSector(signed(bearing(state.own,target)-state.own.h),commitment.side);
    const targetId=targetInSide?target.id:null;
    if(targetId!==lastTarget){events.push({kind:'prepared_main_target',t:now,from:lastTarget,to:targetId});if(lastTarget&&targetId)targetChanges++;lastTarget=targetId;}
    const small=observed.enemies.filter(e=>e.visible&&e.active&&e.profile.torpedoCapable&&distance(state.own,e)<=12.5)
      .sort((a,b)=>distance(state.own,a)-distance(state.own,b))[0];
    const secondaryPriority=small?.id||targetId;
    const actualSecondary=secondaryAllocator(state.own,observed.enemies,secondaryPriority,scene.map.obstacles);
    const secondaryFraction=actualSecondary.allocations.find(a=>a.targetId===targetId)?.fraction||0;
    const ammo=ammoPolicyEnabled?ammoPolicy.chooseAmmo({battleId,now,own:state.own,target,currentAmmo:executor.mainAmmo,bank:state.bank,
      lastShot,secondaryFraction,secondaryRangeKm:12.5,mainRangeKm:16,firingSide:commitment.side,
      mainPathAvailable:!!target&&lineOfSight(scene.map,state.own,target)}):{ammo:executor.mainAmmo,shouldSwitch:false};
    if(ammo.shouldSwitch)events.push({kind:'ammunition_change_proposed',t:now,targetId:targetId,from:executor.mainAmmo,to:ammo.ammo,
      reason:ammo.reason,nominalGainSeconds:ammo.comparison?.nominalGain?.seconds??null});
    const nav=director.command(state.own,observed.enemies,commitment);
    executor.setIntent({battleId,sequence:observation.sequence,issuedAt:now,expiresAt:now+1.5,
      mainTargetId:targetId,firingSide:commitment.side,navigation:nav,mainAmmo:ammo.ammo,
      allowMain:!!targetId&&!decision.strategy.withholdMainForEmergency,secondaryPriorityId:secondaryPriority},observation);
    const result=executor.step(observation,.5);
    const main=result.events.filter(e=>e.kind==='main_salvo'),secondary=result.events.filter(e=>e.kind==='secondary_damage');
    if(main.length)lastShot=main.at(-1);
    for(const e of result.events)if(e.kind!=='secondary_damage')events.push(e);
    const feedback=env.step(.5,result.own,{projectiles:main.map(e=>({id:e.id,targetId:e.targetId,damage:e.assumedDamage,arrivalAt:e.arrivalAt})),
      secondary:secondary.map(e=>({targetId:e.targetId,damage:e.assumedDamage})),
      consumables:shouldUseRepair(observed,scene.own.maxHealth)?[{id:battleId+'/repair/'+sequence,kind:'repair'}]:[]});
    if(typeof executor.applyEnvironmentFeedback==='function')executor.applyEnvironmentFeedback({ownConstraint:feedback.ownConstraint?.collision?feedback.ownConstraint:null,ownAlive:feedback.ownHealth>0});
    else if(feedback.ownConstraint?.collision)throw Error('collision feedback adapter unavailable');
    const hold=result.status.mainHoldReason||'ready';holds[hold]=(holds[hold]||0)+.5;
    if(tick%10===0||feedback.battleStatus!=='active')rows.push({t:now,own:state.own,health:observed.ownHealth,
      applied:state.applied,bank:state.bank,enemies:observed.enemies,torpedoes:observed.torpedoes,combo:commitment,
      mainAmmo:executor.mainAmmo,repair:observed.repair,
      phase:decision.strategy.phase,mode:decision.strategy.mode,mainTargetId:targetId,mainHold:hold,
      secondaryPriority,confirmedRemovedIds:observed.confirmedRemovedIds});
    if(progress&&now>=nextProgress){console.log(JSON.stringify({scene:scene.id,incoming:incomingEnabled,t:now,phase:decision.strategy.phase,
      target:commitment.target,ownHealth:Math.round(observed.ownHealth),removed:observed.confirmedRemovedIds,shots:result.stats.mainSalvos}));nextProgress+=120;}
  }
  const truth=env.stateForReport(),execution=executor.snapshot(),finalObserved=env.observe(execution.own);
  rows.push({t:env.now,own:execution.own,health:finalObserved.ownHealth,applied:execution.applied,bank:execution.bank,
    enemies:finalObserved.enemies,torpedoes:finalObserved.torpedoes,combo:commitment,
    phase:env.battleStatus==='active'?decision.strategy.phase:'complete',
    mode:env.battleStatus==='active'?decision.strategy.mode:'battle_complete',battleStatus:env.battleStatus,
    mainTargetId:env.battleStatus==='active'?lastTarget:null,mainHold:execution.status.mainHoldReason,
    secondaryPriority:null,confirmedRemovedIds:finalObserved.confirmedRemovedIds,terminalSnapshot:true});
  let strategicTargetChanges=0,previousStrategicTarget=null;
  for(const plan of plans)if(plan.combo.target){if(previousStrategicTarget&&plan.combo.target!==previousStrategicTarget)strategicTargetChanges++;previousStrategicTarget=plan.combo.target;}
  const summary={id:scene.id,policyName,incomingEnabled,battleStatus:truth.battleStatus,clock:truth.now,
    allEnemiesEliminated:truth.enemies.every(e=>!e.active),ownAlive:truth.ownHealth>0,ownHealth:truth.ownHealth,
    remainingEnemies:truth.enemies.filter(e=>e.active).map(e=>({id:e.id,health:e.health})),
    confirmedRemovedIds:truth.confirmedRemovedIds,mainSalvos:execution.stats.mainSalvos,mainBarrels:execution.stats.mainBarrels,
    fullBatterySalvos:events.filter(e=>e.kind==='main_salvo'&&e.barrels===8).length,
    equivalentEightBarrelSalvos:execution.stats.mainBarrels/8,
    secondaryAssumedDamage:execution.stats.secondaryDamage,navigationInputs:execution.stats.navigationInputs,
    preparationTargetChanges:targetChanges,strategicTargetChanges,decisions:plans.length,searchSectorVisits:director.completedVisits.length,
    publicSectorsObserved:director.sectorObservedAt.size,
    ownNavigationContacts:truth.events.filter(e=>e.kind==='own_navigation_contact').length,
    incomingTorpedoHits:truth.events.filter(e=>e.kind==='torpedo_hit').length,
    ownDamage:truth.events.filter(e=>e.kind==='own_damage').reduce((n,e)=>n+e.damage,0),
    ownRecovered:truth.repair?.totalHealed||0,repairActivations:truth.repair?.activations||0,
    ammoChanges:execution.stats.ammoChanges,repairEnabled,ammoPolicyEnabled,
    ownNetHealthLoss:truth.ownMaxHealth-truth.ownHealth,holds,elapsedSeconds:(Date.now()-start)/1000,
    clientInputs:0,physicsAndDamageCalibrated:false};
  return {schema:1,scene,summary,implementationHashes,inputHashes,secondarySourceHashes:secondaryBundle.sourceHashes,
    rows,plans,executionEvents:events,environment:truth,executorLimits:execution.limits};
}
function main(){
  const args=process.argv.slice(2),incomingEnabled=args.includes('--incoming');
  const limitArg=args.find(a=>a.startsWith('--limit=')),duration=limitArg?Number(limitArg.slice(8)):undefined;
  const selected=args.filter(a=>!a.startsWith('--')),report=[];
  fs.mkdirSync('output/full-battle',{recursive:true});
  for(const scene of scenarios().filter(s=>!selected.length||selected.includes(s.id))){
    const result=run(scene,{incomingEnabled,duration:duration??scene.duration,progress:true});
    fs.writeFileSync('output/full-battle/'+scene.id+(incomingEnabled?'-incoming':'-outgoing')+'.json',JSON.stringify(result));
    report.push(result.summary);console.log(JSON.stringify({summary:result.summary}));
  }
  fs.writeFileSync('output/full-battle/latest-summary.json',JSON.stringify(report,null,2));
}
module.exports={run};if(require.main===module)main();
