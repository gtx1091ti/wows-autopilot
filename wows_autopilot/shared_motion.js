/* WP2: numerical port of ShipMotionModel.advance + propulsion.advance.
   All ship/loadout coefficients come from the Python-exported candidate bundle.
   No IO, game control, future observations, or fitted constants live here. */
'use strict';
const clone=x=>structuredClone(x);
const freeze=x=>{if(x&&typeof x==='object'){Object.values(x).forEach(freeze);Object.freeze(x);}return x;};
const clamp=(x,a,b)=>Math.max(a,Math.min(b,x));
const rad=x=>x*Math.PI/180,deg=x=>x*180/Math.PI,wrap=x=>(x%360+360)%360;
const signedPow=(x,p)=>Math.sign(x)*Math.abs(x)**p;

function createDynamics(bundle){
  if(bundle?.schema!==1||!bundle.parameters?.propulsion||!bundle.kinematics)throw Error('shared motion bundle required');
  const data=freeze(clone(bundle)),p=data.parameters,k=data.kinematics,e=p.propulsion;
  if(data.after_boost?.after_boost)throw Error('nested boost schedule');
  const post=data.after_boost?createDynamics(data.after_boost):null;
  const get=(name,fallback)=>k[name]===undefined?fallback:k[name];
  // This instance owns a frozen profile. Resolve optional parameters once.
  const baseCompensation=get('cruise_turn_compensation',null),brakingFraction=get('braking_turn_drag_fraction',1);
  const scale=get('km_per_second_per_knot',p.km_per_second_per_knot);
  const normalRadius=get('turning_radius_km',p.turning_radius_km),yawTau=get('yaw_tau_s',p.yaw_tau);
  const normalSpeed=get('normalization_speed_knots',p.equilibrium_knots.at(-1));
  const rudderExponent=get('rudder_exponent_at_full_speed',p.rudder_exponent);
  const lowSpeedExponent=get('additional_low_speed_exponent',0);
  const courseLag=get('course_lag_s',p.course_lag_seconds);
  const fullLoss=get('full_ahead_turn_drag_loss',k.turn_drag_loss);
  const decay=tau=>{
    const quarter=Math.exp(-.25/tau),half=Math.exp(-.5/tau);
    return dt=>dt===.25?quarter:dt===.5?half:Math.exp(-dt/tau);
  };
  const yawDecay=decay(yawTau),dragDecay=decay(k.turn_drag_tau_s),slipDecay=decay(k.course_slip_tau_s);
  function propulsion(s,gear,duration,multiplier){
    let speed=s.speed_knots,power=s.engine_power,down=s.engine_downshift;
    let cruising=gear===s.engine_previous_gear?s.engine_cruising:false;
    const limit=gear>=0?gear/4*e.max_forward:-e.max_reverse;
    if(gear<s.engine_previous_gear&&gear>0)down=!k.downshift_from_speed||speed>=limit;
    else if(gear>s.engine_previous_gear)down=false;
    let rebuilding=k.preserve_power_reversal===true && (gear===s.engine_previous_gear
      ? s.engine_rebuilding===true : s.engine_previous_gear>0&&s.engine_previous_gear<gear&&gear<4&&power<0);
    const compensation=k.turn_drag_gear_cap&&gear>0&&baseCompensation!==null?0:baseCompensation;
    let release=down&&gear>0&&gear<4&&compensation!==null?k.brake_release_fraction:0;
    const balance=rebuilding||release?e.power_forward*(gear/4)**2:0;
    let remaining=duration;
    while(remaining>1e-10){
      const dt=Math.min(.01,remaining);let direction=0;
      const braking=release&&power<0;
      if(braking&&speed<=limit){
        const opposing=-power/(e.power_reverse*release);
        const steady=balance*(1+compensation*(1-(gear/4)**2)*(multiplier-1));
        power=Math.min(e.power_forward,steady)/(1+opposing**4);
        rebuilding=true;cruising=true;release=0;
      }else if(rebuilding&&!cruising&&power>=balance)rebuilding=false;
      if(compensation!==null&&gear!==0&&!rebuilding&&!braking&&Math.abs(speed-limit)<.06)cruising=true;
      let cap=e.power_forward*(down?(gear/4)**2:1);
      if(compensation!==null&&cruising&&gear>0){const f=gear/4;cap=Math.min(e.power_forward,e.power_forward*f*f*(1+compensation*(1-f*f)*(multiplier-1)));}
      const holding=compensation!==null&&cruising&&gear!==0;
      if(holding&&rebuilding){
        const recovery=Math.max(e.spool_reverse,e.spool_forward*(gear/4));
        power=Math.min(power+dt*e.power_forward/recovery,cap);
        if(power>=cap)rebuilding=false;
      }else if(holding)power=gear>0?cap:-e.power_reverse;
      else if(limit>speed||(rebuilding&&limit===speed)){power=Math.min(Math.max(power,0)+dt*e.power_forward/e.spool_forward,cap);direction=1;}
      else if(limit<speed){power=Math.max(Math.min(power,0)-dt*e.power_reverse/e.spool_reverse,-e.power_reverse);direction=-1;}
      else power=speed>=0?(compensation!==null&&cruising?cap:e.power_forward*(gear/4)**2):-e.power_reverse;
      let drag=-speed*Math.abs(speed)/(speed>0?e.max_forward**2:e.max_reverse**2)*(speed>0?e.power_forward:e.power_reverse);
      if(speed>0)drag*=1+(multiplier-1)*(power*speed<0?brakingFraction:1);
      let acceleration=(power+drag)*(multiplier>1||holding?1:Math.abs(direction));
      if(!holding&&speed>=0&&speed<e.boost_limit_forward&&power>0)acceleration=e.power_forward*e.boost_forward+drag;
      else if(!holding&&speed<=0&&speed>-e.boost_limit_reverse&&power<0)acceleration=-e.power_reverse*e.boost_reverse+drag;
      let next=speed+dt*acceleration;
      if(((limit<next&&direction===1)||(limit>next&&direction===-1))&&power*next>0)next=limit;
      if((k.allow_turn_cruise_snap!==false||!holding||multiplier<=1)&&Math.abs(next-limit)<.055&&Math.abs(acceleration)<.25){
        const needsBalance=k.require_balanced_cruise_snap===true&&holding&&gear>0&&multiplier>1;
        if(!needsBalance||Math.abs(e.max_forward*Math.sqrt(power/(e.power_forward*multiplier))-limit)<.055)next=limit;
      }
      if(holding&&!rebuilding&&speed===next)break; // fixed point of this call's constant drag and gear
      speed=next;remaining-=dt;
    }
    return {speed_knots:speed,engine_power:power,engine_previous_gear:gear,engine_downshift:down,engine_cruising:cruising,engine_rebuilding:rebuilding&&(cruising||power<balance)};
  }
  const shape=k.fleet_response;
  function hullGain(speed,rudder){
    const u=Math.min(1.6,Math.abs(speed)/shape.reference_speed);
    const gain=Math.min(1,u/.60)**shape.low_power*(shape.peak-shape.drop/(1+Math.exp((.785-u)*20)));
    const amount=1/(1+Math.exp((.69-u)*19));
    const force=1-(shape.transient||0)*(.0802*(1-Math.abs(rudder))+.0461/(1+Math.exp((.81-u)*20)));
    return gain*(1+(1-Math.abs(rudder))*(shape.partial_gain+.13*amount))*force;
  }
  function yawRateLimit(speed){
    let rate=deg(speed*scale/normalRadius);
    if(shape)rate*=hullGain(speed,1);
    if(k.yaw_gain_saturation_knots)rate*=Math.min(1,Math.abs(speed)/k.yaw_gain_saturation_knots)**k.low_speed_yaw_power;
    return Math.abs(rate);
  }
  const width2=(k.regularized_turn_drag||0)**2;
  const dragExponent=k.turn_drag_exponent, slope=(dragExponent+width2)/(1+width2);
  function turnDragTarget(r,v){
    const legacy=r**dragExponent;
    if(!width2||v<=.75||r===0||r===1)return legacy;
    const smooth=r*((1+width2)/(r*r+width2))**((1-dragExponent)*.5)*(1+slope*r*r*(1-r));
    return legacy+Math.min(1,(v-.75)/.15)*(smooth-legacy);
  }
  function integrate(s,c,dt,platform=null){
    if(!Number.isFinite(dt)||dt<=0||dt>1||![-1,0,1,2,3,4].includes(c.telegraph)||![-2,-1,0,1,2].includes(c.rudder))throw Error('bounded shared motion step required');
    if(!Number.isFinite(s.engine_power))throw Error('initialized engine state required');
    let remain=s.boost_remaining_s;
    if(post && remain!=null){
      if(!Number.isFinite(remain)||remain<0)throw Error('invalid boost integration interval');
      if(remain<=dt){
        if(remain===0)return post.integrate(s,c,dt,platform);
        const mid=integrate({...s,boost_remaining_s:null},c,remain,platform);
        const field=mid.engine_power>=0?'power_forward':'power_reverse';
        mid.engine_power*=post.parameters.propulsion[field]/e[field];
        mid.boost_remaining_s=0;
        return dt-remain>1e-9?post.integrate(mid,c,dt-remain,platform):mid;
      }
      remain-=dt;
    }
    const r=s.rudder_fraction+clamp(c.rudder/2-s.rudder_fraction,-p.rudder_rate_per_second*dt,p.rudder_rate_per_second*dt);
    let turnDrag=s.turn_drag_fraction,multiplier=1/(1-p.full_rudder_speed_loss*Math.abs(r))**2;
    if(k.turn_drag_tau_s){
      const amount=Math.min(1,Math.abs((s.rudder_fraction+r)*.5));
      const target=width2?turnDragTarget(amount,Math.abs(s.speed_knots)/e.max_forward):amount**dragExponent;
      turnDrag=target+(s.turn_drag_fraction-target)*dragDecay(dt);
      const loss=c.telegraph===4?fullLoss:k.turn_drag_loss;
      const retention=1-loss*(s.turn_drag_fraction+turnDrag)*.5;
      multiplier=k.turn_drag_gear_cap&&c.telegraph>0?Math.max(1,(c.telegraph/4)/retention)**2:1/retention**2;
    }
    const next=propulsion(s,c.telegraph,dt,multiplier),rudder=(s.rudder_fraction+r)*.5;
    const alternate=platform!==null&&c.telegraph===platform[0]&&Math.abs(c.rudder)===2;
    if(alternate){
      const target=platform[1],tau=s.speed_knots<target?p.acceleration_tau:p.braking_tau;
      const converged=target+(s.speed_knots-target)*Math.exp(-dt/tau);
      next.speed_knots+=Math.abs(rudder)*(converged-next.speed_knots);
    }
    const speed=(s.speed_knots+next.speed_knots)*.5;
    const exponent=rudderExponent+lowSpeedExponent*(1-Math.min(Math.abs(speed)/normalSpeed,1));
    const radius=alternate?platform[2]:normalRadius;
    let targetYaw=deg(speed*scale/radius)*signedPow(rudder,exponent);
    let driftLimit;
    if(shape){
      targetYaw*=hullGain(speed,rudder);
      const u=Math.min(1.6,Math.abs(speed)/shape.reference_speed);
      const full=shape.drift_deg/(1+Math.exp((shape.drift_center-u)*shape.drift_slope))+3.065104*u**1.016968;
      driftLimit=full*Math.min(1,u/.25)*(1+.0284*(shape.transient||0));
      if(shape.transient){
        const transient=clamp(rudder-s.course_slip_deg/Math.max(deg(.05),driftLimit),-.6,.6);
        targetYaw+=deg(speed*scale/radius)*shape.feedback*transient*Math.min(1,u/.68);
      }
    }
    if(k.yaw_gain_saturation_knots)targetYaw*=Math.min(1,Math.abs(speed)/k.yaw_gain_saturation_knots)**k.low_speed_yaw_power;
    const yaw=targetYaw+(s.yaw_rate_deg_s-targetYaw)*yawDecay(dt),average=(s.yaw_rate_deg_s+yaw)*.5;
    let slip=average*courseLag,nextSlip=slip;
    if(k.course_slip_tau_s){
      let desired;
      if(shape){
        desired=driftLimit*rudder;
      }else{
        const lag=k.course_lag_base_s+k.course_lag_at_30kn_s*(Math.abs(speed)/30)**k.course_lag_speed_power;
        desired=average*lag;
      }
      nextSlip=desired+(s.course_slip_deg-desired)*slipDecay(dt);slip=(s.course_slip_deg+nextSlip)*.5;
    }
    const course=s.heading_deg+average*dt*.5-slip,travel=speed*scale*dt;
    return {speed_knots:next.speed_knots,engine_power:next.engine_power,
      engine_previous_gear:next.engine_previous_gear,engine_downshift:next.engine_downshift,
      engine_cruising:next.engine_cruising,engine_rebuilding:next.engine_rebuilding,x:s.x+Math.sin(rad(course))*travel,north:s.north+Math.cos(rad(course))*travel,
      heading_deg:wrap(s.heading_deg+average*dt),rudder_fraction:r,yaw_rate_deg_s:yaw,course_slip_deg:nextSlip,turn_drag_fraction:turnDrag,
      boost_remaining_s:remain};
  }
  // Public callers retain observation metadata. Board rollouts copy metadata
  // from their own pose representation, so skip copying the native pose twice.
  function advance(s,c,dt,platform=null){return {...s,...integrate(s,c,dt,platform)};}
  return {advance,integrate,yawRateLimit,engineStep:propulsion,parameters:p,kinematics:k,identity:data.identity};
}

module.exports={createDynamics};
