'use strict';
// WP7 minimal intent interface between the strategic director and local planning
// (ARCHITECTURE_DECISION.md §6.3). Version 1 is produced from the legacy combo by a
// narrow-band adapter, so equal intents reproduce the legacy decision exactly.
const VERSION=1;
const LEGACY_HEADING_HALF_WIDTH_DEG=2;
const DEFAULT_VALIDITY_S=5;
const INFEASIBLE_MEMORY_S=5;
const wrap=a=>((a%360)+360)%360;
const signed=a=>{const w=wrap(a);return w>180?w-360:w;};
const finite=Number.isFinite;

function constraintSources(strategy){
  const out=[];
  const guard=strategy?.navigationGuard;
  if(guard){
    const kind=guard.reason==='observed_torpedo_path'?'torpedo_path':
      guard.reason==='restore_maneuvering_clearance'?'clearance_recovery':
      guard.relapse_stop!==undefined||guard.release!==undefined?'shore_release':'terrain_clearance';
    out.push({kind,hard:true,source:'battle_director.protectNavigation',reason:guard.reason??null});
  }
  if(strategy?.mode==='battle_complete')out.push({kind:'battle_complete',hard:true,source:'battle_director.decide',reason:strategy.goal??null});
  if(strategy?.goal==='park_at_strategic_destination')out.push({kind:'terminal_stop',hard:true,source:'battle_director.decide',reason:'terminal_destination'});
  if(strategy?.reloadHullCycle?.phase==='navigation_override')out.push({kind:'navigation_override',hard:false,source:'battle_director.decide',reason:strategy.reloadHullCycle.reason});
  return out;
}

function gearSpeedBand(gear,gearKnots){
  // Legacy band: the gear's equilibrium speed on both ends (narrow); null when unknown.
  const v=typeof gearKnots==='function'?gearKnots(gear):null;
  return {gear,minKnots:finite(v)?v:null,maxKnots:finite(v)?v:null};
}

// Legacy adapter: {target, side, mode, heading|angle, gear} -> intent with a narrow band.
function fromCombo(combo,{now,strategy=null,validityS=DEFAULT_VALIDITY_S,gearKnots=null,sideSwitchCostS=null}={}){
  if(!combo||!finite(combo.gear))throw Error('combo with finite gear required');
  if(!finite(now))throw Error('finite intent time required');
  const heading=combo.mode==='track'
    ?{mode:'target_relative',target:combo.target??null,angle:combo.angle,side:combo.side??1,halfWidth:LEGACY_HEADING_HALF_WIDTH_DEG}
    :{mode:'absolute',center:finite(combo.heading)?wrap(combo.heading):null,halfWidth:LEGACY_HEADING_HALF_WIDTH_DEG};
  const intent={version:VERSION,source:'legacy_combo',issuedAt:now,validUntil:now+validityS,
    target:combo.target??null,side:combo.side??1,sideSwitchCostS,
    heading,range:null,speed:gearSpeedBand(combo.gear,gearKnots),
    constraints:constraintSources(strategy),
    preferences:[{kind:strategy?.phase==='transit'?'route_progress':'tactical_program',source:'battle_director.decide'}],
    interruptOn:['observed_torpedo','terrain_guard','target_lost','battle_end'],
    legacy:{...combo}};
  intent.key=key(intent);
  return intent;
}

// Exact inverse of the adapter for the legacy local planner.
function toCombo(intent){
  if(!intent||intent.version!==VERSION)throw Error('intent v1 required');
  return {...intent.legacy};
}

function key(intent){
  const h=intent.heading;
  const part=h.mode==='target_relative'?`rel:${h.target}:${h.side}:${finite(h.angle)?Math.round(h.angle):'-'}`
    :`abs:${finite(h.center)?Math.round(h.center/(2*h.halfWidth)):'-'}`;
  return `${intent.speed.gear}|${part}`;
}

function validate(intent){
  const errors=[];
  if(intent?.version!==VERSION)errors.push('version');
  if(!finite(intent?.issuedAt)||!finite(intent?.validUntil)||intent.validUntil<intent.issuedAt)errors.push('validity');
  if(!intent?.speed||!Number.isInteger(intent.speed.gear)||intent.speed.gear<-1||intent.speed.gear>4)errors.push('speed.gear');
  if(!intent?.heading||!['absolute','target_relative'].includes(intent.heading.mode))errors.push('heading.mode');
  if(intent?.heading?.mode==='absolute'&&intent.heading.center!==null&&!finite(intent.heading.center))errors.push('heading.center');
  if(!Array.isArray(intent?.constraints)||intent.constraints.some(c=>!c.kind||typeof c.hard!=='boolean'||!c.source))errors.push('constraints');
  if(![1,-1].includes(intent?.side))errors.push('side');
  if(intent?.salvo!==undefined&&(!finite(intent.salvo?.deadline)||!finite(intent.salvo?.band?.low)||!finite(intent.salvo?.band?.high)))errors.push('salvo');
  return errors;
}

// Local feasibility verdict: did any downstream layer change the order derived from the intent?
// stage: which layer changed it; alternative: the order actually executed, as an absolute-band intent.
function feedback(intent,{requested,executed,stage,reason,now,ownHeading}){
  const same=requested&&executed&&requested.telegraph===executed.telegraph&&requested.rudder===executed.rudder;
  const out={version:VERSION,intentKey:intent?.key??null,issuedAt:intent?.issuedAt??null,observedAt:now,
    feasible:!!same,stage:same?null:stage,reason:same?null:(reason||'local_substitution'),
    requested:requested?{telegraph:requested.telegraph,rudder:requested.rudder}:null,
    executed:executed?{telegraph:executed.telegraph,rudder:executed.rudder}:null,alternative:null};
  if(!same&&executed&&finite(ownHeading)){
    out.alternative={speed:{gear:executed.telegraph},heading:{mode:'absolute',center:wrap(ownHeading),halfWidth:LEGACY_HEADING_HALF_WIDTH_DEG},
      rudder:executed.rudder,source:stage};
  }
  return out;
}

// Strategic-side memory of infeasible intents (consumed by the director).
class IntentFeedbackMemory{
  constructor(memoryS=INFEASIBLE_MEMORY_S){this.memoryS=memoryS;this.entries=new Map();this.consumed=0;}
  observe(fb,now,transit=false){
    if(!fb||!fb.intentKey)return;
    if(fb.feasible){this.entries.delete(fb.intentKey);return;}
    // A verified one-step rudder substitution in transit does not invalidate
    // the speed/course pair. Keep any earlier, independent veto until expiry.
    if(transit&&fb.stage==='platform_safety'&&fb.reason==='alternative_checked'&&
       fb.intentKey.includes('|abs:')&&fb.requested&&fb.executed&&
       fb.requested.telegraph>0&&fb.requested.telegraph===fb.executed.telegraph&&
       Math.abs(fb.requested.rudder-fb.executed.rudder)===1)return;
    this.entries.set(fb.intentKey,{until:now+this.memoryS,stage:fb.stage,reason:fb.reason,alternative:fb.alternative});
  }
  prune(now){for(const [k,v] of this.entries)if(v.until<now)this.entries.delete(k);}
  blocked(intentKey,now){const e=this.entries.get(intentKey);return !!e&&e.until>=now;}
  snapshot(now){this.prune(now);return [...this.entries].map(([key,v])=>({key,...v}));}
}


// WP9: salvo intent. The strategic layer states the target, the side, the angle band (target
// bearing off the bow on that side) and the deadline (main battery reload completion, game
// clock). The local salvo planner returns open/release times; `sideSwitchCostS` is the turret
// traverse time to the other side, so the strategic layer can price a side switch.
const FULL_BATTERY_BAND={low:34.25,high:147};   // Schlieffen: all four mounts bear (GameParams)
function salvoIntent(base,{deadline,band=FULL_BATTERY_BAND,mountsRequired=4,sideSwitchCostS=null}){
  if(!base||base.version!==VERSION)throw Error('intent v1 base required');
  if(!finite(deadline))throw Error('finite salvo deadline required');
  if(!band||!finite(band.low)||!finite(band.high)||!(0<=band.low&&band.low<band.high&&band.high<=180))throw Error('angle band 0<=low<high<=180 required');
  const intent={...base,sideSwitchCostS:sideSwitchCostS??base.sideSwitchCostS,
    heading:{mode:'target_relative',target:base.target,side:base.side,low:band.low,high:band.high,
             angle:(band.low+band.high)/2,halfWidth:(band.high-band.low)/2},
    salvo:{deadline,band:{low:band.low,high:band.high},mountsRequired},
    validUntil:Math.max(base.validUntil,deadline+1),source:'salvo_intent'};
  intent.key=key(intent);
  return intent;
}

function comboKey(combo){
  return key(fromCombo(combo,{now:0}));
}

module.exports={VERSION,fromCombo,toCombo,key,comboKey,validate,feedback,IntentFeedbackMemory,
  LEGACY_HEADING_HALF_WIDTH_DEG,DEFAULT_VALIDITY_S,INFEASIBLE_MEMORY_S,signed,salvoIntent,FULL_BATTERY_BAND};
