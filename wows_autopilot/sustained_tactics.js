const {bindTorpedoCourse,interruptsManeuver,unresolvedNearby,courseSegmentBlocked,clearForTurn}=require('./torpedo_course.js');
/* Offline, receding-horizon 1v3 research kernel. No OS, client, or network inputs.
   Strength/pressure/shot-yield values are scenario assumptions, not damage models.
   Decisions receive only current observations, never the scenario event schedule. */
const {create}=require('./board_planner.js');
const {directHelm}=require('./short_maneuver');
const {hullGeometry}=require('./alpha_capsule.js');
const {cruiser,incomingLine,threatWeight,CRUISER_REVIEW_KM}=require('./incoming_fire.js');
const {threatAssessment,damageEstimate,finishBudget,motionGeometry,DEFAULT_ASSUMPTIONS}=require('./engagement_damage.js');
const hullCycle=require('./reload_hull_cycle.js');
const sequence=require('./engagement_sequence.js');
const {FlowObserver,flowForecast}=require('./battle_flow.js');
const {batterySchedule,overlappingFire,firingPasses,powerSchedule,timeFactor,impactExposure,movementReserve,approachExposure,opportunity:engagementWindow,projectedRoom,controlFrontier,rejoinGain}=require('./salvo_cycle.js');
const {fireBlocked}=require('./firing_position.js');
const {rankTargets,rankingBattery,chooseFocus,TARGET_PRIORITY_DEFAULTS}=require('./target_priority.js');
const {MAIN_LINE_MIN_P}=require('./line_of_fire.js');
const {possibleBeam}=require('./last_seen_battleships.js');
const DEBUG_FIRE=Number(process.env.WP14_DEBUG_FIRE)||0;  // diagnostics only (read once, not in the rollout loop)
// Heading capture: arrival band and the predicted overshoot beyond which a minimal counter rudder is allowed.
// User rules 12-09: overshooting the preset posture is never acceptable and a counter rudder is a whole extra
// manoeuvre (it must be centred again); the release instant is chosen for the smallest landing error.
// A non-zero order must beat centring by ORDER_PREFERENCE_DEG (no rudder twitching for nothing).
const ORDER_PREFERENCE_DEG=.25,COUNTER_PENALTY_DEG=.5;
// A small posture deviation is fine; what is not acceptable is anything outside the preset (overshoot, counter
// rudder, re-correcting a landed posture). A landed (settled) hull inside HOLD_BAND_DEG is never touched again.
// Bias toward beam for turret clearance, within the requested oblique fighting band.
const SETTLED_SWING_DEG=1,HOLD_BAND_DEG=2,TRACK_WIDEN_DEG=1;
// Wiggle between salvos only with steerage way (telegraph 3/4 or full); slower hulls turn too slowly to
// return to the salvo angle by the end of the reload (choosing to slow down is a tactical-layer decision).
const RELOAD_CYCLE_MIN_GEAR=3;
// Minimum time a telegraph change is kept (policy assumption; live battle 4 telegraph flicker).
const GEAR_DWELL_SECONDS=3;
// Minimum hold of a chosen threat-response maneuver in critical modes (policy assumption, live battle 4).
const CRITICAL_COMMIT_SECONDS=6;
// Terminal land check (policy assumption, live battle 7): look ahead margin + distance run in this many seconds.
const TERMINAL_LAND_MARGIN_KM=.65,TERMINAL_LAND_SECONDS=12;
// Approach-route guidance (user rule 12-09): score per km of water-route progress toward a target that has no
// clear shot or is out of range. A scoring term only; the tactical layer still owns every control choice.
const APPROACH_ROUTE_WEIGHT=.6;
// Freedom of motion first (user rule 12-09): near terrain every candidate is judged on the SAME exact terrain
// field the navigation guard uses (hull capsule gap vs the measured manoeuvre clearance), and its terminal state
// must keep an escape: some fixed full-rudder / full-ahead / reverse continuation that stays clear for
// ESCAPE_SECONDS and leaves the shore. A candidate without one is a dead end and counts as collision.
// Island SIM 12-09: a 20 s fixed-order test against the 0.34 km manoeuvre clearance flagged ordinary 1.1 km
// channels as pinned (a 1.9 km turning circle never fits), so transit stopped for 150 s. The test is re-applied
// every decision, so a 12 s window against a 0.2 km hull gap is enough to keep a way out at each step.
// The window is also a distance (12 s at full speed): a stopped hull that "escapes" only because it barely moves
// in 12 s is not free (SIM live7 bay: the guard sat at gear 0 for 120 s, 0.79 km from land, bow on).
const ESCAPE_DISTANCE_KM=.95,ESCAPE_MAX_SECONDS=40;
const ROUTE_ESCAPE_LEAD_SECONDS=4,ROUTE_ESCAPE_DEG_PER_RUDDER=12,ROUTE_ESCAPE_MIN_KN=15;  // route-follow helm in the escape test (assumption)
const ESCAPE_SECONDS=12,ESCAPE_MARGIN_KM=.2,ESCAPE_OPEN_WATER_KM=2,ESCAPE_DEAD_END_PENALTY_SECONDS=6;
// A state that can only back out (no forward hard turn or straight run stays clear) is pinned, not free:
// the turning circle is about the same at any speed, so a slow bow-on-to-land hull cannot turn out (SIM live7).
const ESCAPE_PINNED_PENALTY_SECONDS=3;
// Terrain is binding over the window that actually executes before the plan is renewed (guard: 16 s). Past it
// a fixed-course rollout through an archipelago always meets land somewhere (SIM live7: every candidate
// collided, min gap -0.8 km), which drowned the near-term choice; later contact is only a weak preference and
// the freedom test is applied to the state at the end of the window (16 s, same as the navigation guard rollout, so the two layers judge the same state).
const TERRAIN_COMMIT_SECONDS=16,LATE_TERRAIN_WEIGHT=.15;
// Planned terrain break (user rule 12-09): when an attacking posture would put the bow on land, plan the turn
// BEFORE it: the latest moment from which a forward full-ahead turn still ends in free water, preferring the
// turn that keeps the target on the firing side. The posture is scored with that break included; the target
// never changes, only the manoeuvre. The break executes when it is due (BREAK_NOW_SECONDS).
const BREAK_SEARCH_SECONDS=60,BREAK_NOW_SECONDS=1;
// After the break turn the forecast follows the water route to the same target (not a fixed course).
const BREAK_TURN_SECONDS=8;
// Live worker answers within 3 s (response_timeout); the break search is skipped once it has used this much
// wall time in one decision (the rollout then keeps its plain collision accounting). Policy assumption.
const BREAK_SEARCH_LIMIT=Number(process.env.WP14_BREAK_LIMIT||150);  // ~1 s of searches per decision on the live PC (SIM: 129 searches ~0.8 s); policy assumption
// A rollout that ends stopped beside land with no main or secondary fire is not a safe end state (SIM 10: 312 s).
const SHORE_STALL_SPEED_KN=5,SHORE_STALL_GAP_KM=1.2,SHORE_STALL_PENALTY=25;
// Policy margin (same scale as the .12 non-critical retain threshold); validated by SIM intent churn.
const CRITICAL_RETAIN_MARGIN=Number.isFinite(globalThis.__WP14_CRITICAL_RETAIN_MARGIN)?globalThis.__WP14_CRITICAL_RETAIN_MARGIN:.12;  // SIM A/B override only
const K=.0026854,rad=x=>x*Math.PI/180,deg=x=>x*180/Math.PI;
const clamp=(x,a,b)=>Math.max(a,Math.min(b,x)),wrap=x=>(x%360+360)%360,signed=x=>wrap(x+180)-180;
const axis=x=>Math.min(Math.abs(signed(x)),180-Math.abs(signed(x)));
const bearing=(a,b)=>wrap(deg(Math.atan2(b.x-a.x,b.n-a.n)));
const distance=(a,b)=>{const x=a.x-b.x,n=a.n-b.n;return Math.sqrt(x*x+n*n);};
const clone=x=>structuredClone(x);
// A declared side is a firing constraint, not merely a score label.
const inCommittedSector=(relative,side)=>Math.abs(relative)<=5||Math.abs(relative)>=175||Math.sign(relative)===side;
// Calibrated line of fire (line_of_fire.js) when the director supplies it; the circle proxy otherwise.
function mainLineP(obs,a,b){return obs.lineOfFire?obs.lineOfFire.mainProbability(a,b):(clearShot(a,b,obs.obstacles||[])?1:0);}
function mainLineClear(obs,a,b){return obs.lineOfFire?obs.lineOfFire.mainClear(a,b):clearShot(a,b,obs.obstacles||[]);}
function secondaryLineClear(obs,a,b){return obs.lineOfFire?obs.lineOfFire.secondaryClear(a,b):clearShot(a,b,obs.obstacles||[]);}
function clearShot(a,b,obstacles=[]){
  const dx=b.x-a.x,dn=b.n-a.n,length=dx*dx+dn*dn;
  const xmin=Math.min(a.x,b.x),xmax=Math.max(a.x,b.x),nmin=Math.min(a.n,b.n),nmax=Math.max(a.n,b.n);
  for(const c of obstacles){
    const r=c.radiusKm;
    if(c.x+r<xmin||c.x-r>xmax||c.n+r<nmin||c.n-r>nmax)continue;
    const u=length?clamp(((c.x-a.x)*dx+(c.n-a.n)*dn)/length,0,1):0;
    const x=a.x+u*dx-c.x,n=a.n+u*dn-c.n;
    if(x*x+n*n<r*r)return false;
  }
  return true;
}

function destination(m,relative,current){
  const local=signed(relative-m.base),[lo,end]=m.sector;
  if(lo===end)return current+signed(local-current);
  const hi=lo+wrap(end-lo),choices=[];
  for(let k=-2;k<=2;k++)if(local+k*360>=lo&&local+k*360<=hi)choices.push(local+k*360);
  return choices.length?choices.sort((a,b)=>Math.abs(a-current)-Math.abs(b-current))[0]:
    [lo,hi].sort((a,b)=>Math.abs(signed(local-a))-Math.abs(signed(local-b)))[0];
}
function inside(a,s,e,full=false){return s===e?full:wrap(a-s)<=wrap(e-s);}
function canBear(m,relative){const a=wrap(relative-m.base);return inside(a,...m.sector,true)&&!m.dead.some(z=>inside(a,...z));}
function steeringAngle(preset){
  // A turret-clearance allowance always points towards the beam.
  // Faroe 762: 135 + 1 + the 2 degree hold band put the bow turrets
  // exactly on their 138 degree stop, before allowing for target lead.
  const fromEnd=axis(preset),limit=fromEnd>=30&&fromEnd<=40?40:90;
  const aim=Math.min(limit,fromEnd+TRACK_WIDEN_DEG);
  return preset>90?180-aim:aim;
}
// Use the contiguous full-battery interval around the beam on both sides.
// Keep 3 degrees inside it (2-degree hold band plus 1 for tracking). Defensive
// choices may still deliberately sacrifice turrets. Legacy models keep their
// measured pursuit and withdrawal presets, including the close-range variant.
function salvoPostures(model){
  if(!model.ownParameterId||require('./fleet_weapons.js').reviewed(model.ownParameterId))
    return {bow:38,stern:140,closeStern:142,nearBow:35,nearStern:145};
  const all=angle=>model.mounts.every(m=>canBear(m,angle)&&canBear(m,-angle));
  if(!model.mounts.length||!all(90))throw Error('no bilateral full battery at beam');
  let lo=90,hi=90;
  while(lo>1&&all(lo-1))lo--;
  while(hi<179&&all(hi+1))hi++;
  const margin=HOLD_BAND_DEG+TRACK_WIDEN_DEG;
  if(hi-lo<2*margin)throw Error('full battery interval narrower than control margin');
  return {bow:lo+margin,stern:hi-margin,nearBow:lo+1,nearStern:hi-1,closeStern:hi-margin};
}
function seedBank(model,relative,now=0){return model.mounts.map(m=>({yaw:destination(m,relative,0),readyAt:now,available:true,reloadSeconds:m.reloadSeconds||27}));}
function trainBank(model,bank,relative,dt){
  for(let i=0;i<bank.length;i++){const b=bank[i],goal=destination(model.mounts[i],relative,b.yaw);const delta=(model.mounts[i].rotationSpeedDegS||6)*dt;b.yaw+=clamp(goal-b.yaw,-delta,delta);}
}
// Simulate the *moving* requested bearing over a navigation sample.
// A half second of training at the old bearing imposes a fictitious
// 2 deg/s traverse limit with a one-degree alignment test. Do not
// grant training against the final bearing for the whole interval.
function trackBank(model,bank,from,to,dt){
  const sweep=signed(to-from);
  if(!sweep)return trainBank(model,bank,from,dt);
  const parts=Math.max(1,Math.ceil(dt/.10));
  for(let j=0;j<parts;j++)trainBank(model,bank,signed(from+sweep*j/parts),dt/parts);
}
function readyMounts(model,bank,relative,now){
  return bank.map((b,i)=>i).filter(i=>bank[i].available!==false&&bank[i].readyAt<=now+1e-9&&canBear(model.mounts[i],relative)&&
    Math.abs(signed(relative-model.mounts[i].base-bank[i].yaw))<=1.);
}
// An already loaded gun pointing through the superstructure at the
// opposite stop cannot set the deadline for the rest of the ship.
// Compare both the current and the proposed attack bearings. These
// times are for hull scheduling only, never weapon-release authority.
function usableReload(model,bank,now,current,proposed){
  let first=Infinity;
  for(let i=0;i<model.mounts.length;i++){
    const m=model.mounts[i],b=bank[i];
    if(!b||b.available===false||!Number.isFinite(b.readyAt)||!Number.isFinite(b.yaw))continue;
    for(const relative of [current,proposed]){
      if(!Number.isFinite(relative)||!canBear(m,relative))continue;
      const rotation=Math.abs(destination(m,relative,b.yaw)-b.yaw);
      first=Math.min(first,Math.max(0,b.readyAt-now,(rotation-1)/(m.rotationSpeedDegS||6)));
    }
  }
  return first;
}
function salvoReadiness(model,bank,relative,now,maxWait=2,near=false){
  const arc=[],ready=[];
  let barrels=0,arcBarrels=0,waitingSeconds=0,allAligned=true;
  for(let i=0;i<bank.length;i++){
    const b=bank[i],m=model.mounts[i];
    if(b.available===false)continue;
    if(!canBear(m,relative)){allAligned=false;continue;}
    arc.push(i);arcBarrels+=m.barrels;
    const aligned=Math.abs(signed(relative-m.base-b.yaw))<=1;
    if(b.readyAt<=now+1e-9&&aligned){ready.push(i);barrels+=m.barrels;continue;}
    if(!aligned||b.readyAt<=now)allAligned=false;
    waitingSeconds=Math.max(waitingSeconds,b.readyAt-now,
      Math.abs(destination(m,relative,b.yaw)-b.yaw)/(m.rotationSpeedDegS||6));
  }
  const briefWait=arc.length>ready.length&&waitingSeconds<=maxWait&&(!near||allAligned);
  return {arc,ready,barrels,arcBarrels,briefWait,waitingSeconds,
    canFire:barrels>0&&(near||barrels>=Math.min(4,arcBarrels))&&!briefWait};
}
// The near sight line sweeps during turret training. Follow the projected
// game lead, not the current map icon. All angles remain hull-relative.
function crossingBearing(own,e,flight){
  const t=Number.isFinite(flight)?flight:0;
  const course=rad(e.h+(e.yaw||0)*t*.5),run=t*K*(e.speed||0);
  return signed(deg(Math.atan2(e.x-own.x+run*Math.sin(course),e.n-own.n+run*Math.cos(course)))-own.h);
}

function crossingWindow(model,physics,obs,e){
  if(!obs.applied||!obs.combatProfile||!physics?.step||!e.motionEstimate?.speedIsMeasured||
     !Number.isFinite(e.h)||!(distance(obs.own,e)<=4))return null;
  const bank=obs.bank.map(b=>({...b}));
  if(!bank.some(b=>b.available!==false&&b.readyAt<=obs.now+6))return null;
  let own=obs.own;
  const dt=.25;
  for(let i=0;i<=24;i++){
    const t=i*dt,course=rad(e.h+(e.yaw||0)*t*.5),run=t*K*(e.speed||0);
    if(i)own=physics.step(own,obs.applied.gear,obs.applied.rudder,dt);
    const p={x:e.x+Math.sin(course)*run,n:e.n+Math.cos(course)*run,
      speed:e.speed,h:e.h+(e.yaw||0)*t,yaw:e.yaw};
    const d=distance(own,p);
    const aim=crossingBearing(own,p,obs.lineOfFire?.flightSeconds?.(d)??d*.75);
    if(i)trainBank(model,bank,aim,dt);
    const r=salvoReadiness(model,bank,aim,obs.now+t,2,true);
    if(r.canFire)return {at:t,barrels:r.barrels,relative:aim};
  }
  // The horizon is a lower bound, not a claim that an unobserved
  // turret will become ready just after six seconds.
  return {at:null,barrels:0,reviewed:6};
}

function mainQuality(enemy,own,obs){
  const a=axis(bearing(enemy,own)-enemy.h);
  const finish=enemy.hp!==undefined&&enemy.hp<=20?1.25:1;
  const he=obs?.combatProfile?.role==='secondary_cruiser'&&obs.mainAmmo==='HE'&&
    DEFAULT_ASSUMPTIONS.mainSalvo[enemy.kind||enemy.profile.binding?.kind]?.HE;
  const aspect=he?(he.end+(he.side-he.end)*clamp((a-20)/60,0,1))/he.side:.2+.8*clamp((a-20)/50,0,1);
  return aspect*clamp(16/distance(own,enemy),.35,1.)*(enemy.profile.opportunity||1)*finish;
}
const THREAT_ESCAPE_SECONDS=24,THREAT_ESCAPE_DT=1;  // policy assumptions (battle 11): recovery look-ahead after the window
// 'Significant' growth of the terminal threat risk (x1.5 + 20 pressure-seconds) and 'clearly safer' end state (<= 70 %).
const TERMINAL_RISK_GROWTH=1.5,TERMINAL_RISK_MARGIN=20,TERMINAL_SAFER_RATIO=.7;  // policy assumptions, not measured
const SPEED_EVASION=.3;  // policy assumption, not a measured dispersion model
// §37 (battle 17, user): measured damage with a single battleship threat (29 battles) punishes beam exposure at
// 4-12 km (802 / 257 dmg/s vs 11-12 at 30-50 deg) but not at 12-16 km (63 vs 130) or 16-20 km (0 over 200 s).
// The aspect term therefore fades from full weight at 10 km to none at 14 km; the range term still applies.
const BEAM_FULL_KM=10,BEAM_NONE_KM=14;
// Soft angular exposure cost only. Preserve the same closing reward, gear
// search and secondary range for both surface roles.
function coverAngle(obs,km,normal=40){
  return cruiser(obs)?normal-(normal-30)*threatWeight(km):normal;
}
function beamWeight(d){return globalThis.__WP14_FLAT_BEAM_COST?1:clamp((BEAM_NONE_KM-d)/(BEAM_NONE_KM-BEAM_FULL_KM),0,1);}  // switch: SIM A/B only
// Schlieffen's general close-manoeuvre risk. Observed torpedoes and multi-ship
// exposure are assessed independently and can require action at longer range.
const CLOSE_MANOEUVRE_KM=5;

// A turn into a nearby, clear battleship gun line must be survivable
// before a safer end position can be credited. The existing first 16 s
// check gets 4 s of look-through for a crossing that begins near its edge.
const TURN_WINDOW=20, EXPOSED_RUN=4, BRIEF_RUN=2;

// A trained battery is worth keeping, but it cannot justify starting a
// retreat on its own. Compare only courses which survived the same hull,
// crossfire, weapon and terrain checks. The next real shot must survive.
function forwardExchange(obs,subject,held,other,margin){
  if(!held||!other||!subject||obs.combatProfile?.solver!=='secondary_surface'||
     !obs.engagementLine||!obs.secondaryRangeKnown||!Number.isFinite(margin)||
     held.combo.target!==subject.id||other.combo.target!==subject.id||
     other.combo.side===held.combo.side||other.combo.gear<2)return false;
  const at=bearing(obs.own,subject);
  const angle=c=>c.mode==='track'?c.angle:c.mode==='heading'?Math.abs(signed(at-c.heading)):NaN;
  if(!(Math.abs(signed(at-obs.own.h))<90&&angle(held.combo)>90&&angle(other.combo)<90))return false;
  const range=Math.min(obs.secondaryRangeKm,obs.sustainedSecondaryRangeKm||obs.secondaryRangeKm);
  return other.score>held.score+margin&&other.risk<held.risk&&
    held.firstUseful!=null&&other.firstUseful!=null&&other.firstUseful<=held.firstUseful&&
    other.terminalTargetDistance<held.terminalTargetDistance&&other.terminalTargetDistance<=range&&
    other.targetSecondarySeconds>0&&other.firstDanger===null&&other.firstIntervention===null&&
    !other.collision&&!other.torpedoHits&&!other.marginConflict&&!other.pinned&&!other.deadEnd&&
    !other.shoreStall&&!other.earlyBeamSeconds&&!other.maxDualBeamRun&&
    (other.minimumTorpedoDistance??Infinity)>=Math.min(7,held.minimumTorpedoDistance??Infinity)&&
    other.closeTorpedoExposureSeconds<=held.closeTorpedoExposureSeconds&&
    other.geometryCost<=held.geometryCost&&other.flightExposure<=held.flightExposure&&
    other.broadsideExposureSeconds<=held.broadsideExposureSeconds;
}

// A close torpedo-capable contact can make a turn necessary without
// making this instant the best time to show the belt. Compare the
// same exit after a covered approach. This is a forecast, never a
// deferred helm order. Every frame still needs a valid new forecast.
function shelteredPass(obs,chosen,pool,scoreCourse,admission,hull,span){
  const w=obs.engagementWindow,p=chosen.passage,c=chosen.combo;
  if(!w||w.reserved||w.control||!p?.threat||p.run<EXPOSED_RUN||!chosen.armedPass||
     !chosen.armedBeamSeconds||chosen.collision||chosen.torpedoHits||chosen.turnReserve||
     !c.target||!admission||obs.combatProfile?.solver!=='secondary_surface'||
     obs.crossfireCourse||obs.torpedoViewTarget||!clearForTurn(obs,hull,span))return null;
  const bb=obs.batterySchedule?.sources.get(p.threat);
  if(!bb?.usable||bb.distance>BEAM_FULL_KM||bb.until+bb.flightTime>TURN_WINDOW)return null;
  const entry=pool.filter(v=>v.combo.target===c.target&&v.combo.side===c.side&&
    v.combo.mode==='heading'&&v.combo.gear>=2&&!v.turnReserve&&!v.plannedBreakAt&&
    !v.earlyBeamSeconds&&!v.maxDualBeamRun&&!v.collision&&!v.torpedoHits&&
    v.flightExposure<=chosen.flightExposure&&v.closeTorpedoExposureSeconds<=chosen.closeTorpedoExposureSeconds)
    .sort((a,b)=>a.geometryCost-b.geometryCost||b.earlyMinTorpedoKm-a.earlyMinTorpedoKm);
  if(!entry.length)return null;
  const first=entry.reduce((a,b)=>a.earlyMinTorpedoKm>=b.earlyMinTorpedoKm?a:b);
  const guard=Math.ceil(Math.max(w.helm,bb.until+bb.flightTime));
  const next=Math.ceil(Math.max(guard,chosen.firstUseful??0));
  const candidates=[];
  for(const after of new Set([guard,next])){
    if(!(after>0&&after<=TURN_WINDOW-w.helm))continue;
    const turn={after,reason:'cover_before_outward_turn',follow:{...c,gear:4}};
    const v=scoreCourse(first.combo,turn,true);
    if(v.collision||v.deadEnd||v.pinned||v.shoreStall||v.marginConflict||
       v.torpedoHits||v.maxDualBeamRun||v.flightExposure>chosen.flightExposure||
       !(v.terminalThreatRisk<=admission.limit&&v.escapeRoom>0&&v.exitSpeed>w.cruise*.45)||
       !(v.minimumTorpedoDistance>=2*w.radius+.65&&v.earlyMinTorpedoKm>=3*w.radius+.65)||
       v.closeTorpedoExposureSeconds>chosen.closeTorpedoExposureSeconds||
       v.earlyBeamSeconds+BRIEF_RUN>chosen.earlyBeamSeconds||
       v.passage.run+BRIEF_RUN>p.run||v.armedPass>=chosen.armedPass||
       v.armedBeamSeconds>=chosen.armedBeamSeconds||v.geometryCost>=chosen.geometryCost||
       v.overlapLoad>chosen.overlapLoad||v.targetSecondarySeconds<chosen.targetSecondarySeconds-w.helm||
       chosen.firstUseful!=null&&!(v.firstUseful!=null&&v.firstUseful<=chosen.firstUseful+.5))continue;
    candidates.push(v);
  }
  if(!candidates.length)return null;
  const pick=candidates.sort((a,b)=>a.armedPass-b.armedPass||b.score-a.score)[0];
  return {chosen:pick,review:{threat:p.threat,aimedAt:c.target,delay:pick.turnReserve.after,
    armed:[chosen.armedBeamSeconds,pick.armedBeamSeconds],exposure:[p.run,pick.passage.run],
    torpedo:[chosen.closeTorpedoExposureSeconds,pick.closeTorpedoExposureSeconds],
    firstUseful:[chosen.firstUseful,pick.firstUseful],weaponReleaseAuthorized:false}};
}
function turnPassageChoice(pool,prior) {
  if(!prior?.combo?.target||!prior.passage||prior.passage.run<EXPOSED_RUN||prior.collision)return null;
  const v=prior;
  // Compare the whole maneuver, not just the instantaneous rudder. When
  // inertia already makes exposure inevitable, reducing its duration is
  // still a material gain. Keep the subject and a viable return-fire window.
  const options=pool.filter(s=>{
    if(!s.passage||s.combo.target!==v.combo.target||s.collision||s.deadEnd||s.pinned||s.shoreStall||
       s.terminalThreatRisk&&!Number.isFinite(s.terminalThreatHeading))return false;
    const saved=v.passage.seconds-s.passage.seconds;
    if(saved<BRIEF_RUN||s.passage.run>v.passage.run-BRIEF_RUN||
       s.maxDualBeamRun>v.maxDualBeamRun||s.geometryCost+.03>=v.geometryCost||
       s.risk>v.risk*1.05||s.torpedoHits>v.torpedoHits||
       (s.passage.hits||0)>(v.passage.hits||0))return false;
    // Exposure to a *possible* launch is not an observed hit. Only trade
    // a small increase against a proportionately bigger beam reduction.
    if(s.earlyMinTorpedoKm<Math.min(v.earlyMinTorpedoKm-.30,CLOSE_MANOEUVRE_KM)||
       s.closeTorpedoExposureSeconds>v.closeTorpedoExposureSeconds+Math.min(2,saved*.15))return false;
    if(v.firstUseful!=null)return s.firstUseful!=null&&s.firstUseful<=v.firstUseful+2;
    return s.firstUseful!=null||s.targetSecondarySeconds>0||v.targetSecondarySeconds===0;
  });
  if(!options.length)return null;
  // Within one forecast step of the safest, retain the existing throttle
  // and sector when possible. The old scoring model breaks the remaining ties.
  const safest=Math.min(...options.map(s=>s.passage.seconds));
  const safe=options.filter(s=>s.passage.seconds<=safest+.5);
  const sameGear=safe.filter(s=>s.combo.gear===v.combo.gear);
  const paced=sameGear.length?sameGear:safe;
  const sameSide=paced.filter(s=>s.combo.side===v.combo.side);
  const pick=(sameSide.length?sameSide:paced).reduce((a,b)=>a.score>=b.score?a:b);
  const describe=v=>({target:v.combo.target,side:v.combo.side,angle:v.combo.angle??null,
    heading:v.combo.heading??null,gear:v.combo.gear,exposure:v.passage.run,
    firstUseful:v.firstUseful,torpedoHits:v.torpedoHits,geometryCost:+v.geometryCost.toFixed(3)});
  return {chosen:pick,review:{horizon:TURN_WINDOW,viable:options.length,
    threat:v.passage.threat,avoided:describe(v),alternative:describe(pick)}};
}
// Stale tracks still participate in collision and close approach checks.
// Decay only their hypothetical contribution to aggregate pressure.
function trackConfidence(e){
  if(e.visible!==false)return 1;
  return Math.max(.05,1-clamp(((e.lastSeenAge||0)-12)/48,0,1));
}
function pressure(own,enemies,posture=null,inbound=null,totalOnly=false,barrier=null,twin=null,reusable=null){
  let total=0,dominant=null;const threats=[];
  for(const e of enemies){
    if(!e.active)continue;
    if(twin&&reusable.has(e)){
      // Only matching visible BBs. Each changed or unobserved source
      // keeps its full calculation and its original place in the sum.
      const row=twin.pressure.threats.find(p=>p.id===e.id);
      if(row){
        threats.push(row);
        total+=row.pressure;
        if(!dominant||row.pressure>dominant.pressure)dominant=row;
        if(twin.bb.includes(row))posture.bb.push(row);
        if(e.profile.brawl>=2&&row.distance<row.closeDangerRange&&row.closeThreatEligible)posture.close=true;
      }
      continue;
    }
    const centerDistance=distance(own,e),uncertainty=e.uncertainty||0;
    const d=Math.max(.1,centerDistance-uncertainty),p=e.profile;
    if(d>p.range||e.cruiserDefense&&d>CRUISER_REVIEW_KM)continue;
    // On both sides of a headland, classify the future gun line from
    // this pair of poses. The current shadow is only a current observation.
    const maskedBattery=e.incomingBlocked||!!(inbound&&e.futurePosition&&e.incomingReviewed&&
      e.visible!==false&&!inbound(e,own));
    // Even behind a ridge, a close hull can take away manoeuvring room.
    if(maskedBattery&&d>=Math.min(CLOSE_MANOEUVRE_KM,p.closeRange)+2)continue;
    const b=bearing(own,e);
    const angular=uncertainty>=centerDistance?90:uncertainty?deg(Math.asin(uncertainty/Math.max(.1,centerDistance))):0;
    const bowAngle=Math.abs(signed(b-own.h));
    const a=Math.min(90,Math.min(bowAngle,180-bowAngle)+angular);
    const range=clamp((12/Math.max(2,d))**1.2,.2,4);
    let exposureShape;
    if((e.kind||p.binding?.kind)==='Battleship'){
      // Schlieffen handling preference against battleship fire. This score
      // ranks postures; it is not a penetration probability.
      const bowCost=.25*clamp((30-Math.max(0,Math.min(bowAngle,180-bowAngle)-angular))/30,0,1)**2;
      const sideCost=clamp((a-40)/50,0,1);
      exposureShape=Math.max(bowCost,sideCost);
    }else exposureShape=Math.sin(rad(a))**3;
    // §37 fade applies to every battleship aspect, bow or stern side (a stern-side-only full cost made the
    // pressure jump tenfold across 90 deg at long range; Codex review 12-10).
    if((e.kind||p.binding?.kind)==='Battleship')exposureShape*=e.cruiserDefense?threatWeight(d):beamWeight(d);
    const exposure=(p.overmatchFloor||.1)+(1-(p.overmatchFloor||.1))*exposureShape;
    const trend=e.battleshipTrend;
    const relief=trend?.trend==='declining'&&!uncertainty&&d>=trend.rangeKm-.1?
      1-.55*clamp((d-12)/10,0,1):1;
    // Own speed spoils the enemy's lead over long shell flights (live battle 9, 352-375 s: in a channel with 6 km of
    // free water ahead the planner held telegraph 2 and fell from 28 to 16.5 kn because a slower hull closes less and
    // nothing credited speed itself). Up to 30 % less hit pressure at full speed beyond ~14 km, none inside 4 km.
    const evasion=globalThis.__WP14_NO_SPEED_EVASION?1:  // switch: SIM A/B only
      1-SPEED_EVASION*clamp(Math.abs(own.speed||0)/30,0,1)*clamp((d-4)/10,0,1);
    const fireWeight=maskedBattery?0:e.fireWeight??1;
    const main=p.main*range*exposure*relief*evasion*fireWeight;
    const kind=e.kind||p.binding?.kind;
    const smallTorpedo=p.torpedoCapable&&(kind==='Destroyer'||kind==='Cruiser'||kind==='Submarine');
    // This inner loop needs only the two radial components. Building a
    // complete CPA/relationship report here dominated the Okinawa replay.
    const needClosure=!totalOnly||smallTorpedo;
    const ownKnots=needClosure?(own.speed||0)*Math.cos(rad(own.h-b)):0;
    const enemyKnots=needClosure?(e.speed||0)*Math.cos(rad(e.h-b)):0;
    const closingKnots=ownKnots-enemyKnots;
    const leaving=smallTorpedo&&Math.abs(e.speed)>=2&&enemyKnots*K>.005;
    const departing=leaving&&closingKnots*K<-.003;
    const pursued=leaving&&!departing;
    const kiting=smallTorpedo&&bowAngle>=115&&bowAngle<=165&&ownKnots*K<-.005;
    const chasing=leaving&&bowAngle<=65&&ownKnots*K>.005;
    const maintainedRelation=kiting||chasing;
    const directionWeight=maintainedRelation?.2:departing?.3:pursued?.6:smallTorpedo?1.4:1;
    // The generic brawling/secondary advantage radius is not a torpedo rush
    // boundary. For small torpedo ships, use the same 7 km concern envelope
    // as relationship assessment, then weight it by pursuit/kiting geometry.
    const closeDangerRange=Math.min(CLOSE_MANOEUVRE_KM,p.closeRange);
    // Recompute for each candidate pose. One island shadow is not a
    // prediction that the opponent cannot emerge around the headland.
    const masked=smallTorpedo&&e.visible!==false&&
      d<=Math.max(DEFAULT_ASSUMPTIONS.torpedoConcernRangeKm,closeDangerRange+2,posture?.zone||0)&&
      barrier?.(own,e);
    const close=masked?0:p.brawl*Math.max(0,1-d/(closeDangerRange+2))**2*4*directionWeight*(e.processingThreatFactor??1);
    const closeThreatEligible=smallTorpedo?(!masked&&!maintainedRelation&&!departing&&!pursued&&(e.processingThreatFactor??1)>=1):
      (d<=4||closingKnots>=0);
    const confidence=trackConfidence(e);
    const contribution=confidence*(main+close);
    if(maskedBattery&&!(close>0))continue;
    const row={id:e.id,distance:d,bearing:b,angle:a,pressure:contribution,weight:p.main*range*confidence*fireWeight,
      fireWeight,closingKmS:closingKnots*K,closeDangerRange,closeThreatEligible};
    total+=contribution;threats.push(row);
    if(!dominant||row.pressure>dominant.pressure)dominant=row;
    if(posture){
      if(p.brawl>=2&&d<closeDangerRange&&closeThreatEligible)posture.close=true;
      if(!maskedBattery&&(kind==='Battleship'||(!kind&&p.main>=.8))&&d<=Math.min(e.cruiserDefense?CRUISER_REVIEW_KM:16,p.range))posture.bb.push(row);
      if(smallTorpedo&&!masked){
        posture.minTorp=Math.min(posture.minTorp,d);
        const beam=clamp((a-45)/35,0,1),intruding=Math.max(0,1-d/posture.zone);
        const cost=(Math.max(0,1-d/7)*beam*(closingKnots>0?1:.25)+intruding*2)*(e.processingThreatFactor??1);
        posture.torpRisk=Math.max(posture.torpRisk,cost);
      }
    }
  }
  for(let i=0;i<threats.length;i++)for(let j=0;j<i;j++){
    const spread=axis(threats[i].bearing-threats[j].bearing);
    total+=.4*Math.min(threats[i].weight,threats[j].weight)*clamp((spread-45)/45,0,1);
  }
  // Additional pressure is the part beyond the strongest incoming source,
  // including the pairwise crossing-angle term. Never subtract our aim target.
  return {total,threats,dominantId:dominant?.id??null,
    overlapping:Math.max(0,total-(dominant?.pressure??0))};
}
// Relatives for one own pose and one enemy forecast slice. Pressure already
// computed each close approach: don't look up and project every torpedo ship
// again inside the time integration loop.
function poseThreats(own,enemies,zone,inbound,barrier,twin=null,reusable=null){
  const sample={x:own.x,n:own.n,h:own.h,speed:own.speed,slip:own.courseSlip,zone,bb:[],minTorp:Infinity,
    torpRisk:0,close:false,pressure:null,priority:null,credit:null};
  sample.pressure=pressure(own,enemies,sample,inbound,false,barrier,twin,reusable);
  return sample;
}

// Lifetime is one decide() call. Only the current forecast slice, exact hull
// state and actual applied orders are interchangeable. No quantized position,
// previous proposal, gun bank or held control is ever replayed.
class RolloutMemo {
  constructor(dt,zone,inbound,barrier){
    this.barrier=barrier;
    this.dt=dt;this.zone=zone;this.inbound=inbound;
    this.steps=new WeakMap();this.views=new WeakMap();this.visibleTwin=new WeakMap();
    this.sourceTwin=new WeakMap();
    this.reusable=new WeakSet();
    this.stepCount=0;this.viewCount=0;
  }
  // Forecasts generated together share the observed ship list. A branch
  // which only changes lost contacts has identical visible gunnery. This
  // does not merge collision, last-seen pressure or motion hypotheses.
  alignVisible(a,b){
    for(let t=0;t<a.length&&t<b.length;t++){
      const row=a[t],other=b[t];
      if(row.length!==other.length)continue;
      let same=true,shared=false;
      for(let j=0;j<row.length;j++){
        const p=row[j],q=other[j];
        if(p.id!==q.id||p.active!==q.active||p.visible!==q.visible||
          p.visible===true&&(!Object.is(p.x,q.x)||!Object.is(p.n,q.n)||!Object.is(p.h,q.h)||
            !Object.is(p.speed,q.speed)||!Object.is(p.yaw,q.yaw)||
            p.forecastStoppedAtLand!==q.forecastStoppedAtLand)){same=false;continue;}
        // These are projections of the same observation at the same
        // instant. Keep the comparison local to the fixed armament and
        // measured state which pressure() actually reads.
        if(p.visible===true&&p.active&&p.kind==='Battleship'&&q.kind===p.kind&&
           p.parameterId===q.parameterId&&p.profile&&q.profile&&
           p.uncertainty===q.uncertainty&&p.incomingReviewed===q.incomingReviewed&&
           p.incomingBlocked===q.incomingBlocked&&p.futurePosition===q.futurePosition&&
           p.fireWeight===q.fireWeight&&p.cruiserDefense===q.cruiserDefense&&
           p.processingThreatFactor===q.processingThreatFactor&&
           p.battleshipTrend?.trend===q.battleshipTrend?.trend&&p.battleshipTrend?.rangeKm===q.battleshipTrend?.rangeKm&&
           p.profile.main===q.profile.main&&p.profile.range===q.profile.range&&p.profile.brawl===q.profile.brawl&&
           p.profile.closeRange===q.profile.closeRange&&p.profile.overmatchFloor===q.profile.overmatchFloor){
          this.reusable.add(q);shared=true;
        }
      }
      if(same)this.visibleTwin.set(other,row);
      if(shared)this.sourceTwin.set(other,row);
    }
  }
  step(physics,own,gear,rudder){
    // One parent pose per identical control prefix, rooted at obs.own.
    // The three turning-radius hypotheses have independent transition trees.
    if(!Number.isInteger(gear)||!Number.isInteger(rudder)||gear< -1||gear>4||Math.abs(rudder)>2)
      return physics.step(own,gear,rudder,this.dt);
    let tree=this.steps.get(physics);
    if(!tree){tree=new WeakMap();this.steps.set(physics,tree);}
    let node=tree.get(own);
    const k=(gear+1)*5+rudder+2;
    if(node?.[k])return node[k];
    const next=physics.step(own,gear,rudder,this.dt);
    if(this.stepCount<16384){
      if(!node){node=[];tree.set(own,node);}
      node[k]=next;this.stepCount++;
    }
    return next;
  }
  view(own,enemies){
    // Clearing a full table can cause latency spikes. At the cap, simply
    // recompute misses; old entries remain valid until this decision ends.
    let byX=this.views.get(enemies);
    const row=byX?.get(own.x);
    if(row&&Object.is(row.x,own.x)&&Object.is(row.n,own.n)&&
       Object.is(row.h,own.h)&&Object.is(row.speed,own.speed)&&Object.is(row.slip,own.courseSlip))return row;
    const twin=this.sourceTwin.get(enemies)||this.visibleTwin.get(enemies);
    const common=twin&&this.views.get(twin)?.get(own.x);
    const identical=common&&Object.is(common.x,own.x)&&Object.is(common.n,own.n)&&
       Object.is(common.h,own.h)&&Object.is(common.speed,own.speed)&&Object.is(common.slip,own.courseSlip);
    const v=poseThreats(own,enemies,this.zone,this.inbound,this.barrier,identical?common:null,this.reusable);
    if(identical&&this.visibleTwin.get(enemies)===twin)v.visibleCredit=common;
    if(this.viewCount<32768){
      if(!byX){byX=new Map();this.views.set(enemies,byX);}
      byX.set(own.x,v);this.viewCount++;
    }
    return v;
  }
}
const SHIP_CONTACT_KM=.65;
function enemyForecast(observed,horizon,dt,branch,own=null){
  const states=clone(observed);
  function hiddenStep(e,tick){
    const speed=e.forecastSpeed??e.lastSpeed??0;
    const desired=branch==='approach'&&own?bearing(e,own):e.h;
    const delta=clamp(signed(desired-e.h),-(e.profile.maxTurn||2)*tick,(e.profile.maxTurn||2)*tick);
    // Do not accelerate a lost contact to the telemetry outlier threshold. Preserve
    // a higher observed speed (boost, upgrades), and the original reachability bound.
    const cruise=Math.min(e.profile.baseSpeedKnots||Infinity,e.profile.maxSpeed||35);
    e.forecastSpeed=speed+(branch==='approach'?clamp(cruise-speed,0,(e.profile.maxAcceleration||.5)*tick):0);
    const h=e.h+delta*.5;e.x+=Math.sin(rad(h))*e.forecastSpeed*K*tick;e.n+=Math.cos(rad(h))*e.forecastSpeed*K*tick;e.h=wrap(e.h+delta);
    // These are hypotheses only. The observed last position remains untouched,
    // and visible=false prevents either branch from becoming an aim target.
    e.uncertainty=.05;e.hypothesis=branch==='approach'?'bounded_turn_toward_own':'last_observed_course';
  }
  for(const e of states)if(e.visible===false){
    let age=e.lastSeenAge||0;
    // hiddenStep uses a narrow point hypothesis for pressure. Keep the original
    // observation envelope separately for collision admissibility, before stepping.
    e.lastSeenRadiusKm=Math.max(e.uncertainty||0,.05+(e.profile.maxSpeed||35)*K*age);
    while(age>1e-8){const tick=Math.min(dt,age);hiddenStep(e,tick);age-=tick;}
  }
  // Only the kinematic fields are written below. The packet was deep
  // copied on entry. Snapshot those fields without cloning every fixed
  // weapon table and threat profile into every half-second slot.
  const rows=[states.map(e=>({...e}))];
  for(let i=1;i<=horizon/dt;i++){
    for(let j=0;j<states.length;j++){
      const e=states[j],source=observed[j];
      if(source.visible===false){hiddenStep(e,dt);e.reachableRadius=(source.uncertainty||0)+(source.profile.maxSpeed||35)*K*i*dt;continue;}
      const yaw=branch==='continue'&&i*dt<=30?clamp(source.yaw||0,-2.5,2.5):0;
      const h=wrap(e.h+yaw*dt/2);e.x+=Math.sin(rad(h))*e.speed*K*dt;e.n+=Math.cos(rad(h))*e.speed*K*dt;
      e.h=wrap(e.h+yaw*dt);
    }
    rows.push(states.map(e=>({...e})));
  }
  return rows;
}
function comboKey(c){return [c.target,c.side,c.mode,c.angle??'',c.mode==='route'?'':c.heading??''].join('/');}
function intentKey(c){return [c.target,c.side,c.mode==='track'?(c.angle<90?'advance':'kite'):c.mode].join('/');}

function secondaryRangeOpportunity(own,enemy,{rangeKm=12.5,responseSeconds=20,rangeExponent=1.25,maxRangeEffect=3}={}){
  if(![rangeKm,responseSeconds,rangeExponent,maxRangeEffect].every(Number.isFinite)||
    rangeKm<=0||responseSeconds<=0||rangeExponent<=0||maxRangeEffect<1)throw Error('positive secondary opportunity assumptions required');
  const d=distance(own,enemy);
  if(enemy.active!==true||enemy.visible!==true||d>rangeKm||d<1e-8)
    return {weight:0,rangeEffect:0,sustainability:0,timeToRangeExitSeconds:null,rangeKm:d};
  const geometry=motionGeometry(own,enemy),opening=Math.max(0,-geometry.closingKmPerSecond);
  const exit=opening>1e-8?Math.max(0,rangeKm-d)/opening:null;
  // Relative effectiveness is normalized at the range limit, never an ideal
  // kilometre distance. Bounded inverse-range response is a policy hypothesis,
  // not measured accuracy, penetration, damage or additional gun mounts.
  const rangeEffect=clamp((rangeKm/Math.max(d,rangeKm*.2))**rangeExponent,1,maxRangeEffect);
  // Some output is still possible just before leaving the circle; discount
  // its continuity when separation outpaces our modeled response window.
  const sustainability=exit===null?1:.25+.75*clamp(exit/responseSeconds,0,1);
  return {weight:rangeEffect*sustainability,rangeEffect,sustainability,timeToRangeExitSeconds:exit,
    openingKmPerSecond:opening,rangeKm:d,responseSeconds,calibrated:false};
}

// Telegraph hysteresis belongs inside an unchanged engagement combination.
// It has no timed lock and cannot decide targets, sides or navigation order.
// Wire order mirror of control_feedback.next_axis (live battle 4): rudder first; the telegraph keeps priority
// when braking/reversing (wish <= 0) or getting under way (applied <= 1/4).
// Live battle 8 (21822-21842 s): two cruiser torpedoes were visible 16 s before impact (-15.5k, -15.1k) but the
// combat planner never simulated torpedoes in the water (only the transit rollout did). Each rollout step now
// sweeps the hull segment against every observed straight-running torpedo; a crossing counts as collision.
const defaultHull=hullGeometry();
function torpedoHull(model){
  const size=model.sharedMotion?.hullDimensionsM;
  // Same arena scale as land_distance.live_clearance: 30 m per native unit.
  return size?hullGeometry(size.length/1000,size.beam/1000):defaultHull;
}
function torpedoCrossings(a,b,torpedoes,t0,dt,hit,hull=defaultHull){
  let count=0;
  const turn=signed(b.h-a.h),sweep=distance(a,b),halfLength=hull.axis+hull.beam;
  for(let k=0;k<torpedoes.length;k++){
    if(hit.has(k))continue;
    const tp=torpedoes[k],ta=rad(tp.h),v=(tp.speed||0)*K,vx=Math.sin(ta)*v,vn=Math.cos(ta)*v;
    const x0=tp.x+vx*t0-a.x,n0=tp.n+vn*t0-a.n;
    const reach=halfLength+v*dt+sweep;
    if(x0*x0+n0*n0>reach*reach)continue;
    // In the body frame, sweep each short relative segment against the full
    // capsule, including round tips. Subdivide turns to limit rotation error.
    const steps=Math.max(1,Math.ceil(Math.abs(turn)/2));
    let lastL,lastB;
    for(let s=0;s<=steps;s++){
      const f=s/steps,hr=rad(a.h+turn*f),sn=Math.sin(hr),cs=Math.cos(hr);
      const x=x0+(vx*dt-(b.x-a.x))*f,n=n0+(vn*dt-(b.n-a.n))*f;
      const l=x*sn+n*cs,u=x*cs-n*sn;
      if(s&&segmentHitsHull(lastL,lastB,l,u,hull)){hit.add(k);count++;break;}
      lastL=l;lastB=u;
    }
  }
  return count;
}
function segmentHitsHull(l0,b0,l1,b1,hull){
  const {axis,beam}=hull;
  if(Math.min(b0,b1)>beam||Math.max(b0,b1)<-beam)return false;
  const dl=l1-l0,db=b1-b0,length2=dl*dl+db*db,r2=beam*beam;
  if(b0*b1<=0&&db!==0&&Math.abs(l0-dl*b0/db)<=axis)return true;
  if(Math.abs(l0)<=axis&&Math.abs(b0)<=beam||Math.abs(l1)<=axis&&Math.abs(b1)<=beam)return true;
  for(const tip of [-axis,axis]){
    const t=length2?clamp(((tip-l0)*dl-b0*db)/length2,0,1):0;
    if((l0+t*dl-tip)**2+(b0+t*db)**2<=r2)return true;
  }
  return false;
}
// Terminal-state escape test on the exact field. Fixed orders, no controller: if even the simplest hard turn,
// straight run or reverse cannot keep the hull clear for ESCAPE_SECONDS, the state is a dead end.
const ESCAPE_ORDERS=[[4,2],[4,-2],[4,0],[4,1],[4,-1]],ESCAPE_REVERSE=[[-1,0],[-1,2],[-1,-2]];
const ESCAPE_REDUCED=[3,2].flatMap(gear=>[2,-2,0,1,-1].map(rudder=>[gear,rudder]));
// Live battle 10 (3765-3800 s, 3412-3463 s): approaching a route corner near an island at speed, every fixed
// rudder order ran out of water inside the escape window, so the corner was scored a dead end and the guard
// crept in at telegraph 1 bow-on until 0.3 km off, instead of carrying way and turning with the route. The
// escape test therefore also follows the water route (steepest geodesic descent toward the goal) when one is
// supplied: a state from which the route itself can be sailed is free.
function routeRudder(s,desired){
  const err=signed(desired-s.h),lead=err-ROUTE_ESCAPE_LEAD_SECONDS*(s.yaw||0);
  return clamp(Math.round(lead/ROUTE_ESCAPE_DEG_PER_RUDDER),-2,2);
}
// RolloutMemo shares the very same object for an identical control prefix.
// Distinguish changes of inflow, yaw, thrust and applied helm even if the
// endpoints land in the same grid cell. One observation owns these caches.
function memoBranch(parent,object){
  let m=parent.get(object);
  if(!m){m=new Map();parent.set(object,m);}
  return m;
}
// Tactical movement and the escape proof both start at the observed
// control notches. A projection cannot skip input cadence or serialize
// the two axes when they are available together.
function moveControls(c,wish,independent,interval){
  const axis=independent?'both':nextAxis(c,wish);
  const dg=axis==='rudder'?0:Math.sign(wish.gear-c.gear);
  const dr=axis==='gear'?0:Math.sign(wish.rudder-c.rudder);
  c.gear+=dg;c.rudder+=dr;
  return dg||dr?interval:0;
}
// Estimate the water we could need for a combat turn, separately from
// the hull's tracking envelope. This is independent of the gun target.
function needsTurnRoom(obs,model){
  if(interruptsManeuver(obs)||obs.grounded||obs.own.obstructed)return true;
  const {turning_radius_km:r,propulsion:{max_forward:top},rudder_rate_per_second:rate}=model.motion;
  if(!(r>0&&top>0&&rate>0&&obs.secondaryRangeKnown&&obs.secondaryRangeKm>0))return true;
  const own=obs.own,heading=rad(own.h-(own.courseSlip||0));
  const u=K*own.speed*Math.sin(heading),v=K*own.speed*Math.cos(heading);
  const small=obs.destroyerScreen?.some(e=>!e.departing&&
    e.rangeKm<=CLOSE_MANOEUVRE_KM+2*r+Math.max(0,own.speed)*K/rate);
  if(small)return true;
  if(obs.lastSeenBattleships?.some(t=>t.age<=TERRAIN_COMMIT_SECONDS)){
    const recent=obs.lastSeenBattleships.filter(t=>t.age<=TERRAIN_COMMIT_SECONDS);
    for(const t of [4,8,12,16]){
      const p={...own,x:own.x+t*u,n:own.n+t*v};
      if(possibleBeam(p,recent,t,obs.lineOfFire))return true;
    }
  }
  // Closest approach over one helm response and a half circle at
  // the planning turn speed. Actual candidates still use the ship model.
  const horizon=1/rate+Math.PI*r/(.8*top*K);
  const pressureLimit=Math.min(obs.secondaryRangeKm,CLOSE_MANOEUVRE_KM+4*r);
  for(const e of obs.enemies){
    if(!e.active||e.visible===false)continue;
    const d=distance(own,e);
    if(d<CLOSE_MANOEUVRE_KM)return true;
    if((e.kind||e.profile?.binding?.kind)!=='Battleship'||e.profile?.binding?.mainBatteryAvailable===false)continue;
    const a=rad(e.h),speed=(e.speed||0)*K;
    const dx=speed*Math.sin(a)-u,dn=speed*Math.cos(a)-v;
    const x=e.x-own.x,n=e.n-own.n;
    const rate2=dx*dx+dn*dn,closing=-(x*dx+n*dn);
    if(!(closing>0&&rate2>0))continue;
    const t=Math.min(horizon,closing/rate2);
    if(Math.hypot(x+t*dx,n+t*dn)>=pressureLimit)continue;
    if(incomingLine(obs,e,own))return true;
    // The headland can cease to protect either ship during the approach.
    if(e.incomingReviewed&&obs.incomingForecast){
      const at=Math.min(t,TERRAIN_COMMIT_SECONDS);
      const p={...own,x:own.x+at*u,n:own.n+at*v};
      const q={x:e.x+at*(dx+u),n:e.n+at*(dn+v)};
      if(obs.waterGap?.(p)>0&&obs.waterGap(q)>0&&incomingLine(obs,e,p,q))return true;
    }
  }
  return false;
}

// This is a continuation of an already flown trajectory. Start with the
// gear and the helm that actually reached its last sample. In particular,
// the last rudder notch can still oppose a proposed turn.
function exitControls(planner,applied){
  return {gear:applied.gear,rudder:applied.rudder,wait:applied.navigationWait||0,
    interval:planner.navigationIntervalSeconds,independent:planner.independentHelm,
    axis:planner.torpedoHull?.axis};
}
function controlKey(c){
  return c?[c.gear,c.rudder,c.wait,c.interval,Number(c.independent),c.axis].join('/'):'';
}
// A near-shore turn can leave the outer manoeuvring margin for
// several seconds while the entire hull still clears the measured
// tracking tube. A short clear prefix cannot prove an outlet. Require
// another forward run in open clearance after crossing the narrow part.
function checkPassage(state,obs,physics,controls,startGap,margin){
  const tight=obs.trackingKm;
  if(typeof obs.pixelSweep!=='function'||!(controls?.axis>0)||!(state.speed>0)||
      !(tight>0&&tight<margin&&startGap>=margin))return null;
  for(const order of [...ESCAPE_ORDERS,...ESCAPE_REDUCED]){
    const run=flyExit(state,obs,physics,()=>order,tight,startGap,controls,margin);
    if(run)return {viable:true,pinned:false,startGap,order:[...order],minimum:run.minimum,
      openGap:run.endGap,through:true};
  }
  return null;
}
function flyExit(state,obs,physics,steer,margin,startGap,controls,clearance=null){
  let s=state,gap=startGap,travelled=0,lowest=Infinity,open=0;
  const c=controls&&{...controls};
  for(let i=1;i<=ESCAPE_MAX_SECONDS*2&&(i<=ESCAPE_SECONDS*2||travelled<ESCAPE_DISTANCE_KM||clearance&&open<ESCAPE_DISTANCE_KM);i++){
    let [gear,rudder]=steer(s);
    if(c){
      if(c.wait<=1e-9)c.wait=moveControls(c,{gear,rudder},c.independent,c.interval);
      c.wait=Math.max(0,c.wait-.5);
      gear=c.gear;rudder=c.rudder;
    }
    const prev=s;s=physics.step(s,gear,rudder,.5);
    const run=distance(prev,s);travelled+=run;
    if(c&&Number.isFinite(c.axis)){
      // Same conservative segment bound as TerrainField.capsule: include
      // the end caps' movement while the centre translates and rotates.
      const now=obs.terrainGap(s);
      let bound=Math.min(gap,now)-.5*(run+c.axis*Math.abs(rad(signed(s.h-prev.h))));
      if(bound<(clearance||margin)&&bound>=obs.trackingKm&&obs.pixelSweep){
        const refined=obs.pixelSweep(prev,s);
        if(Number.isFinite(refined))bound=refined;
        else if(clearance)return null;
      }
      if(clearance){
        if(!(bound>=margin&&s.speed>0))return null;
        open=bound>=clearance?open+run:0;
      }
      lowest=Math.min(lowest,bound);
      gap=now;
    }else if(i%2===0){
      gap=obs.terrainGap(s);lowest=Math.min(lowest,gap);
    }
    if(lowest<margin)return null;
  }
  if(c&&travelled<ESCAPE_DISTANCE_KM)return null;
  if(clearance&&!(open>=ESCAPE_DISTANCE_KM&&gap>=clearance))return null;
  return {end:s,endGap:gap,minimum:lowest};
}
function escapeFrom(state,obs,physics,route=null,controls=null){
  const startGap=obs.terrainGap(state);
  if(startGap>=ESCAPE_OPEN_WATER_KM)return {viable:true,startGap,order:null};
  const memo=memoBranch(memoBranch(obs.escapeMemo||(obs.escapeMemo=new Map()),physics),state);
  // Route-specific exits share the fixed-order proof. The test of a
  // different destination must not re-run fifteen identical turns.
  const fixedKey='fixed|'+controlKey(controls);
  const key=route?'route:'+route.key+'|'+fixedKey:fixedKey;
  if(memo.has(key))return memo.get(key);
  const reverse=(state.speed||0)<9;
  const margin=Math.min(ESCAPE_MARGIN_KM,obs.manoeuvreKm,Math.max(0,startGap-.02));
  let result={viable:false,startGap,order:null};
  const trial=steer=>flyExit(state,obs,physics,steer,margin,startGap,controls);
  const find=orders=>{
    for(const order of orders){
      const run=trial(()=>order);
      if(run)return {viable:true,pinned:order[0]<0,startGap,order:[...order],minimum:run.minimum};
    }
    return null;
  };
  if(memo.has(fixedKey))result=memo.get(fixedKey);
  else{
    result=find(ESCAPE_ORDERS)||result;
    // Turning radius changes with speed. Try powered alternatives
    // over the same minimum distance before declaring a dead end.
    if(!result.viable&&controls)result=find(ESCAPE_REDUCED)||result;
    if(!result.viable)result=checkPassage(state,obs,physics,controls,startGap,margin)||result;
    // Route-follow and backing out are disjoint speed regimes.
    if(!result.viable&&reverse)result=find(ESCAPE_REVERSE)||result;
    memo.set(fixedKey,result);
  }
  // Only a hull carrying way follows the route out (SIM live10_3405: admitting it for a stopped hull removed the
  // pinned cost of stopping and the ship sat 15 s); a slow hull keeps the fixed and reverse orders.
  if(!result.viable&&route&&(state.speed||0)>=ROUTE_ESCAPE_MIN_KN&&!globalThis.__WP14_NO_ROUTE_ESCAPE){  // switch: SIM A/B only
    for(const gear of [4,2]){
      if(trial(s=>{const h=route.heading(s);return [gear,Number.isFinite(h)?routeRudder(s,h):0];})){
        result={viable:true,pinned:false,startGap,order:[gear,'route']};break;}
    }
  }
  memo.set(key,result);return result;
}
function threatEscapeRisk(state,enemies,obs,physics){
  const branches=obs.threatEscapeMemo??=new WeakMap();
  let forecast=branches.get(enemies);
  if(!forecast){
    forecast={active:enemies.filter(e=>e.active),positions:[],byDynamics:new WeakMap()};
    branches.set(enemies,forecast);
  }
  const memo=memoBranch(forecast.byDynamics,physics);
  const key=state;
  if(memo.has(key))return memo.get(key);
  const {active,positions}=forecast;
  if(!active.length)return {risk:0,heading:null,policies:0};
  // This is the residual escape cost *after* the simulated contact. The
  // end of the roll and these extra full-speed exits are too far away
  // to count a transitory island shadow again. Keep this upper bound
  // separate from pressure on the actual candidate trajectory.
  const now=pressure(state,active,null,null,false,obs.lineOfFire?.screenedApproach);
  let wx=0,wn=0,w=0;
  for(const t of now.threats){const e=active.find(e=>e.id===t.id);wx+=t.pressure*e.x;wn+=t.pressure*e.n;w+=t.pressure;}
  if(w<=0){const r={risk:0,heading:null,policies:0};memo.set(key,r);return r;}
  const away=bearing({x:wx/w,n:wn/w},state);
  const terrain=typeof obs.terrainGap==='function'&&!globalThis.__WP14_NO_FIELD_TACTICS,margin=obs.manoeuvreKm||.34;
  // This enemy forecast belongs to one hypothesis. Its positions do not
  // depend on our escape order, firing target, or propulsion branch.
  let best=null;
  // Four exits often issue the same first rudder orders. Only an exact
  // prefix under this physics instance, start state and forecast can
  // reuse a terrain-checked step and cumulative pressure.
  const root={};
  for(const heading of [state.h,away,away-60,away+60].map(h=>(h+360)%360)){
    let s=state,risk=0,blocked=false,parent=root;
    for(let t=THREAT_ESCAPE_DT;t<=THREAT_ESCAPE_SECONDS+1e-9;t+=THREAT_ESCAPE_DT){
      const rudder=routeRudder(s,heading),key=rudder+2;
      if(parent[key]){
        parent=parent[key];s=parent.s;risk=parent.risk;
        if(best&&risk>=best.risk)break;
        continue;
      }
      s=physics.step(s,4,rudder,THREAT_ESCAPE_DT);
      if(terrain&&obs.terrainGap(s)<margin){blocked=true;break;}
      const moved=positions[t]??=active.map(e=>{const go=Math.max(0,e.speed||0)*K*t;
        return {...e,x:e.x+Math.sin(rad(e.h||0))*go,n:e.n+Math.cos(rad(e.h||0))*go};});
      const pace=clamp(Math.abs(s.speed)/30,0,1);
      risk+=pressure(s,moved,null,null,true,obs.lineOfFire?.screenedApproach).total*(1+.5*(1-pace)+(s.speed<-.5?.2:0))*THREAT_ESCAPE_DT;
      parent[key]={s,risk};parent=parent[key];
      if(best&&risk>=best.risk)break; // Only nonnegative costs remain.
    }
    if(!blocked&&(best===null||risk<best.risk))best={risk,heading};
  }
  // Every recovery runs into land: keep the window's own terminal pressure for the whole look-ahead.
  const result=best?{...best,policies:4}:{risk:now.total*THREAT_ESCAPE_SECONDS*1.5,heading:null,policies:0};
  memo.set(key,result);return result;
}
function breakOptions(state,obs,physics,controls){
  const memo=memoBranch(memoBranch(obs.breakMemo||(obs.breakMemo=new Map()),physics),state);
  const key=controlKey(controls);
  if(memo.has(key))return memo.get(key);
  const startGap=obs.terrainGap(state),margin=Math.min(ESCAPE_MARGIN_KM,obs.manoeuvreKm,Math.max(0,startGap-.02)),out=[];
  for(const order of ESCAPE_ORDERS){
    const run=flyExit(state,obs,physics,()=>order,margin,startGap,controls);
    if(run)out.push({gear:order[0],rudder:order[1],...run});
  }
  memo.set(key,out);return out;
}
function nextAxis(applied,wish){
  const gear=applied.gear!==wish.gear,rudder=applied.rudder!==wish.rudder;
  if(gear&&rudder)return globalThis.__WP14_GEAR_FIRST||wish.gear<=0||applied.gear<=1?'gear':'rudder';  // switch: SIM A/B only
  return gear?'gear':rudder?'rudder':null;
}
// A stern chase can lose its useful battery without ever crossing the
// boundary in the next rollout: we may already be outside. Reserve space
// for one helm/engine response, using radial motion, not a fixed distance.
function sternContact(obs,target,response){
  const own=obs.own,radius=obs.secondaryRangeKm;
  if(!target?.active||target.visible===false||obs.secondaryRangeKnown===false||
     !(radius>0&&response>0&&own.speed>0)||!Number.isFinite(target.speed))return null;
  const d=distance(own,target),b=bearing(own,target);
  const away=-own.speed*K*Math.cos(rad(own.h-b));
  const pursuit=-target.speed*K*Math.cos(rad(target.h-b));
  if(!(away>0&&pursuit>0&&d>CLOSE_MANOEUVRE_KM&&d<=obs.mainRangeKm))return null;
  const opening=away-pursuit;
  const reserve=Math.min(Math.max(0,radius-CLOSE_MANOEUVRE_KM)/2,away*response);
  const inside=radius-reserve;
  const projected=d+opening*response;
  if(projected<=inside)return null;
  return {id:target.id,range:d,radius,inside,opening,projected,response};
}
function gainsPrincipalSecondaryTime(base,next){
  return next.targetSecondarySeconds-base.targetSecondarySeconds>=GEAR_DWELL_SECONDS&&
    next.opportunity>=base.opportunity&&next.collision<=base.collision&&next.risk<=base.risk&&
    next.maxDualBeamRun<=base.maxDualBeamRun&&next.torpedoHits<=base.torpedoHits;
}

function dwellForecast(results,chosen,priorGear){
  return results.find(v=>v.combo.gear===priorGear&&comboKey(v.combo)===comboKey(chosen.combo)&&
    v.collision<=chosen.collision&&v.maxDualBeamRun<=chosen.maxDualBeamRun&&
    v.torpedoHits<=chosen.torpedoHits&&!gainsPrincipalSecondaryTime(v,chosen));
}

// Cover is a property of the forecast hull path, independent of its recipient.
// Use the existing distance fade, pressure shape and time window. Compare
// courses with the same controls for each candidate, including partial arcs.
function coverCourses(obs){
  const light=cruiser(obs);
  if(!obs.engagementLine||(!light&&(obs.crossfireCourse||obs.enemies.filter(e=>e.active).length<2)))return [];
  const threats=obs.enemies.filter(e=>e.active&&e.visible!==false&&
    (e.kind||e.profile?.binding?.kind)==='Battleship'&&
    distance(obs.own,e)<=Math.min(light?CRUISER_REVIEW_KM:BEAM_NONE_KM,e.profile.range)&&
    (light||e.incomingReviewed?incomingLine(obs,e,obs.own):mainLineClear(obs,e,obs.own)));
  // The two extreme bearings alone miss the balanced course between a
  // close battleship and a second, more distant crossing line.
  const candidates=threats.map(e=>{
    const rel=signed(bearing(obs.own,e)-obs.own.h),angle=axis(rel);
    if(angle<30)return null;
    const desired=coverAngle(obs,distance(obs.own,e),35);
    const shift=Math.sign(rel)*(Math.abs(rel)-(Math.abs(rel)<=90?desired:180-desired));
    return {id:e.id,shift,heading:wrap(obs.own.h+shift)};
  }).filter(Boolean).sort((a,b)=>a.shift-b.shift);
  const outer=candidates.length<=2?candidates:[candidates[0],candidates.at(-1)];
  if(!light||threats.length<2||!candidates.length)return outer;
  const incoming=threats.map(e=>({relative:signed(bearing(obs.own,e)-obs.own.h),
    weight:threatWeight(distance(obs.own,e))}));
  let best=Infinity,shift=0;
  for(let d=-90;d<=90;d++){
    let peak=0;
    for(const t of incoming)peak=Math.max(peak,t.weight*Math.max(0,axis(t.relative-d)-30));
    if(peak<best||peak===best&&Math.abs(d)<Math.abs(shift)){best=peak;shift=d;}
  }
  if(outer.some(c=>Math.abs(c.shift-shift)<1))return outer;
  return [{shift,heading:wrap(obs.own.h+shift),balanced:true},...outer];
}
// Output and risk have different worst branches. Select the least profitable
// firing forecast for yield, but always use the envelope of physical risk.
const HIGH_RISK_FIELDS=['collision','maxDualBeamRun','earlyBeamSeconds','maxBroadsideRun','earlyPeakAspect',
  'broadsideExposureSeconds','crossfireSeconds','closeTorpedoExposureSeconds','torpedoHits','marginConflict','geometryCost',
  'terminalThreatRisk','risk','peak','tailPressure','coverCost','outsideRisk','angleDebt','flightExposure','mobilityDebt','armedPass','armedBeamSeconds','approachLoad','overlapLoad'];
function guardedForecast(variants){
  const result={...variants.reduce((a,b)=>a.score<b.score?a:b),branchCount:variants.length};
  if(variants.length>1)for(const v of variants){
    if(result.finish&&(!v.finish||result.finish.main>0&&
        (v.finish.main===0||v.finish.coverage<result.finish.coverage)))result.finish=v.finish;
    // A rejoin must gain ground in every retained motion hypothesis.
    if(result.rejoinGainKm!=null)
      result.rejoinGainKm=Math.min(result.rejoinGainKm,v.rejoinGainKm??0);
    if(v.terminalThreatRisk>result.terminalThreatRisk)result.terminalThreatHeading=v.terminalThreatHeading;
    for(const key of HIGH_RISK_FIELDS)if(v[key]>result[key])result[key]=v[key];
    for(const key of ['escapeRoom','minimumBeamDistance','exitSpeed','responseRoom'])
      if(v[key]<result[key])result[key]=v[key];
    if(result.cycleBarrels!=null)result.cycleBarrels=Math.min(result.cycleBarrels,v.cycleBarrels??0);
    if(result.releaseBarrels!=null)result.releaseBarrels=Math.min(result.releaseBarrels,v.releaseBarrels??0);
    if(result.baseProgressKm!=null)result.baseProgressKm=Math.min(result.baseProgressKm,v.baseProgressKm??-Infinity);
    if(v.earlyMinTorpedoKm<result.earlyMinTorpedoKm)result.earlyMinTorpedoKm=v.earlyMinTorpedoKm;
    if(v.minimumTorpedoDistance!=null&&v.minimumTorpedoDistance<(result.minimumTorpedoDistance??Infinity))
      result.minimumTorpedoDistance=v.minimumTorpedoDistance;
    if(v.firstIntervention!=null&&(result.firstIntervention==null||v.firstIntervention<result.firstIntervention)){
      result.firstIntervention=v.firstIntervention;result.interventionTarget=v.interventionTarget;
    }
    if(v.firstDanger!=null&&(result.firstDanger==null||v.firstDanger<result.firstDanger)){
      result.firstDanger=v.firstDanger;result.firstDangerReason=v.firstDangerReason;
    }
  }
  result.worstPressure=result.peak;
  return result;
}

function compareSameFlank(paths,nominated,{ranking=[],finishing=null}={}){
  const primary=paths.filter(v=>v.combo.target===nominated);
  const productive=v=>v.firstUseful!=null||v.targetSecondarySeconds>0;
  const useful=primary.filter(productive);
  const best=group=>group.reduce((a,b)=>!a||b.score>a.score?b:a,null);
  const incumbent=best(useful.length?useful:primary);
  const value=id=>ranking.find(c=>c.id===id)?.value;
  const nominatedValue=value(nominated);
  const productiveGain=v=>{
    if(finishing===nominated||ranking.find(r=>r.id===v.combo.target)?.finishDeferred)return false;
    const candidateValue=value(v.combo.target);
    // Compare the value of useful damage, including the strategic benefit
    // of removing a low-health vessel. Do not let a better helm score erase it.
    return !Number.isFinite(nominatedValue)||!Number.isFinite(candidateValue)||
      v.effectiveOutput*candidateValue>incumbent.effectiveOutput*nominatedValue*TARGET_PRIORITY_DEFAULTS.switchRatio;
  };
  const alternatives=paths.filter(v=>v.combo.target!==nominated&&productive(v)&&
    v.collision===0&&v.torpedoHits===0&&v.earlyBeamSeconds<2&&v.maxDualBeamRun<2);
  const challenger=best(alternatives.filter(v=>!incumbent||
    v.closeTorpedoExposureSeconds<=incumbent.closeTorpedoExposureSeconds+.5&&
    v.terminalThreatRisk<=incumbent.terminalThreatRisk+1));
  // Both courses must be useful. A shot at a better-bearing contact can
  // protect us from the whole group AND provide more usable output.
  if(incumbent&&useful.length){
    const dominates=best(alternatives.filter(v=>
      v.terminalThreatRisk<=incumbent.terminalThreatRisk+1&&
      v.closeTorpedoExposureSeconds<=incumbent.closeTorpedoExposureSeconds+.5&&
      v.risk<=incumbent.risk&&v.coverCost<=incumbent.coverCost&&
      v.score>incumbent.score+.04&&v.effectiveOutput>incumbent.effectiveOutput+.04&&productiveGain(v)));
    if(dominates)return {nominated,selected:dominates.combo.target,reason:'better_protected_output'};
  }
  // Losing one high-scoring course is insufficient if another safe course
  // still serves the same subject. Changes require a feasibility transition.
  const exposed=useful.length>0&&useful.every(v=>v.earlyBeamSeconds>=4);
  if(challenger&&(!useful.length||exposed)){
    return {nominated,selected:challenger.combo.target,
      reason:exposed?'all_productive_courses_exposed':'no_productive_course'};
  }
  return {nominated,selected:(incumbent||best(paths)).combo.target,
    reason:incumbent?'retain_feasible_subject':'only_admissible_alternative'};
}

function selectStableSpeed(current,chosen,{enabled=true,strategyMode,urgent=false}={}){
  const audit={eligible:false,retained:false,reason:'outside_stable_speed_comparison',
    thresholdsArePolicyAssumptions:true,holdSeconds:null};
  if(!enabled||!current||!chosen||strategyMode!=='sustain_duel'||urgent||
    comboKey(current.combo)!==comboKey(chosen.combo)||current.combo.target===null||
    current.collision!==0||!Number.isFinite(current.score)||!Number.isFinite(chosen.score))return {chosen,audit};
  if(current.combo.gear===chosen.combo.gear){audit.reason='telegraph_unchanged';return {chosen,audit};}
  const steps=Math.abs(chosen.combo.gear-current.combo.gear),opposite=current.combo.gear*chosen.combo.gear<0;
  // Score units are conditional salvo/secondary opportunity minus pressure,
  // not measured damage. A reversal also spends braking/engine-power time.
  const threshold=.18+.05*steps+(opposite?.20:0),gain=chosen.score-current.score;
  const improvesDeadline=key=>current[key]!==null&&Number.isFinite(current[key])&&
    (chosen[key]===null||Number.isFinite(chosen[key])&&chosen[key]>=current[key]+.5);
  const materialRiskChange=current.geometryCost-chosen.geometryCost>=.03||
    improvesDeadline('firstDanger')||improvesDeadline('firstIntervention')||
    current.maxBroadsideRun>=2&&current.maxBroadsideRun-chosen.maxBroadsideRun>=1||
    current.closeTorpedoExposureSeconds-chosen.closeTorpedoExposureSeconds>=.5||
    current.risk-chosen.risk>=Math.max(5,.2*current.risk)&&current.peak-chosen.peak>=.15;
  const materialOutputChange=(current.firstUseful===null&&chosen.firstUseful!==null)||
    Number.isFinite(current.firstUseful)&&Number.isFinite(chosen.firstUseful)&&chosen.firstUseful<=current.firstUseful-1||
    chosen.opportunity-current.opportunity>=1||gainsPrincipalSecondaryTime(current,chosen);
  Object.assign(audit,{eligible:true,fromGear:current.combo.gear,proposedGear:chosen.combo.gear,
    scoreGain:gain,changeThreshold:threshold,controlSteps:steps,oppositeThrust:opposite,
    materialRiskChange,materialOutputChange});
  if(materialRiskChange||materialOutputChange){audit.reason='material_risk_or_output_change';return {chosen,audit};}
  if(gain>=threshold){audit.reason='material_score_gain';return {chosen,audit};}
  Object.assign(audit,{retained:true,reason:'small_gain_does_not_cover_telegraph_change'});
  return {chosen:current,audit};
}

function terrainSteeringAt(combo,elapsed,routeGuide){
  if(combo.breakAt==null||elapsed<combo.breakAt)return combo;
  const followRoute=elapsed>=combo.breakAt+BREAK_TURN_SECONDS&&routeGuide?.goals.has(combo.target);
  return {target:combo.target,side:combo.side,mode:followRoute?'route':'heading',heading:combo.breakHeading,gear:4};
}

function opensFiringLine(review,c){
  const required=review?.get(c.target)?.requiredCourse;
  return !required||(c.mode===required.mode&&c.gear===required.gear&&
    c.side===required.side&&c.angle===required.angle);
}

// One imminent reload cycle. The angle comes from this installation's
// working mounts. Do not lock the rudder or ask the gunner to wait.
function stanceRequest(obs,model,postures){
  const line=obs.lineSearch;
  if(!line?.chosen||line.urgent||obs.crossfireCourse||obs.grounded||obs.own.obstructed||
     obs.openingDeparture?.active||obs.engagementLine?.exception||obs.torpedoViewTarget||
     interruptsManeuver(obs)||!obs.combatProfile||!obs.secondaryRangeKnown)return null;
  const target=obs.enemies.find(e=>e.id===line.chosen&&e.active&&e.visible!==false);
  if(!target||obs.lineReview?.get(target.id)?.blocked)return null;
  const km=distance(obs.own,target);
  if(km>obs.mainRangeKm||km<=CLOSE_MANOEUVRE_KM||!mainLineClear(obs,obs.own,target))return null;
  const rel=signed(bearing(obs.own,target)-obs.own.h);
  const front=Math.abs(rel)<90,side=Math.sign(rel)||obs.commitment?.side||1;
  const aperture=front?postures.bow:postures.stern;
  const active=model.mounts.filter((m,i)=>obs.bank[i]?.available!==false);
  const barrels=active.reduce((n,m)=>n+m.barrels,0);
  const bearingNow=active.reduce((n,m)=>n+(canBear(m,rel)?m.barrels:0),0);
  if(!barrels||!active.every(m=>canBear(m,side*aperture)))return null;
  const clock=hullCycle.reloadState(obs.bank,obs.now);
  if(!Number.isFinite(clock.lastReadyAt))return null;
  // Reaching the horizontal limit is not the end of a firing pass. If
  // one bank is now ready, compare whether it is still trained when the
  // other group comes up. A new reload ends the need on its own.
  const continuing=bearingNow===barrels;
  if(continuing&&(!clock.anyReady||obs.commitment?.target!==target.id||
      obs.commitment.side!==side||clock.lastReadyAt<=obs.now))return null;
  return {target:target.id,side,front,angle:aperture,barrels,bearingNow,continuing,
    horizon:clock.reloadSeconds,readyIn:Math.max(0,clock.lastReadyAt-obs.now)};
}

// A small same-side swing can expose the loaded bank before a long
// return turn is safe. Choose only among paths that passed the complete
// collision, exposure, recovery, terrain and terminal admission tests.
function recoverFiringStance(obs,chosen,pool,window){
  const req=obs.stanceRequest;
  if(!req||!chosen||chosen.combo.target!==req.target||window?.reserved||window?.converging||
     chosen.collision||chosen.combo.gear<2||chosen.cycleBarrels==null)return null;
  const fullAtRelease=v=>v.releaseBarrels>=req.barrels;
  if(chosen.cycleBarrels>=req.barrels&&fullAtRelease(chosen))return null;
  const phase=window?.control?.phase;
  if(phase==='power_and_cover'||phase==='reload_closed')return null;
  const options=pool.filter(v=>v.combo.target===req.target&&v.combo.side===req.side&&
    v.combo.mode==='track'&&v.combo.angle===req.angle&&v.combo.gear>=2&&
    (v.cycleBarrels>chosen.cycleBarrels||v.cycleBarrels===chosen.cycleBarrels&&
     fullAtRelease(v)&&!fullAtRelease(chosen))&&v.firstUseful!=null&&
    !v.collision&&!v.torpedoHits&&!v.marginConflict&&!v.deadEnd&&!v.pinned&&v.firstLandContact==null&&
    !v.armedBeamSeconds&&!v.earlyBeamSeconds&&!v.maxDualBeamRun&&
    v.flightExposure<=chosen.flightExposure+.05&&v.armedPass<=chosen.armedPass&&
    v.escapeRoom>=Math.min(1,chosen.escapeRoom)&&v.terminalThreatRisk<=chosen.terminalThreatRisk+1&&
    v.earlyMinTorpedoKm>=Math.min(5,chosen.earlyMinTorpedoKm-.1)&&
    v.closeTorpedoExposureSeconds<=chosen.closeTorpedoExposureSeconds&&
    v.targetSecondarySeconds>=chosen.targetSecondarySeconds&&
    (chosen.firstUseful==null||v.firstUseful<=chosen.firstUseful+1)&&
    (chosen.baseProgressKm==null||v.baseProgressKm>=Math.max(0,chosen.baseProgressKm))&&
    (v.effectiveOutput>chosen.effectiveOutput||fullAtRelease(v)&&v.cycleBarrels===chosen.cycleBarrels));
  const best=options.sort((a,b)=>b.cycleBarrels-a.cycleBarrels||
    (b.releaseBarrels??0)-(a.releaseBarrels??0)||
    Number(b.combo.gear===chosen.combo.gear)-Number(a.combo.gear===chosen.combo.gear)||b.score-a.score)[0];
  return best?{chosen:best,audit:{reason:'restore_current_battery',target:req.target,side:req.side,
    priorBarrels:chosen.cycleBarrels,expectedBarrels:best.cycleBarrels,firstUseful:best.firstUseful,
    priorAtRelease:chosen.releaseBarrels,alignedAtRelease:best.releaseBarrels,readyIn:req.readyIn,
    angle:req.angle,gear:best.combo.gear,weaponReleaseAuthorized:false}}:null;
}

// At equal or lower physical risk and without giving up a main shot,
// use a better part of the same side's secondary arc. Only compare the
// already admitted trajectories, not a new steering command.
function recoverSecondaryStance(obs,chosen,pool,window){
  const c=chosen.combo;
  if(!obs.engagementLine||!obs.secondaryRangeKnown||!c.target||c.gear<2||chosen.collision||
     !obs.combatProfile||obs.engagementLine.homeDefense?.returning||window?.reserved||
     window?.converging||window?.control||obs.lineSearch?.urgent||obs.crossfireCourse||
     obs.torpedoViewTarget||obs.openingDeparture?.active||interruptsManeuver(obs))return null;
  if(chosen.turnReserve?.reason==='duel_with_exit')return null;
  const picks=pool.filter(v=>v!==chosen&&v.combo.target===c.target&&v.combo.side===c.side&&
    v.combo.gear===c.gear&&!v.deadEnd&&!v.pinned&&!v.marginConflict&&
    v.armedBeamSeconds<=chosen.armedBeamSeconds&&v.earlyBeamSeconds<=chosen.earlyBeamSeconds&&
    v.closeTorpedoExposureSeconds<=chosen.closeTorpedoExposureSeconds&&
    v.flightExposure<=chosen.flightExposure&&v.angleDebt<=chosen.angleDebt&&
    v.escapeRoom>=Math.min(1,chosen.escapeRoom)&&v.terminalThreatRisk<=chosen.terminalThreatRisk&&
    v.secondaryRawSeconds>=chosen.secondaryRawSeconds&&v.fullSeconds>=chosen.fullSeconds&&
    (chosen.firstUseful==null||v.firstUseful!=null&&v.firstUseful<=chosen.firstUseful)&&
    gainsPrincipalSecondaryTime(chosen,v));
  const best=picks.sort((a,b)=>b.targetSecondarySeconds-a.targetSecondarySeconds||b.score-a.score)[0];
  return best?{chosen:best,audit:{reason:'restore_secondary_fire',target:c.target,side:c.side,gear:c.gear,
    before:chosen.targetSecondarySeconds,after:best.targetSecondarySeconds,weaponReleaseAuthorized:false}}:null;
}

// Compare the integrated worst incoming angle for the next manoeuvre,
// before assigning guns. Sum only excess above the cruiser protection angle.
// An actual torpedo or terrain veto remains stronger than this comparison.
// When the course to keep the battery bearing reaches a bank, a hull
// can still turn part-way towards the incoming bearings, or hold that
// firing quarter on less power. Check both on the full existing horizon.
// This is a search expansion, never a shore speed limit.
function coastalQuarter(obs,window,pool,floor,bow,score){
  if(obs.combatProfile?.solver!=='secondary_surface'||!obs.sweptExit||floor!==2||
     !window?.rivals?.length||!window.target||!obs.secondaryRangeKnown||!obs.lineOfFire?.arc||
     obs.grounded||obs.own.obstructed||obs.torpedoViewTarget||interruptsManeuver(obs)||
     unresolvedNearby(obs)||obs.engagementLine?.homeDefense?.returning)return [];
  const water=v=>!v.collision&&!v.torpedoHits&&!v.marginConflict&&!v.deadEnd&&!v.pinned;
  const viable=pool.filter(water);
  if(viable.some(v=>v.maxDualBeamRun<2)||
     !pool.some(v=>v.firstLandContact>0&&v.combo.gear===floor))return [];
  const target=obs.enemies.find(e=>e.id===window.target&&e.active&&e.visible!==false);
  const rivals=obs.enemies.filter(e=>window.rivals.includes(e.id)&&e.active&&e.visible!==false&&!e.incomingBlocked);
  if(!target||rivals.length<2)return [];
  const own=obs.own,aim=bearing(own,target);
  const p=rivals.reduce((a,e)=>({x:a.x+e.x/rivals.length,n:a.n+e.n/rivals.length}),{x:0,n:0});
  if(distance(own,p)<=window.radius)return [];
  let h=bearing(own,p);
  if(Math.abs(signed(h-own.h))>90)h=wrap(h+180);
  const accepted=[];
  for(const delta of [0,-bow/2,bow/2]){
    const heading=wrap(h+delta),side=Math.sign(signed(aim-heading))||window.side;
    const v=score({target:target.id,mode:'heading',heading,side,gear:floor});
    if(water(v)&&v.maxDualBeamRun<2&&v.targetSecondarySeconds>0)accepted.push(v);
  }
  const side=Math.sign(signed(aim-own.h))||window.side;
  const angle=Math.abs(signed(aim-own.h))>90?180-bow:bow;
  const air=Math.min(...viable.map(v=>v.flightExposure));
  for(const gear of [1,0]){
    if(!gear&&accepted.length)break;
    for(const flank of [side,-side]){
      const q=score({target:target.id,mode:'track',side:flank,angle,gear});
      if(water(q)&&!q.maxDualBeamRun&&!q.armedBeamSeconds&&!q.earlyBeamSeconds&&
         q.targetSecondarySeconds>0&&q.escapeRoom>0&&q.flightExposure<=air)accepted.push(q);
    }
  }
  // Do not abandon an already productive side for the exact bisector
  // if the actual incoming windows and the way out are no better there.
  return accepted.filter(v=>!accepted.some(q=>
    q.effectiveOutput>v.effectiveOutput&&q.secondary>v.secondary&&
    q.targetSecondarySeconds>v.targetSecondarySeconds&&q.escapeRoom>v.escapeRoom&&
    q.flightExposure<=v.flightExposure&&q.angleDebt<=v.angleDebt&&
    q.armedPass<=v.armedPass&&q.overlapLoad<=v.overlapLoad&&
    q.minimumTorpedoDistance>=Math.min(v.minimumTorpedoDistance,7)));
}

function protectedCruiserCourses(pool,obs,strategy){
  if(!cruiser(obs)||!pool.length||unresolvedNearby(obs)||
     !pool.every(v=>v.collision===0&&Number.isFinite(v.angleDebt)))return pool;
  const best=Math.min(...pool.map(v=>v.angleDebt));
  const safe=pool.filter(v=>v.angleDebt<=best+2);
  const window=obs.engagementWindow;
  if(window?.target&&!window.front&&!window.reserved){
    // The aft full battery can require more than 40 degrees from the
    // stern. Compare the real arc before settling for a single mount.
    for(const v of pool)if(v.combo.target===window.target&&v.combo.side===window.side&&
      v.combo.mode==='track'&&v.combo.angle===window.angle&&v.combo.gear>0&&
      !v.maxDualBeamRun&&v.earlyBeamSeconds===0&&!v.torpedoHits&&v.firstFullSalvo!=null&&
      v.angleDebt<=best+Math.max(2,150-window.angle)&&
      v.armedPass===0&&v.flightExposure<=Math.min(...safe.map(s=>s.flightExposure))+.25)safe.push(v);
  }
  // The existing full-salvo allowance also applies when the same
  // mounts discharge in separate groups before one nominal reload.
  const req=obs.stanceRequest;
  if(req&&!req.front&&window&&!window.reserved&&!window.converging&&
     window.pressing===0&&window.rivalDistance>obs.secondaryRangeKm){
    const shellLimit=Math.min(...safe.map(s=>s.flightExposure))+.05;
    for(const v of pool)if(v.combo.target===req.target&&v.combo.side===req.side&&
      v.combo.mode==='track'&&v.combo.angle===req.angle&&v.combo.gear>=2&&
      v.cycleBarrels>=req.barrels&&v.firstUseful!=null&&!v.armedBeamSeconds&&!v.armedPass&&
      !v.earlyBeamSeconds&&!v.maxDualBeamRun&&!v.torpedoHits&&!v.marginConflict&&
      v.flightExposure<=shellLimit&&v.angleDebt<=best+Math.max(2,150-req.angle))safe.push(v);
  }
  // A stationary course with a marginally better aspect may otherwise
  // exclude every powered exit before mobility and salvo timing are scored.
  if(obs.engagementWindow&&safe.every(v=>v.combo.gear<2)){
    const debt=Math.min(...safe.map(v=>v.mobilityDebt));
    for(const v of pool)if(v.combo.gear>=2&&v.mobilityDebt<debt&&v.angleDebt<=best+6&&
      !v.torpedoHits&&v.earlyBeamSeconds===0&&!v.maxDualBeamRun)safe.push(v);
  }
  const result=pool.filter(v=>safe.includes(v)||!safe.some(s=>
    s.torpedoHits<=v.torpedoHits&&s.maxDualBeamRun<=v.maxDualBeamRun&&
    s.earlyBeamSeconds<=v.earlyBeamSeconds&&s.closeTorpedoExposureSeconds<=v.closeTorpedoExposureSeconds+.5&&
    s.earlyMinTorpedoKm>=Math.min(5,v.earlyMinTorpedoKm-.15)));
  strategy.cruiserProtection={minimumMeanExcess:best,before:pool.length,after:result.length,
    limitKm:CRUISER_REVIEW_KM,angleDeg:30};
  return result;
}

// A single closing cruiser can make an indefinite bow track unsafe while
// leaving room for the next helm response. Forecast the approach together
// with a same-side exit, starting from the actual gear and rudder. Only the
// first order is issued; recheck both legs on the next observation.
function canPlanDuelExit(obs,strategy,active,assessments,rate,window,urgent){
  if(urgent||strategy.mode!=='sustain_duel'||obs.combatProfile?.solver!=='secondary_surface'||
     !obs.engagementLine||!obs.secondaryRangeKnown||active.length!==1||!(rate>0)||
     obs.crossfireCourse||interruptsManeuver(obs)||window?.reserved||window?.control||
     obs.grounded||obs.own.obstructed||obs.torpedoViewTarget||obs.engagementLine.homeDefense?.returning)return false;
  const e=active[0],a=assessments.find(x=>x.id===strategy.focus);
  return e.visible!==false&&a!=null&&e.id===a.id&&a.kind==='Cruiser'&&a.rangeKm>7&&
    a.rangeKm<=obs.secondaryRangeKm&&a.enemyApproachKmPerSecond>0&&
    a.ownApproachKmPerSecond>0&&Math.abs(a.ownRelativeBearingDeg)<75;
}

function forwardPass(chosen,pool,range){
  if(!chosen.combo.target||chosen.combo.mode!=='track'||chosen.combo.angle<=90)return null;
  // Both pressure terms are integrated on the same trajectory. Compare
  // them together, only within the existing side-change score margin.
  return pool.find(v=>v.turnReserve?.reason==='duel_with_exit'&&
    v.combo.target===chosen.combo.target&&v.terminalTargetDistance<=range&&
    v.firstDanger===null&&v.firstIntervention===null&&v.firstUseful!=null&&
    (chosen.firstUseful==null||v.firstUseful<=chosen.firstUseful)&&
    v.broadsideExposureSeconds<=chosen.broadsideExposureSeconds&&
    v.effectiveOutput>=chosen.effectiveOutput&&v.targetSecondarySeconds>=chosen.targetSecondarySeconds&&
    v.terminalThreatRisk+v.risk<=chosen.terminalThreatRisk+chosen.risk&&v.score+.3>=chosen.score)||null;
}

// Look ahead one centre-to-stop rudder travel, then check an actual way
// out. This is a candidate, never a delay timer or a forced turn. Match
// the existing approach and keep a hard inbound torpedo veto.
function approachReserve(obs,assessments,postures,rate){
  if(!obs.engagementLine||obs.crossfireCourse||obs.lineSearch?.urgent||
      interruptsManeuver(obs)||obs.own.obstructed||
      obs.grounded||obs.applied.gear<3||!(obs.own.speed>9.5)||!(rate>0))return null;
  const contacts=assessments.filter(a=>a.torpedoCapable&&a.kind==='Destroyer'&&a.rangeKm>7&&
    a.closestApproachKm!=null&&a.closestApproachKm<7&&a.enemyApproachKmPerSecond>0&&
    a.ownApproachKmPerSecond>0&&Math.abs(a.ownRelativeBearingDeg)<60);
  if(contacts.length!==1)return null;
  const a=contacts[0],side=Math.sign(a.ownRelativeBearingDeg);
  if(!side||!obs.enemies.some(e=>e.active&&e.visible!==false&&e.id===a.id))return null;
  return {after:1/rate,threat:a.id,side,angle:postures.stern};
}

// Modes whose focus is the target ranking's choice (WP12 target-first). The remaining modes are torpedo or
// small-craft emergencies, survival, transit and a briefly unobserved subject.
const RANKED_FOCUS_MODES=['sustain_duel','control_distance','reassess_contacts','find_productive_engagement','choose_duel',
  'prevent_intervention','sustain_kiting_engagement','pursue_favorable_engagement','pursue_small_craft'];
// Approaching a group is still desirable while a checked exit and a
// working battery are available. Give up a closure bonus only for an
// already simulated choice that preserves the present exchange. Changing
// the gun target cannot change the pressure load computed on a path.
function preserveApproach(pool,chosen,obs){
  if(!obs.engagementWindow||!(chosen?.approachLoad>.08)||!chosen.combo.target||chosen.combo.gear<2||
     chosen.collision||chosen.torpedoHits||chosen.marginConflict||obs.crossfireCourse||
     obs.lineSearch?.urgent||interruptsManeuver(obs)||obs.own.obstructed||
     obs.engagementWindow?.reserved||obs.engagementLine?.homeDefense?.returning||
     obs.combatProfile?.solver!=='secondary_surface'||!obs.secondaryRangeKnown)return null;
  const alternatives=pool.filter(v=>v.combo.target===chosen.combo.target&&v.combo.side===chosen.combo.side&&
    v.combo.gear>=2&&v.approachLoad+.06<chosen.approachLoad&&v.exitSpeed>=obs.engagementWindow.cruise*.4&&
    !v.collision&&!v.torpedoHits&&!v.marginConflict&&!v.deadEnd&&!v.pinned&&
    v.earlyBeamSeconds<=chosen.earlyBeamSeconds&&v.maxDualBeamRun<=chosen.maxDualBeamRun&&
    v.flightExposure<=chosen.flightExposure+.001&&v.broadsideExposureSeconds<=chosen.broadsideExposureSeconds+.1&&
    v.earlyMinTorpedoKm>=Math.min(chosen.earlyMinTorpedoKm,6)&&
    v.closeTorpedoExposureSeconds<=chosen.closeTorpedoExposureSeconds&&
    v.terminalThreatRisk<=chosen.terminalThreatRisk+1&&v.risk<=chosen.risk*1.03+.1&&
    v.escapeRoom>=Math.min(chosen.escapeRoom,1)&&v.opportunity+.04>=chosen.opportunity&&
    (chosen.firstUseful==null||v.firstUseful!=null&&v.firstUseful<=chosen.firstUseful+.5)&&
    v.secondaryRawSeconds>=chosen.secondaryRawSeconds-.5&&
    v.targetSecondarySeconds>=chosen.targetSecondarySeconds-.5&&
    (v.firstUseful!=null||v.targetSecondarySeconds>0));
  const value=v=>v.score-3*v.approachLoad;
  const best=alternatives.sort((a,b)=>value(b)-value(a))[0];
  return best&&value(best)>value(chosen)+.15?best:null;
}
// Live battle 4 (2026-12-13, 711-735 s): with an engagement line present the strategic ranking was skipped and
// prevent_intervention set the focus to an invisible carrier; the torpedo designation followed it. The line has
// already ranked its reachable ships (rankTargets/chooseFocus hysteresis, finishing, crossfire relation), so its
// subject is the focus whenever it is a current fire candidate. The mode keeps describing the threat situation.
function lineRankedFocus(strategy,line,ranking){
  const subject=line?.engagementSubject;
  if(!RANKED_FOCUS_MODES.includes(strategy.mode)||subject==null||!(line.fireCandidates||[]).includes(subject))return null;
  const next=subject===strategy.focus?{...strategy}:{...strategy,focus:subject,modeFocus:strategy.focus??null};
  next.targetPriority={reason:'engagement_line_ranking',lineReason:line.targetPriority?.reason??null,
    ranking:(line.targetPriority?.ranking||ranking||[]).slice(0,6)};
  return next;
}
// A secondary-range DD is normally the preferred subject. Do not let a
// distant, late-arriving shot supersede a nearer, more dangerous and more
// productive subject merely because the DD briefly cleared a headland.
function destroyerPriority(obs,destroyers,urgent){
  const line=obs.engagementLine,ranking=line?.targetPriority?.ranking;
  const subject=ranking?.find(r=>r.id===line.engagementSubject);
  const deferred=[];
  if(urgent)return {selected:destroyers.find(d=>d.id===urgent.id)?.id,deferred};
  for(const d of destroyers){
    const current=subject&&obs.lineReview?.get(subject.id);
    const challenger=obs.lineReview?.get(d.id);
    // Ranking can be abbreviated for the status panel, or the DD
    // absent because its forecast fired through a short-lived opening.
    // The strategic nomination is authoritative in either case.
    const inside=subject&&Number.isFinite(subject.bandLimitKm)&&
      subject.rangeKm<=subject.bandLimitKm&&d.rangeKm>subject.bandLimitKm;
    // The near band is set by *all* contacts. An unrelated closer hull
    // should not unseat a confirmed one-salvo finish in favour of a later,
    // more distant destroyer. An imminent run still interrupts below.
    const finishing=subject&&obs.combatProfile?.solver==='secondary_surface'&&
      (line.finishingTarget?.id===subject.id||line.targetPriority?.selected===subject.id&&subject.tier===0)&&
      subject.salvosToKill===1&&subject.rangeKm<d.rangeKm&&current?.window?.stable===true;
    const dominates=(inside||finishing)&&
      subject.shootable&&current?.blocked===false&&challenger?.blocked===false&&
      Number.isFinite(current.readySeconds)&&Number.isFinite(challenger.readySeconds)&&
      Number.isFinite(current.seconds)&&current.seconds<challenger.seconds&&
      (finishing||current.readySeconds<=challenger.readySeconds);
    const imminent=d.closeTorpedoThreat||d.effectiveApproachThreat===true&&
      Number.isFinite(d.timeToRelationshipBreakSeconds)&&
      d.timeToRelationshipBreakSeconds<=Math.max(challenger?.seconds||0,obs.damageAssumptions?.mainReloadSeconds||0);
    if(!dominates||imminent)return {selected:d.id,deferred};
    deferred.push({id:d.id,impact:challenger.seconds,retained:subject.id,
      retainedImpact:current.seconds,reason:finishing?'earlier_confirmed_finish':'earlier_higher_threat_in_working_band'});
  }
  return {selected:undefined,deferred};
}

class SustainedPlanner{
  exitControls(applied){return exitControls(this,applied);}
  constructor(model,options={}){
    this.flowObserver=new FlowObserver();
    this.torpedoHull=torpedoHull(model);
    this.fullBarrels=Math.max(1,model.mounts.reduce((sum,m)=>sum+m.barrels,0));
    this.salvoPostures=salvoPostures(model);
    this.model=model;this.motion=create(model);this.minimumHorizon=options.horizon||70;this.horizon=this.minimumHorizon;this.dt=.5;
    this.adaptiveHorizon=options.adaptiveHorizon!==false;
    this.lastCombo=null;this.holdUntil=-Infinity;this.planCount=0;
    this.visibility=new Map();
    this.engagementPhase=null;
    this.torpedoResponseContact=null;
    this.sideHoldUntil=-Infinity;this.targetHoldUntil=-Infinity;this.priorityFocus=null;this.priorityFocusSince=-Infinity;
    this.motionFactors=options.motionFactors||[.8,1,1.2];
    this.navigationIntervalSeconds=options.navigationIntervalSeconds??.5;this.swingCache=new Map();
    this.secondaryAllocator=options.secondaryAllocator||null;
    this.reuseRollouts=options.reuseRollouts!==false;
    this.deferEscapeReview=options.deferEscapeReview!==false;
    this.maxSalvoWaitSeconds=options.maxSalvoWaitSeconds??2;
    this.speedStability=options.speedStability!==false;this.gearHoldUntil=-Infinity;this.criticalCommitUntil=-Infinity;
    this.reloadHullCycles=options.reloadHullCycles!==false;
    this.reloadHullPlan=null;this.reloadHullEpochReadyAt=null;this.lastObservedNow=null;
    this.secondaryRangeKm=options.secondaryRangeKm??12.5;
    this.secondaryResponseSeconds=options.secondaryResponseSeconds??(
      (model.motion.propulsion?.spool_forward??model.motion.acceleration_tau)+
      1/model.motion.rudder_rate_per_second+this.navigationIntervalSeconds);
    if(!Number.isFinite(this.secondaryRangeKm)||this.secondaryRangeKm<=0||
      !Number.isFinite(this.secondaryResponseSeconds)||this.secondaryResponseSeconds<=0||this.secondaryResponseSeconds>120)
      throw Error('bounded secondary range and response model required');
    if(this.navigationIntervalSeconds<.5||!Number.isFinite(this.navigationIntervalSeconds))throw Error('navigation cadence must be finite and >= 0.5 s');
    this.refreshHypotheses();
  }
  updateDynamics(model){
    // Preserve strategic commitment and contact history across perk transitions.
    this.model=model;this.motion=create(model);this.refreshHypotheses();
    this.swingCache.clear();this.reloadHullPlan=null;this.reloadHullEpochReadyAt=null;
  }
  refreshHypotheses(){
    const model=this.model;
    this.motionHypotheses=this.motionFactors.map(f=>create({...model,motion:{...model.motion,turning_radius_km:model.motion.turning_radius_km*f},
      sharedMotion:model.sharedMotion?{...model.sharedMotion,kinematics:{...model.sharedMotion.kinematics,
        turning_radius_km:model.sharedMotion.kinematics.turning_radius_km*f},identity:{...model.sharedMotion.identity,radiusHypothesisFactor:f}}:undefined}));
  }
  mainAccess(obs,enemy,own=obs.own,bank=obs.bank,now=obs.now){
    const relative=signed(bearing(own,enemy)-own.h),times=[];
    const operational=this.model.mounts.reduce((n,m,i)=>n+(bank[i].available!==false?m.barrels:0),0);
    this.model.mounts.forEach((m,i)=>{
      if(bank[i].available!==false&&canBear(m,relative))times.push({barrels:m.barrels,
        seconds:Math.max(0,bank[i].readyAt-now,Math.abs(destination(m,relative,bank[i].yaw)-bank[i].yaw)/(m.rotationSpeedDegS||6))});
    });
    times.sort((a,b)=>a.seconds-b.seconds);let barrels=0,eta=null;
    const bearingBarrels=times.reduce((n,row)=>n+row.barrels,0);
    for(const row of times){barrels+=row.barrels;if(barrels>=Math.min(4,bearingBarrels)&&bearingBarrels>0){eta=row.seconds+.8;break;}}
    const crossing=own===obs.own&&bank===obs.bank?crossingWindow(this.model,this.motion,obs,enemy):null;
    if(crossing?.at!=null)return {mainInArc:true,mainBarrelFraction:crossing.barrels/this.fullBarrels,
      mainFirstReadySeconds:crossing.at+.8,crossing};
    if(crossing&&eta!==null)eta=Math.max(eta,crossing.reviewed+.8);
    const availableAtEta=eta===null?0:times.filter(r=>r.seconds<=eta).reduce((n,r)=>n+r.barrels,0);
    return {mainInArc:eta!==null,mainBarrelFraction:availableAtEta/this.fullBarrels,mainFirstReadySeconds:eta};
  }
  fireAccess(obs,enemy,own=obs.own,bank=obs.bank,now=obs.now){
    const relative=signed(bearing(own,enemy)-own.h);
    const allocated=this.secondaryAllocator?this.secondaryAllocator(own,[enemy],enemy.id,obs.obstacles||[],obs.lineOfFire?.secondaryClear??null):null;
    const secondaryFraction=allocated?allocated.allocations.find(a=>a.targetId===enemy.id)?.fraction||0:
      (Math.abs(relative)>=20&&Math.abs(relative)<=160?1:0);
    return {...this.mainAccess(obs,enemy,own,bank,now),
      mainAmmo:obs.mainAmmo||'unknown',secondaryInArc:secondaryFraction>0&&secondaryLineClear(obs,own,enemy),
      secondaryAllocation:secondaryFraction,projectileFlightSeconds:obs.lineOfFire?.flightSeconds?.(distance(own,enemy))??distance(own,enemy)*.75,
      // Only the selected opponent owns the existing firing-side relation.
      // An unrelated ship being on the other side is not itself a breach.
      committedSide:obs.commitment?.target===enemy.id?obs.commitment.side:undefined,
      assumptions:obs.damageAssumptions,
      assumptionsNote:'exclusive target allocation; own shell flight table with 0.75 s/km fallback'};
  }
  assessContacts(obs){
    return obs.enemies.filter(e=>e.active&&e.visible!==false).map(e=>{
      const access=this.fireAccess(obs,e),relative=Math.abs(signed(bearing(obs.own,e)-obs.own.h));
      const potential=obs.engagementLine||obs.lineLayout;
      const uncertain=!!potential&&!obs.lineOfFire&&!access.secondaryInArc&&relative>=20&&relative<=160&&
        distance(obs.own,e)<=(obs.secondaryRangeKm||0);
      if(uncertain){
        // A coarse navigation circle has no island height or shell trajectory.
        // This discounted strategic estimate never authorizes actual firing.
        access.secondaryInArc=true;
        access.secondaryAllocation=Math.max(access.secondaryAllocation||0,.4);
      }
      const terrainBlocked=fireBlocked(obs,e);
      if(terrainBlocked)access.mainInArc=false;
      // A hidden gun line alone says nothing about a water path. Do
      // not retain this result on the enemy or on future forecast poses.
      if(terrainBlocked&&e.profile?.torpedoCapable&&obs.lineOfFire?.screenedApproach?.(obs.own,e))
        access.directTorpedoScreened=true;
      return {id:e.id,...threatAssessment(obs.own,e,access),
        terrainBlocked,
        secondaryTerrainUncertain:uncertain,secondaryTerrainDiscount:uncertain?.4:1,
        allocationScope:'alternative_exclusive_focus_not_simultaneous_damage'};
    });
  }
  responseReserve(obs){
    const slowYaw=Math.max(.2,this.motion.yawRateLimit(obs.own.speed)/Math.max(...this.motionFactors));
    let reserve=Math.min(90,Math.max(30,90/slowYaw+1/this.model.motion.rudder_rate_per_second+5));
    if(obs.bank){
      const transfer=obs.enemies.filter(e=>e.active).map(e=>{
        const a=signed(bearing(obs.own,e)-obs.own.h);
        return Math.max(...this.model.mounts.map((m,i)=>Math.abs(destination(m,a,obs.bank[i].yaw)-obs.bank[i].yaw)/(m.rotationSpeedDegS||6)));
      });
      reserve=Math.max(reserve,Math.min(60,Math.max(0,...transfer)));
    }
    return reserve;
  }
  // User rule 12-09: chasing with a mountain ahead, turn off and follow the new (water) route to the SAME target.
  // Direction of steepest descent of the terrain-field geodesic toward the target's observed position.
  routeHeadingAt(own,targetId){
    const guide=this.routeGuide,goal=guide?.goals.get(targetId);
    if(!goal)return null;
    const key=Math.round(own.x*10)+','+Math.round(own.n*10)+'|'+targetId;
    if(!guide.memo.has(key)){const r=guide.cost(own,goal);guide.memo.set(key,r?.toward?bearing(own,r.toward):null);}
    return guide.memo.get(key);
  }
  command(own,enemies,combo,now=this.lastObservedNow,applied=null,search=false){
    const temporary=directHelm(combo);
    if(temporary)return temporary;
    const target=combo.mode==='track'?enemies.find(e=>e.id===combo.target&&e.active&&e.visible!==false):null;
    let desired=own.h;
    const phase=combo.reloadHull&&hullCycle.basisKey(combo)===combo.reloadHull.basis?
      hullCycle.phaseAt(combo.reloadHull,now):null;
    if(combo.mode==='track'&&target)desired=wrap(bearing(own,target)-combo.side*(phase?.activeAngle??combo.angle));
    if(combo.mode==='heading'||combo.mode==='escape')desired=combo.heading;
    if(combo.mode==='route'){const h=this.routeHeadingAt(own,combo.target);desired=Number.isFinite(h)?h:(combo.heading??own.h);}
    const error=signed(desired-own.h);
    if(own.speed<-.5||globalThis.__WP14_LEGACY_STEERING===true){  // legacy switch: SIM A/B only
      // Astern (rare, low speed) keeps the former proportional law.
      const maxYaw=Math.max(.2,this.motion.yawRateLimit(own.speed));
      const wanted=clamp(error/3.5,-maxYaw,maxYaw);
      let rudder=clamp(Math.round(2*(wanted+.65*(wanted-own.yaw))/maxYaw),-2,2);
      if(own.speed<0)rudder=-rudder;
      return {gear:combo.gear,rudder};
    }
    // WP14 (user rules 12-09): full rudder at once and centre at the instant that lands the hull on the preset
    // posture with the smallest possible error; overshooting the posture is never accepted. One-step lookahead
    // on the shared motion model: each candidate order (-2..+2) is held for one input interval, then the rudder
    // walks back notch by notch (same cadence as advance()) until the hull settles; the candidate whose settled
    // heading lands closest to the posture wins. For a track/broadside posture the posture is evaluated at the
    // settle time with both ships advanced (the bearing keeps drifting while the hull coasts). A counter rudder
    // is itself a whole extra manoeuvre, so its own centring is inside its prediction and it also carries a
    // penalty: it is chosen only when it really lands closer (a sign the posture was preset badly).
    const level=applied&&Number.isInteger(applied.rudder)?applied.rudder:Math.round(clamp((own.rudder||0)*2,-2,2));
    const wait=applied?.navigationWait||0;
    const preset=phase?.activeAngle??combo.angle;
    const oblique=axis(preset)>=30&&axis(preset)<=40;
    const trackAngle=combo.mode==='track'?combo.side*steeringAngle(preset):0;
    const residual=swing=>{
      if(combo.mode!=='track'||!target)return signed(desired-own.h-swing.turned);
      const c=Math.cos(rad(own.h)),s=Math.sin(rad(own.h));
      const end={x:own.x+swing.forward*s+swing.right*c,n:own.n+swing.forward*c-swing.right*s};
      const travel=(target.speed||0)*K*swing.seconds,goal={x:target.x+Math.sin(rad(target.h||0))*travel,n:target.n+Math.cos(rad(target.h||0))*travel};
      return signed(wrap(bearing(end,goal)-trackAngle)-own.h-swing.turned);
    };
    // Only inner search rollouts may share quantized states. Actual orders use
    // the observed hull, engine and rudder state, memoized within this call.
    const cache=search?this.swingCache:new Map();
    const startGear=applied?.gear??own.gear??combo.gear;
    const centred=this.releaseSwing(own,combo.gear,level,wait,0,cache,startGear),landed=residual(centred);
    const projectedAxis=axis(trackAngle+landed);
    const insidePosture=combo.mode!=='track'||!oblique||(projectedAxis>=30&&projectedAxis<=40);
    if(insidePosture&&Math.abs(centred.turned)<=SETTLED_SWING_DEG&&Math.abs(landed)<=HOLD_BAND_DEG)return {gear:combo.gear,rudder:0};
    const direction=Math.sign(landed)||Math.sign(error);
    // Bang-bang trunk: while even a further interval of full rudder still lands short, it is full rudder.
    const full=residual(this.releaseSwing(own,combo.gear,level,wait,2*direction,cache,startGear));
    if(full*direction>HOLD_BAND_DEG)return {gear:combo.gear,rudder:2*direction};
    let best=null;
    for(const order of [0,direction,2*direction,-direction,-2*direction]){
      if(best&&order===best.order)continue;
      const miss=Math.abs(residual(this.releaseSwing(own,combo.gear,level,wait,order,cache,startGear)));
      const counter=order*direction<0&&order!==0;
      const score=miss+(counter?COUNTER_PENALTY_DEG:0)+(order===0?0:ORDER_PREFERENCE_DEG);
      if(!best||score<best.score)best={order,score,miss};
    }
    return {gear:combo.gear,rudder:best.order};
  }
  releaseSwing(own,gear,level,wait,hold=0,cache=this.swingCache,startGear=own.gear??gear){
    // Hold order `hold` for one input interval, then centre: the rudder walks notch by notch toward the order
    // whenever the input interval has elapsed (exactly as advance()). Returns degrees turned until the hull is
    // settled, the seconds that took, and the displacement in the current body frame (km forward/right).
    // Pack the same quantized search key; no change to physical inputs
    // or the isolated cache used for a real command.
    const v=Math.round(own.speed*2),yaw=Math.round(own.yaw*40),rud=Math.round((own.rudder||0)*40),w0=Math.round(wait*4);
    const poseKey=this.navigationIntervalSeconds===.5&&Number.isInteger(gear)&&gear>=-1&&gear<=4&&
      Number.isInteger(level)&&Math.abs(level)<=2&&Number.isInteger(hold)&&Math.abs(hold)<=2&&
      v>=-128&&v<=127&&Math.abs(yaw)<512&&Math.abs(rud)<64&&w0>=0&&w0<32?
      ((((((gear*5+level)*5+hold)*256+v)*1024+yaw)*128+rud)*32+w0):
      [this.navigationIntervalSeconds,gear,level,hold,v,yaw,rud,w0].join(',');
    // A simultaneous speed change may take several input intervals.
    // The same helm pulse lands differently when power is building.
    const key=startGear===gear?poseKey:poseKey+'/'+startGear+'/'+Number(!!this.independentHelm);
    const cached=cache.get(key);if(cached!==undefined)return cached;
    const c={rudder:level,gear:startGear};
    let s={...own,x:0,n:0,h:0},w=Math.max(0,wait),t=0,turned=0;
    const dt=.25,until=w+this.navigationIntervalSeconds;
    while(t<60){
      const order=t<until-1e-9?hold:0;
      if(w<=1e-9&&(c.gear!==gear||c.rudder!==order))
        w=moveControls(c,{gear,rudder:order},this.independentHelm,this.navigationIntervalSeconds);
      const n=this.motion.step(s,c.gear,c.rudder,dt);turned+=signed(n.h-s.h);s=n;t+=dt;w=Math.max(0,w-dt);
      if(t>=until&&c.rudder===0&&Math.abs(s.yaw)<.02&&Math.abs(s.rudder)<.005)break;
    }
    const result={turned,seconds:t,forward:s.n,right:s.x};
    if(cache.size>50000)cache.clear();
    cache.set(key,result);return result;
  }
  advance(own,applied,enemies,combo,dt,physics=this.motion,now=this.lastObservedNow,memo=null,search=true){
    if(own.obstructed)return {...own,speed:0,yaw:0};
    applied.navigationWait=Math.max(0,applied.navigationWait||0);
    if(applied.navigationWait<=1e-9){
      const wish=this.command(own,enemies,sequence.scheduled(combo,now),now,applied,search);
      applied.navigationWait=moveControls(applied,wish,this.independentHelm,this.navigationIntervalSeconds);
    }
    applied.navigationWait=Math.max(0,applied.navigationWait-dt);
    return memo?memo.step(physics,own,applied.gear,applied.rudder):physics.step(own,applied.gear,applied.rudder,dt);
  }
  secondaryCredits(obs,own,enemies,target,secondaryRange){
    const credited=[];
    if(this.secondaryAllocator){
      const allocation=this.secondaryAllocator(own,enemies,target,obs.obstacles||[],obs.lineOfFire?.secondaryClear??null);
      for(const row of allocation.allocations||[]){
        const enemy=enemies.find(e=>String(e.id)===String(row.targetId));
        if(enemy&&Number.isFinite(row.fraction)&&row.fraction>0&&(['conservative_navigation_circle_line_proxy','calibrated_terrain_field_line','secondary_projectile_arc'].includes(allocation.occlusionSource)||secondaryLineClear(obs,own,enemy)))
          credited.push({targetId:enemy.id,fraction:row.fraction,effect:secondaryRangeOpportunity(own,enemy,
            {rangeKm:secondaryRange,responseSeconds:this.secondaryResponseSeconds})});
      }
    }else{
      // One useful recipient per approximate side. The physical allocator
      // path above is exclusive; never add this coarse bank a second time.
      for(const side of [-1,1]){
        const possible=enemies.filter(e=>e.active&&e.visible===true&&distance(own,e)<=secondaryRange&&secondaryLineClear(obs,own,e)&&Math.sign(signed(bearing(own,e)-own.h))===side)
          .map(enemy=>({targetId:enemy.id,fraction:clamp((axis(bearing(own,enemy)-own.h)-5)/45,0,1),
            effect:secondaryRangeOpportunity(own,enemy,{rangeKm:secondaryRange,responseSeconds:this.secondaryResponseSeconds})}));
        possible.sort((a,b)=>b.fraction*b.effect.weight-a.fraction*a.effect.weight);
        if(possible.length)credited.push(possible[0]);
      }
    }
    return credited;
  }
  simulate(obs,combo,forecast,options={}){
    const base=this.simulateOnce(obs,combo,forecast,options),trajectory=base.trajectory;delete base.trajectory;
    if(combo.breakAt!=null||globalThis.__WP14_NO_TERRAIN_BREAK||globalThis.__WP14_NO_FIELD_TACTICS||  // switch: SIM A/B only
       typeof obs.terrainGap!=='function'||base.firstLandContact===null||base.firstLandContact>BREAK_SEARCH_SECONDS)return base;
    // Deterministic budget (a count, not wall time): SIM regression under parallel load skipped planned breaks
    // once the 350 ms wall budget ran out and a scene touched land 9 times that is clean when run alone.
    const clock=obs.breakClock||(obs.breakClock={searches:0,skipped:0});
    if(clock.searches>=BREAK_SEARCH_LIMIT){clock.skipped++;return base;}
    clock.searches++;globalThis.__wp14BreakSearches=(globalThis.__wp14BreakSearches||0)+1;  // diagnostics counter
    const physics=options.physics||this.motion,target=obs.enemies.find(e=>e.id===combo.target&&e.active);
    // Latest feasible break by bisection over the pre-contact trajectory (room to turn only shrinks as the
    // bow closes the land, so feasibility is treated as monotone): ~6 escape tests instead of one per second.
    const points=trajectory.filter(p=>p.t<base.firstLandContact);
    let lo=0,hi=points.length-1,found=null;
    const optionsAt=point=>breakOptions(point.own,obs,physics,point.controls);
    if(points.length&&optionsAt(points[0]).length){
      found=0;
      while(lo<hi){const mid=Math.ceil((lo+hi)/2);if(optionsAt(points[mid]).length){found=mid;lo=mid;}else hi=mid-1;}
    }
    for(const point of found===null?[]:[points[found]]){
      const turns=optionsAt(point);
      const keepsSide=o=>!!target&&inCommittedSector(signed(bearing(o.end,target)-o.end.h),combo.side);
      turns.sort((a,b)=>Number(keepsSide(b))-Number(keepsSide(a))||b.endGap-a.endGap);
      const heading=turns[0].end.h;
      const composite=this.simulateOnce(obs,{...combo,breakAt:point.t,breakHeading:heading},forecast,options);
      delete composite.trajectory;
      if(composite.collision<base.collision)
        return {...composite,combo,plannedBreakAt:point.t,breakHeading:heading,breakKeepsSide:keepsSide(turns[0]),unbrokenCollision:base.collision};
      break;
    }
    return base;
  }
  simulateOnce(obs,combo,forecast,{details=false,physics=this.motion,horizonSeconds=this.horizon,memo=null,turnReserve=null,deferred=null}={}){
    let own=memo?obs.own:clone(obs.own),bank=obs.bank.map(g=>({...g})),applied={...obs.applied},risk=0,opportunity=0,secondary=0;
    let secondaryRawSeconds=0,secondaryDistanceWeightedSeconds=0,secondaryExitReserveDiscountSeconds=0;
    let targetSecondarySeconds=0,firstTargetSecondary=null,firstPosture=null;
    let earlyFullArc=0,firstFullSalvo=null;
    const nextContact=obs.engagementLine?.nextEngagement;
    // Fork the *output* calculation only. All physical and incoming-fire
    // checks below still see every live ship, even past its estimated end.
    const transfer=nextContact?.phase==='prepare'&&nextContact.from===combo.target&&
      obs.combatProfile?.solver==='secondary_surface'&&obs.secondaryRangeKnown&&
      this.secondaryAllocator&&obs.lineOfFire&&!obs.lineSearch?.urgent&&!interruptsManeuver(obs)&&
      !obs.engagementLine.homeDefense?.returning&&
      forecast[0].find(x=>x.id===nextContact.to&&x.active&&x.visible!==false);
    let nextBank=null,followMain=0,followSide=0,mainAtSplit=0,sideAtSplit=0,followFirst=null;
    let collision=0,uncertainContactSeconds=0,firstDanger=null,firstDangerReason=null,firstUseful=null,fullSeconds=0,peak=0,shots=0,tailPressure=0,offSectorSeconds=0,processing=null;
    const controlSnapshot=()=>obs.sweptExit?exitControls(this,applied):null;
    const measurePath=obs.sweptExit&&obs.trackingKm>0&&this.torpedoHull?.axis>0&&
      typeof obs.terrainGap==='function'&&!(obs.reserveTurnRoom??needsTurnRoom(obs,this.model));
    let lastPose=measurePath?own:null,lastGap=lastPose?obs.terrainGap(own):null,spaceUsed=0;
    let minTerrainGap=Infinity,lastLandContact=false,commitState=null,firstLandContact=null;const trajectory=[{t:0,own,controls:controlSnapshot()}];
    let marginConflict=false;
    let torpedoHits=0;const hitTorpedoes=new Set(),waterTorpedoes=globalThis.__WP14_NO_TORPEDO_SIM?[]:obs.torpedoes||[];  // switch: SIM A/B only
    const rows=[],limit=2.2*Math.max(.35,obs.healthFraction??1),target=obs.enemies.find(e=>e.id===combo.target);
    const operational=this.model.mounts.reduce((n,m,i)=>n+(bank[i].available!==false?m.barrels:0),0);
    const mainRange=obs.mainRangeKm||16;
    const secondaryRange=obs.secondaryRangeKm??this.secondaryRangeKm;
    const interventionBudget=.65*Math.sqrt(Math.max(.2,obs.healthFraction??1))*(obs.duelStrength||1)*Math.max(.25,operational/this.fullBarrels);
    let interventionRun=0,firstIntervention=null,interventionTarget=null,outsideRisk=0;
    let flightExposure=0,mobilityDebt=0,armedPass=0,minimumBeamDistance=Infinity,minimumWaterRoom=Infinity;
    const window=obs.engagementWindow;
    let earlyBeamSeconds=0,earlyMinTorpedoKm=Infinity,earlyPeakAspect=0,coverCost=0,angleDebt=0;
    let armedBeamSeconds=0,cycleBarrels=0,usedMounts=0,releaseBarrels=0;
    const recovery=obs.stanceRequest?.target===combo.target?obs.stanceRequest:null;
    const releaseTick=recovery?Math.max(1,Math.ceil(recovery.readyIn/this.dt)):-1;
    const home=obs.engagementLine?.homeDefense;
    const light=cruiser(obs),defenseLimit=light?CRUISER_REVIEW_KM:BEAM_NONE_KM;
    const entering=window&&obs.combatProfile?.solver==='secondary_surface'&&
      obs.secondaryRangeKnown&&!home?.returning&&!obs.grounded&&!obs.own.obstructed&&
      !interruptsManeuver(obs)&&obs.own.speed>window.cruise*.36&&obs.applied?.gear>0&&
      obs.enemies.filter(e=>e.active&&e.visible!==false).length>=2;
    let approachLoad=0,overlapLoad=0;
    let closeRun=0;
    const passage={run:0,seconds:0,threat:null};
    let broadsideExposureSeconds=0,crossfireSeconds=0,closeTorpedoExposureSeconds=0,broadsideRun=0,maxBroadsideRun=0,dualBeamRun=0,maxDualBeamRun=0;
    let minimumTorpedoDistance=null;
    const count=Math.min(forecast.length-1,Math.floor(horizonSeconds/this.dt)),horizon=count*this.dt;
    const budget=window?.paired&&window.rivals.includes(target?.id)&&
      distance(obs.own,target)<=secondaryRange&&!obs.lineReview?.get(target.id)?.blocked&&
      !obs.lineSearch?.urgent&&!interruptsManeuver(obs)&&
      !obs.engagementLine?.homeDefense?.returning?
      finishBudget(target,Math.min(horizon,obs.damageAssumptions?.mainReloadSeconds||27),obs.damageAssumptions):null;
    const cycle=combo.reloadHull,cycleSamples=[];let cycleFullShotAt=null,cycleRecoveredAt=null;
    const bbPeakAngles={},focusAt=forecast[0].findIndex(e=>e.id===combo.target);
    for(let i=0;i<=count;i++){
      const elapsed=i*this.dt,now=obs.now+elapsed,enemies=forecast[i];
      const focus=focusAt>=0&&enemies[focusAt]?.id===combo.target?(enemies[focusAt].active?enemies[focusAt]:null):enemies.find(e=>e.id===combo.target&&e.active);
      const shared=memo?memo.view(own,enemies):poseThreats(own,enemies,2*this.model.motion.turning_radius_km+.65,obs.incomingForecast,obs.lineOfFire?.screenedApproach);
      const p=shared.pressure;
      if(cycle){
        for(const threat of p.threats){
          const enemy=enemies.find(e=>e.id===threat.id);
          if((enemy.kind||enemy.profile.binding?.kind)==='Battleship')bbPeakAngles[threat.id]=Math.max(bbPeakAngles[threat.id]||0,threat.angle);
        }
        if(i%2===0)cycleSamples.push({clock:now,x:own.x,n:own.n,h:own.h,speed:own.speed,rudder:own.rudder,
          target:focus?{x:focus.x,n:focus.n,h:focus.h}:null});
        if(cycle.returnAt!==null&&now>=cycle.returnAt&&focus&&
           Math.abs(Math.abs(signed(bearing(own,focus)-own.h))-cycle.defensiveAngle)<=3&&
           Math.abs(own.rudder)<.15&&Math.abs(own.yaw)<.5&&cycleRecoveredAt===null)cycleRecoveredAt=now;
      }
      peak=Math.max(peak,p.total);
      const closeThreat=shared.close;
      const danger=p.total>limit||closeThreat;
      if(danger&&firstDanger===null){
        firstDanger=elapsed;
        firstDangerReason=closeThreat?'close_manoeuvre_or_torpedo_risk':'projected_incoming_pressure_high';
      }
      const outside=p.overlapping;
      interventionRun=outside>interventionBudget?interventionRun+this.dt:Math.max(0,interventionRun-this.dt*2);
      if(interventionRun>=6&&firstIntervention===null){
        firstIntervention=Math.max(0,elapsed-6);
        interventionTarget=p.dominantId;
      }
      if(i){
        // WP12: incoming fire is easier to land on a slow or reversing hull (no dodge, lead is
        // trivial, no authority to break the pattern). Without this term every stop/reverse/half
        // speed looked as safe as full speed while also not closing range, so the search always
        // chose the slowest legal gear.
        const pace=clamp(Math.abs(own.speed)/30,0,1),speedRisk=1+.5*(1-pace)+(own.speed<-.5?.2:0);
        risk+=p.total*speedRisk*this.dt;
        outsideRisk+=outside*this.dt;
        // Joint engagement geometry is evaluated against EVERY threatening BB,
        // independently of which enemy this candidate proposes to shoot.
        const battleships=shared.bb;
        if(obs.batterySchedule&&i%4===0&&elapsed<=obs.batterySchedule.horizon){
          shared.overlapLoad??=overlappingFire(obs.batterySchedule,own,battleships,elapsed);
          overlapLoad+=shared.overlapLoad*4*this.dt/Math.min(obs.batterySchedule.horizon,horizon);
        }
        if(obs.impacts?.size)flightExposure+=impactExposure(obs.impacts.get(i),own,this.torpedoHull);
        if(window&&i%4===0&&elapsed<=Math.min(32,horizon))
          mobilityDebt+=movementReserve(own,battleships,window.cruise,window.radius,window.helm)*2/Math.min(32,horizon);
        if(entering&&i%4===0&&elapsed<=Math.min(32,horizon)){
          shared.approachExposure??=approachExposure(own,battleships,shared.torpRisk,window);
          approachLoad+=shared.approachExposure*2/Math.min(32,horizon);
        }
        if(window)for(const r of battleships){
          if(r.angle>=60){
            minimumBeamDistance=Math.min(minimumBeamDistance,r.distance);
            if(elapsed<=TURN_WINDOW)armedPass+=this.dt*r.fireWeight*clamp((12-r.distance)/5,0,1);
          }
          minimumWaterRoom=Math.min(minimumWaterRoom,r.distance-.65-2*window.radius);
          if(budget&&r.distance<.65+2*window.radius+Math.max(0,r.closingKmS||0)*window.restore)
            budget.restrict(elapsed);
        }
        if(obs.crossfireCourse&&elapsed<=16){
          for(const r of battleships)if(obs.crossfireCourse.ids.includes(r.id))
            earlyPeakAspect=Math.max(earlyPeakAspect,r.angle);
        }
        if((obs.lineSearch?.assessCover||light)&&elapsed<=16){
          let worst=0,excess=0;
          for(const r of battleships){
            if(r.distance>defenseLimit)continue;
            const angle=coverAngle(obs,r.distance);
            if(r.angle<=(light?30:angle))continue;
            const source=enemies.find(e=>e.id===r.id);
            if(light||source.incomingReviewed?!incomingLine(obs,source,own):!mainLineClear(obs,source,own))continue;
            const weight=light?threatWeight(r.distance):beamWeight(r.distance);
            // Preserve the long-term station while a short opportunity
            // is borrowed. The tactic must prove its return or new exit
            // independently before spending the loading interval.
            const availability=Math.max(r.fireWeight,clamp((r.angle-45)/20,0,1));
            const transient=window?.distant.includes(r.id);
            // A less urgent BB may be omitted from the local range
            // cycle, but an open broadside during its firing window
            // still belongs to the joint protection comparison.
            if(!transient)excess=Math.max(excess,weight*availability*(r.angle-30));
            else if((source.fireCycle?.guardIn??0)<=elapsed+this.dt)
              excess=Math.max(excess,weight*availability*Math.max(0,r.angle-45));
            worst=Math.max(worst,r.weight*weight*clamp((r.angle-angle)/20,0,1));
          }
          coverCost+=worst*this.dt/16;
          if(light)angleDebt+=excess*this.dt/Math.min(horizon,16);
        }
        let exposure=0,showing=false,armedBeam=false;
        const beamThreats=[];
        for(const r of battleships){
          if(r.angle>45)exposure=Math.max(exposure,clamp((r.angle-45)/30,0,1)*
            (light?threatWeight(r.distance):beamWeight(r.distance))*r.fireWeight*
            (window?.distant.includes(r.id)?.35:1));
          if(r.angle>=60){
            if(r.distance<=defenseLimit){
              showing=true;
              // The 8 km crossing guard alone cannot protect a cruiser
              // during a distant rejoin. Test the actual incoming arc for
              // every BB; an unknown battery is treated as available.
              if(!armedBeam&&window&&elapsed<=TURN_WINDOW){
                const source=enemies.find(e=>e.id===r.id);
                if((source.fireCycle?.guardIn??0)<=elapsed+this.dt&&
                   (source.incomingReviewed?incomingLine(obs,source,own):mainLineClear(obs,source,own)))
                  armedBeam=true;
              }
            }
            if(r.distance<=12&&enemies.find(e=>e.id===r.id)?.visible!==false)beamThreats.push(r);
          }
        }
        if(armedBeam)armedBeamSeconds+=this.dt;
        broadsideExposureSeconds+=exposure*this.dt;
        broadsideRun=showing?broadsideRun+this.dt:0;
        let clearBeams=0,closeThreat=null;
        for(const r of beamThreats){
          const near=elapsed<=TURN_WINDOW&&r.distance<=BEAM_FULL_KM;
          if(!near&&elapsed>=16&&beamThreats.length<2&&!obs.lastSeenBattleships?.length)continue;
          const source=enemies.find(e=>e.id===r.id);
          if(light||source.incomingReviewed?!incomingLine(obs,source,own):!mainLineClear(obs,own,source))continue;
          clearBeams++;
          if(near&&(source.kind||source.profile?.binding?.kind)==='Battleship')closeThreat=r.id;
          if(clearBeams>=2&&(closeThreat!==null||elapsed>TURN_WINDOW))break;
        }
        if(elapsed<=TURN_WINDOW){
          closeRun=closeThreat===null?0:closeRun+this.dt;
          if(closeThreat!==null)passage.seconds+=this.dt;
          if(closeRun>passage.run){passage.run=closeRun;passage.threat=closeThreat;}
        }
        if(elapsed<16&&clearBeams>0)earlyBeamSeconds+=this.dt;
        if(clearBeams<2&&obs.lastSeenBattleships?.length>=2-clearBeams&&
           possibleBeam(own,obs.lastSeenBattleships,elapsed,obs.lineOfFire,2-clearBeams))clearBeams=2;
        dualBeamRun=clearBeams>=2?dualBeamRun+this.dt:0;
        maxDualBeamRun=Math.max(maxDualBeamRun,dualBeamRun);
        maxBroadsideRun=Math.max(maxBroadsideRun,broadsideRun);
        crossing:for(let u=1;u<battleships.length;u++)for(let v=0;v<u;v++){
          if(axis(battleships[u].bearing-battleships[v].bearing)>60){
            crossfireSeconds+=this.dt;break crossing;
          }
        }
        if(shared.minTorp<Infinity){
          if(elapsed<16)earlyMinTorpedoKm=Math.min(earlyMinTorpedoKm,shared.minTorp);
          minimumTorpedoDistance=Math.min(minimumTorpedoDistance??Infinity,shared.minTorp);
          closeTorpedoExposureSeconds+=shared.torpRisk*this.dt;
        }
        const bounds=obs.mapBounds||{xmin:-obs.bounds,xmax:obs.bounds,nmin:-obs.bounds,nmax:obs.bounds};
        const fieldTerrain=typeof obs.terrainGap==='function'&&!globalThis.__WP14_NO_FIELD_TACTICS;  // switch: SIM A/B only
        let landContact=false;
        if(fieldTerrain&&measurePath){
          // Charge the width consumed for steering as a preference.
          // Crossing the hull's tracking bound plus one input interval
          // instead makes this trajectory unusable. No gear is prescribed.
          const next=shared.hullGap??=obs.terrainGap(own);
          const swept=distance(lastPose,own)+this.torpedoHull.axis*Math.abs(rad(signed(own.h-lastPose.h)));
          const gap=Math.min(lastGap,next)-swept*.5;
          minTerrainGap=Math.min(minTerrainGap,gap);
          const need=obs.trackingKm+swept/this.dt*this.navigationIntervalSeconds;
          landContact=gap<need;
          if(landContact&&firstLandContact===null)firstLandContact=elapsed;
          if(!landContact&&gap<obs.manoeuvreKm)spaceUsed+=this.dt*(obs.manoeuvreKm-gap)/obs.manoeuvreKm;
          lastPose=own;lastGap=next;
        }else if(fieldTerrain){
          if(i%2===0||i===count){const gap=shared.hullGap??=obs.terrainGap(own);minTerrainGap=Math.min(minTerrainGap,gap);landContact=gap<obs.manoeuvreKm;
            if(landContact&&firstLandContact===null)firstLandContact=elapsed;}
          else landContact=lastLandContact;
          lastLandContact=landContact;
        }else landContact=own.x<bounds.xmin+.4||own.x>bounds.xmax-.4||own.n<bounds.nmin+.4||own.n>bounds.nmax-.4||
          (obs.obstacles||[]).some(c=>distance(own,c)<c.radiusKm+.4);
        // A stale extrapolation must not veto every route just because one
        // hypothetical centre crosses it. Keep recent/visible contacts hard.
        // Charge stale overlaps in the same risk integral as other uncertainty.
        let hardContact=false;
        for(const e of enemies){
          if(!e.active||distance(own,e)>=SHIP_CONTACT_KM)continue;
          if(e.visible===false&&e.lastSeenRadiusKm>SHIP_CONTACT_KM){
            const weighted=this.dt*SHIP_CONTACT_KM/e.lastSeenRadiusKm;
            uncertainContactSeconds+=weighted;
            risk+=weighted;
          }else hardContact=true;
        }
        if(hardContact)collision+=this.dt;
        else if(landContact)collision+=fieldTerrain&&elapsed>TERRAIN_COMMIT_SECONDS?this.dt*LATE_TERRAIN_WEIGHT:this.dt;
        if(elapsed>horizon-15)tailPressure+=p.total*this.dt/15;
      }
      let ready=0;
      if(transfer&&elapsed>=nextContact.seconds&&i){
        if(!nextBank){
          nextBank=bank.map(b=>({...b}));mainAtSplit=opportunity;sideAtSplit=secondary;
        }
        const recipient=enemies.find(e=>e.id===transfer.id&&e.active&&e.visible!==false);
        if(recipient){
          const rel=signed(bearing(own,recipient)-own.h);
          trainBank(this.model,nextBank,rel,this.dt);
          const hot=readyMounts(this.model,nextBank,rel,now);
          if(hot.length&&distance(own,recipient)<=mainRange&&mainLineClear(obs,own,recipient)){
            for(const k of hot){
              followMain+=this.model.mounts[k].barrels/this.fullBarrels*mainQuality(recipient,own,obs);
              nextBank[k].readyAt=now+(nextBank[k].reloadSeconds||27);
            }
            if(followFirst===null)followFirst=elapsed;
          }
          // A predicted elimination may prompt a second allocation on
          // every remaining time step. It sees only this branch's live
          // contacts except for the outgoing ship, and has its own priority.
          // Never share gun banks, reloads, hits, or credited seconds.
          const pass=memo&&this.secondaryAllocator.poseDeterministic===true?
            (shared.visibleCredit||shared):null;
          let follow=pass?.relief;
          if(!follow||follow.from!==nextContact.from||follow.to!==recipient.id||
              follow.range!==secondaryRange){
            const available=enemies.filter(e=>e.id!==nextContact.from);
            follow={from:nextContact.from,to:recipient.id,range:secondaryRange,
              rows:this.secondaryCredits(obs,own,available,recipient.id,secondaryRange)};
            if(pass)pass.relief=follow;
          }
          for(const x of follow.rows){
            followSide+=x.fraction*x.effect.weight*this.dt;
            if(x.targetId===recipient.id&&x.effect.weight>0&&followFirst===null)followFirst=elapsed;
          }
        }
      }
      if(firstPosture===null&&combo.mode==='track'&&focus&&focus.visible!==false&&
         Math.abs(signed(bearing(own,focus)-own.h-combo.side*combo.angle))<=HOLD_BAND_DEG)firstPosture=elapsed;
      if(i&&focus&&focus.visible!==false){
        const km=distance(own,focus),near=km<=4&&!!obs.combatProfile&&focus.motionEstimate?.speedIsMeasured===true;
        const relative=near?crossingBearing(own,focus,obs.lineOfFire?.flightSeconds?.(km)??km*.75):
          signed(bearing(own,focus)-own.h);
        const sectorFits=inCommittedSector(relative,combo.side);
        if(sectorFits)trainBank(this.model,bank,relative,i?this.dt:0);
        else if(i)offSectorSeconds+=this.dt;
        const battery=salvoReadiness(this.model,bank,relative,now,this.maxSalvoWaitSeconds,near);
        const lineP=sectorFits&&km<=mainRange&&(battery.canFire||elapsed<=10||i===releaseTick)?mainLineP(obs,own,focus):0;
        const accessAllowed=lineP>=MAIN_LINE_MIN_P;
        const mounts=battery.ready;
        if(DEBUG_FIRE&&Math.abs(obs.now-DEBUG_FIRE)<.3&&combo.mode==='track'&&combo.angle===140&&combo.side===1&&combo.gear===4&&i%4===1)  // diagnostics only
          console.error('FIRE',obs.now.toFixed(1),'t',(i*this.dt).toFixed(1),'rel',relative.toFixed(0),'sector',sectorFits,'dist',distance(own,focus).toFixed(2),'range',mainRange,
            'clear',lineP.toFixed(2),'canFire',battery.canFire,'ready',JSON.stringify(battery.ready),'readyAt',bank.map(b=>(b.readyAt-now).toFixed(1)).join('/'),
            'yaw',bank.map(b=>Math.round(b.yaw)).join('/'),'avail',bank.map(b=>b.available).join('/'),'side',combo.side,'commit',JSON.stringify(obs.commitment&&{s:obs.commitment.side,t:obs.commitment.target}));
        ready=accessAllowed?battery.barrels:0;
        const arcCount=battery.arcBarrels;
        // Count the mounts trained at the readiness boundary independently
        // of earlier split shots in this forecast. This is an arc measure,
        // not a second damage credit or an instruction to delay a shot.
        if(i===releaseTick&&accessAllowed)for(let j=0;j<bank.length;j++){
          const m=this.model.mounts[j];
          if(bank[j].available!==false&&canBear(m,relative)&&Math.abs(signed(relative-m.base-bank[j].yaw))<=1)
            releaseBarrels+=m.barrels;
        }
        if(i&&sectorFits&&arcCount===operational){
          fullSeconds+=this.dt;
          if(operational>0&&accessAllowed&&elapsed<=10)earlyFullArc+=this.dt;
        }
        if(accessAllowed&&battery.canFire){
          if(firstFullSalvo===null&&ready===operational)firstFullSalvo=elapsed;
          // A ready masked group may swing out before a different
          // group finishes loading. Credit each physical mount once.
          if(recovery&&elapsed<=recovery.horizon)
            for(const k of mounts)if(!(usedMounts&(1<<k))){
              usedMounts|=1<<k;cycleBarrels+=this.model.mounts[k].barrels;
            }
          if(cycle&&ready===operational&&hullCycle.phaseAt(cycle,now)?.phase==='pre_salvo_open'&&cycleFullShotAt===null)cycleFullShotAt=now;
          const quality=mainQuality(focus,own,obs),value=ready/this.fullBarrels*quality*lineP;
          opportunity+=value*(elapsed<=15?1.15:1);shots++;
          if(processing===null){
            const access=this.fireAccess(obs,focus,own,bank,now);
            processing=damageEstimate(own,focus,{...access,mainFirstReadySeconds:0,mainBarrelFraction:ready/this.fullBarrels});
            processing.startAfterSeconds=elapsed;
          }
          if(budget){
            const group=processing.startAfterSeconds===elapsed?processing:
              damageEstimate(own,focus,{mainFirstReadySeconds:0,mainInArc:true,
                mainAmmo:obs.mainAmmo,mainBarrelFraction:ready/this.fullBarrels,
                projectileFlightSeconds:obs.lineOfFire?.flightSeconds?.(km)??km*.75,
                assumptions:obs.damageAssumptions});
            budget.salvo(elapsed+group.projectileFlightSeconds,group.nominalMainSalvoDamage*lineP);
          }
          for(const k of mounts)bank[k].readyAt=now+(bank[k].reloadSeconds||27);
          if(firstUseful===null)firstUseful=elapsed;
        }
      }
      if(i){
        const reuse=memo&&this.secondaryAllocator?.poseDeterministic===true;
        const store=shared.visibleCredit||shared;
        let credited=!reuse?null:store.priority===combo.target?store.credit:
          store.previousTarget===combo.target?store.previousCredit:null;
        if(!credited){
          credited=this.secondaryCredits(obs,own,enemies,combo.target,secondaryRange);
          if(reuse){
            if(store.credit){store.previousTarget=store.priority;store.previousCredit=store.credit;}
            store.priority=combo.target;store.credit=credited;
          }
        }
        for(const {targetId,fraction,effect} of credited){
          if(effect.weight<=0)continue;
          if(targetId===combo.target&&fraction>0){
            if(firstTargetSecondary===null)firstTargetSecondary=elapsed;
            targetSecondarySeconds+=fraction*this.dt;
            if(budget&&focus){
              const km=distance(own,focus);
              budget.support(elapsed+km*(obs.damageAssumptions?.assumedFlightSecondsPerKm??
                DEFAULT_ASSUMPTIONS.assumedFlightSecondsPerKm),km,fraction*this.dt);
            }
          }
          secondaryRawSeconds+=fraction*this.dt;
          secondaryDistanceWeightedSeconds+=fraction*effect.rangeEffect*this.dt;
          secondaryExitReserveDiscountSeconds+=fraction*effect.rangeEffect*(1-effect.sustainability)*this.dt;
          secondary+=fraction*effect.weight*this.dt;
        }
      }
      if(details&&i%2===0)rows.push({t:elapsed,x:own.x,n:own.n,h:own.h,speed:own.speed,pressure:p.total,ready,enemy:clone(enemies)});
      if(i<count){
        const steer=turnReserve&&elapsed>=turnReserve.after?
          turnReserve.follow||{target:turnReserve.threat,side:turnReserve.side,mode:'track',angle:turnReserve.angle,gear:4}:
          terrainSteeringAt(combo,elapsed,this.routeGuide);
        const before=own;own=this.advance(own,applied,enemies,steer,this.dt,physics,now,memo);
        if(Math.round((i+1)*this.dt*2)%2===0)trajectory.push({t:(i+1)*this.dt,own,controls:controlSnapshot()});
        if(commitState===null&&(i+1)*this.dt>=TERRAIN_COMMIT_SECONDS-1e-9)commitState={own,shots,secondary:secondaryRawSeconds,controls:controlSnapshot()};
        if(obs.torpedoGuard&&!marginConflict)
          marginConflict=courseSegmentBlocked(obs.torpedoGuard,before,own,elapsed,this.dt);
        if(waterTorpedoes.length)torpedoHits+=torpedoCrossings(before,own,waterTorpedoes,elapsed,this.dt,hitTorpedoes,this.torpedoHull);
      }
    }
    // User (12-08): Schlieffen is strong at close range; while healthy the planner accepts more
    // exposure for main/secondary output instead of treating every encirclement as fatal.
    const health=Math.max(.2,obs.healthFraction??1),aversion=1.1/Math.sqrt(health);
    // The former proxy credited 125 full-side seconds as one salvo.
    // Compare the nominal damage achievable in the same reload cycle.
    const secondaryWeight=obs.combatProfile&&obs.secondaryRangeKnown&&this.secondaryAllocator?
      clamp(.025*(this.model.nominalScale?.secondary||1),.012,.035):.008;
    const switched=obs.commitment&&combo.side!==obs.commitment.side;
    // Processing time is only a tie-break preference. Never remove a forecast
    // enemy because this conditional damage estimate says it might die.
    const conservative=processing?.processingTime.conservative;
    const completionPreference=conservative==null?0:.4*clamp(1-(processing.startAfterSeconds+conservative)/horizon,0,1);
    const nominal=processing?.processingTime.nominal;
    const removalPreference=nominal==null?0:.8*clamp(horizon/(processing.startAfterSeconds+nominal+1),0,2);
    // Live battle 7 (21160-21330 s, prevent_intervention, bow-on toward enemies behind an island): every window
    // found 'creep ahead at 1/4' collision-free, so the ship crept to the 0.4 km margin, the margin forced a
    // reverse and the next window crept in again (three cycles). User steering rule: the terminal state must be
    // inside the envelope. A window that ENDS moving toward land it cannot stop or turn before counts as
    // collision exposure; stopped, reversing or turned-away terminal states are not penalised.
    // Prefer a path clearing the measured error envelope. Keep the hit
    // count physical and never price a near pass like a confirmed strike.
    collision+=torpedoHits||(marginConflict ? .25 : 0);
    let terminalLandApproach=false,deadEnd=false,pinned=false,shoreStall=false;
    if(typeof obs.terrainGap==='function'&&!globalThis.__WP14_NO_FIELD_TACTICS&&!globalThis.__WP14_NO_ESCAPE){  // switch: SIM A/B only
      const at=commitState||{own,shots,secondary:secondaryRawSeconds,controls:controlSnapshot()};
      let escape=escapeFrom(at.own,obs,physics,null,at.controls);
      // Only test geodesic exits if no fixed manoeuvre works. The same
      // routes are available regardless of which ship the guns point at.
      if(!escape.viable&&this.routeGuide&&at.own.speed>=ROUTE_ESCAPE_MIN_KN){
        for(const id of this.routeGuide.goals.keys()){
          escape=escapeFrom(at.own,obs,physics,{key:'t'+id,heading:p=>this.routeHeadingAt(p,id)},at.controls);
          if(escape.viable)break;
        }
      }
      if(!escape.viable){collision+=ESCAPE_DEAD_END_PENALTY_SECONDS;deadEnd=true;}
      else if(escape.pinned){collision+=ESCAPE_PINNED_PENALTY_SECONDS;pinned=true;}
      shoreStall=Math.abs(at.own.speed||0)<SHORE_STALL_SPEED_KN&&escape.startGap<SHORE_STALL_GAP_KM&&at.shots===0&&!(at.secondary>0);
    }else if(!globalThis.__WP14_NO_TERMINAL_LAND&&(own.speed||0)>2&&(obs.obstacles||[]).length){  // switch: SIM A/B only
      const reach=TERMINAL_LAND_MARGIN_KM+own.speed*K*TERMINAL_LAND_SECONDS;
      for(let d=.1;d<=reach+1e-9&&!terminalLandApproach;d+=.1){
        const ahead={x:own.x+Math.sin(rad(own.h))*d,n:own.n+Math.cos(rad(own.h))*d};
        if(obs.obstacles.some(c=>distance(ahead,c)<c.radiusKm+.2)){collision+=this.dt;terminalLandApproach=true;}
      }
    }
    // Value the usable firing posture left at the end of the short control
    // window. Otherwise parking with two guns can beat a safe turn whose
    // full-battery benefit begins just beyond that window indefinitely.
    const terminalEnemies=forecast[count],terminalTarget=terminalEnemies.find(e=>e.id===combo.target&&e.active);
    const terminalRelative=terminalTarget?signed(bearing(own,terminalTarget)-own.h):0;
    const protectedEnd=terminalEnemies.every(e=>!e.active||e.incomingBlocked||
      (e.kind||e.profile.binding?.kind)!=='Battleship'||distance(own,e)>Math.min(light?CRUISER_REVIEW_KM:16,e.profile.range)||
      axis(bearing(own,e)-own.h)<=50);
    const terminalBarrels=terminalTarget&&inCommittedSector(terminalRelative,combo.side)&&
      distance(own,terminalTarget)<=mainRange&&mainLineClear(obs,own,terminalTarget)?
      this.model.mounts.reduce((sum,m,i)=>sum+(bank[i].available!==false&&canBear(m,terminalRelative)?m.barrels:0),0):0;
    const terminalPostureValue=obs.engagementLine&&horizon<=45&&protectedEnd&&collision===0?
      .8*terminalBarrels/Math.max(1,operational):0;
    // User rule 12-09 (live battle 11, 390-438 s): the rollout must judge the state an order leaves us in, not only
    // the window. Bow-on lowers exposure inside 16 s, so turning into the main group (2 BB + 4 CA) looked safe while
    // the position it reached could not be left; stopping there was not charged either. Aspect changes in seconds,
    // position does not: from the terminal state, the best of a few full-speed recoveries is flown for
    // THREAT_ESCAPE_SECONDS against the enemies' continued courses and its fire pressure is charged like window risk.
    const later=deferred&&combo.breakAt==null&&!globalThis.__WP14_NO_THREAT_ESCAPE;
    const threatEscape=later||globalThis.__WP14_NO_THREAT_ESCAPE?null:  // switch: SIM A/B only
      threatEscapeRisk(own,terminalEnemies,obs,physics);
    const terminalThreatRisk=threatEscape?.risk??0,terminalThreatHeading=threatEscape?.heading??null;
    let routeProgressKm=null;
    const routeGuide=obs.approachRoute?.targets.get(combo.target);
    if(routeGuide){
      const endKm=obs.approachRoute.cost(own,routeGuide.goal);
      if(Number.isFinite(endKm))routeProgressKm=routeGuide.startKm-endKm;
    }
    const escapeRoom=window?Math.min(minimumWaterRoom,projectedRoom(own,terminalEnemies,window.radius,
        clamp(window.look-horizon+window.helm,12,30))):Infinity;
    if(window?.converging){
      mobilityDebt+=Math.min(3,Math.max(0,2-escapeRoom))*.85+
        Math.max(0,.6-own.speed/window.cruise)*1.7;
    }
    const finish=budget?.result();
    // Replace the static estimate in a contested window. The same kill
    // must not earn both a static removal bonus and a trajectory bonus.
    const removal=finish?(finish.main>0?clamp(3*(finish.coverage-.8),0,2):0):
      completionPreference+removalPreference;
    const effectiveOutput=opportunity+targetSecondarySeconds*secondaryWeight+removal;
    // The two futures are alternatives, not two batteries. Leave the
    // current shot in both branches and limit the effect of uncertain HP.
    const transitionGain=nextBank?Math.min(.72,Math.max(-.72,
      (followMain-(opportunity-mainAtSplit)+secondaryWeight*(followSide-(secondary-sideAtSplit)))*
      (nextContact.ownWindow?.55:.35))):0;
    const score=opportunity+secondary*secondaryWeight+removal+terminalPostureValue+transitionGain-
      aversion*(coverCost+flightExposure*.85+mobilityDebt*2+overlapLoad)+
      APPROACH_ROUTE_WEIGHT*(routeProgressKm??0)-(shoreStall?SHORE_STALL_PENALTY:0)-aversion*((risk+terminalThreatRisk)/45+tailPressure*.8)-collision*100-spaceUsed/Math.max(1,horizon)-
      // WP11: the real cost of a side change (exposure while turning, firepower lost while the turrets
      // traverse) is in the forecast above; this is only an anti-dither margin.
      (switched?.04:0)-(obs.commitment&&combo.target!==obs.commitment.target?.04:0);
    const geometryCost=(broadsideExposureSeconds+.8*crossfireSeconds+closeTorpedoExposureSeconds)/Math.max(this.dt,horizon);
    // Re-evaluate after one helm response at the end of a complete
    // tactical rollout. Do not project another 20-30 s of unchanged
    // controls as a precondition for holding both bow sectors today.
    const responseRoom=window?.paired?Math.min(minimumWaterRoom,
      projectedRoom(own,terminalEnemies,window.radius,Math.max(window.turn,window.helm))):escapeRoom;
    const result={combo,score,effectiveOutput,coverCost,responseRoom,finish,marginConflict,flightExposure,mobilityDebt,armedPass,minimumBeamDistance,escapeRoom,exitSpeed:own.speed,risk,peak,tailPressure,terminalThreatRisk,terminalThreatHeading,opportunity,secondary,collision,uncertainContactSeconds,trajectory,firstLandContact,terminalLandApproach,deadEnd,pinned,shoreStall,minTerrainGap:Number.isFinite(minTerrainGap)?minTerrainGap:null,torpedoHits,routeProgressKm,firstDanger,firstDangerReason,firstIntervention,interventionTarget,outsideRisk,firstUseful,fullSeconds,shots,rows,offSectorSeconds,processing,
      terminalPostureValue,terminalBarrels,terminalProtected:protectedEnd,earlyFullArc,firstFullSalvo,earlyPeakAspect,angleDebt,
      secondaryRawSeconds,targetSecondarySeconds,firstTargetSecondary,firstPosture,secondaryDistanceWeightedSeconds,secondaryExitReserveDiscountSeconds,
      secondaryOpportunityModel:{rangeKm:secondaryRange,responseSeconds:this.secondaryResponseSeconds,
        rangeExponent:1.25,maxRangeEffect:3,edgeExitFloor:.25,calibrated:false,idealDistanceKm:null,
        units:'range_and_continuity_weighted_firing_seconds_not_damage',
        responseSource:'engine spool plus full rudder travel plus input cadence; adjustable model assumption'},
      geometryCost,passage,broadsideExposureSeconds,earlyBeamSeconds,earlyMinTorpedoKm,crossfireSeconds,closeTorpedoExposureSeconds,maxBroadsideRun,maxDualBeamRun,terminalTargetAxis:terminalTarget?axis(terminalRelative):null,minimumTorpedoDistance,
      reloadHullAudit:cycle?{fullShotAt:cycleFullShotAt,recoveredAt:cycleRecoveredAt,bbPeakAngles,samples:cycleSamples,
        expectedGunWindowOnly:true,weaponReleaseAuthorized:false}:null,
      initialTargetDistance:target?distance(obs.own,target):null,
      terminalTargetDistance:forecast[count].some(e=>e.id===combo.target)?distance(own,forecast[count].find(e=>e.id===combo.target)):null,
      weaponReleaseAuthorized:false,missingTarget:!target};
    result.armedBeamSeconds=armedBeamSeconds;
    result.approachLoad=approachLoad;
    result.overlapLoad=overlapLoad;
    if(nextBank)result.followUp={from:nextContact.from,to:nextContact.to,after:nextContact.seconds,
      first:followFirst,main:followMain,secondary:followSide,scoreDelta:transitionGain};
    if(recovery){
      result.cycleBarrels=cycleBarrels;
      result.releaseBarrels=releaseBarrels;
      if(home?.returning&&home.home)result.baseProgressKm=distance(obs.own,home.home)-distance(own,home.home);
    }
    if(window?.returnDue&&combo.target===window.target&&terminalTarget)
      result.rejoinGainKm=rejoinGain(obs.own,own,terminalTarget,horizon);
    if(later)deferred.set(result,{own,terminalEnemies,physics,aversion});
    return result;
  }
  estimateReloadHullTimes(obs,combo,forecast,defensive=hullCycle.defensiveAngleFor(combo.angle)){
    let own=clone(obs.own),applied=clone(obs.applied),bank=clone(obs.bank),elapsed=0;
    const move=(angle,requireFull)=>{
      const start=elapsed;
      while(elapsed<Math.min(this.horizon-1,75)){
        const enemies=forecast[Math.min(forecast.length-1,Math.round(elapsed/this.dt))];
        const target=enemies.find(e=>e.id===combo.target&&e.active&&e.visible!==false);
        if(!target)return null;
        const relative=signed(bearing(own,target)-own.h);
        trainBank(this.model,bank,relative,this.dt);
        const full=this.model.mounts.every((m,i)=>bank[i].available===false||canBear(m,relative)&&
          Math.abs(signed(relative-m.base-bank[i].yaw))<=1);
        const settled=Math.abs(Math.abs(relative)-angle)<=2.5&&Math.abs(own.rudder)<.2&&Math.abs(own.yaw)<.5;
        if(elapsed>start&&(requireFull?full:settled))return elapsed-start;
        own=this.advance(own,applied,enemies,{...hullCycle.stripCycle(combo),angle},this.dt,this.motion,obs.now+elapsed);
        elapsed+=this.dt;
      }
      return null;
    };
    const closeSeconds=move(defensive,false),openSeconds=closeSeconds===null?null:move(combo.angle,true);
    const recoverSeconds=openSeconds===null?null:move(defensive,false);
    return {closeSeconds,openSeconds,recoverSeconds,source:'acknowledged rudder plus moving target and per-mount rotation rollout'};
  }
  planExchange(obs,window,forecast){
    if(!window.target||window.returnDue||obs.openingDeparture?.active||
       obs.commitment?.side&&obs.commitment.side!==window.side||
       obs.engagementLine?.progress?.recovery||obs.own.speed<.42*window.cruise)return;
    const target=obs.enemies.find(e=>e.id===window.target);
    const rel=signed(bearing(obs.own,target)-obs.own.h);
    if(Math.abs(rel-window.side*window.angle)>23)return;
    // No clock on a different flank can be borrowed for our own opening.
    const spread=obs.enemies.filter(e=>window.rivals.includes(e.id)).some(e=>
      Math.abs(signed(bearing(obs.own,e)-bearing(obs.own,target)))>28);
    const reload=hullCycle.reloadState(obs.bank,obs.now);
    if(!Number.isFinite(reload.firstReadyAt))return;
    const band=obs.battleId&&obs.combatProfile?.solver==='secondary_surface'&&
      sequence.firingBand(this.model,this.salvoPostures,window.side,window.front);
    const compareOnly=spread||window.converging||!window.rivals.length;
    if(compareOnly&&!band)return;
    const until=obs.combatProfile?.solver==='secondary_surface'&&obs.salvoReview?
      usableReload(this.model,obs.bank,obs.now,rel,window.side*window.angle):Math.max(0,reload.firstReadyAt-obs.now);
    if(!Number.isFinite(until))return;
    const base={mode:'track',angle:window.angle,target:window.target,side:window.side,gear:window.match};
    const timing=this.estimateReloadHullTimes(obs,base,forecast,band?.hold??window.guardAngle);
    // Recalculate the departure deadline on the new measured pose. A
    // failed round trip never justifies holding a loaded partial turret.
    const open=timing.openSeconds;
    const returnTime=timing.recoverSeconds;
    // Re-open against the measured bank traverse, even when the
    // geometric six-degree cycle would take much longer. Acceleration
    // and closing the aspect have independent lead times.
    const prepare=until<=(open??window.turn)+this.navigationIntervalSeconds;
    const coverLead=Math.max(1,returnTime??window.turn)+this.navigationIntervalSeconds;
    const enemyRecover=window.loadedSoon||window.window>0&&window.window<=coverLead;
    const powerPlan=powerSchedule(obs,window,this.motion,this.navigationIntervalSeconds);
    const power=powerPlan.gear;
    // In a crossing we cannot borrow a single battery's reload clock. Offer
    // the complete tuck/open/return to the ordinary joint search instead.
    if(band&&Number.isInteger(power)&&!obs.torpedoViewTarget&&!interruptsManeuver(obs)){
      const c=sequence.firingCycle(obs,window,band,timing,until,power,
        Math.max(this.navigationIntervalSeconds,obs.controlLag||0));
      if(c)window.cycle=c;
    }
    if(compareOnly)return;
    const exposure=axis(window.angle)-axis(window.guardAngle);
    const lowSpeed=obs.applied.gear<=2&&obs.own.speed<window.cruise*.6;
    const canOpen=!enemyRecover||exposure<=6||until<.5;
    let phase,angle,gear;
    if(prepare&&canOpen){
      phase='open_salvo';angle=window.angle;
      gear=power;
    }else if(enemyRecover){
      phase='power_and_cover';angle=window.guardAngle;gear=power;
    }else if(window.phase==='reloading'){
      phase='match_and_fire';angle=window.angle;gear=power;
    }else if(!lowSpeed&&Number.isFinite(open)&&Number.isFinite(returnTime)){
      phase='reload_closed';angle=window.guardAngle;gear=window.tightening||!window.front?power:Math.max(3,power);
    }else{
      phase='steady_battery';angle=window.angle;gear=power;
    }
    window.control={phase,angle,gear,ownReadyIn:until,openSeconds:open,returnSeconds:returnTime,
      openIn:open==null?null:until-open-this.navigationIntervalSeconds,
      defenseIn:window.window-coverLead,powerPlan,weaponReleaseAuthorized:false};
  }
  applyReloadHull(obs,chosen,branches,strategy){
    const original=hullCycle.stripCycle(chosen.combo),reload=hullCycle.reloadState(obs.bank,obs.now);
    const legacyGate=globalThis.__WP14_RELOAD_CYCLE_LEGACY_GATE===true;  // SIM A/B only
    // A line-search 'keep heading while firing' posture is expressed as the equivalent salvo angle on the
    // same side, so the reload cycle can tuck and re-open around it. Without a validated cycle the
    // original heading posture is returned unchanged.
    let base=original;
    if(!legacyGate&&original.mode==='heading'&&original.target!==null&&Number.isFinite(original.heading)){
      const focus=obs.enemies.find(e=>e.id===original.target&&e.active&&e.visible!==false);
      const relative=focus?signed(bearing(obs.own,focus)-original.heading):null;
      // At either end of the hull, rounding can erase the side entirely.
      // Retain the absolute heading rather than emitting an invalid track.
      const angle=Math.round(Math.abs(relative));
      if(focus&&angle>0&&angle<180&&inCommittedSector(relative,original.side))
        base={target:original.target,side:original.side,mode:'track',angle,gear:original.gear};
    }
    // A slow or stopped engagement is deliberate. Never raise its telegraph
    // just to enable a close/reopen program.
    const defensiveOnly=!legacyGate&&base.gear<RELOAD_CYCLE_MIN_GEAR;
    const audit={enabled:this.reloadHullCycles,phase:'base_posture',baseAngle:base.angle??null,
      activeAngle:base.angle??null,target:base.target,side:base.side,candidateCount:0,
      enemyReloadKnown:false,weaponReleaseAuthorized:false,exactSafetyProven:false};
    const cancel=reason=>{this.reloadHullPlan=null;audit.reason=reason;};
    if(obs.openingDeparture?.active){
      cancel('departure_must_establish_motion_before_reload_posture_cycle');
      return {chosen:{...chosen,combo:original},audit};
    }
    // User rule 12-09: at mid/high speed, tuck the bow between salvos and swing out only so that the
    // battery is ready exactly when the salvo angle is reached (both legs use the bang-bang law).
    // Battle-3/SIM audit: the former mode list excluded sustain_priority_target and
    // hold_engagement_relation, so the cycle never started in a whole SIM battle.
    const allowedModes=legacyGate?['sustain_duel','pursue_favorable_engagement','sustain_kiting_engagement','reassess_contacts']:
      ['sustain_duel','pursue_favorable_engagement','sustain_kiting_engagement','reassess_contacts','sustain_priority_target','hold_engagement_relation'];
    const target=obs.enemies.find(e=>e.id===base.target&&e.active&&e.visible!==false);
    const threateningBattleships=obs.enemies.filter(e=>e.active&&(e.kind||e.profile.binding?.kind)==='Battleship'&&
      distance(obs.own,e)-(e.uncertainty||0)<=e.profile.range);
    const unsupported=!this.reloadHullCycles?'reload_hull_cycles_disabled':base.mode!=='track'?'posture_mode_'+base.mode:
      !target?'target_not_visible':(!globalThis.__SIM_SALVO_ANGLE_STUDY||legacyGate)&&!allowedModes.includes(strategy.mode)?'strategy_mode_'+strategy.mode:
      !threateningBattleships.length?'no_battleship_in_range':
      !inCommittedSector(signed(bearing(obs.own,target)-obs.own.h),base.side)?'target_outside_committed_sector':null;
    if(unsupported){
      cancel('current_engagement_does_not_support_reload_maneuver:'+unsupported);return {chosen:{...chosen,combo:original},audit};
    }
    const oppositeSideThreat=threateningBattleships.some(e=>!inCommittedSector(signed(bearing(obs.own,e)-obs.own.h),base.side));
    const newReload=this.reloadHullEpochReadyAt===null||reload.allLoading&&
      reload.lastReadyAt>this.reloadHullEpochReadyAt+reload.reloadSeconds*.5;
    if(this.reloadHullPlan&&newReload)cancel('new_observed_reload_epoch');
    let retained=this.reloadHullPlan;
    if(retained){
      const phase=hullCycle.phaseAt(retained,obs.now);
      const invalid=hullCycle.basisKey(base)!==retained.basis?'engagement_basis_changed':
        obs.now>=retained.expiresAt?'program_deadline_elapsed':
        hullCycle.observationDeviation(retained,obs)||
        (reload.anyReady&&reload.lastReadyAt>retained.readyAt+reload.reloadSeconds*.5?
          'partial_release_preserves_remaining_ready_opportunity':null)||
        (reload.anyReady&&phase?.phase==='reload_closed'?'ready_mount_preempts_closing_wait':null);
      if(invalid){cancel(invalid);retained=null;}
    }
    if(!retained&&(!reload.allLoading||!newReload)){
      audit.reason=audit.reason||(!reload.allLoading?'available_ready_mount_prevents_new_cycle':'same_reload_epoch_not_restarted');
      return {chosen:{...chosen,combo:original},audit};
    }
    let plans,timing;
    if(retained){plans=[retained];timing=retained.timing;}
    else{
      this.reloadHullEpochReadyAt=reload.lastReadyAt;
      timing=defensiveOnly?{source:'hold_slow_telegraph',openSeconds:null,recoverSeconds:null}:
        this.estimateReloadHullTimes(obs,base,branches[0]);
      // A failed turn estimate still admits a defensive partial-battery
      // comparison; it cannot manufacture a full-salvo opening.
      plans=hullCycle.makePrograms(obs,base,{...timing,
        openSeconds:timing.openSeconds??90,recoverSeconds:timing.recoverSeconds??90,
        navigationSeconds:this.navigationIntervalSeconds});
      if(defensiveOnly)plans=plans.filter(p=>p.kind==='defensive_hold');
    }
    if(!plans.length){cancel('reload_round_trip_not_constructible');return {chosen:{...chosen,combo:original},audit};}
    const horizon=Math.min(this.horizon,Math.max(this.dt,plans[0].expiresAt-obs.now));
    const evaluate=combo=>branches.flatMap(f=>this.motionHypotheses.map(physics=>this.simulate(obs,combo,f,{physics,horizonSeconds:horizon})));
    const baseVariants=evaluate(base);
    const defensivePlan={...plans[0],kind:'defensive_hold',openingAt:null,returnAt:null,
      phases:[{name:'defensive_partial',until:plans[0].expiresAt,angle:plans[0].defensiveAngle}]};
    const defensive=evaluate({...base,reloadHull:defensivePlan});
    if(retained?.kind==='cycle')plans=[retained,{...defensivePlan,id:retained.id+'/defensive-fallback'}];
    const candidates=[];
    for(const plan of plans){
      const variants=plan.kind==='defensive_hold'?defensive:evaluate({...base,reloadHull:plan});
      const valid=variants.every((v,i)=>{
        const baseline=baseVariants[i],closed=defensive[i],a=v.reloadHullAudit;
        const geometry=v.collision<=baseline.collision&&v.geometryCost<=baseline.geometryCost+.02&&
          v.closeTorpedoExposureSeconds<=baseline.closeTorpedoExposureSeconds+.5;
        // Extra exposure to other ships must not be hidden by the selected
        // target's gun benefit. Continuous pressure is used, never an assumed
        // enemy reload gap. Tolerances are explicit policy assumptions.
        const others=v.outsideRisk<=closed.outsideRisk+Math.max(.75,closed.outsideRisk*.1);
        const full=plan.kind!=='cycle'||!oppositeSideThreat&&a.fullShotAt!==null&&a.fullShotAt<=plan.returnAt&&
          a.recoveredAt!==null&&a.recoveredAt<a.fullShotAt+plan.reloadSeconds-this.navigationIntervalSeconds;
        return geometry&&others&&full;
      });
      const worst=variants.reduce((a,b)=>a.score<b.score?a:b);
      candidates.push({plan,variants,worst,valid});
    }
    audit.candidateCount=candidates.length;audit.timing=timing;
    audit.candidates=candidates.map(c=>({id:c.plan.id,kind:c.plan.kind,supported:c.valid,score:c.worst.score,
      gunWindows:c.variants.map(v=>v.reloadHullAudit.fullShotAt),recoveries:c.variants.map(v=>v.reloadHullAudit.recoveredAt)}));
    // Once a ready battery has missed this program's gun window, return its
    // unmodified posture to the weapon path instead of masking READY with a
    // newly manufactured defensive wait.
    const eligible=candidates.filter(c=>c.valid&&!(retained?.kind==='cycle'&&reload.anyReady&&c.plan.kind==='defensive_hold'));
    if(!eligible.length){cancel('fresh_motion_or_threats_invalidate_program');return {chosen:{...chosen,combo:original},audit};}
    eligible.sort((a,b)=>b.worst.score-a.worst.score);
    const best=retained?eligible.find(c=>c.plan.id===retained.id)||eligible[0]:eligible[0];
    const compact={...best.plan};delete compact.samples;delete compact.timing;
    const combo={...base,reloadHull:compact};
    const nominal=this.simulate(obs,combo,branches[0],{horizonSeconds:horizon});
    this.reloadHullPlan={...compact,samples:nominal.reloadHullAudit.samples,timing};
    Object.assign(audit,hullCycle.phaseAt(compact,obs.now),{reason:retained?'retain_original_program_anchor':
      best.plan.kind==='cycle'?'validated_reload_open_recover_program':'defensive_partial_when_round_trip_not_productive',
      id:compact.id,anchorClock:compact.anchorClock,branchCount:best.variants.length,
      expectedFullShotAt:best.worst.reloadHullAudit.fullShotAt,expectedRecoveryAt:best.worst.reloadHullAudit.recoveredAt,
      constraints:{positionDeviationKm:.25,headingDeviationDeg:8,speedDeviationKnots:4,
        targetCourseDeviationDeg:15,additionalOutsidePressureTolerance:'max(0.75, 10% of defensive baseline)',
        thresholdsArePolicyAssumptions:true}});
    return {chosen:{...chosen,...best.worst,combo,branchCount:best.variants.length},audit};
  }
  openWaterGearFloor(obs){
    const speed=Math.max(Math.abs(obs.own.speed||0),Math.abs(obs.own.hudSpeed??0));
    const edge=obs.mapBounds?Math.min(obs.own.x-obs.mapBounds.xmin,obs.mapBounds.xmax-obs.own.x,obs.own.n-obs.mapBounds.nmin,obs.mapBounds.nmax-obs.own.n):Infinity;
    const land=typeof obs.terrainGap==='function'?Math.min(edge,obs.terrainGap(obs.own)):
      Math.min(edge,...(obs.obstacles||[]).map(c=>distance(obs.own,c)-c.radiusKm));
    const contact=!!(obs.grounded||obs.executionFeedback?.collision||obs.executionFeedback?.ownConstraint?.collision);
    this.gearFloorReason=contact?'contact_recovery':speed<=9.5&&land<1.2?'low_speed_close_quarters':null;
    if(this.gearFloorReason)return -1;
    // User rule (12-08): we are strong at close range, so slowing/reversing is not a default escape.
    // It becomes a legal option only when enemy battleships at close range clearly form, or are
    // forming, a crossfire angle on us; the joint search then weighs it against a big turn.
    const crossfire=this.battleshipCrossfire(obs);
    this.gearFloorReason=crossfire?'battleship_crossfire_'+crossfire:null;
    if(crossfire)return -1;
    // Shoreline feasibility belongs to the moving hull and its exit.
    // A clear ray along the present bow says nothing about another
    // throttle/helm pair, or the position reached after the next shot.
    if(!obs.followingBattery&&obs.destroyerScreen?.some(e=>!e.departing)&&!interruptsManeuver(obs)){
      this.gearFloorReason='nearby_destroyer_mobility';return 3;
    }
    return 2;
  }
  crossfireCourse(obs){
    if(!obs.engagementLine||obs.engagementLine.homeDefense?.returning||obs.grounded||obs.own.obstructed)return null;
    const close=obs.enemies.filter(e=>e.active&&e.visible!==false&&
      (e.kind||e.profile?.binding?.kind)==='Battleship'&&distance(obs.own,e)<=10&&
      incomingLine(obs,e,obs.own));
    if(close.length<2)return null;
    const bearings=close.map(e=>signed(bearing(obs.own,e)-obs.own.h));
    const left=Math.min(...bearings),right=Math.max(...bearings);
    if(left>=0||right<=0||right-left<70||right-left>150)return null;
    if(close.every(e=>e.battleshipTrend?.trend==='declining'&&
       e.battleshipTrend.projectedRangeKm>e.battleshipTrend.rangeKm))return null;
    return {ids:close.map(e=>e.id),heading:wrap(obs.own.h+(left+right)/2),separation:right-left};
  }
  battleshipCrossfire(obs,closeKm=10,separationDeg=70,lookSeconds=30){
    const bbs=obs.enemies.filter(e=>e.active&&e.visible!==false&&!e.incomingBlocked&&(e.kind||e.profile?.binding?.kind)==='Battleship');
    if(bbs.length<2)return null;
    const at=(ship,t)=>({x:ship.x+Math.sin(rad(ship.h))*(ship.speed||0)*K*t,n:ship.n+Math.cos(rad(ship.h))*(ship.speed||0)*K*t});
    for(const [label,t] of [['formed',0],['forming',lookSeconds]]){
      const own=at(obs.own,t),close=bbs.map(e=>at(e,t)).filter(p=>distance(own,p)<=closeKm);
      for(let i=0;i<close.length;i++)for(let j=i+1;j<close.length;j++)
        if(Math.abs(signed(bearing(own,close[i])-bearing(own,close[j])))>=separationDeg)return label;
    }
    return null;
  }
  // Extra absolute courses (user rule 12-09): the water-route direction toward a blocked/out-of-range target,
  // and wide turns (+/-60, +/-90 deg) when the hull is near terrain, so a way out is always among the choices.
  freedomCourses(obs,targetIds){
    const out=[];
    // (The water-route direction is offered as a dynamic 'route' posture in routeChoices.)
    if(typeof obs.terrainGap==='function'&&!globalThis.__WP14_NO_FIELD_TACTICS&&obs.terrainGap(obs.own)<ESCAPE_OPEN_WATER_KM)
      for(const d of [-90,-60,60,90])out.push(wrap(obs.own.h+d));
    return out;
  }
  routeChoices(obs,targetIds,side,gears){
    const out=[];
    if(globalThis.__WP14_NO_ROUTE_POSTURE)return out;  // switch: SIM A/B only
    for(const id of targetIds||[])if(id&&obs.approachRoute?.targets.has(id))
      for(const gear of gears)out.push({target:id,side,mode:'route',heading:obs.approachRoute.targets.get(id).heading,gear});
    return out;
  }
  fightingAngles(obs,target){
    const {bow,stern,closeStern}=this.salvoPostures;
    const angles=globalThis.__SIM_SALVO_ANGLE_STUDY?[20,28,38,60,120,140]:[bow,60,120,stern];
    if(!target)return angles;
    const subject=obs.enemies.find(e=>e.id===target&&e.visible!==false&&e.active);
    if(!subject)return angles;
    // Reflect the forward posture about the beam. A defensive stern angle
    // can fall outside the arcs of the forward mounts.
    const closeLight=['Cruiser','Destroyer'].includes(subject.kind||subject.profile?.binding?.kind)&&
      distance(obs.own,subject)<=8;
    if(closeLight&&this.model.mounts.every(m=>canBear(m,closeStern)&&canBear(m,-closeStern))){
      if(!angles.includes(closeStern))angles.push(closeStern);
      if(Math.abs(obs.own.speed)>9.5&&obs.applied.gear>=2)return angles;
    }
    const relative=Math.abs(signed(bearing(obs.own,subject)-obs.own.h));
    // At low way either end may be presented. When kiting at speed add only
    // the stern option. Keep the normal salvo candidates and their real arcs.
    if(Math.abs(obs.own.speed)<=9.5||obs.applied.gear<=1)return [...new Set([...angles,32,148])];
    return relative>90||obs.commitment?.angle>90?[...angles,148]:angles;
  }
  candidates(obs,strategy){
    const permitted=id=>!obs.lineTargetIds||obs.lineTargetIds.has(id);
    if(obs.lineSearch){
      const {chosen,quiet,alternate,urgent,sameFlank=[]}=obs.lineSearch,prior=obs.commitment;
      const side=prior?.side||1,gear=obs.applied.gear;
      const cover=obs.lineSearch.cover||[];
      const timing=obs.engagementWindow;
      if(quiet&&prior&&!alternate&&!sameFlank.length&&!cover.length&&!obs.crossfireCourse){
        this.searchScope={targetIds:[chosen],visibleEnemies:obs.enemies.filter(e=>e.active&&e.visible!==false).length,threatsRetained:obs.enemies.filter(e=>e.active).length,allThreatsRetained:true,pruningApplied:true};
        return [{...prior}];
      }
      const choices=[];
      if(timing?.control&&timing.target===chosen)choices.push({target:chosen,mode:'track',
        side:timing.side,angle:timing.control.angle,gear:timing.control.gear});
      if(timing?.target&&timing.target===chosen){
        // All controls are evaluated by the same hull, fire and threat
        // rollouts. Timing never sends a separate steering command.
        for(const speed of new Set([timing.match,3,4])){
          choices.push({target:chosen,side:timing.side,mode:'track',angle:timing.angle,gear:speed});
          if(timing.control||!timing.front||timing.phase==='recover'||timing.phase==='guard'&&timing.tightening)
            choices.push({target:chosen,side:timing.side,mode:'track',angle:timing.guardAngle,gear:speed});
        }
      }
      for(const course of cover){
        for(const id of [chosen,...sameFlank.map(e=>e.id)].filter(Boolean)){
          const e=obs.enemies.find(v=>v.id===id);
          const flank=Math.sign(signed(bearing(obs.own,e)-course.heading))||side;
          for(const speed of [4,2])
            choices.push({target:id,side:flank,mode:'heading',heading:course.heading,gear:speed});
        }
      }
      for(const contact of sameFlank){
        const relative=signed(bearing(obs.own,contact)-obs.own.h);
        const flank=Math.sign(relative);
        choices.push({target:contact.id,side:flank,mode:'heading',heading:obs.own.h,gear:4});
        const {nearBow,bow,nearStern,closeStern}=this.salvoPostures;
        const angles=Math.abs(relative)<90?[nearBow,bow,closeStern]:[nearStern,closeStern,bow];
        for(const angle of angles){
          for(const speed of [4,2])choices.push({target:contact.id,side:flank,mode:'track',angle,gear:speed});
        }
      }
      if(obs.crossfireCourse){
        const heading=obs.crossfireCourse.heading;
        for(const id of [chosen,alternate].filter(Boolean)){
          const subject=obs.enemies.find(e=>e.id===id);
          const flank=Math.sign(signed(bearing(obs.own,subject)-heading))||side;
          for(const speed of [0,2,4])choices.push({target:id,side:flank,mode:'heading',heading,gear:speed});
        }
      }
      if(alternate){
        // In a split approach the second ship must survive the initial
        // pruning. Compare stop, half and full on each side for both ships.
        for(const target of [chosen,alternate]){
          for(const flank of [-1,1])for(const gear of [0,2,4])
            choices.push({target,side:flank,mode:'track',angle:this.salvoPostures.bow,gear});
        }
      }
      const angles=chosen?this.fightingAngles(obs,chosen):[];
      if(prior&&prior.target===chosen&&(prior.mode!=='track'||angles.includes(prior.angle)))
        choices.push({...prior});
      const heading=obs.navigationHeading??obs.own.h;
      const speeds=chosen?[...new Set(obs.lineSearch.stern?[gear,4,3,2,0,-1]:[gear,4,2,0,-1])]:[4,gear];
      // A side is part of a joint firing/posture solution. Even a currently
      // protected bow may need the opposite side to open useful main arcs.
      // Traversal time and the existing switch hysteresis price the change.
      const sides=[side,-side];
      // WP11: intermediate salvo angles let the hull leave a posture only as far as the target needs.
      if(chosen)for(const flank of sides)for(const a of angles){
        // The turn-away alternative needs steering authority; stopping or
        // reversing while staying on the present side is evaluated separately.
        // WP12 tactical families for one strategic target: keep pursuing on this side (full speed),
        // slow down and swing the guns to the other side (gear 1-2 shortens the turn), or turn away
        // to a kiting angle (120/140). Speed is searched for the side change too.
        const family=flank===side&&(obs.lineSearch.stern&&a>90||[32,this.salvoPostures.bow,this.salvoPostures.closeStern,148].includes(a)||(globalThis.__SIM_SALVO_ANGLE_STUDY&&a<38))?speeds:flank!==side?[...new Set([4,gear,2,1])]:[4,gear];
        for(const speed of family)choices.push({target:chosen,side:flank,mode:'track',angle:a,gear:speed});
      }
      const target=obs.enemies.find(e=>e.id===chosen);
      const courses=[heading,obs.own.h,...this.freedomCourses(obs,[chosen])];
      if(timing?.converging&&chosen&&!urgent){
        // Find an open flank before the bow enters the crossing. These
        // trajectories are still compared against all armed opponents.
        const pressing=obs.enemies.filter(e=>e.active&&e.visible!==false&&!e.incomingBlocked&&
          timing.rivals.includes(e.id));
        const centroid=pressing.reduce((a,e)=>({x:a.x+(e.x-obs.own.x)/pressing.length,
          n:a.n+(e.n-obs.own.n)/pressing.length}),{x:obs.own.x,n:obs.own.n});
        const away=signed(bearing(centroid,obs.own)-obs.own.h);
        for(const offset of [-65,65,-105,105,away-36,away+36]){
          const h=wrap(obs.own.h+offset),flank=Math.sign(signed(bearing(obs.own,target)-h))||side;
          choices.push({target:chosen,side:flank,mode:'heading',heading:h,gear:4});
        }
      }
      if(urgent&&target)courses.push(wrap(bearing(target,obs.own)));
      choices.push(...this.routeChoices(obs,[chosen],side,[...new Set([4,gear])]));
      for(const h of new Set(courses))for(const speed of speeds){
        const relative=target?signed(bearing(obs.own,target)-h):0;
        const actual=inCommittedSector(relative,side)?side:Math.sign(relative);
        choices.push({target:chosen??null,side:actual,mode:'heading',heading:h,gear:speed});
      }
      const keys=new Set(),unique=choices.filter(c=>{const key=comboKey(c)+'/'+c.gear;if(keys.has(key))return false;keys.add(key);return true;});
      this.searchScope={targetIds:[chosen,alternate,...sameFlank.map(e=>e.id)].filter(Boolean),visibleEnemies:obs.enemies.filter(e=>e.visible!==false&&e.active).length,
        threatsRetained:obs.enemies.filter(e=>e.active).length,allThreatsRetained:true,pruningApplied:true};
      return unique;
    }
    if(strategy.mode==='hold_engagement_relation'&&permitted(obs.commitment?.target)){
      this.searchScope={targetIds:[],visibleEnemies:obs.enemies.filter(e=>e.active&&e.visible!==false).length,
        threatsRetained:obs.enemies.filter(e=>e.active).length,pruningApplied:false,allThreatsRetained:true};
      return [...new Set([obs.applied.gear,Math.max(1,obs.applied.gear-1)])].map(gear=>({...obs.commitment,gear}));
    }
    const result=[];if(obs.commitment&&permitted(obs.commitment.target)&&obs.enemies.some(e=>e.id===obs.commitment.target&&e.active)){
      for(const gear of [...new Set([obs.commitment.gear,Math.max(1,obs.commitment.gear-1),4])])result.push({...obs.commitment,gear});
    }
    const currentGear=obs.applied.gear;
    // Speed, stance, firing side and opponent are alternatives in one search.
    // Stopping/reversing must compete on the actual deceleration trajectory.
    const gears=[-1,0,1,2,3,4];
    const committedTarget=obs.enemies.find(e=>e.id===obs.commitment?.target&&e.active);
    const phase=c=>{
      if(c.mode==='escape')return 'outward';
      if(c.mode==='track')return c.angle<90?'inward':'outward';
      return committedTarget&&Math.abs(signed(bearing(obs.own,committedTarget)-c.heading))>90?'outward':'inward';
    };
    const committedPhase=obs.commitment?phase(obs.commitment):null;
    const preservePhase=['sustain_duel','reassess_contacts'].includes(strategy.mode)&&committedPhase;
    const visible=obs.enemies.filter(e=>e.active&&e.visible!==false&&permitted(e.id));
    const mostPressing=pressure(obs.own,visible,null,null,false,obs.lineOfFire?.screenedApproach).threats.sort((a,b)=>b.pressure-a.pressure)[0]?.id;
    const ranked=[...visible].sort((a,b)=>mainQuality(b,obs.own,obs)/(1+Math.max(0,distance(obs.own,b)-16))-
      mainQuality(a,obs.own,obs)/(1+Math.max(0,distance(obs.own,a)-16)));
    const nearestLocal=visible.filter(e=>distance(obs.own,e)<=(obs.mainRangeKm||16)).sort((a,b)=>distance(obs.own,a)-distance(obs.own,b))[0];
    const priority=strategy.priorityOrder||[];
    const ids=[...new Set([strategy.requestedThreat,strategy.focus,priority[0],nearestLocal?.id,obs.commitment?.target,priority[1],mostPressing,...priority,...ranked.map(e=>e.id)].filter(id=>visible.some(e=>e.id===id)))].slice(0,4);
    const targets=visible.filter(e=>strategy.lockTarget&&permitted(strategy.focus||obs.commitment?.target)?e.id===(strategy.focus||obs.commitment?.target):ids.includes(e.id));
    this.searchScope={targetIds:targets.map(e=>e.id),visibleEnemies:visible.length,threatsRetained:obs.enemies.filter(e=>e.active).length,
      pruningApplied:!strategy.lockTarget&&visible.length>4,allThreatsRetained:true};
    for(const e of targets)
      for(const side of [-1,1].filter(s=>!strategy.lockSide||s===obs.commitment?.side))
      for(const angle of this.fightingAngles(obs,e.id))for(const gear of gears){
      result.push({target:e.id,side,angle,mode:'track',gear});
    }
    const live=obs.enemies.filter(e=>e.active),weighted=live.reduce((a,e)=>{const w=e.profile.main/Math.max(1,distance(obs.own,e));return {x:a.x+e.x*w,n:a.n+e.n*w,w:a.w+w};},{x:0,n:0,w:0});
    const away=weighted.w?wrap(bearing(obs.own,{x:weighted.x/weighted.w,n:weighted.n/weighted.w})+180):obs.own.h;
    const headingTargets=[...new Set([strategy.requestedThreat,live.find(e=>e.id===obs.commitment?.target)?.id,targets[0]?.id,live[0]?.id].filter(id=>id&&permitted(id)))].slice(0,2);
    if(!headingTargets.length)headingTargets.push(null);
    const side=obs.commitment?.side||1;
    const headings=[...new Set([obs.navigationHeading,obs.commitment?.heading,obs.own.h,wrap(obs.own.h-25),wrap(obs.own.h+25),away,
      ...this.freedomCourses(obs,headingTargets)].filter(Number.isFinite))];
    result.push(...this.routeChoices(obs,headingTargets,side,[...new Set([4,...gears])]));
    for(const target of headingTargets)for(const heading of headings)for(const gear of gears){
      const contact=live.find(e=>e.id===target),relative=contact?signed(bearing(obs.own,contact)-heading):0;
      const actualSide=inCommittedSector(relative,side)?side:Math.sign(relative);
      if(strategy.lockSide&&actualSide!==side)continue;
      result.push({target,side:actualSide,mode:heading===away?'escape':'heading',heading,gear});
    }
    const seen=new Set();return result.filter(c=>{
      if(c.target!==null&&preservePhase&&phase(c)!==committedPhase)return false;
      const k=comboKey(c)+'/'+c.gear;if(seen.has(k))return false;seen.add(k);return true;
    });
  }
  decide(obs){
    this.planCount++;
    this.lastObservedNow=obs.now;
    obs=bindTorpedoCourse(obs,this);
    // A previous proposal carries displayable phase metadata, but only this
    // planner's persistent program owns its clock and prediction trace.
    if(obs.commitment?.reloadHull)obs={...obs,commitment:hullCycle.stripCycle(obs.commitment)};
    if(!obs.enemies.some(e=>e.active)){
      this.reloadHullPlan=null;
      this.engagementPhase='transit';
      return {combo:{target:null,side:obs.commitment?.side||1,mode:'heading',heading:obs.navigationObjective?bearing(obs.own,obs.navigationObjective):obs.own.h,gear:obs.navigationObjective?4:obs.applied.gear},
      strategy:{mode:obs.navigationObjective?'transit':'no_contact',phase:'transit',reason:'need_navigation_objective'},changed:!!obs.commitment?.target,reason:'no_visible_or_remembered_opponent',
      forecast:null,currentForecast:null,alternativeCount:0,top:[],predictionUsesFutureScenarioSchedule:false,execute:false};
    }
    // A transit heading with no opponent has not committed the main battery to
    // an attack side. Do not charge a fictitious side switch at first contact.
    if(obs.commitment?.target===null)obs={...obs,commitment:null};
    const assessments=obs.contactAssessments||this.assessContacts(obs);
    // A conditional fast finish can reduce willingness to abandon an attack;
    // it never deletes that enemy from the pressure or forecast collections.
    obs={...obs,enemies:obs.enemies.map(e=>({...e,processingThreatFactor:
      assessments.find(a=>a.id===e.id)?.manageableBeforeRelationshipBreak===true?.3:1}))};
    const active=obs.enemies.filter(e=>e.active),nearest=Math.min(...active.map(e=>Math.max(0,distance(obs.own,e)-(e.uncertainty||0))));
    const currentThreats=pressure(obs.own,active,null,null,false,obs.lineOfFire?.screenedApproach),currentPressure=currentThreats.total;
    const entryRange=Math.min(obs.mainRangeKm||16,14),exitRange=Math.max(obs.mainRangeKm||16,18);
    if(this.engagementPhase===null)this.engagementPhase=nearest<=entryRange||currentPressure>=.8?'combat':'transit';
    else if(this.engagementPhase==='transit'&&(nearest<=entryRange||currentPressure>=.8))this.engagementPhase='combat';
    else if(this.engagementPhase==='combat'&&nearest>exitRange&&currentPressure<.6)this.engagementPhase='transit';
    const reacquired=obs.enemies.some(e=>e.active&&e.visible!==false&&this.visibility.get(e.id)===false);
    for(const e of obs.enemies)this.visibility.set(e.id,e.visible!==false);
    const focus=obs.enemies.find(e=>e.id===obs.commitment?.target&&e.active&&e.visible!==false);
    const missing=obs.enemies.find(e=>e.id===obs.commitment?.target&&e.active&&e.visible===false);
    const reserve=this.responseReserve(obs);
    if(this.adaptiveHorizon){
      const reload=Math.max(0,...obs.bank.filter(b=>b.available!==false).map(b=>b.reloadSeconds||27));
      this.horizon=Math.max(this.minimumHorizon,Math.min(150,Math.ceil((reserve+reload+15)/10)*10));
    }
    // An unchanged group gets one shared course/speed. Retain every contact's
    // position and weapons in risk calculations, including ships on other lines.
    const inLine=obs.engagementLine?.fireCandidates||[];
    const lineDD=assessments.find(a=>inLine.includes(a.id)&&a.kind==='Destroyer'&&a.rangeKm<=obs.secondaryRangeKm);
    const principal=lineDD?.id||(inLine.includes(focus?.id)?focus.id:inLine[0]);
    const flow=obs.engagementLine?this.flowObserver.review(obs,currentThreats.dominantId):null;
    const project=branch=>{
      const rows=flow?flowForecast(flow,obs,this.horizon,this.dt,branch,enemyForecast):
        enemyForecast(obs.enemies,this.horizon,this.dt,branch,obs.own);
      const stopped=new Map(),obstacles=obs.obstacles||[];
      for(let i=1;i<rows.length;i++){
        const prior=new Map(rows[i-1].map(e=>[e.id,e]));
        rows[i]=rows[i].map(e=>{
          if(e.fireCycle)e.fireWeight=timeFactor(e.fireCycle,i*this.dt);
          if(e.incomingReviewed){
            e.incomingBlocked=e.profile?.binding?.mainBatteryAvailable===false;
            e.futurePosition=true;
          }
          if(stopped.has(e.id))return {...e,...stopped.get(e.id),speed:0,yaw:0,forecastStoppedAtLand:true};
          const before=prior.get(e.id);
          // A straight-course forecast cannot move a hull through an island.
          // Leave observed contacts inside coarse proxies untouched.
          if(before&&(obs.waterGap?obs.waterGap(before)>0&&obs.waterGap(e)<=0:
              !obstacles.some(c=>distance(before,c)<c.radiusKm)&&!clearShot(before,e,obstacles))){
            const position={x:before.x,n:before.n};
            stopped.set(e.id,position);
            return {...e,...position,speed:0,yaw:0,forecastStoppedAtLand:true};
          }
          return e;
        });
      }
      return rows;
    };
    const branches=[project('hold')],individuals=flow?flow.singles:obs.enemies;
    if(individuals.some(e=>e.visible!==false&&Math.abs(e.yaw||0)>.15))branches.push(project('continue'));
    if(individuals.some(e=>e.active&&e.visible===false&&(!flow||distance(obs.own,e)-(e.uncertainty||0)<=(obs.mainRangeKm||16))))branches.push(project('approach'));
    // Live battles 7/8: with the opponent behind a large island the 45 s window only saw straight-line closing,
    // so the ship pressed at the island instead of going round to the side with a firing line. For each target
    // without a clear shot (or out of main range), measure the water-route distance (terrain-field geodesic);
    // rollouts are credited for route progress. Inactive once a firing line exists.
    obs.approachRoute=null;
    this.routeGuide=typeof obs.approachCostToGo==='function'&&!globalThis.__WP14_NO_APPROACH_ROUTE?
      {cost:obs.approachCostToGo,goals:new Map(obs.enemies.filter(e=>e.active).map(e=>[e.id,{x:e.x,n:e.n,id:e.id}])),memo:new Map()}:null;
    if(typeof obs.approachCostToGo==='function'&&!globalThis.__WP14_NO_APPROACH_ROUTE){  // switch: SIM A/B only
      const memo=new Map(),targets=new Map();
      const cost=(p,goal)=>{
        const key=Math.round(p.x*10)+','+Math.round(p.n*10)+'|'+goal.id;
        if(!memo.has(key))memo.set(key,obs.approachCostToGo(p,goal));
        return memo.get(key)?.km??null;
      };
      for(const e of obs.enemies.filter(e=>e.active)){
        if(distance(obs.own,e)<=(obs.mainRangeKm||16)&&mainLineClear(obs,obs.own,e))continue;
        const goal={x:e.x,n:e.n,id:e.id},startKm=cost(obs.own,goal);
        const toward=obs.approachCostToGo(obs.own,goal)?.toward;
        // The water-route direction is offered as one more course; the tactical score still decides.
        if(Number.isFinite(startKm))targets.set(e.id,{goal,startKm,heading:toward?bearing(obs.own,toward):null});
      }
      if(targets.size)obs.approachRoute={targets,cost};
    }
    // Recompute each decision. No target, heading or previously approved
    // order is used to decide whether to reserve a defensive turn.
    if(obs.sweptExit)obs.reserveTurnRoom=needsTurnRoom(obs,this.model);
    const memo=this.reuseRollouts?new RolloutMemo(this.dt,2*this.model.motion.turning_radius_km+.65,obs.incomingForecast,obs.lineOfFire?.screenedApproach):null;
    if(memo&&this.secondaryAllocator?.visibleOnly===true)
      for(let j=1;j<branches.length;j++)memo.alignVisible(branches[0],branches[j]);
    const evaluate=(c,horizonSeconds)=>branches.flatMap(f=>this.motionHypotheses.map(physics=>this.simulate(obs,c,f,{physics,horizonSeconds,memo})));
    let cyclePreview=null;
    if(this.reloadHullCycles&&!obs.openingDeparture?.active&&obs.commitment?.mode==='track'&&focus){
      const baseVariants=evaluate(obs.commitment),baseWorst=baseVariants.reduce((a,b)=>a.score<b.score?a:b);
      const savedPlan=this.reloadHullPlan,savedEpoch=this.reloadHullEpochReadyAt;
      const preview=this.applyReloadHull(obs,baseWorst,branches,{mode:'sustain_duel'});
      if(preview.chosen.combo.reloadHull)cyclePreview={combo:preview.chosen.combo,plan:this.reloadHullPlan,
        epoch:this.reloadHullEpochReadyAt,remainingForecast:preview.chosen};
      this.reloadHullPlan=savedPlan;this.reloadHullEpochReadyAt=savedEpoch;
    }
    const currentVariants=obs.commitment&&obs.enemies.some(e=>e.id===obs.commitment.target&&e.active)?
      evaluate(cyclePreview?.combo||obs.commitment):[];
    const currentView=currentVariants.length?guardedForecast(currentVariants):null;
    const deadlines=currentVariants.map(v=>v.firstIntervention).filter(x=>x!==null);
    const deadline=deadlines.length?Math.min(...deadlines):null;
    const dangers=currentVariants.map(v=>v.firstDanger).filter(x=>x!==null);
    const danger=dangers.length?Math.min(...dangers):null;
    // WP11: the side is never locked by mode; the joint target/side/posture search decides it with the
    // forecast's turret traverse and exposure to every visible threat.
    let strategy={mode:'sustain_duel',lockTarget:true,lockSide:false,focus:focus?.id||null,reason:'effective_intervention_remains_limited'};
    if(!focus&&missing)strategy={mode:'hold_engagement_relation',lockTarget:true,lockSide:true,focus:missing.id,reason:'observation_lost_not_engagement_lost'};
    else if(!focus)strategy={mode:'choose_duel',lockTarget:false,lockSide:false,focus:null,reason:'opponent_unavailable'};
    else if((obs.healthFraction??1)<.3)strategy={mode:'survival_first',lockTarget:false,lockSide:false,focus:focus.id,reason:'low_remaining_survival_margin'};
    // User rule 2026-12-13 (live battle 4): the intervening third party is a threat output, never the target.
    // Who is shot is decided only by the target ranking (threat, ease of damage, health, range, class), where
    // that third party already competes through its threat term if it is visible, in range and unobstructed.
    else if(deadline!==null&&deadline!==undefined&&deadline<=reserve)
      strategy={mode:'prevent_intervention',lockTarget:true,lockSide:false,focus:focus.id,
        interventionThreat:currentVariants.filter(v=>v.firstIntervention!==null).sort((a,b)=>a.firstIntervention-b.firstIntervention)[0].interventionTarget??null,
        reason:'third_party_will_invalidate_duel'};
    else if(danger!==null&&danger<=reserve)
      strategy={mode:'control_distance',lockTarget:true,lockSide:false,focus:focus.id,reason:currentVariants.find(v=>v.firstDanger===danger)?.firstDangerReason||'projected_incoming_pressure_high'};
    else if(currentView&&currentView.opportunity===0&&distance(obs.own,focus)>(obs.mainRangeKm||16))
      strategy={mode:'find_productive_engagement',lockTarget:false,lockSide:false,focus:focus.id,reason:'current_engagement_no_longer_produces_opportunities'};
    else if(reacquired)strategy={mode:'reassess_contacts',lockTarget:false,lockSide:false,focus:focus.id,reason:'new_observation_resolves_uncertainty'};
    if(this.engagementPhase==='transit'&&strategy.mode!=='survival_first')
      strategy={mode:'transit',lockTarget:false,lockSide:false,focus:focus?.id||null,reason:'approach_next_engagement_without_sector_lock'};
    // Loss of vision does not protect an already dangerous remembered threat.
    // Keep accounting for the lost contact, but it has no live firing arc.
    // Locking its old side can eliminate every safe heading against visible ships.
    if(missing&&(deadline!==null&&deadline<=reserve||danger!==null&&danger<=reserve))
      strategy={mode:'control_uncertain_contact',lockTarget:true,lockSide:false,focus:missing.id,reason:'remembered_threat_can_materially_intervene'};
    const hardApproach=a=>a.effectiveApproachThreat===true;
    const uncertainBreak=a=>a.effectiveApproachThreat===null&&a.timeToRelationshipBreakSeconds!==null&&
      a.timeToRelationshipBreakSeconds<=reserve;
    const retained=assessments.find(a=>a.id===this.torpedoResponseContact&&a.rangeKm<=7.75&&a.torpedoCapable&&hardApproach(a));
    const urgentAssessment=assessments.filter(a=>a.closeTorpedoThreat&&(hardApproach(a)||uncertainBreak(a))).sort((a,b)=>b.priority-a.priority||
      (a.timeToRelationshipBreakSeconds??Infinity)-(b.timeToRelationshipBreakSeconds??Infinity)||a.rangeKm-b.rangeKm)[0]||retained;
    const urgent=urgentAssessment&&obs.enemies.find(e=>e.id===urgentAssessment.id);
    if(urgent){
      const access=this.fireAccess(obs,urgent),eta=access.mainFirstReadySeconds;
      const pointBlank=urgentAssessment.timeToRelationshipBreakSeconds!==null&&urgentAssessment.timeToRelationshipBreakSeconds<=10;
      const window=pointBlank?8:Math.max(8,Math.min(30,urgentAssessment.timeToRelationshipBreakSeconds??30));
      const canRespond=eta!==null&&eta+access.projectileFlightSeconds<=window;
      strategy={mode:pointBlank?(canRespond?'emergency_small_craft':'emergency_evade'):(canRespond?'contain_torpedo_approach':'evade_torpedo_approach'),lockTarget:false,lockSide:!canRespond,
        focus:focus?.id||missing?.id||urgent.id,requestedThreat:urgent.id,forcedTarget:null,
        reason:uncertainBreak(urgentAssessment)?'relationship_break_before_processing_can_be_resolved':'opponent_can_break_engagement_before_processing_finishes',urgentContact:urgent.id,mainResponseEta:eta,
        responseWindowSeconds:window,responseWindowIsPolicyAssumption:true,mainResponseFeasible:canRespond,
        withholdMainForEmergency:!obs.engagementLine&&pointBlank&&!canRespond,killBeforeThreatGuaranteed:false,
        mainTimingPredictionOnly:!!obs.engagementLine,
        processingTime:urgentAssessment.processingTime,timeToCloseDanger:urgentAssessment.timeToDangerSeconds,
        canClearBeforeDanger:urgentAssessment.canClearBeforeDanger,
        timeToRelationshipBreakSeconds:urgentAssessment.timeToRelationshipBreakSeconds,
        manageableBeforeRelationshipBreak:urgentAssessment.manageableBeforeRelationshipBreak};
      this.torpedoResponseContact=urgent.id;
      this.engagementPhase='combat';
    }else{
      this.torpedoResponseContact=null;
      const manageable=assessments.filter(a=>a.closeTorpedoThreat&&a.manageableBeforeRelationshipBreak===true)
        .sort((a,b)=>a.processingTime.conservative-b.processingTime.conservative)[0];
      const pursuitRelation=focus&&assessments.find(a=>a.id===focus.id&&a.pursuitCompatible);
      const pursuing=pursuitRelation&&(['Destroyer','Cruiser'].includes(pursuitRelation.kind)||
        (pursuitRelation.kind==='Battleship'&&strategy.mode==='sustain_duel'&&
          currentView&&currentView.firstDanger===null));
      const kiting=focus&&assessments.find(a=>a.id===focus.id&&a.kitingCompatible&&['Destroyer','Cruiser'].includes(a.kind));
      const noImminentIntervention=deadline===null||deadline>reserve;
      if(manageable&&noImminentIntervention&&(obs.healthFraction??1)>=.3){
        strategy={mode:'finish_manageable_approach',lockTarget:false,lockSide:!!obs.commitment,focus:focus?.id||manageable.id,
          requestedThreat:manageable.id,forcedTarget:null,reason:'conservative_processing_fits_before_relationship_break',
          processingTime:manageable.processingTime,timeToRelationshipBreakSeconds:manageable.timeToRelationshipBreakSeconds,
          killBeforeThreatGuaranteed:false};
      }else if(pursuing&&noImminentIntervention&&(obs.healthFraction??1)>=.3){
        strategy={mode:pursuitRelation.kind==='Battleship'?'pursue_favorable_engagement':'pursue_small_craft',lockTarget:true,lockSide:!!obs.commitment,focus:focus.id,
          reason:'we_close_on_withdrawing_target_not_enemy_initiated_approach',processingTime:pursuing.processingTime,
          killBeforeThreatGuaranteed:false};
      }else if(kiting&&noImminentIntervention&&(obs.healthFraction??1)>=.3){
        strategy={mode:'sustain_kiting_engagement',lockTarget:true,lockSide:!!obs.commitment,focus:focus.id,
          reason:'kiting_posture_and_firing_side_remain_usable',processingTime:kiting.processingTime,
          timeToRelationshipBreakSeconds:kiting.timeToRelationshipBreakSeconds,killBeforeThreatGuaranteed:false};
      }
    }
    // WP12 target-first: rank every visible opponent independent of the present posture. In the
    // non-forced modes the top-ranked opponent becomes the strategic focus (with hysteresis), and
    // the firing side is then free to follow it. Forced modes (torpedo emergencies, survival, transit,
    // remembered threats) keep their own subject; the ranking still orders their search. With an engagement
    // line, the line's own ranking of its reachable ships supplies the focus (lineRankedFocus).
    const ranking=rankTargets(obs.own,obs.enemies,{mainRangeKm:obs.mainRangeKm||16,...rankingBattery(obs),
      permitted:obs.engagementLine?id=>obs.engagementLine.fireCandidates?.includes(id):undefined,
      blocked:e=>obs.lineReview?.get(e.id)?.blocked??(assessments.find(a=>a.id===e.id)?.terrainBlocked===true||!mainLineClear(obs,obs.own,e))});
    strategy.priorityOrder=ranking.map(r=>r.id);
    // A third party that will interrupt the duel is in the ranking through its threat term, so
    // prevent_intervention no longer picks its own subject: the ranking decides who that is.
    const lineFocus=obs.engagementLine?lineRankedFocus(strategy,obs.engagementLine,ranking):null;
    if(lineFocus){
      strategy=lineFocus;
    }else if(!obs.engagementLine&&RANKED_FOCUS_MODES.includes(strategy.mode)){
      const committedVisible=obs.enemies.some(e=>e.id===obs.commitment?.target&&e.active&&e.visible!==false);
      if(committedVisible)this.focusSeenAt=obs.now;
      const committedBrieflyLost=!committedVisible&&obs.commitment?.target!=null&&obs.commitment.target===this.priorityFocus&&
        obs.enemies.some(e=>e.id===obs.commitment.target&&e.active)&&obs.now-(this.focusSeenAt??-Infinity)<=4;
      const current=committedVisible||committedBrieflyLost?obs.commitment.target:strategy.focus??null;
      if(current!==this.priorityFocus){this.priorityFocus=current;this.priorityFocusSince=obs.now;}
      const choice=committedBrieflyLost?{focus:current,switch:false,reason:'focus_briefly_unobserved_retained'}:
        chooseFocus(ranking,current,obs.now,this.priorityFocusSince);
      if(choice.focus&&choice.focus!==current){
        strategy={...strategy,mode:'retarget_priority',lockTarget:true,lockSide:false,focus:choice.focus,
          previousFocus:current,reason:choice.reason,suppressedMode:strategy.mode};
        this.priorityFocus=choice.focus;this.priorityFocusSince=obs.now;
      }else if(choice.focus&&choice.focus!==strategy.focus)
        strategy={...strategy,mode:'sustain_priority_target',lockTarget:true,lockSide:false,focus:choice.focus,
          reason:choice.reason,suppressedMode:strategy.mode};
      else if(choice.focus)strategy={...strategy,lockSide:false};
      strategy.targetPriority={reason:choice.reason,ratio:choice.ratio??null,ranking:ranking.slice(0,6)};
    }else strategy.targetPriority={reason:'forced_mode_or_line_subject',ranking:ranking.slice(0,6)};
    strategy.threatAssessments=assessments;
    strategy.predictedInterventionIn=deadline??null;strategy.reorganizationReserve=reserve;
    const distanceSubject=obs.enemies.find(e=>e.id===strategy.focus&&e.active&&e.visible!==false);
    const currentRange=distanceSubject?distance(obs.own,distanceSubject):null;
    strategy.distanceReview={subject:distanceSubject?.id??null,rangeKm:currentRange,
      ownSecondaryRangeKm:obs.secondaryRangeKm??null,
      insideOwnSecondaryRange:currentRange!==null&&obs.secondaryRangeKm>0?currentRange<=obs.secondaryRangeKm:null,
      closeManoeuvreKm:CLOSE_MANOEUVRE_KM,currentCourseDangerIn:danger,
      currentCourseDangerCause:currentVariants.find(v=>v.firstDanger!==null&&v.firstDanger===danger)?.firstDangerReason??null};
    strategy.phase=this.engagementPhase;
    strategy.phaseRanges={entryKm:entryRange,exitKm:exitRange};
    strategy.predictionHorizon=this.horizon;
    if(obs.engagementLine){
      const line=obs.engagementLine,allowed=new Set(line.fireCandidates);
      const intervention=strategy.mode==='prevent_intervention'&&focus&&allowed.has(focus.id)?strategy.interventionThreat:null;
      const interveningBB=obs.enemies.find(e=>e.id===intervention&&e.active&&e.visible!==false&&
        (e.kind||e.profile.binding?.kind)==='Battleship'&&distance(obs.own,e)<=Math.min(16,e.profile.range)&&
        axis(bearing(obs.own,e)-obs.own.h)>=60);
      const threat=urgent||interveningBB;
      let exception=null;
      if(threat&&!allowed.has(threat.id)&&!fireBlocked(obs,threat,assessments.find(a=>a.id===threat.id))&&distance(obs.own,threat)<=(obs.mainRangeKm||16)){
        exception={target:threat.id,reason:strategy.reason};allowed.add(threat.id);
      }
      const localAssessments=assessments.filter(a=>line.localIds.includes(a.id));
      const strength=urgent?'relationship_at_risk':localAssessments.some(a=>a.manageableBeforeRelationshipBreak===true)?'manageable_contact':'unresolved';
      strategy.engagementLine={...line,allowedTargetIds:[...allowed],exception,strength,
        phase:urgent?'battle':line.phase,task:urgent?(strategy.mainResponseFeasible?'engage_urgent_contact':'evade_urgent_contact'):line.task,
        goal:exception?'protect_current_line':line.goal};
      if(flow)strategy.engagementLine.flow=flow.report;
      obs={...obs,lineTargetIds:allowed};
    }
    const destroyers=obs.secondaryRangeKnown===false?[]:assessments.filter(a=>(!obs.lineTargetIds||obs.lineTargetIds.has(a.id))&&a.kind==='Destroyer'&&
      a.rangeKm<=obs.secondaryRangeKm).sort((a,b)=>Number(b.id===urgent?.id)-Number(a.id===urgent?.id)||
        Number(b.id===focus?.id)-Number(a.id===focus?.id)||b.priority-a.priority||a.rangeKm-b.rangeKm);
    const ddReview=destroyerPriority(obs,destroyers,urgent);
    const priorityDD=ddReview.selected;
    if(ddReview.deferred?.length)strategy.destroyerPriorityReview=ddReview;
    const localContacts=obs.enemies.filter(e=>e.active&&e.visible!==false&&distance(obs.own,e)<=(obs.mainRangeKm||16));
    const distantFocus=focus&&distance(obs.own,focus)>(obs.mainRangeKm||16)&&localContacts.length>0;
    const searchStrategy=priorityDD?{...strategy,lockTarget:false,requestedThreat:priorityDD}:distantFocus?{...strategy,lockTarget:false}:strategy;
    obs.crossfireCourse=this.crossfireCourse(obs);
    if(flow){
      const mission=strategy.engagementLine;
      // Nominate the local subject before testing hull maneuvers. A confirmed
      // relationship break can direct this effort to an intervening threat.
      const chosen=mission.exception?.target||priorityDD||mission.engagementSubject||(obs.lineTargetIds.has(focus?.id)?focus.id:
        obs.lineTargetIds.has(strategy.focus)?strategy.focus:obs.lineTargetIds.has(principal)?principal:null);
      const nearby=localContacts.filter(e=>obs.lineTargetIds.has(e.id)&&
        (e.kind||e.profile?.binding?.kind)==='Battleship'&&distance(obs.own,e)<=10);
      const primary=nearby.find(e=>e.id===chosen);
      const alternate=primary&&obs.crossfireCourse&&!mission.exception?
        nearby.filter(e=>e.id!==chosen&&obs.crossfireCourse.ids.includes(e.id)&&
          signed(bearing(obs.own,primary)-obs.own.h)*signed(bearing(obs.own,e)-obs.own.h)<0)
          .sort((a,b)=>distance(obs.own,a)-distance(obs.own,b))[0]?.id:null;
      const cover=coverCourses(obs);
      const nominee=localContacts.find(e=>e.id===chosen);
      const sameFlank=nominee&&!obs.crossfireCourse&&!mission.exception&&!priorityDD&&!urgent&&
          !mission.homeDefense?.returning?
        localContacts.filter(e=>e.id!==chosen&&obs.lineTargetIds.has(e.id)&&
          (e.kind||e.profile?.binding?.kind)==='Battleship'&&
          (Math.min(distance(obs.own,e),distance(obs.own,nominee))<=BEAM_FULL_KM||
            cover.some(p=>p.id===e.id||p.id===chosen))&&
          signed(bearing(obs.own,nominee)-obs.own.h)*signed(bearing(obs.own,e)-obs.own.h)>0)
          .sort((a,b)=>distance(obs.own,a)-distance(obs.own,b)).slice(0,2):[];
      obs={...obs,lineTargetIds:new Set([chosen,alternate,...sameFlank.map(e=>e.id)].filter(Boolean))};
      const same=chosen&&obs.commitment?.target===chosen;
      const intent=[mission.goal,mission.task,strategy.mode,chosen].join('/');
      const retainSpeed=!['pursue_small_craft','pursue_favorable_engagement'].includes(strategy.mode)||obs.commitment?.gear>0;
      const stern=!urgent&&!mission.homeDefense?.returning&&!interruptsManeuver(obs)&&
        sternContact(obs,nominee,this.secondaryResponseSeconds);
      if(stern)mission.sternContact=stern;
      const assessCover=!!(obs.crossfireCourse||cover.length||active.some(e=>!e.incomingBlocked&&
        (e.kind||e.profile?.binding?.kind)==='Battleship'&&distance(obs.own,e)<=(cruiser(obs)?CRUISER_REVIEW_KM:BEAM_NONE_KM)));
      const quiet=!stern&&!assessCover&&same&&retainSpeed&&intent===this.lastFlowIntent&&!urgent&&!mission.exception&&!flow.changes.length&&!mission.progress.stalled&&
        currentView&&currentView.collision===0&&currentView.firstIntervention===null&&currentView.firstDanger===null&&
        (currentView.firstUseful!==null||currentView.secondaryRawSeconds>0)&&
        currentView.fullSeconds>=this.horizon*.5&&
        // WP12: a held posture that shows a broadside to any battleship is never revalidated blindly.
        currentView.broadsideExposureSeconds<=2;
      this.lastFlowIntent=intent;
      obs.lineSearch={chosen,alternate,sameFlank,cover,assessCover,stern,quiet,urgent:!!urgent,canHoldSide:same&&!urgent&&!mission.exception&&
        currentView?.collision===0&&currentView.maxBroadsideRun<2};
      mission.searchMode=alternate?'compare_crossfire_relationships':sameFlank.length?'compare_same_flank_courses':
        quiet?'revalidate_committed_maneuver':'compare_maneuvers_for_strategic_subject';
    }
    const reloadWindow=Math.max(0,...obs.bank.filter(b=>b.available!==false).map(b=>b.reloadSeconds||27));
    const tacticalHorizon=obs.engagementLine?clamp(reloadWindow+nearest*.75,30,45):undefined;
    strategy.planningWindows={strategicSeconds:this.horizon,tacticalSeconds:tacticalHorizon??this.horizon,
      tacticalBasis:'one_reload_and_flight_window_with_repeated_replanning',
      longHorizonIsNotAPermanentThrottleOrder:true};
    // WP12 (user rule): in open water the ship escapes and repositions by turning only - full speed
    // or down to half speed. Stop and reverse are legal only at low speed in close quarters
    // (land within 1.2 km) or after a contact/grounding; the director's recovery handles those.
    obs.stanceRequest=stanceRequest(obs,this.model,this.salvoPostures);
    const window=engagementWindow(obs,this.model,this.motion,this.salvoPostures);
    if(window){
      obs.engagementWindow=window;
      obs.batterySchedule=batterySchedule(obs,window,this.torpedoHull);
      if(obs.batterySchedule)window.fireSchedule={horizon:obs.batterySchedule.horizon,
        sources:[...obs.batterySchedule.sources.values()]};
      window.reentry=sequence.returnWindow(obs,window);
      this.planExchange(obs,window,branches[0]);
      if(window.control){this.reloadHullPlan=null;cyclePreview=null;}
      strategy.engagementWindow=window;
      if((window.target||window.converging)&&obs.lineSearch)obs.lineSearch.quiet=false;
    }
    const gearFloor=this.openWaterGearFloor(obs);
    const gearSeen=new Set();
    // Re-evaluate the geographic continuation even after switching guns.
    // It goes through the same threat, terrain and collision filters, and
    // uses the new subject exclusively for computing weapon opportunity.
    const candidates=this.candidates(obs,searchStrategy);
    const prior=obs.previousLeg,subject=active.find(e=>e.id===obs.lineSearch?.chosen&&e.visible!==false);
    const free=subject&&!urgent&&!obs.crossfireCourse&&!obs.engagementLine?.exception&&
      !obs.engagementLine?.homeDefense?.returning&&!obs.torpedoViewTarget&&!interruptsManeuver(obs);
    const continuation=free&&sequence.continuingOrder(prior,obs,subject);
    const entry=free&&sequence.openingOrder(obs,obs.screenedApproach,subject);
    if(entry&&opensFiringLine(obs.lineReview,entry))candidates.push(entry);
    if(continuation&&continuation.gear>=gearFloor&&opensFiringLine(obs.lineReview,continuation)&&
        (prior.suspended||prior.reference!==subject.id||prior.phase==='return_to_battery_range'||
         prior.phase==='isolate_flank'||prior.phase==='sustained_exchange'))candidates.unshift(continuation);
    if(free&&window?.reentry?.drifting&&subject.id===window.target){
      // Include the ship's actual firing quarter in the same search as a
      // paced withdrawal. Do not aim the bow at the target for re-entry.
      for(const gear of new Set([window.match,4]))for(const angle of [this.salvoPostures.bow,this.salvoPostures.stern]){
        candidates.push({target:subject.id,mode:'track',side:window.side,angle,gear});
      }
    }
    const legalCandidates=candidates.map(c=>c.gear<gearFloor?{...c,gear:gearFloor}:c).filter(c=>{
      const k=comboKey(c)+'/'+c.gear+'/'+(c.heading??'');if(gearSeen.has(k))return false;gearSeen.add(k);return true;});
    const cycle=window?.cycle,firstLeg=cycle?.legs[0];
    if(firstLeg&&!urgent&&!obs.crossfireCourse&&!obs.engagementLine?.exception&&
        !obs.engagementLine?.homeDefense?.returning&&firstLeg.gear>=gearFloor&&
        obs.lineSearch?.chosen===firstLeg.target&&opensFiringLine(obs.lineReview,firstLeg)){
      const {at,...candidate}=firstLeg;
      legalCandidates.push(sequence.bind(candidate,cycle,obs.now));
    }
    const turnReserve=approachReserve(obs,assessments,this.salvoPostures,this.model.motion.rudder_rate_per_second);
    strategy.gearFloor=gearFloor;strategy.gearFloorReason=this.gearFloorReason;
    if(obs.sweptExit)strategy.coastalEnvelope={reserveTurnRoom:obs.reserveTurnRoom,
      trackingKm:obs.trackingKm,manoeuvreKm:obs.manoeuvreKm,controlSeconds:this.navigationIntervalSeconds};
    // Okinawa 262: 867 rollouts took 1.28 s. The terminal escape cost
    // cannot rescue a rejected collision/beam path. Compute it only for
    // survivors, for every original hypothesis, before scoring or ranking.
    const deferred=obs.engagementLine&&this.deferEscapeReview?new WeakMap():null;
    const needed=new Map();
    let bestCollision=Infinity,cutBranches=0;
    const scoreCourse=(c,turn=null,complete=false)=>{
      if(!turn&&!sequence.isScheduled(c)&&cyclePreview&&hullCycle.basisKey(c)===hullCycle.basisKey(cyclePreview.combo)&&
        ['sustain_duel','pursue_favorable_engagement','sustain_kiting_engagement','reassess_contacts'].includes(strategy.mode))c=cyclePreview.combo;
      const variants=[];
      outer:for(const f of branches)for(const physics of this.motionHypotheses){
        const options={physics,horizonSeconds:tacticalHorizon,memo,turnReserve:turn,deferred:complete?null:deferred};
        const v=turn?this.simulateOnce(obs,c,f,options):this.simulate(obs,c,f,options);
        variants.push(v);
        // Collision is a maximum and is the very first admission test.
        // Once strictly dominated, no remaining branch can lower it.
        if(deferred&&v.collision>bestCollision){
          cutBranches+=branches.length*this.motionHypotheses.length-variants.length;
          break outer;
        }
      }
      if(['find_productive_engagement','transit'].includes(strategy.mode))for(const v of variants){
        const comfortable=v.collision===0&&v.peak<1.2*Math.sqrt(obs.healthFraction??1)*(obs.duelStrength||1)&&
          (v.firstIntervention===null||v.firstIntervention>reserve+15);
        if(comfortable)v.score+=.5*clamp((v.initialTargetDistance??0)-(v.terminalTargetDistance??0),0,6);
      }
      if(['pursue_small_craft','pursue_favorable_engagement'].includes(strategy.mode))for(const v of variants){
        const comfortable=v.collision===0&&(v.firstIntervention===null||v.firstIntervention>reserve)&&v.peak<2.2;
        if(comfortable)v.score+=.8*clamp((v.initialTargetDistance??0)-(v.terminalTargetDistance??0),0,8);
      }
      if(strategy.mode==='finish_manageable_approach')for(const v of variants){
        if(v.collision===0&&v.processing?.processingTime.conservative!=null)
          v.score+=.8*clamp(1-(v.firstUseful+v.processing.processingTime.conservative)/this.horizon,0,1);
      }
      if(strategy.requestedThreat&&c.target===strategy.requestedThreat&&strategy.mainResponseFeasible!==false)for(const v of variants)
        v.score+=v.opportunity>0?(strategy.mode==='emergency_small_craft'?2:1):0;
      if(strategy.mode==='survival_first'&&!obs.engagementLine)for(const v of variants){
        // Strategy changes the objective, rather than merely renaming an
        // unchanged damage-maximizing policy. Opportunistic fire is incidental.
        v.score-=.85*v.opportunity+.008*v.secondary+v.risk/35+v.tailPressure+(v.terminalThreatRisk||0)/35;
      }
      if(obs.engagementLine&&!urgent)for(const v of variants){
        const start=v.initialTargetDistance,end=v.terminalTargetDistance;
        if(!Number.isFinite(start)||!Number.isFinite(end))continue;
        const closing=Math.max(0,start-8)-Math.max(0,end-8);
        const healthUrgency=1+clamp((.5-(obs.healthFraction??1))/.5,0,1);
        // The gain is earned on reaching the working band. Do not
        // pay a closure bonus to a trajectory that loses its way out.
        if(!window?.converging||v.escapeRoom>=0||closing<0)v.score+=1.2*healthUrgency*clamp(closing,-5,5);
        if(window&&window.target===c.target&&!v.collision&&!v.torpedoHits){
          const plan=window.control;
          if(plan&&c.side===window.side&&c.mode==='track'&&v.earlyBeamSeconds===0){
            const covered=plan.angle===c.angle;
            const paced=plan.gear===c.gear;
            v.score+=(covered?.8:0)+(paced?.5:0);
          }
          if(!window.front&&c.side===window.side&&c.mode==='track'&&
              c.angle===window.angle&&v.firstFullSalvo!=null&&v.earlyBeamSeconds===0)
            v.score+=Math.min(1.6,v.fullSeconds/tacticalHorizon*1.6);
          const nearGunSide=c.side===window.side;
          const room=Math.max(0,window.centre-end)-Math.max(0,window.centre-start);
          // Losing room below a useful distance is a cost only if we
          // are still closing. A kiting target can instead be pursued.
          if(room>0&&window.tightening)v.score-=Math.min(3,room)*.7;
          if(window.phase==='reloading'&&nearGunSide&&c.mode==='track'&&
              Math.abs(c.angle-window.angle)<2&&v.firstUseful!==null){
            v.score+=.65/(1+Math.abs(c.gear-window.match));
          }
          if(!window.front&&window.opening&&nearGunSide&&c.mode==='track'&&c.angle>90){
            v.score-=Math.min(2.5,Math.max(0,end-(window.sustainedSecondaryRangeKm??obs.secondaryRangeKm)+.6));
            if(c.gear===window.match&&end>=window.centre-.7)v.score+=.45;
          }
          // Small changes in the instantaneous radial speed do not call
          // for two opposite telegraph steps inside a single fire phase.
          if(!window.converging&&nearGunSide&&c.mode==='track'&&window.d>5&&
             !window.opening&&window.d<obs.secondaryRangeKm&&window.phase==='guard'&&c.gear>=2)
            v.score+=.34/(1+Math.abs(c.gear-window.match));
          if(!window.control&&window.phase==='recover'&&nearGunSide&&c.mode==='track'&&
              Math.abs(c.angle-window.guardAngle)<2&&c.gear>=3)v.score+=.55*c.gear/4;
        }
        const radius=obs.secondaryRangeKm;
        const stern=obs.lineSearch?.stern;
        if(stern&&c.target===stern.id&&!v.collision&&!v.torpedoHits&&v.firstDanger===null){
          // Continuous on either side of the circle. An exit with no
          // secondary time is worse than a speed that restores real access.
          const loss=Math.max(0,end-stern.inside);
          const scale=Math.max(.1,stern.radius-stern.inside);
          const missed=1-clamp(v.targetSecondarySeconds/tacticalHorizon,0,1);
          v.edgeLoss=clamp(loss/scale,0,2)*missed;
          v.score-=v.edgeLoss;
        }else if(radius>0&&obs.secondaryRangeKnown!==false&&start<=radius&&end>radius&&
           !v.collision&&!v.torpedoHits&&v.firstDanger===null){
          v.edgeLoss=clamp((end-radius)/Math.max(.5,radius*.1),0,1);
          v.score-=v.edgeLoss;
        }
      }
      if(obs.engagementLine&&obs.healthFraction<.65)for(const v of variants){
        const healthPressure=clamp((.65-obs.healthFraction)/.45,0,1);
        // Retain steering authority among geometrically viable courses.
        v.score+=healthPressure*Math.max(0,v.combo.gear)/4;
      }
      const breaking=variants.filter(v=>v.plannedBreakAt!=null).sort((a,b)=>a.plannedBreakAt-b.plannedBreakAt)[0];
      const result={...guardedForecast(variants),turnReserve:turn,
        plannedBreakAt:breaking?.plannedBreakAt??null,breakHeading:breaking?.breakHeading??null,
        passage:variants.reduce((a,v)=>{
          if(!v.passage)return a;
          if(v.passage.run>a.run){a.run=v.passage.run;a.threat=v.passage.threat;}
          a.seconds=Math.max(a.seconds,v.passage.seconds);
          a.hits=Math.max(a.hits,v.torpedoHits||0);
          return a;
        },{run:0,seconds:0,hits:0,threat:null})};
      if(!turn)bestCollision=Math.min(bestCollision,result.collision);
      if(deferred)needed.set(result,variants);
      return result;
    };
    const allResults=legalCandidates.map(c=>scoreCourse(c));
    for(const {approach,turn} of firingPasses(obs,window,allResults)){
      const staged=scoreCourse(approach,turn);
      delete staged.trajectory;
      if(staged.firstUseful!=null&&staged.firstUseful<=turn.after&&!staged.collision&&
         !staged.torpedoHits&&!staged.maxDualBeamRun&&!staged.deadEnd&&!staged.pinned&&
         staged.escapeRoom>0&&staged.minimumBeamDistance>=5.5&&staged.closeTorpedoExposureSeconds<=.5){
        allResults.push(staged);
      }
    }
    const helmRate=this.model.motion.rudder_rate_per_second;
    const duel=canPlanDuelExit(obs,strategy,active,assessments,helmRate,window,urgent);
    if(duel){
      // At most one half-speed approach on each side. Use the same motion
      // hypotheses, terrain checks and terminal admission as a simple leg.
      const entries=allResults.filter(v=>v.combo.target===strategy.focus&&v.combo.mode==='track'&&
        v.combo.angle===this.salvoPostures.bow&&v.combo.gear===2&&!v.combo.reloadHull&&
        v.firstUseful!=null&&v.firstDanger===null&&v.firstIntervention===null&&
        !v.torpedoHits&&v.geometryCost<.12);
      for(const entry of entries){
        const c=entry.combo,after=Math.min(entry.firstUseful,1/helmRate);
        if(after<=this.dt||after>=tacticalHorizon)continue;
        const turn={after,follow:{...c,angle:this.salvoPostures.stern},reason:'duel_with_exit'};
        const v=scoreCourse(c,turn);
        delete v.trajectory;
        if(v.firstUseful!=null&&v.firstUseful<=entry.firstUseful&&!v.collision&&!v.torpedoHits&&
           !v.deadEnd&&!v.pinned&&!v.marginConflict&&!v.shoreStall&&!v.flightExposure&&
           !v.earlyBeamSeconds&&!v.maxDualBeamRun&&v.minimumTorpedoDistance>=7&&
           v.closeTorpedoExposureSeconds<=.5&&v.targetSecondarySeconds>0)allResults.push(v);
      }
    }
    if(turnReserve){
      const approach=legalCandidates.find(c=>c.target===turnReserve.threat&&c.mode==='track'&&
        c.angle===this.salvoPostures.bow&&c.side===turnReserve.side&&c.gear===4&&!c.reloadHull);
      if(approach){
        const staged=scoreCourse(approach,turnReserve);
        delete staged.trajectory;
        // No credit for relying on an unobserved kill or turning through
        // another battleship's arc. Both phases are checked as one path.
        if(!staged.collision&&!staged.torpedoHits&&!staged.earlyBeamSeconds&&!staged.maxDualBeamRun&&
            staged.minimumTorpedoDistance>=CLOSE_MANOEUVRE_KM&&staged.closeTorpedoExposureSeconds<=.5)
          allResults.push(staged);
      }
    }
    // First establish viable (target, firing side, posture) relationships. Only
    // then compare range, ship capability and conditional processing yield.
    if(process.env.WP14_DEBUG_ALL&&obs.now<=Number(process.env.WP14_DEBUG_ALL)&&obs.now>=Number(process.env.WP14_DEBUG_FROM||0))  // diagnostics only
      for(const r of allResults)console.error('ALL',obs.now.toFixed(1),r.combo.target,r.combo.side,r.combo.mode,Math.round(r.combo.heading??r.combo.angle??-1),r.combo.gear,
        'score',r.score.toFixed(2),'geo',r.geometryCost.toFixed(3),'risk',r.risk.toFixed(0),'term',(r.terminalThreatRisk||0).toFixed(0),'col',r.collision,
        'opp',(r.opportunity??0).toFixed(2),'sec',(r.secondary??0).toFixed(2),'d0',r.initialTargetDistance?.toFixed(1),'d1',r.terminalTargetDistance?.toFixed(1),'shots',r.shots,
        'dead',r.deadEnd,'pin',r.pinned,'land',r.firstLandContact,'gap',r.minTerrainGap?.toFixed?.(2),'tland',r.terminalLandApproach);
    if(process.env.WP14_DEBUG_TRAJ&&obs.now<=Number(process.env.WP14_DEBUG_ALL)&&obs.now>=Number(process.env.WP14_DEBUG_FROM||0))  // diagnostics only
      for(const r of allResults.filter(r=>process.env.WP14_DEBUG_TRAJ.split(',').includes(r.combo.mode+(r.combo.angle??''))))
        console.error('TRAJ',obs.now.toFixed(1),r.combo.mode,r.combo.angle??Math.round(r.combo.heading),r.combo.side,r.combo.gear,
          (r.trajectory||[]).filter((_,i)=>i%2===0).map(p=>[p.t,p.own.x.toFixed(2),p.own.n.toFixed(2),Math.round(p.own.h),Math.round(p.own.speed),
            typeof obs.terrainGap==='function'?obs.terrainGap(p.own).toFixed(2):''].join(':')).join(' '));
    if(process.env.WP14_DEBUG_TRAJ&&obs.now<=Number(process.env.WP14_DEBUG_ALL)&&obs.now>=Number(process.env.WP14_DEBUG_FROM||0)){  // diagnostics only
      const g=this.routeGuide;for(const [id,goal] of g?.goals||[]){const r=g.cost(obs.own,goal);
        console.error('ROUTE',obs.now.toFixed(1),id,'own',obs.own.x.toFixed(2),obs.own.n.toFixed(2),Math.round(obs.own.h),'goal',goal.x.toFixed(1),goal.n.toFixed(1),'km',r?.km?.toFixed(2),'toward',r?.toward?.x?.toFixed(2),r?.toward?.n?.toFixed(2),'gap',obs.terrainGap?.(obs.own)?.toFixed(2));}}
    const quarters=coastalQuarter(obs,window,allResults,gearFloor,this.salvoPostures.bow,scoreCourse);
    if(quarters.length){
      allResults.push(...quarters);
      strategy.coastalQuarter={accepted:quarters.length,lowestGear:Math.min(...quarters.map(q=>q.combo.gear))};
      if(strategy.coastalQuarter.lowestGear<gearFloor){
        strategy.gearFloor=strategy.coastalQuarter.lowestGear;
        strategy.gearFloorReason='protected_quarter_at_bank';
      }
    }
    const minCollision=Math.min(...allResults.map(v=>v.collision));
    let collisionEligible=allResults.filter(v=>v.collision===minCollision);
    const originalPool=collisionEligible;
    const shortExposure=originalPool.filter(v=>v.maxDualBeamRun<2);
    if(shortExposure.length){
      collisionEligible=originalPool.filter(v=>v.maxDualBeamRun<2||!shortExposure.some(s=>
        (s.torpedoHits||0)<=(v.torpedoHits||0)&&s.closeTorpedoExposureSeconds<=v.closeTorpedoExposureSeconds+.000001));
    }
    strategy.dualBeamAdmission={before:originalPool.length,after:collisionEligible.length};
    const covered=[];
    collisionEligible=controlFrontier(collisionEligible,obs,window,covered);
    // Only now choose between already protected approaches and early
    // exits. No predicted sinking is passed into the physical forecasts.
    if(covered.length){
      const offers=covered.filter(v=>v.finish?.main>0&&v.finish.coverage>=1);
      window.finishWindow={protected:covered.length,offers:offers.length};
      collisionEligible.push(...offers);
    }
    // First compare each candidate hull path against the whole threat picture.
    // A different gun target cannot make a broadside safe.
    const earlySafe=collisionEligible.filter(v=>v.earlyBeamSeconds<2&&v.maxDualBeamRun<2&&v.combo.gear>=2);
    const beforeBeam=collisionEligible.length;
    if(earlySafe.length&&!window?.reserved)collisionEligible=collisionEligible.filter(v=>v.earlyBeamSeconds<4||
      !earlySafe.some(s=>s.torpedoHits<=v.torpedoHits&&
        s.earlyMinTorpedoKm>=Math.min(v.earlyMinTorpedoKm,2*this.model.motion.turning_radius_km+.65)&&
        (s.earlyMinTorpedoKm>=Math.min(7,v.earlyMinTorpedoKm-.15)||
         s.earlyMinTorpedoKm>=6&&s.closeTorpedoExposureSeconds<=v.closeTorpedoExposureSeconds)));
    strategy.beamReview={before:beforeBeam,after:collisionEligible.length,earlySafe:earlySafe.length};
    if(obs.crossfireCourse&&!window?.reserved){
      const safe=collisionEligible.filter(v=>v.collision===0&&v.torpedoHits===0&&v.maxDualBeamRun<2);
      const slow=safe.filter(v=>v.combo.gear>=0&&v.combo.gear<=2);
      const peak=Math.min(...safe.map(v=>v.earlyPeakAspect));
      // When inertia already makes beam exposure inevitable, keep comparing
      // against the best recoverable trajectory instead of dropping the guard.
      const leastExposure=Math.min(...safe.map(v=>v.earlyBeamSeconds));
      const leastClose=Math.min(...safe.map(v=>v.closeTorpedoExposureSeconds));
      const balanced=slow.filter(v=>v.earlyPeakAspect<=peak+3&&
        v.earlyBeamSeconds<=Math.max(2,leastExposure+this.dt)&&v.closeTorpedoExposureSeconds<=leastClose+.5);
      const fast=safe.filter(v=>v.combo.gear>=3&&v.earlyPeakAspect<=peak+3&&
        v.earlyPeakAspect<50&&v.earlyBeamSeconds===0&&v.closeTorpedoExposureSeconds<=leastClose+.5);
      const mobile=safe.filter(v=>v.combo.gear>=2&&v.earlyPeakAspect<=peak+6&&
        v.earlyPeakAspect<55&&v.earlyBeamSeconds<=leastExposure+this.dt&&v.closeTorpedoExposureSeconds<=leastClose+.5&&
        v.mobilityDebt<Math.min(...balanced.map(s=>s.mobilityDebt)));
      const controlled=balanced.length>0&&!fast.length&&!mobile.length;
      strategy.crossfireCourse={...obs.crossfireCourse,minimumPeak:Number.isFinite(peak)?peak:null,
        controlled,eligible:balanced.length,protectedForward:fast.length,escapeCourses:mobile.length};
      if(controlled){
        const powered=safe.filter(v=>v.combo.gear>=2&&v.earlyBeamSeconds<=leastExposure+1&&
          v.closeTorpedoExposureSeconds<=leastClose+.5&&v.earlyPeakAspect<=peak+5);
        // Do not stop in a narrowing fork merely because a zero-speed
        // course wins a three-degree tie at the 16 second cutoff.
        collisionEligible=window?.converging&&powered.length?powered:balanced;
      }
    }
    collisionEligible=protectedCruiserCourses(collisionEligible,obs,strategy);
    if(deferred){
      let reviewed=0;
      for(const course of collisionEligible){
        const variants=needed.get(course);
        for(const v of variants){
          const job=deferred.get(v);
          if(!job)continue;
          const outcome=threatEscapeRisk(job.own,job.terminalEnemies,obs,job.physics);
          v.terminalThreatRisk=outcome.risk;v.terminalThreatHeading=outcome.heading;
          v.score-=job.aversion*outcome.risk/45;
          reviewed++;
        }
        const {passage,plannedBreakAt,breakHeading}=course;
        Object.assign(course,guardedForecast(variants),{passage,plannedBreakAt,breakHeading});
        delete course.trajectory;
      }
      strategy.rolloutWork={cutCollisionBranches:cutBranches,terminalChecks:reviewed,
        forecastBranches:branches.length*this.motionHypotheses.length,admitted:collisionEligible.length};
    }
    const minimumGeometry=Math.min(...collisionEligible.map(v=>v.geometryCost));
    const geometryTolerance=.12; // allows brief transitional angular errors
    let geometryEligible=collisionEligible.filter(v=>v.geometryCost<=minimumGeometry+geometryTolerance);
    // User rule 12-09 (live battle 11, 390 s): the aspect filter alone admitted only 'track the target on this
    // side' postures; 'turn away from the main group at full' had the best score and a terminal threat risk of 60
    // against 189 for the chosen one, but showed more beam while turning and was dropped before scoring. Aspect is
    // transitional, position is durable: an order whose end state is clearly safer is admitted despite a worse
    // aspect, and an order whose end state is clearly more dangerous than the best recovery from where we are now
    // is not done ('if the risk grows significantly, don't').
    let terminalAdmission=null;
    if(!globalThis.__WP14_NO_TERMINAL_ADMISSION&&!globalThis.__WP14_NO_THREAT_ESCAPE&&collisionEligible.length){  // switch: SIM A/B only
      const baseline=threatEscapeRisk(obs.own,active,obs,this.motion).risk;
      const bestTerminal=Math.min(...collisionEligible.map(v=>v.terminalThreatRisk||0));
      const limit=Math.max(baseline*TERMINAL_RISK_GROWTH+TERMINAL_RISK_MARGIN,bestTerminal*TERMINAL_RISK_GROWTH+TERMINAL_RISK_MARGIN);
      const aspectBest=Math.min(...geometryEligible.map(v=>v.terminalThreatRisk||0));
      const admitted=collisionEligible.filter(v=>(v.terminalThreatRisk||0)<=limit&&
        (v.geometryCost<=minimumGeometry+geometryTolerance||(v.terminalThreatRisk||0)<=aspectBest*TERMINAL_SAFER_RATIO));
      terminalAdmission={baseline:+baseline.toFixed(1),bestTerminal:+bestTerminal.toFixed(1),limit:+limit.toFixed(1),
        aspectEligible:geometryEligible.length,admitted:admitted.length};
      if(admitted.length)geometryEligible=admitted;
    }
    // A course required to clear a ridge must itself pass the defensive
    // checks. Never delete a safe heading before testing the firing course.
    if(obs.lineReview&&geometryEligible.some(v=>!opensFiringLine(obs.lineReview,v.combo))){
      const constrained=geometryEligible.filter(v=>opensFiringLine(obs.lineReview,v.combo));
      if(constrained.length)geometryEligible=constrained;
    }
    // A pressing contact may win ONLY among already admissible relationships,
    // and only if that actual posture can produce a timely main-gun response.
    const timelyThreat=urgent&&strategy.mainResponseFeasible?geometryEligible.filter(v=>
      v.combo.target===strategy.requestedThreat&&v.firstUseful!==null&&
      v.firstUseful+distance(obs.own,urgent)*.75<=strategy.responseWindowSeconds):[];
    let results=timelyThreat.length?timelyThreat:geometryEligible;
    const pacing=window?.control||window?.converging||window?.returnDue||window?.target!=null&&window.target===strategy.focus&&
      (window.tightening||window.phase!=='guard'||!window.front&&window.opening);
    if(!pacing&&['pursue_small_craft','pursue_favorable_engagement'].includes(strategy.mode)){
      const closing=geometryEligible.filter(v=>v.combo.target===strategy.focus&&
        v.terminalTargetDistance!==null&&v.terminalTargetDistance<v.initialTargetDistance-.2&&
        (v.combo.mode!=='track'||v.combo.angle<90));
      if(closing.length)results=closing;
      else {strategy.mode='reorganize_engagement';strategy.reason='no_viable_joint_pursuit_relationship';}
    }
    if(strategy.mode==='sustain_kiting_engagement'&&!window?.opening&&!window?.returnDue){
      const kiting=geometryEligible.filter(v=>v.combo.target===strategy.focus&&
        (v.combo.mode==='track'?v.combo.angle>90:Math.abs(signed(bearing(obs.own,focus)-v.combo.heading))>=115));
      if(kiting.length)results=kiting;
      else {strategy.mode='reorganize_engagement';strategy.reason='kiting_relationship_requires_reorganization';}
    }
    const advanceTarget=assessments.find(a=>a.id===focus?.id)||(active.length===1?assessments[0]:null);
    // A fast ship sailing nearly across our bearing can exceed the absolute
    // radial-speed cutoff without turning in. Keep evaluating forward paths.
    const crossingCourse=advanceTarget?.enemyBowAngleDeg>=75&&advanceTarget.enemyBowAngleDeg<=105;
    const loneBattleship=active.length===1&&advanceTarget?.kind==='Battleship'&&
      (advanceTarget.enemyApproachKmPerSecond<=.005||crossingCourse);
    const departingDestroyer=advanceTarget?.kind==='Destroyer'&&
      advanceTarget.orientation==='withdrawing_and_separating'&&advanceTarget.effectiveApproachThreat===false;
    const sustainChase=!pacing&&!obs.openingDeparture?.active&&(loneBattleship||departingDestroyer)&&
      Math.abs(advanceTarget.ownRelativeBearingDeg)<=65&&
      (obs.healthFraction??1)>=.3&&!urgent&&!interruptsManeuver(obs)&&
      (danger===null||danger>this.secondaryResponseSeconds);
    if(obs.openingDeparture?.active||sustainChase){
      const permitted=['sustain_duel','choose_duel','transit','reassess_contacts','find_productive_engagement',
        'pursue_favorable_engagement','pursue_small_craft','sustain_kiting_engagement',
        'prevent_intervention','control_distance','reorganize_engagement'].includes(strategy.mode)&&!urgent;
      const horizon=Math.min(this.horizon,Math.max(12,this.secondaryResponseSeconds));
      const departures=[];
      const rejectedPaths={publicMap:0,forecast:0};
      if(permitted&&typeof obs.departurePathCheck==='function'){
        const options=this.candidates(obs,{...strategy,mode:'opening_departure',lockTarget:false,
          lockSide:!!obs.commitment}).filter(c=>c.gear===4&&c.mode==='track'&&c.angle<90&&
            (!sustainChase||c.target===advanceTarget.id));
        for(const combo of options){
          const path=obs.departurePathCheck(combo);
          if(!path.allowed){rejectedPaths.publicMap++;continue;}
          const variants=branches.flatMap(f=>this.motionHypotheses.map(physics=>this.simulate(obs,combo,f,{physics,horizonSeconds:horizon})));
          // A departure is a short acceleration/entry maneuver, not a promise
          // to hold full throttle at the same angle for the next 140 seconds.
          // Every known threat still participates in every geometry branch.
          if(!variants.every(v=>v.collision===0&&v.firstDanger===null&&v.firstIntervention===null&&
            v.crossfireSeconds===0&&v.maxBroadsideRun<1&&v.geometryCost<=.12&&v.closeTorpedoExposureSeconds<=.5)){
            rejectedPaths.forecast++;continue;
          }
          departures.push({...guardedForecast(variants),departurePath:path});
        }
      }
      const initialMode=strategy.mode;
      strategy.openingDeparture={active:true,planningSeconds:horizon,feasibleFullSpeedRelationships:departures.length,
        rejectedPaths,searchPermitted:permitted,
        status:departures.length?'establish_moving_attack_sector':'tactical_or_path_exception',
        originalStrategyMode:strategy.mode,noUnconditionalThrottleOverride:true,
        elapsedBattleTimeUsedAsPermission:false,forecastDoesNotAssumePermanentFullSpeed:true};
      if(departures.length){
        results=departures;
        if(sustainChase){
          strategy.pursuitLookaheadSeconds=horizon;
          strategy.mode='pursue_favorable_engagement';strategy.reason='advance_in_verified_short_horizon_sector';
          delete strategy.openingDeparture;
        }else{
          strategy.mode='opening_engagement';strategy.reason='build_maneuver_speed_in_feasible_firing_sector';
          strategy.phase='departure';
        }
      }
      if(sustainChase){
        strategy.pursuitReview={target:advanceTarget.id,forecastSeconds:horizon,allowed:departures.length,
          rejectedPaths,initialMode,
          enemyApproachKmPerSecond:advanceTarget.enemyApproachKmPerSecond,observedDangerSeconds:danger};
        delete strategy.openingDeparture;
      }
    }
    if(priorityDD){
      // Select the firing target while evaluating maneuver risk from every contact.
      // The same target may be marked while keeping a defensive heading.
      const matching=results.filter(v=>v.combo.target===priorityDD);
      const alternatives=matching.length?matching:geometryEligible.filter(v=>v.combo.target===priorityDD);
      if(alternatives.length)results=alternatives;
      strategy.secondaryRangeDestroyerPriority={target:priorityDD,available:alternatives.length>0};
    }
    if(distantFocus){
      const localIds=new Set(localContacts.map(e=>e.id));
      const reachable=results.filter(v=>localIds.has(v.combo.target)&&v.firstUseful!==null);
      if(reachable.length)results=reachable;
    }
    // A target or a steady throttle breaks ties only within physically
    // admitted paths. Never discard a defensive course to retain a target.
    if(strategy.crossfireCourse?.controlled&&obs.commitment){
      const stable=results.filter(v=>v.combo.gear===obs.commitment.gear);
      const stableTargets=new Set(stable.map(v=>v.combo.target));
      results=results.filter(v=>!stableTargets.has(v.combo.target)||
        v.combo.gear===obs.commitment.gear||v.score>Math.max(...stable.filter(s=>s.combo.target===v.combo.target).map(s=>s.score))+.35);
    }
    if(obs.lineSearch?.sameFlank?.length){
      const nominated=obs.lineSearch.chosen;
      const line=strategy.engagementLine;
      const choice=compareSameFlank(results,nominated,{ranking:line.targetPriority?.ranking||[],
        finishing:line.finishingTarget?.id});
      strategy.engagementLine.sameFlankReview={...choice,
        alternatives:[...new Set(results.map(v=>v.combo.target))].map(id=>{
          const best=results.filter(v=>v.combo.target===id).reduce((a,b)=>a.score>b.score?a:b);
          return {id,gear:best.combo.gear,angle:best.combo.angle,heading:best.combo.heading,side:best.combo.side,
            risk:best.risk,coverCost:best.coverCost,output:best.effectiveOutput,score:best.score};
        })};
      if(choice.selected!==nominated)strategy.engagementLine.finishingTarget=null;
      results=results.filter(v=>v.combo.target===choice.selected);
      if(choice.selected!==nominated)strategy.engagementLine.engagementSubject=choice.selected;
    }
    if(obs.lineSearch?.alternate){
      const proposed=strategy.engagementLine.targetPriority?.closeOut;
      if(proposed){
        const held=results.filter(v=>v.combo.target===proposed.held&&v.finish?.main>0&&v.finish.coverage>=1&&
          !v.collision&&!v.torpedoHits&&v.earlyBeamSeconds<2&&!v.maxDualBeamRun);
        if(held.length)results=held;
        else if(results.some(v=>v.combo.target===proposed.threat)){
          obs.lineSearch.chosen=proposed.threat;
          strategy.engagementLine.finishingTarget=null;
          strategy.engagementLine.engagementSubject=proposed.threat;
        }
        proposed.protectedFinishAvailable=held.length>0;
      }
      const nominated=results.filter(v=>v.combo.target===obs.lineSearch.chosen);
      if(nominated.length)results=nominated;
    }
    if(strategy.engagementLine){
      // Rollouts above test whether each relationship is viable. Strategy now
      // assigns one opponent; the remaining choices are poses and speeds for it.
      const line=strategy.engagementLine,side=obs.commitment?.side;
      const cards=[];
      for(const id of line.allowedTargetIds){
        const paths=results.filter(v=>v.combo.target===id);
        if(!paths.length)continue;
        const useful=paths.filter(v=>v.firstUseful!==null||v.secondaryRawSeconds>0);
        const sameSide=useful.filter(v=>!side||v.combo.side===side);
        const feasible=useful.length?useful:paths;
        const forecast=feasible.reduce((best,v)=>v.score>best.score?v:best);
        const assessment=assessments.find(a=>a.id===id);
        const removal=forecast.processing?.processingTime?.conservative;
        cards.push({id,timelyThreat:id===strategy.requestedThreat&&strategy.mainResponseFeasible===true,
          productive:useful.length>0,maintainsSide:sameSide.length>0,
          firstUseful:forecast.firstUseful,firstDanger:forecast.firstDanger,firstIntervention:forecast.firstIntervention,
          manageable:assessment?.manageableBeforeRelationshipBreak===true,
          forecastFinishSeconds:Number.isFinite(removal)&&forecast.firstUseful!==null?removal+forecast.firstUseful:null,
          projectedScore:forecast.score,committed:id===obs.commitment?.target});
      }
      cards.sort((a,b)=>Number(b.timelyThreat)-Number(a.timelyThreat)||Number(b.productive)-Number(a.productive)||
        Number(b.maintainsSide)-Number(a.maintainsSide)||Number(b.manageable)-Number(a.manageable)||
        Number(b.committed)-Number(a.committed)||(a.forecastFinishSeconds??Infinity)-(b.forecastFinishSeconds??Infinity)||
        b.projectedScore-a.projectedScore);
      // User rule (12-09): choosing the opponent is strategic; threat response changes the MEANS (salvo angle,
      // bow-on and slow), not the target. Live battle 7 switched target 29 times because boolean card flags
      // flickered tick to tick. Keep the committed opponent while it remains productive, unless the new card is
      // decisively better (only it can produce damage, or it finishes in under half the time) or is a timely
      // torpedo-capable threat inside secondary range. Urgent contacts are handled elsewhere.
      const committedCard=cards.find(c=>c.committed);
      if(committedCard&&cards[0]!==committedCard&&!urgent&&!globalThis.__WP14_NO_TARGET_RETAIN){  // switch: SIM A/B only
        const top=cards[0],topAssessment=assessments.find(a=>a.id===top.id);
        const torpedoThreat=top.timelyThreat&&['Destroyer','Submarine'].includes(topAssessment?.kind)&&
          (topAssessment?.rangeKm??Infinity)<=(obs.secondaryRangeKm||10);
        const decisive=top.productive&&!committedCard.productive||
          top.productive&&top.forecastFinishSeconds!=null&&committedCard.forecastFinishSeconds!=null&&
          top.forecastFinishSeconds<.5*committedCard.forecastFinishSeconds;
        if(!torpedoThreat&&!decisive&&committedCard.productive){
          cards.splice(cards.indexOf(committedCard),1);cards.unshift(committedCard);
          line.targetRetention='strategic_target_retained_over_'+top.id;
        }
      }
      if(obs.lineSearch?.alternate){
        const nominated=obs.lineSearch.chosen;
        const options=collisionEligible.filter(v=>v.collision===0&&(v.firstUseful!==null||v.targetSecondarySeconds>0));
        const bestFor=id=>options.filter(v=>v.combo.target===id).sort((a,b)=>b.score-a.score)[0];
        const primary=bestFor(nominated),other=bestFor(obs.lineSearch.alternate);
        // A missing tactical variant is not evidence of a changed strategic
        // relationship. Only the line review may voluntarily change subject.
        line.crossfireComparison={nominated,alternate:obs.lineSearch.alternate,
          choices:[primary,other].filter(Boolean).map(v=>({combo:v.combo,score:v.score,earlyBeam:v.earlyBeamSeconds,
            firstUseful:v.firstUseful,fullArc:v.fullSeconds,terminalRisk:v.terminalThreatRisk})),
          stoppingCandidates:allResults.filter(v=>v.combo.gear===0).map(v=>({target:v.combo.target,
            side:v.combo.side,score:v.score,collision:v.collision,geometry:v.geometryCost,admitted:results.includes(v)}))};
        const index=cards.findIndex(c=>c.id===nominated);
        if(index>0)cards.unshift(cards.splice(index,1)[0]);
        line.crossfireComparison.selection=index<0?'no_admissible_primary_path':'strategic_subject';
      }
      line.principalTargetId=cards[0]?.id??null;line.targetAssessment=cards;
      if(cards.length){
        results=results.filter(v=>v.combo.target===line.principalTargetId);
        const principal=cards[0];
        if(!urgent&&!line.exception){
          line.strength=!principal.productive?'cannot_engage_effectively':principal.manageable?'manageable_contact':
            principal.firstDanger===null&&principal.firstIntervention===null?'sustainable_in_forecast':'contested';
          if(!line.progress.recovery){
            line.task=line.finishingTarget?.id===line.principalTargetId?'finish_local_opponent':
              !principal.productive?'establish_firing_position':principal.manageable?'finish_local_opponent':
              line.strength==='sustainable_in_forecast'?'sustain_local_fire':'preserve_local_firing_posture';
          }
        }
      }
    }
    results.sort((a,b)=>b.score-a.score);
    if(process.env.WP14_DEBUG_ALL&&obs.now<=Number(process.env.WP14_DEBUG_ALL)&&obs.now>=Number(process.env.WP14_DEBUG_FROM||0))  // diagnostics only
      for(const r of results)console.error('CAND',obs.now.toFixed(1),r.combo.target,r.combo.side,r.combo.mode,Math.round(r.combo.heading??r.combo.angle??-1),r.combo.gear,
        'score',r.score.toFixed(2),'risk',r.risk.toFixed(0),'term',(r.terminalThreatRisk||0).toFixed(0),'opp',r.opportunity.toFixed(2),'col',r.collision);
    if(process.env.WP14_DEBUG_GEARS&&obs.now<=Number(process.env.WP14_DEBUG_GEARS)){  // diagnostics only
      const best=new Map();for(const r of results)if(!best.has(r.combo.gear))best.set(r.combo.gear,r);
      for(const [g,r] of best)console.log('GEAR',obs.now.toFixed(1),g,JSON.stringify(r.combo),JSON.stringify(Object.fromEntries(Object.entries(r).filter(([k,v])=>typeof v==="number").map(([k,v])=>[k,+v.toFixed(3)]))));
    }
    // Compare one executable same-sector program, not the instantaneous
    // danger number of an unrelated cross-flank opponent. The guard and
    // the open shot share the same tested pool and the same deadlines.
    let clockSelected=false;
    if(window?.control&&!window.reserved&&!urgent&&results[0]?.combo.target===window.target){
      const preferred=window.control;
      const prior=results[0];
      const available=results.filter(v=>v.combo.target===window.target&&v.combo.side===window.side&&
        v.combo.mode==='track'&&v.combo.gear>=2&&!v.collision&&!v.torpedoHits&&!v.maxDualBeamRun&&
        !v.deadEnd&&!v.pinned&&!v.earlyBeamSeconds&&v.flightExposure<=prior.flightExposure+.15&&
        v.terminalThreatRisk<=prior.terminalThreatRisk+4&&v.closeTorpedoExposureSeconds<=prior.closeTorpedoExposureSeconds+.5&&
        v.escapeRoom>=Math.min(1,prior.escapeRoom)&&v.earlyMinTorpedoKm>=Math.min(5,prior.earlyMinTorpedoKm-.1)&&
        (v.combo.angle===preferred.angle||v.combo.angle===window.angle||v.combo.angle===window.guardAngle)&&
        (v.targetSecondarySeconds>0||v.firstUseful!=null));
      const rank=v=>v.score+(v.combo.gear===preferred.gear?.8:0)+(v.combo.angle===preferred.angle?.8:0)-
        Math.abs(v.combo.gear-obs.applied.gear)*.18;
      available.sort((a,b)=>rank(b)-rank(a));
      const best=available[0];
      if(best&&(rank(best)>=prior.score||window.distant.length&&best.risk<=prior.risk*1.25+1&&
          best.targetSecondarySeconds>=prior.targetSecondarySeconds)){
        results=[best,...results.filter(v=>v!==best)];
        clockSelected=true;
      }
    }
    const current=obs.commitment?results.find(r=>comboKey(r.combo)===comboKey(obs.commitment)&&r.combo.gear===obs.commitment.gear):null;
    let chosen=results[0],reason='best_joint_combination';
    if(continuation&&!clockSelected&&!window?.reserved&&!window?.reentry?.urgent){
      const carry=results.find(v=>v.combo===continuation);
      if(carry&&carry!==chosen&&carry.combo.target===chosen.combo.target&&
         !carry.collision&&!carry.torpedoHits&&!carry.deadEnd&&!carry.pinned&&
         carry.maxDualBeamRun<=chosen.maxDualBeamRun&&carry.armedPass<=chosen.armedPass&&
         carry.flightExposure<=chosen.flightExposure&&carry.angleDebt<=chosen.angleDebt&&
         carry.terminalThreatRisk<=chosen.terminalThreatRisk&&carry.earlyBeamSeconds<=chosen.earlyBeamSeconds&&
         carry.effectiveOutput>=chosen.effectiveOutput&&carry.score>=chosen.score-.04&&
         (chosen.firstUseful==null||carry.firstUseful!=null&&carry.firstUseful<=chosen.firstUseful+this.dt)){
        chosen=carry;reason='continue_checked_approach';
      }
    }
    if(chosen.combo.target&&chosen.terminalTargetAxis!==null&&chosen.terminalTargetAxis<20&&
       (Math.abs(obs.own.speed)<=9.5||chosen.combo.gear<=1||chosen.combo.angle>90)){
      const angled=results.find(v=>v.combo.target===chosen.combo.target&&v.combo.side===chosen.combo.side&&
        [32,148].includes(v.combo.angle)&&v.terminalTargetAxis>=30&&v.terminalTargetAxis<=40&&
        v.collision<=chosen.collision&&v.maxDualBeamRun<=chosen.maxDualBeamRun&&v.torpedoHits<=chosen.torpedoHits&&
        v.risk<=chosen.risk&&v.targetSecondarySeconds>chosen.targetSecondarySeconds&&v.opportunity>=chosen.opportunity);
      if(angled){chosen=angled;reason='oblique_end_on_posture_retains_secondary_fire';}
    }
    const restoring=obs.lineSearch?.stern&&current&&current.edgeLoss>chosen.edgeLoss&&
      chosen.combo.target===current.combo.target&&chosen.combo.side===current.combo.side&&
      chosen.targetSecondarySeconds>=current.targetSecondarySeconds+GEAR_DWELL_SECONDS&&
      chosen.combo.gear>0&&chosen.terminalThreatRisk<=current.terminalThreatRisk+1;
    const avoidExit=current?.edgeLoss>0&&(!chosen.edgeLoss||restoring)&&chosen.combo.target===current.combo.target&&
      chosen.collision===0&&chosen.torpedoHits===0&&chosen.firstDanger===null&&
      chosen.geometryCost<=current.geometryCost+.01&&chosen.targetSecondarySeconds>current.targetSecondarySeconds;
    if(avoidExit)reason='maintain_productive_range';
    if(clockSelected)reason='timed_salvo_and_cover';
    if(!clockSelected&&current&&current.collision===0&&!avoidExit){
      const critical=!['sustain_duel','hold_engagement_relation','reassess_contacts','sustain_priority_target'].includes(strategy.mode);
      const threshold=obs.now<this.holdUntil?.35:.12;
      // Live 2026-12-09 (battle 3, 4834-4846 s): critical modes re-chose the best combination every tick.
      // While contacts appeared one by one the order flipped every 0.5 s (heading 214/179/117/176/114/230/
      // 204/348/220, telegraph 4/1/0/1/2/1/0/4) - actions outside any preset. A committed maneuver is now
      // kept in critical modes too unless the alternative materially relieves risk (collision, a danger
      // or intervention that the committed plan meets and the alternative avoids) or wins by the margin.
      const relief=chosen.collision<current.collision||
        current.firstDanger!==null&&chosen.firstDanger===null||
        current.firstIntervention!==null&&chosen.firstIntervention===null;
      // Live battle 4 (17940-17994 s, prevent_intervention, target unchanged): the forecast intervention time
      // jittered so 'relief' fired every tick and the response was re-optimised every 0.5 s (telegraph
      // full/3/4/1/2/1/4/stop, heading vs escape). User rule: the threat response is a committed means for the
      // same target (swing the salvo angle, or bow-on and slow); it is held CRITICAL_COMMIT_SECONDS. Only a
      // lower collision, an urgent contact or a lost/changed target breaks the hold early.
      const committedResponse=critical&&!globalThis.__WP14_NO_CRITICAL_COMMIT&&!urgent&&obs.now<this.criticalCommitUntil&&
        chosen.combo.target===current.combo.target&&!(chosen.collision<current.collision);  // switch: SIM A/B only
      if(!critical&&chosen.score-current.score<threshold){chosen=current;reason='retain_committed_sector';}
      else if(committedResponse){chosen=current;reason='hold_committed_threat_response';}
      else if(critical&&!relief&&chosen.score-current.score<CRITICAL_RETAIN_MARGIN){chosen=current;reason='retain_committed_maneuver_in_critical_mode';}
      else if(critical)reason='remaining_window_short';
      else if(comboKey(chosen.combo)!==comboKey(current.combo))reason='future_exchange_improves';
      else reason='adjust_speed_preserve_combination';
    }
    // Reorganizing the engagement must survive small ranking fluctuations.
    // Compare the best feasible alternative on the old side/target, not only
    // the exact old rudder/speed tuple. Emergency contacts may interrupt it.
    if(!clockSelected&&obs.commitment&&this.engagementPhase==='combat'&&!urgent){
      const meaningfulRiskReduction=(before,after)=>before.collision>after.collision||
        (before.peak>2.2*Math.max(.35,obs.healthFraction??1)&&after.risk<before.risk*.75&&after.peak<before.peak*.9);
      if(chosen.combo.side!==obs.commitment.side){
        const priorSide=results.filter(r=>r.combo.side===obs.commitment.side);
        const subject=obs.enemies.find(e=>e.id===chosen.combo.target&&e.active&&e.visible!==false);
        const shot=obs.executionFeedback?.mainShot;
        const reload=Math.max(0,...obs.bank.filter(b=>b.available!==false).map(b=>b.reloadSeconds||27));
        const productiveSide=subject&&priorSide.some(v=>v.combo.target===subject.id)&&shot?.target===subject.id&&
          obs.now>=shot.at&&obs.now-shot.at<=reload+this.dt&&
          inCommittedSector(signed(bearing(obs.own,subject)-obs.own.h),obs.commitment.side);
        // WP12: whether to pull a hard turn out of the present salvo angle now, or keep it and change
        // side later, is decided by the other visible threats. If keeping the side exposes the hull
        // to another ship (broadside to a battleship), the turn is taken at once; with no other
        // threat the side is kept until the change pays clearly.
        const otherThreat=obs.enemies.some(e=>e.active&&e.visible!==false&&e.id!==chosen.combo.target&&!e.incomingBlocked&&
          distance(obs.own,e)<=Math.min(e.profile?.range||16,e.cruiserDefense?CRUISER_REVIEW_KM:Infinity));
        const usable=v=>subject&&v.combo.target===subject.id&&
          inCommittedSector(signed(bearing(obs.own,subject)-obs.own.h),obs.commitment.side)&&
          (productiveSide||obs.trainedTarget===subject.id||v.earlyFullArc>0);
        // Napoli 129: the highest-scoring course on the old side lost its
        // exit. A slightly lower-ranked course preserved both shots and a
        // clear turn. Check every admitted course before crossing the bow.
        const maintain=priorSide.find(v=>usable(v)&&v.collision===0&&v.torpedoHits<=chosen.torpedoHits&&
          v.maxDualBeamRun<=chosen.maxDualBeamRun&&v.earlyBeamSeconds<=chosen.earlyBeamSeconds&&
          v.closeTorpedoExposureSeconds<=chosen.closeTorpedoExposureSeconds+.5&&
          v.coverCost<=chosen.coverCost+.05&&v.terminalThreatRisk<=chosen.terminalThreatRisk+1&&
          v.broadsideExposureSeconds-chosen.broadsideExposureSeconds<4&&!meaningfulRiskReduction(v,chosen)&&
          v.firstUseful!==null&&(chosen.firstUseful===null||v.firstUseful<=chosen.firstUseful+this.dt)&&
          v.effectiveOutput+.04>=chosen.effectiveOutput);
        const sameSide=maintain||priorSide[0];
        const exposureRelief=sameSide&&sameSide.broadsideExposureSeconds-chosen.broadsideExposureSeconds>=4;
        const switchMargin=otherThreat&&exposureRelief?.05:
          obs.engagementLine?(otherThreat?.15:.3):(productiveSide||obs.now<this.sideHoldUntil?Infinity:.65);
        const forward=!!maintain&&strategy.mode==='sustain_duel'&&
          forwardExchange(obs,subject,maintain,chosen,switchMargin);
        strategy.sideSwitchBasis={otherThreat,exposureRelief:!!exposureRelief,switchMargin,forwardExchange:forward,
          maintain:!!maintain,trained:obs.trainedTarget===subject?.id,recentShot:!!productiveSide,
          kept:sameSide?{side:sameSide.combo.side,gear:sameSide.combo.gear,useful:sameSide.firstUseful,
            output:sameSide.effectiveOutput,risk:sameSide.risk,score:sameSide.score}:null,
          alternate:{side:chosen.combo.side,gear:chosen.combo.gear,useful:chosen.firstUseful,
            output:chosen.effectiveOutput,risk:chosen.risk,score:chosen.score}};
        if(forward)reason='keep_advancing_across_bow';
        else if(sameSide&&!meaningfulRiskReduction(sameSide,chosen)&&(maintain||chosen.score-sameSide.score<switchMargin)){
          chosen=sameSide;reason='retain_sector_until_material_risk_or_yield_change';
        }
      }
      if(chosen.combo.target!==obs.commitment.target&&!(strategy.mode==='retarget_priority'&&chosen.combo.target===strategy.focus)){
        const sameTarget=results.find(r=>r.combo.target===obs.commitment.target&&r.combo.side===chosen.combo.side);
        if(sameTarget&&!meaningfulRiskReduction(sameTarget,chosen)&&
          (obs.now<this.targetHoldUntil||chosen.score-sameTarget.score<.3)){
          chosen=sameTarget;reason='retain_opponent_until_material_change';
        }
      }
    }
    // A shared reload is not evidence that another opponent has become a
    // better engagement. Keep training on the selected unresolved threat when
    // changing target cannot deliver an earlier shot, unless its geometry is
    // no longer admissible. This does not freeze the navigation posture.
    const reloadRemaining=Math.min(...obs.bank.filter(b=>b.available!==false).map(b=>Math.max(0,b.readyAt-obs.now)));
    if(!strategy.engagementLine&&urgent&&obs.commitment?.target===urgent.id&&chosen.combo.target!==urgent.id&&reloadRemaining>2){
      const retainedTarget=geometryEligible.filter(v=>v.combo.target===urgent.id&&v.combo.side===chosen.combo.side)
        .sort((a,b)=>b.score-a.score)[0];
      if(retainedTarget&&retainedTarget.collision===0&&
        (chosen.firstUseful===null||retainedTarget.firstUseful!==null&&chosen.firstUseful>=retainedTarget.firstUseful-.5)){
        chosen=retainedTarget;reason='shared_reload_does_not_invalidate_selected_engagement';
      }
    }
    // A one-second horizon shift must not dismantle an already validated
    // open/recover excursion for a marginal heading/telegraph score change.
    // This is value hysteresis, not a timed lock: new threats, useful earlier
    // fire, geometry improvement or a substantial yield gain interrupt it.
    if(!window?.reserved&&!window?.control&&!avoidExit&&cyclePreview&&this.reloadHullPlan&&current?.combo.reloadHull&&!urgent&&
       ['sustain_duel','pursue_favorable_engagement','sustain_kiting_engagement','reassess_contacts'].includes(strategy.mode)&&
       chosen.combo.target===current.combo.target&&chosen.combo.side===current.combo.side){
      const remaining=cyclePreview.remainingForecast;
      const alternatives=branches.flatMap(f=>this.motionHypotheses.map(physics=>this.simulate(obs,chosen.combo,f,
        {physics,horizonSeconds:Math.min(this.horizon,this.reloadHullPlan.expiresAt-obs.now)})));
      const alternative=alternatives.reduce((a,b)=>a.score<b.score?a:b);
      const materialRisk=alternative.collision<remaining.collision||remaining.geometryCost-alternative.geometryCost>=.03||
        remaining.firstDanger!==null||remaining.firstIntervention!==null;
      const materialFire=remaining.firstUseful===null&&alternative.firstUseful!==null||
        remaining.firstUseful!==null&&alternative.firstUseful!==null&&alternative.firstUseful<=remaining.firstUseful-1||
        alternative.opportunity-remaining.opportunity>=1;
      strategy.reloadProgramContinuity={remainingSeconds:this.reloadHullPlan.expiresAt-obs.now,
        commonHorizonScoreGain:alternative.score-remaining.score,materialRisk,materialFire,threshold:.35,
        thresholdsArePolicyAssumptions:true};
      if(!materialRisk&&!materialFire&&alternative.score-remaining.score<.35){chosen=current;reason='retain_validated_reload_program_for_marginal_gain';}
    }
    const pass=duel&&!clockSelected?forwardPass(chosen,results,obs.secondaryRangeKm):null;
    if(pass){chosen=pass;reason='preserve_forward_pass';}
    const speedDecision=selectStableSpeed(current,chosen,{enabled:this.speedStability&&!avoidExit&&!clockSelected,strategyMode:strategy.mode,urgent:!!urgent});
    chosen=speedDecision.chosen;
    if(speedDecision.audit.retained)reason='retain_telegraph_for_marginal_gain';
    // Live battle 4: outside sustain_duel (and whenever the posture key changed, e.g. a heading posture
    // following the own heading) the telegraph was re-chosen every 0.5 s and flickered 3/4/full/stop.
    // A telegraph change now holds GEAR_DWELL_SECONDS unless urgent, the retained plan collides, or a
    // contact/crossfire floor demands astern.
    const priorGear=obs.commitment?.gear;
    if(Number.isInteger(priorGear)&&chosen.combo.gear!==priorGear&&!globalThis.__WP14_NO_GEAR_DWELL){  // switch: SIM A/B only
      // Battle 8: target/posture flicker left no exact 'current' plan, which exempted every tick (full/3/4 flicker).
      const exempt=avoidExit||!!urgent||window?.phase==='recover'&&chosen.combo.gear>priorGear||!!current&&current.collision>0||chosen.collision>0||interruptsManeuver(obs)||
        chosen.combo.gear<0&&!!this.gearFloorReason;
      const retained=!exempt&&obs.now<this.gearHoldUntil?dwellForecast(results,chosen,priorGear):null;
      if(retained){chosen=retained;reason='telegraph_dwell';}
      else this.gearHoldUntil=obs.now+GEAR_DWELL_SECONDS;
    }
    const recovered=recoverFiringStance(obs,chosen,results,window)||
      recoverSecondaryStance(obs,chosen,results,window);
    if(recovered){
      chosen=recovered.chosen;reason=recovered.audit.reason;
    }
    // Evaluate both stern-quarter approaches using the actual bank orientation
    // and cooldown. Static arc membership alone cannot justify a side change.
    const closeContact=active.find(e=>e.id===chosen.combo.target&&e.visible!==false&&
      ['Cruiser','Destroyer'].includes(e.kind||e.profile?.binding?.kind)&&distance(obs.own,e)<=8);
    if(closeContact&&strategy.engagementLine&&!strategy.engagementLine.homeDefense?.returning&&
       (!urgent||urgent.id===closeContact.id)&&chosen.collision===0){
      const viable=collisionEligible.filter(v=>v.combo.target===closeContact.id&&v.combo.gear>=2&&
        v.earlyBeamSeconds<=chosen.earlyBeamSeconds&&v.maxDualBeamRun<=chosen.maxDualBeamRun&&
        v.torpedoHits===0&&v.firstLandContact==null&&
        v.earlyMinTorpedoKm>=Math.min(chosen.earlyMinTorpedoKm-.25,4.5)&&
        v.terminalThreatRisk<=chosen.terminalThreatRisk+5&&v.risk<=chosen.risk*1.1+1);
      const byWindow=(a,b)=>(a.firstFullSalvo??Infinity)-(b.firstFullSalvo??Infinity)||
        b.earlyFullArc-a.earlyFullArc||b.fullSeconds-a.fullSeconds||b.score-a.score;
      const describe=v=>v?{side:v.combo.side,angle:v.combo.angle,mode:v.combo.mode,gear:v.combo.gear,
        fullSalvo:v.firstFullSalvo,earlyArc:v.earlyFullArc,fullArc:v.fullSeconds,firstUseful:v.firstUseful}:null;
      const sides=[-1,1].map(side=>describe(viable.filter(v=>v.combo.mode==='track'&&
        v.combo.side===side&&v.combo.angle>90).sort(byWindow)[0]));
      const best=viable.filter(v=>v.firstUseful!==null&&v.firstUseful<=Math.min(12,(chosen.firstUseful??Infinity)+2)&&
        ((v.firstFullSalvo??Infinity)<=12&&v.firstFullSalvo+1<(chosen.firstFullSalvo??Infinity)||
         v.earlyFullArc>=chosen.earlyFullArc+2&&v.opportunity>=chosen.opportunity&&
         (v.firstFullSalvo??Infinity)<=(chosen.firstFullSalvo??Infinity))).sort(byWindow)[0];
      strategy.closeEngagementReview={target:closeContact.id,prior:describe(chosen),kiteBySide:sides,selected:describe(best||chosen)};
      if(best){
        chosen=best;
        reason='preserve_close_salvo_window';
      }
    }
    // The 24 s terminal escape estimate can admit a broadside maneuver.
    // Compare that actual winner against already simulated, collision- and
    // crossfire-vetted courses before committing or planning a reload swing.
    // Do not globally delete alternatives: that can make a different target
    // or a late turret traverse win even though a timely protected shot exists.
    const passageReview=turnPassageChoice(geometryEligible,chosen)||
      (urgent&&shelteredPass(obs,chosen,collisionEligible,scoreCourse,terminalAdmission,
        this.torpedoHull,tacticalHorizon));
    if(passageReview){
      strategy.turnExposure=passageReview.review;
      chosen=passageReview.chosen;
      reason='preserve_fire_during_protected_turn';
    }
    const approach=!passageReview&&!clockSelected&&!urgent&&!chosen.combo.reloadHull&&
      preserveApproach(geometryEligible,chosen,obs);
    if(approach){
      strategy.approachReview={from:chosen.approachLoad,to:approach.approachLoad,
        target:chosen.combo.target,gear:approach.combo.gear,weaponReleaseAuthorized:false};
      chosen=approach;
      reason='retain_space_for_next_contact';
    }
    if(recovered&&chosen===recovered.chosen)strategy.stanceRecovery=recovered.audit;
    if(cyclePreview&&hullCycle.basisKey(chosen.combo)===hullCycle.basisKey(cyclePreview.combo)){
      this.reloadHullPlan=cyclePreview.plan;this.reloadHullEpochReadyAt=cyclePreview.epoch;
    }
    if(chosen.turnReserve)strategy.approachReserve={...chosen.turnReserve,
      minimumKm:chosen.minimumTorpedoDistance,forecastOnly:true};
    const coordinated=window?.control&&chosen.combo.target===window.target;
    const scheduled=sequence.isScheduled(chosen.combo);
    const reloadHull=scheduled?{chosen,audit:{active:true,reason:'continuous_battery_window',
        phase:cycle.hold===cycle.salvo?'steady_battery':cycle.open<=obs.now?'open_salvo':'reload_closed',
        baseAngle:cycle.salvo,activeAngle:chosen.combo.angle,weaponReleaseAuthorized:false}}:
      strategy.stanceRecovery?{chosen,audit:{active:true,reason:'recover_usable_battery',
      phase:'restore_arc',baseAngle:chosen.combo.angle,activeAngle:chosen.combo.angle,weaponReleaseAuthorized:false}}:
      coordinated?{chosen,audit:{active:true,reason:'joint_firing_and_recovery_window',
      phase:window.control.phase,baseAngle:window.angle,activeAngle:chosen.combo.angle??null,
      weaponReleaseAuthorized:false}}:chosen.turnReserve?{chosen,audit:{active:false,reason:'verified_turn_reserve'}}:
      this.applyReloadHull(obs,chosen,branches,strategy);
    chosen=reloadHull.chosen;strategy.reloadHullCycle=reloadHull.audit;
    if(strategy.openingDeparture&&chosen.departurePath)strategy.openingDeparture.selected={
      target:chosen.combo.target,side:chosen.combo.side,angle:chosen.combo.angle,gear:chosen.combo.gear,
      path:chosen.departurePath};
    const sideChanged=obs.commitment&&chosen.combo.side!==obs.commitment.side;
    const targetChanged=!obs.commitment||chosen.combo.target!==obs.commitment.target;
    if(sideChanged)this.sideHoldUntil=obs.now+30;
    if(targetChanged)this.targetHoldUntil=obs.now+15;
    const changed=!obs.commitment||intentKey(chosen.combo)!==intentKey(obs.commitment);
    if((changed||chosen.combo.gear!==obs.commitment?.gear)&&
       !['sustain_duel','hold_engagement_relation','reassess_contacts','sustain_priority_target'].includes(strategy.mode))
      this.criticalCommitUntil=obs.now+CRITICAL_COMMIT_SECONDS;
    if(changed)this.holdUntil=obs.now+12;
    this.lastCombo=clone(chosen.combo);
    strategy.principalOpponent=chosen.combo.target;
    if(continuation&&chosen.combo===continuation)strategy.sequenceChoice={kept:true,reason:'continue_checked_approach'};
    if(entry&&chosen.combo===entry)strategy.sequenceChoice={kept:false,reason:'screened_approach_at_contact'};
    if(strategy.cruiserProtection)strategy.cruiserProtection.selectedMeanExcess=chosen.angleDebt;
    strategy.threatResponseDeferredByEngagementBasis=!!strategy.requestedThreat&&chosen.combo.target!==strategy.requestedThreat;
    if(strategy.threatResponseDeferredByEngagementBasis){
      strategy.requestedResponseMode=strategy.mode;
      // A deferred target change cannot cancel emergency manoeuvring. The director
      // consumes this mode to protect the helm from a routine transit override.
      if(strategy.mode!=='emergency_evade'){
        strategy.mode='preserve_engagement_while_reorganizing';
        strategy.reason='threat_response_must_preserve_joint_engagement_geometry';
      }
    }
    // Failure to rotate onto the threatening craft does not itself prohibit
    // an already available safe shot at the retained principal opponent.
    if(chosen.plannedBreakAt!=null&&chosen.plannedBreakAt<=BREAK_NOW_SECONDS&&Number.isFinite(chosen.breakHeading)){
      // Same target and side; the means change to the planned free-water course.
      chosen={...chosen,combo:{target:chosen.combo.target,side:chosen.combo.side,mode:'heading',heading:chosen.breakHeading,gear:4}};
      reason='planned_terrain_break';
    }
    strategy.terrainBreak=chosen.plannedBreakAt!=null?{plannedAt:chosen.plannedBreakAt,heading:chosen.breakHeading,due:reason==='planned_terrain_break'}:null;
    if(strategy.engagementWindow)Object.assign(strategy.engagementWindow,{
      finish:chosen.finish,responseRoom:chosen.responseRoom,rejoinGainKm:chosen.rejoinGainKm,
      mobilityDebt:chosen.mobilityDebt,flightExposure:chosen.flightExposure,overlapLoad:chosen.overlapLoad,selectedGear:chosen.combo.gear,
      selectedAngle:chosen.combo.angle??null,terminalDistance:chosen.terminalTargetDistance,escapeRoom:chosen.escapeRoom});
    const anyReadyInWindow=obs.bank.some(b=>b.available!==false&&b.readyAt<=obs.now+strategy.responseWindowSeconds);
    strategy.withholdMainForEmergency=!!strategy.withholdMainForEmergency&&
      (chosen.combo.target===strategy.requestedThreat||!anyReadyInWindow);
    if(chosen.followUp&&strategy.engagementLine?.nextEngagement)
      strategy.engagementLine.nextEngagement.forecast=chosen.followUp;
    if(window&&chosen.approachLoad>0)window.approachExposure=chosen.approachLoad;
    strategy.forcedTarget=strategy.requestedThreat===chosen.combo.target&&strategy.mainResponseFeasible===true?chosen.combo.target:null;
    strategy.engagementBasis={target:chosen.combo.target,side:chosen.combo.side,
      posture:chosen.combo.mode==='track'?(chosen.combo.angle<90?'advance':'kite'):chosen.combo.mode,
      heading:chosen.combo.heading??null,angle:chosen.combo.angle??null,
      activePurposeAngle:reloadHull.audit.activeAngle,baseSalvoAngle:reloadHull.audit.baseAngle,
      hullCyclePhase:reloadHull.audit.phase,
      order:['joint_posture_firing_side_target','distance_ship_capability_processing_time','tactical_speed_and_steering'],
      considered:allResults.length,geometryEligible:geometryEligible.length,terminalAdmission,timelyThreatEligible:timelyThreat.length,minimumGeometryCost:minimumGeometry,
      selectedGeometryCost:chosen.geometryCost,broadsideExposureSeconds:chosen.broadsideExposureSeconds,
      crossfireSeconds:chosen.crossfireSeconds,closeTorpedoExposureSeconds:chosen.closeTorpedoExposureSeconds,
      maxContinuousCloseBroadsideSeconds:chosen.maxBroadsideRun,minimumForecastTorpedoContactKm:chosen.minimumTorpedoDistance,
      broadsideExposureUnits:'weighted_equivalent_seconds_not_continuous_duration',allKnownThreatsRetained:true,
      unsafeGeometryStillPresent:minimumGeometry>geometryTolerance||minCollision>0,
      exactSafetyProven:false,geometryToleranceIsPolicyAssumption:true};
    strategy.stabilityPolicy={sideHoldUntil:this.sideHoldUntil===-Infinity?null:this.sideHoldUntil,
      targetHoldUntil:this.targetHoldUntil===-Infinity?null:this.targetHoldUntil,
      speed:speedDecision.audit,
      emergencyMayInterrupt:true,thresholdsArePolicyAssumptions:true};
    strategy.secondaryOpportunity={...chosen.secondaryOpportunityModel,
      rawAllocatedSeconds:chosen.secondaryRawSeconds,targetAllocatedSeconds:chosen.targetSecondarySeconds,
      firstTargetSecondarySeconds:chosen.firstTargetSecondary,firstRequestedPostureSeconds:chosen.firstPosture,
      rangeWeightedSeconds:chosen.secondaryDistanceWeightedSeconds,
      exitReserveDiscountSeconds:chosen.secondaryExitReserveDiscountSeconds,weightedSeconds:chosen.secondary};
    return {combo:sequence.transfer(chosen.combo,clone(chosen.combo)),reason,changed,strategy,forecast:chosen,currentForecast:current,
      searchScope:this.searchScope,
      alternativeCount:allResults.length,top:results.slice(0,3).map(r=>({combo:r.combo,score:r.score,firstDanger:r.firstDanger,firstUseful:r.firstUseful})),
      predictionUsesFutureScenarioSchedule:false,execute:false};
  }
}
module.exports={RolloutMemo,moveControls,coastalQuarter,usableReload,needsTurnRoom,canPlanDuelExit,forwardPass,forwardExchange,steeringAngle,recoverSecondaryStance,stanceRequest,recoverFiringStance,crossingWindow,crossingBearing,destroyerPriority,coverAngle,opensFiringLine,approachReserve,guardedForecast,salvoPostures,turnPassageChoice,shelteredPass,beamWeight,trackConfidence,sternContact,coverCourses,compareSameFlank,torpedoHull,CLOSE_MANOEUVRE_KM,clearShot,SustainedPlanner,torpedoCrossings,escapeFrom,pressure,mainQuality,seedBank,trainBank,trackBank,readyMounts,salvoReadiness,destination,canBear,enemyForecast,comboKey,intentKey,bearing,distance,signed,wrap,axis,K,clone,inCommittedSector,selectStableSpeed,dwellForecast,secondaryRangeOpportunity,terrainSteeringAt,lineRankedFocus,RANKED_FOCUS_MODES};
