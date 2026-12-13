'use strict';
const {alternative}=require('./platform_safety.js');

// Same neutral braking program and settling criteria as braking_trajectory.
// Positions are in km, heading in degrees and speed in game knots.
function projectNeutralStop(model,start,current,program,{firstPulse=.12,pulsePeriod=.5,timeFactor=1}={}){
  let state=start,control={...current},elapsed=0,nextPulse=firstPulse;
  while(elapsed<90-1e-9){
    const rudder=elapsed<program.hold&&Math.abs(state.speed_knots)>=1?program.rudder:0;
    if(elapsed>=nextPulse-1e-9){
      if(control.telegraph!==0)control={...control,telegraph:control.telegraph-Math.sign(control.telegraph)};
      else if(control.rudder!==rudder)control={...control,rudder:control.rudder+Math.sign(rudder-control.rudder)};
      nextPulse=elapsed+pulsePeriod;
    }
    let dt=Math.min(.5,90-elapsed,nextPulse-elapsed);
    if(elapsed<program.hold&&program.hold<elapsed+dt)dt=program.hold-elapsed;
    const previous=state;
    state=model.advance(previous,control,dt/timeFactor);
    if(timeFactor!==1){
      // Test slower response at actual travel speed. The controller clock and
      // pulse schedule stay in real seconds.
      state.x=previous.x+(state.x-previous.x)*timeFactor;
      state.north=previous.north+(state.north-previous.north)*timeFactor;
    }
    elapsed+=dt;
    if(control.telegraph===0&&control.rudder===0&&Math.abs(state.speed_knots)<.05&&
       Math.abs(state.rudder_fraction)<.025&&Math.abs(state.yaw_rate_deg_s)<.12){
      return {stopped:true,elapsed,state};
    }
  }
  return {stopped:false,elapsed,state};
}

// The terminal gate has at most one in-flight pulse. Acknowledgement of a
// previously submitted rudder command can arrive after the hold has ended.
// receipt: a pulse already submitted but not acknowledged ({axis,value,age_s}).
// It lands at its expected time in each ACK branch and blocks the next pulse.
function projectAcknowledgedStop(model,start,current,program,ackDelay,timeFactor,reference=null,receipt=null){
  let state=start,controls=current,pending=null,lastSent=-10;
  if(receipt){
    pending={at:Math.max(0,ackDelay-receipt.age_s),controls:{...controls,[receipt.axis]:receipt.value}};
    lastSent=-receipt.age_s;
  }
  for(let tick=0;tick<=320;tick++){
    const t=tick*.25;
    if(pending&&t>=pending.at){controls=pending.controls;pending=null;}
    if(tick%2===0){
      const rudder=t<program.hold&&Math.abs(state.speed_knots)>=1?program.rudder:0;
      const axis=controls.telegraph!==0?'telegraph':controls.rudder!==rudder?'rudder':null;
      if(!pending&&axis&&t-lastSent>=.25){
        const target=axis==='telegraph'?0:rudder;
        pending={at:t+ackDelay,controls:{...controls,[axis]:controls[axis]+Math.sign(target-controls[axis])}};
        lastSent=t;
      }
      if(!pending&&!controls.telegraph&&!controls.rudder&&Math.abs(state.speed_knots)<.05&&
         Math.abs(state.rudder_fraction)<.025&&Math.abs(state.yaw_rate_deg_s)<.12)return {state,stopped:true,elapsed:t};
    }
    const previous=state;
    state=model.advance(state,controls,.25/timeFactor,reference===null?null:alternative(controls,reference));
    state.x=previous.x+(state.x-previous.x)*timeFactor;
    state.north=previous.north+(state.north-previous.north)*timeFactor;
  }
  return {state,stopped:false,elapsed:80};
}

function rankNeutralStops(model,start,current,goal,approachFrom=null,starts=[start],receipt=null){
  const dx=approachFrom?goal.x-approachFrom.x:0,dn=approachFrom?goal.n-approachFrom.n:0;
  const length=Math.hypot(dx,dn);
  const ux=length?dx/length:0,un=length?dn/length:0;
  let best=null;
  for(const rudder of [0,-1,1,-2,2])for(const hold of rudder===0?[0]:[4,8,12,16,20,24]){
    const program={rudder,hold};
    let worst=0,shortTargetError=0,farthestAlong=-Infinity;
    for(const initial of starts)for(const delay of [.5,1,2])for(const timeFactor of [1,1.04]){
      const platforms=starts.length>1 && current.telegraph>=2 && Math.abs(current.rudder)===2?[null,0,50]:[null];
      for(const reference of platforms){
      const p=projectAcknowledgedStop(model,initial,current,program,delay,timeFactor,reference,receipt);
      const error=p.stopped?Math.hypot(p.state.x-goal.x,p.state.north-goal.n):Infinity;
      worst=Math.max(worst,error);
      farthestAlong=Math.max(farthestAlong,(p.state.x-goal.x)*ux+(p.state.north-goal.n)*un);
      shortTargetError=Math.max(shortTargetError,Math.hypot(p.state.x-goal.x+.035*ux,p.state.north-goal.n+.035*un));
    }
    }
    const cost=length?shortTargetError+Math.max(0,farthestAlong):worst;
    if(!best||cost<best.cost)best={...program,worst,cost,farthestAlong};
  }
  return best;
}

// Is there room to use the requested cruise setting on the final straight
// leg and still brake? Simulate the ramp and the subsequent neutral stop.
function approachGear(model,start,current,requested,remaining){
  for(let gear=Math.max(1,requested);gear>1;gear--){
    let s=start,c={...current},travel=0;
    for(let t=0;t<90;t++){
      if(t%2===0&&c.telegraph!==gear)c={...c,telegraph:c.telegraph+Math.sign(gear-c.telegraph)};
      const next=model.advance(model.advance(s,c,.5),c,.5);
      travel+=Math.hypot(next.x-s.x,next.north-s.north);s=next;
      if(travel>=remaining)break;
      if(c.telegraph===gear&&s.speed_knots>=.9*model.parameters.equilibrium_knots[gear+1])break;
    }
    if(travel>=remaining)continue;
    const stop=projectAcknowledgedStop(model,s,c,{rudder:0,hold:0},2,1.04);
    if(stop.stopped&&travel+Math.hypot(stop.state.x-s.x,stop.state.north-s.north)<=remaining)return gear;
  }
  return 1;
}

// Forward-only turning onto the goal (Claude ruling 2026-12-08). Fast reverse is not
// allowed in transit, so a goal inside the turning circle on its own side cannot be
// captured by turning toward it: the ship orbits. captureTime simulates a held hard
// turn (ACK-paced, 2 s) and returns when the course first comes within 15 deg of the
// goal bearing, or Infinity if that does not happen within one full turn (360 deg).
// Gear 1 is not the tightest circle: rudder authority falls with speed.
function courseError(s,goal){
  const direction=Math.atan2(goal.x-s.x,goal.n-s.north)*180/Math.PI;
  const course=s.heading_deg-s.course_slip_deg+(s.speed_knots<0?180:0);
  return (direction-course+540)%360-180;
}
function captureTime(model,start,current,gear,goal,rudder){
  let s=start,c={...current},next=2,turned=0;
  for(let t=0;t<600&&Math.abs(turned)<360;t+=.5){
    if(t>=next){
      if(c.telegraph!==gear)c={...c,telegraph:c.telegraph+Math.sign(gear-c.telegraph)};
      else if(c.rudder!==rudder)c={...c,rudder:c.rudder+Math.sign(rudder-c.rudder)};
      next=t+2;
    }
    const n=model.advance(s,c,.5);turned+=(n.heading_deg-s.heading_deg+540)%360-180;s=n;
    if(Math.abs(courseError(s,goal))<15)return t+.5;
  }
  return Infinity;
}
function captures(model,start,current,gear,goal,rudder){return captureTime(model,start,current,gear,goal,rudder)<Infinity;}
function needsGoAround(model,start,current,gear,goal){
  const error=courseError(start,goal);
  return start.speed_knots>1&&Math.abs(error)>30&&!captures(model,start,current,gear,goal,error>0?2:-2);
}
// Off course by more than 30 deg: the (gear <= limit, hard rudder side) pair that
// brings the course onto the goal soonest. null when on course or nothing captures.
function turnOntoGoal(model,start,current,limit,goal){
  if(!(start.speed_knots>1)||Math.abs(courseError(start,goal))<=30)return null;
  let best=null;
  for(let gear=1;gear<=Math.max(1,limit);gear++)for(const rudder of [-2,2]){
    const t=captureTime(model,start,current,gear,goal,rudder);
    if(t<Infinity&&(!best||t<best.t))best={gear,rudder,t};
  }
  return best;
}
function steerForwardToGoal(model,start,current,gear,goal){
  const error=courseError(start,goal);
  if(needsGoAround(model,start,current,gear,goal)){
    const toward=error>0?2:-2;
    return captures(model,start,current,gear,goal,-toward)?-toward:0;
  }
  const speed=Math.max(Math.abs(start.speed_knots),1);
  const remaining=Math.hypot(goal.x-start.x,goal.n-start.north);
  const look=Math.max(6,Math.min(18,.45*remaining/(speed*model.parameters.km_per_second_per_knot)));
  let best=null;
  for(const rudder of [current.rudder,0,-1,1,-2,2]){
    let cost=0;
    for(const delay of [.5,2]){
      let s=start,c={...current},next=delay;
      for(let t=0;t<look;t+=.5){
        if(t>=next){
          if(c.telegraph!==gear)c={...c,telegraph:c.telegraph+Math.sign(gear-c.telegraph)};
          else if(c.rudder!==rudder)c={...c,rudder:c.rudder+Math.sign(rudder-c.rudder)};
          next=t+Math.max(delay,c.telegraph===gear?1:.5);
        }
        s=model.advance(s,c,.5);
      }
      const direction=Math.atan2(goal.x-s.x,goal.n-s.north)*180/Math.PI;
      const course=s.heading_deg-s.course_slip_deg+(s.speed_knots<0?180:0);
      const error=Math.abs((direction-course+540)%360-180);
      cost=Math.max(cost,error+2*Math.abs(s.yaw_rate_deg_s)+.1*Math.abs(rudder-current.rudder));
    }
    if(!best||cost<best.cost)best={rudder,cost};
  }
  return best.rudder;
}

module.exports={projectNeutralStop,rankNeutralStops,projectAcknowledgedStop,approachGear,steerForwardToGoal,captures,needsGoAround,courseError,captureTime,turnOntoGoal};
