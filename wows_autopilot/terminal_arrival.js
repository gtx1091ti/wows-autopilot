'use strict';

const {rankNeutralStops,approachGear,steerForwardToGoal,turnOntoGoal}=require('./terminal_braking.js');
const HOLD_KN=.5;

// Coordinates in navigation are centered. The safety context uses the southwest
// corner. Keep certificates in the strategic frame for independent execution checks.
function brakingCandidate(model,start,current,goal,receipt=null){
  const nominal=rankNeutralStops(model,start,current,goal,null,[start],receipt);
  if(nominal.worst>.075)return nominal;
  // Check the position estimator's speed band even when one nominal state
  // appears to be outside a switching regime. A delayed pulse can enter it.
  const variants=[start,...[-0.1,0.1].map(offset=>({...start,speed_knots:start.speed_knots+offset}))];
  return rankNeutralStops(model,start,current,goal,null,variants,receipt);
}

class TerminalArrival {
  constructor(){this.reset();}
  reset(){this.goal=null;this.approachFrom=null;this.brake=null;this.creep=false;}
  decide(args){const out=this.decideInner(args);out.diag=this.diag;this.diag=null;return out;}
  decideInner({intent,navigation,guard,context,model,normal,now,threat,executionVeto,sequence}){
    const cancel=reason=>{this.reset();return {reason,order:normal};};
    if(!intent||intent.arrival!=='stop')return cancel('no_stop_intent');
    const same=(a,b)=>a&&b&&a.x===b.x&&a.n===b.n;
    if(this.goal&&!same(intent,this.goal))return cancel('target_changed');
    if(threat)return cancel('threat');
    if(!context||context.source_sequence!==sequence||context.initial.obstructed||context.existingHazards.length||
        context.jammed_axes.length||!navigation?.routeReachable||navigation.projectedDestination)
      return cancel('observation_or_guard_unavailable');
    if(guard?.reason!=='follow_clear_public_route'||!same(navigation.destination,intent))return cancel('maneuver_conflict');
    const point={x:context.initial.x-context.width/2,n:context.initial.north-context.height/2};
    if(executionVeto){
      const holding= Math.hypot(point.x-intent.x,point.n-intent.n)<=.075 &&
        context.current.telegraph===0 && context.current.rudder===0;
      this.reset();
      return {reason:'execution_veto',order:holding?{telegraph:0,rudder:0}:normal};
    }
    const temporaryWaypoint=!same(navigation.resolvedDestination,intent);
    const distanceToGoal=Math.hypot(point.x-intent.x,point.n-intent.n);
    const followTemporaryWaypoint=()=>{
      const gear=normal.telegraph>1?approachGear(model,context.initial,context.current,normal.telegraph,distanceToGoal):normal.telegraph;
      return {reason:'transit_to_clear_waypoint',order:{...normal,telegraph:gear}};
    };
    if(temporaryWaypoint&&(distanceToGoal>2||navigation.route.length!==1)){
      this.brake=null;
      return followTemporaryWaypoint();
    }
    if(!this.goal){
      this.goal={x:intent.x,n:intent.n};
      this.approachFrom=temporaryWaypoint?point:(navigation.route.at(-2)||point);
      if(Math.hypot(this.approachFrom.x-intent.x,this.approachFrom.n-intent.n)<1e-6){
        const h=context.initial.heading_deg*Math.PI/180;
        this.approachFrom={x:intent.x-Math.sin(h),n:intent.n-Math.cos(h)};
      }
    }
    const route=navigation.route;
    if(!route.length)return cancel('no_route');
    const current=context.current,start={...context.initial,x:point.x,north:point.n};
    if(route.length>1){
      if(this.brake)return cancel('maneuver_conflict');
      const d=Math.hypot(point.x-route[0].x,point.n-route[0].n);
      const remaining=route.reduce((n,p,i)=>i?n+Math.hypot(p.x-route[i-1].x,p.n-route[i-1].n):n,d);
      let gear=normal.telegraph;
      if(gear<=0&&(d<=.075||(current.telegraph===0&&Math.abs(start.speed_knots)<.5)))gear=1;
      if(gear>1)gear=approachGear(model,start,current,gear,remaining);
      return {reason:'transit',order:gear===normal.telegraph?normal:{telegraph:gear,rudder:
        normal.telegraph<=0?steerForwardToGoal(model,start,current,gear,route[0]):normal.rudder}};
    }
    const goal=this.goal,d=Math.hypot(point.x-goal.x,point.n-goal.n);
    // Preserve a neutral order while the physical rudder is still centering.
    // Arrival is independently confirmed by fresh speed and actuator readings.
    // A stopped ship's speed estimate is noisy (HUD band ~0.1 kn): hold inside the
    // radius at low speed instead of re-approaching under power.
    if(!this.brake&&d<=.075&&Math.abs(start.speed_knots)<HOLD_KN&&current.telegraph===0&&current.rudder===0&&!context.pending_navigation)
      this.brake={rudder:0,hold:0,at:now,worst:d};
    // Re-approach (Claude ruling 2026-12-08): a finished brake that left the ship at
    // rest outside the radius is released, so the approach creeps in and commits again.
    // Beyond 200 m the ordinary approach resumes. Within 200 m a single gear-1 pulse
    // followed at once by the brake must itself be certified (worst stop <=75 m and
    // better than staying put); otherwise the ship holds where it is.
    if(this.brake&&now-this.brake.at>=this.brake.hold&&d>.075&&Math.abs(start.speed_knots)<HOLD_KN&&
        current.telegraph===0&&current.rudder===0&&!context.pending_navigation){
      if(d>.2){this.brake=null;this.creep=false;}
      else{
        const creep=brakingCandidate(model,start,current,goal,{axis:'telegraph',value:1,age_s:0});
        this.diag={creepWorst:creep.worst,distance:d};
        if(creep.worst<=.075&&creep.worst<d){this.brake=null;this.creep=true;}
      }
    }
    // Approach order this frame (used both for execution and for the commit lookahead).
    const approach=()=>{
      if(temporaryWaypoint)return followTemporaryWaypoint();
      let gear=approachGear(model,start,current,normal.telegraph,d);
      // Creep (re-approach from rest, <=200 m): one gear-1 pulse with the rudder left
      // alone, so the brake key is not queued behind rudder keys; commit follows at once.
      if(this.creep)return {reason:'terminal_creep',order:{telegraph:Math.min(gear,1),rudder:current.rudder}};
      // Off course (>30 deg): hold the fastest-capturing hard turn, gear up to
      // max(approach gear, 2) since gear 1 has little rudder authority. This also
      // covers the go-around when the goal is inside the turning circle. No braking
      // commit happens off course; the commit check resumes once on course.
      const turn=turnOntoGoal(model,start,current,Math.max(gear,2),goal);
      if(turn)return {reason:'terminal_approach',order:{telegraph:turn.gear,rudder:turn.rudder}};
      return {reason:'terminal_approach',order:{telegraph:gear,rudder:steerForwardToGoal(model,start,current,gear,goal)}};
    };
    if(!this.brake&&d<=2&&(start.speed_knots>1||this.creep&&context.pending_navigation?.axis==='telegraph')){
      const receipt=context.pending_navigation||null;
      const selected=brakingCandidate(model,start,current,goal,receipt);
      let commit=selected.worst<=.050||this.creep,later=null;
      if(!commit&&selected.worst<=.075){
        // Lookahead (Claude ruling 2026-12-07): compare with committing one frame
        // later *after* the key the approach would send now. Holding the present
        // controls was assumed before; the actual pulse then landed mid-brake.
        const order=approach().order,applied=receipt?{...current,[receipt.axis]:receipt.value}:current;
        let next=receipt?{...receipt,age_s:receipt.age_s+.5}:null;
        if(!receipt){
          const axis=order.telegraph!==current.telegraph?'telegraph':order.rudder!==current.rudder?'rudder':null;
          if(axis)next={axis,value:current[axis]+Math.sign(order[axis]-current[axis]),age_s:.5};
        }
        const landed=receipt&&receipt.age_s+.5>=2?applied:current;
        const ahead=model.advance(model.advance(start,current,.25),landed,.25);
        later=brakingCandidate(model,ahead,next&&next.age_s>=2?{...current,[next.axis]:next.value}:current,goal,
          next&&next.age_s<2?next:null).worst;
        commit=later>=selected.worst;
      }
      this.diag={worst:selected.worst,later,rudder:selected.rudder,hold:selected.hold,pending:!!receipt,commit};
      if(commit)this.brake={...selected,at:now};
    }
    if(!this.brake)return approach();
    const remaining=Math.max(0,this.brake.hold-(now-this.brake.at));
    const order={telegraph:0,rudder:remaining>0&&Math.abs(start.speed_knots)>=1?this.brake.rudder:0};
    return {reason:'terminal_braking',order,certificate:{goal,approachFrom:this.approachFrom,rudder:this.brake.rudder,
      initialCommit:this.brake.at===now && start.speed_knots>1,remainingHold:remaining,pending:context.pending_navigation||null,issuedAt:now,sourceSequence:sequence,worstPredictedErrorKm:this.brake.worst}};
  }
}
module.exports={TerminalArrival};
