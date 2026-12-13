/* Pure reload/posture phase descriptions. No clock reads, client or inputs.
   Angles are tactical preferences, not armor immunity or firing permission. */
const clamp=(x,a,b)=>Math.max(a,Math.min(b,x));
const signed=x=>((x+180)%360+360)%360-180;
const basisKey=c=>[c.target,c.side,c.mode,c.angle,c.gear].join('/');
function stripCycle(combo){const result={...combo};delete result.reloadHull;return result;}
function reloadState(bank,now){
  const active=(bank||[]).filter(b=>b.available!==false);
  if(!active.length||active.some(b=>!Number.isFinite(b.readyAt)||!Number.isFinite(b.reloadSeconds)||b.reloadSeconds<=0))
    return {allLoading:false,reason:'complete_available_mount_clocks_required'};
  return {allLoading:active.every(b=>b.readyAt>now+.05),anyReady:active.some(b=>b.readyAt<=now+.05),
    firstReadyAt:Math.min(...active.map(b=>b.readyAt)),lastReadyAt:Math.max(...active.map(b=>b.readyAt)),
    reloadSeconds:Math.min(...active.map(b=>b.reloadSeconds)),availableMounts:active.length,
    readinessIsFirePermission:false};
}
function phaseAt(plan,now){
  if(!plan||!Number.isFinite(now)||now<plan.anchorClock-1e-6||now>=plan.expiresAt)return null;
  const phase=plan.phases.find(p=>now<p.until-1e-9)||plan.phases.at(-1);
  return phase?{phase:phase.name,activeAngle:phase.angle,baseAngle:plan.baseAngle,
    anchorClock:plan.anchorClock,openingAt:plan.openingAt,returnAt:plan.returnAt,
    expiresAt:plan.expiresAt,target:plan.target,side:plan.side,
    nominalReadyAt:plan.readyAt,weaponReleaseAuthorized:false}:null;
}
// A same-side reload maneuver should only tuck a few degrees from the salvo posture.
function defensiveAngleFor(baseAngle){
  return baseAngle<90?Math.min(32,baseAngle):Math.max(148,baseAngle);
}
function makePrograms(obs,combo,{closeSeconds=0,openSeconds,recoverSeconds,navigationSeconds=1}={}){
  const reload=reloadState(obs.bank,obs.now),base=stripCycle(combo);
  if(base.mode!=='track'||!base.target||![1,-1].includes(base.side)||!Number.isFinite(base.angle)||
     !reload.allLoading||!Number.isFinite(openSeconds)||!Number.isFinite(recoverSeconds))return [];
  // Axis angle is separated from pursuit/kiting posture. No desired range or
  // close-range trigger participates in this local cyclic maneuver.
  const defensiveAngle=defensiveAngleFor(base.angle);
  const anchorClock=obs.now,readyAt=reload.firstReadyAt;
  const expiresAt=readyAt+reload.reloadSeconds;
  const common={version:1,anchorClock,readyAt,expiresAt,target:base.target,side:base.side,
    basis:basisKey(base),gear:base.gear,baseAngle:base.angle,defensiveAngle,
    source:'same_basis_reload_hull_model',reloadSeconds:reload.reloadSeconds,
    enemyReloadKnown:false,weaponReleaseAuthorized:false};
  const defensive={...common,id:`${anchorClock}/defensive`,kind:'defensive_hold',openingAt:null,returnAt:null,
    phases:[{name:'defensive_partial',until:expiresAt,angle:defensiveAngle}]};
  const result=[defensive];
  // Three model-derived advance margins, each with two short gun windows.
  // Window width follows acknowledged control cadence, not a camera timer.
  for(const factor of [1,1.25,1.5])for(const settle of [2,4]){
    const openingAt=readyAt-openSeconds*factor-navigationSeconds;
    const returnAt=readyAt+settle*navigationSeconds;
    if(openingAt<=anchorClock+(closeSeconds??90)+navigationSeconds||returnAt+recoverSeconds>=expiresAt-navigationSeconds)continue;
    result.push({...common,id:`${anchorClock}/${factor}/${settle}`,kind:'cycle',openingAt,returnAt,
      phases:[{name:'reload_closed',until:openingAt,angle:defensiveAngle},
              {name:'pre_salvo_open',until:returnAt,angle:base.angle},
              {name:'recover_closed',until:expiresAt,angle:defensiveAngle}]});
  }
  return result;
}
function observationDeviation(plan,obs){
  if(!plan?.samples?.length)return 'prediction_trace_unavailable';
  const nearest=plan.samples.reduce((a,b)=>Math.abs(b.clock-obs.now)<Math.abs(a.clock-obs.now)?b:a);
  if(Math.abs(nearest.clock-obs.now)>1.1)return 'source_clock_outside_prediction_trace';
  const position=Math.hypot(obs.own.x-nearest.x,obs.own.n-nearest.n),heading=Math.abs(signed(obs.own.h-nearest.h));
  if(position>.25||heading>8||Math.abs(obs.own.speed-nearest.speed)>4||Math.abs(obs.own.rudder-nearest.rudder)>.4)
    return 'observed_hull_departed_prediction';
  const target=obs.enemies.find(e=>e.id===plan.target&&e.active&&e.visible!==false);
  if(!target)return 'target_not_currently_observed';
  if(nearest.target&& (Math.hypot(target.x-nearest.target.x,target.n-nearest.target.n)>.3||
      Math.abs(signed(target.h-nearest.target.h))>15))return 'target_motion_departed_prediction';
  return null;
}
module.exports={basisKey,stripCycle,reloadState,phaseAt,defensiveAngleFor,makePrograms,observationDeviation};
