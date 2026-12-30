/* Same offline equations as helm_response.py. Python exports the accepted
 * hull, effective loadout, fitted coefficients, and (optional) boost expiry. */
'use strict';
const {createDynamics} = require('../../wows_autopilot/shared_motion.js');

function createHelmResponse(bundle) {
  const {base, response: fit, identity} = structuredClone(bundle);
  if (identity?.basis !== 'experimental_helm' || identity.live_verified !== false ||
      fit?.schema !== 1 || fit.torque?.length !== 9 || fit.lateral?.length !== 14 ||
      fit.resistance?.length !== 9 || !(fit.step > 0 && fit.step <= .05) ||
      base.kinematics.fleet_response?.reference_speed !== fit.reference ||
      identity.configuration_sha256 !== base.identity.configuration_sha256)
    throw Error('qualified offline helm bundle required');
  const [A,B,C,D,E,F,G,H,J] = fit.resistance;
  const [force,width,power,quadratic,linear,attack,drift,centre,inflow] = fit.torque;
  const [a,b,c,d,e,f,g,h,i,j,k,l,m,n] = fit.lateral;
  const {abs,min,max,sqrt,sin,cos,PI} = Math;
  function extraDrag(speed, helm, slip, yaw) {
    const u=max(.18,speed/fit.reference),s=slip/30,w=yaw/8,incidence=helm-s;
    const work = A*abs(s)+(B+D*u)*s*s+(C+G*abs(helm))*helm*w/u+
      (E*abs(incidence)+F*u)*s*incidence+(H+J*u)*w*w;
    return max(0,min(1,work));
  }
  function slipRate(u, slip, yaw, helm, slew) {
    const s=max(-1.1,min(1.1,slip/20)), r=abs(helm), drift=abs(s), attack=1.5*helm-s, flow=max(.16,u);
    const damping=a/flow+b*s*s*u+c*drift*r+g*r+j*drift*u;
    const load=d*attack*abs(attack)*drift+e*helm*u+h*slew+
      yaw*(f*u/8+i/(8*flow)+k+l*drift+m*u*u+n*abs(attack));
    const rate=yaw-(slip/20)*damping-load*(u/flow);
    const opposing=min(1,max(0,-8*s*helm));
    return rate+opposing*(yaw-slip*max(.75,.74/flow)-rate);
  }
  function rotation(speed, slip, yaw, helm, slew, dt) {
    const u=min(1.4,speed/fit.reference),mid=slip+.5*dt*slipRate(u,slip,yaw,helm,slew);
    let flowSlip=max(-22,min(22,mid));
    flowSlip*=1-min(1,max(0,-helm*flowSlip*.4-1));
    const incidence=sin((30*helm-flowSlip)*PI/180),r=abs(helm);
    const load=((r+centre)/(r+width))**1.5;
    const gain=max(.03,1+attack*abs(incidence)+drift*abs(flowSlip/30)+inflow*(u-1)*r);
    const torque=quadratic*force*u**power*incidence*load*gain;
    const driven=yaw+dt*.5*torque,damp=1+dt*.5*linear;
    const mean=2*driven/(damp+sqrt(damp*damp+2*dt*quadratic*abs(driven)));
    return [2*mean-yaw,slip+dt*slipRate(u,mid,mean,helm,slew)];
  }
  function assemble(data) {
    const normal=createDynamics(data),p=normal.parameters;
    const after=data.after_boost ? assemble(data.after_boost) : null;
    function step(s, c, dt) {
      const v=s.speed_knots,w=s.yaw_rate_deg_s,d=s.course_slip_deg;
      if (v<0 || (v===0 && c.telegraph<0))
        return normal.advance({...s,boost_remaining_s:null},c,dt);
      const limit=p.rudder_rate_per_second*dt;
      const change=max(-limit,min(limit,c.rudder/2-s.rudder_fraction));
      const helm=s.rudder_fraction+.5*change;
      const cruise=s.engine_cruising || (c.telegraph===4 && s.engine_previous_gear===4 &&
        v>p.propulsion.max_forward && s.engine_power>0);
      const engine=normal.engineStep({...s,engine_cruising:cruise},c.telegraph,dt,1+extraDrag(v,helm,d,w));
      if (engine.speed_knots<0) return normal.advance({...s,boost_remaining_s:null},c,dt);
      const speed=(v+engine.speed_knots)*.5;
      const [yaw,slip]=rotation(speed,d,w,helm,change/dt,dt);
      const turn=.5*(yaw+w)*dt,course=(s.heading_deg+.5*(turn-d-slip))*PI/180;
      const travel=speed*p.km_per_second_per_knot*dt;
      return {...s,...engine,x:s.x+sin(course)*travel,north:s.north+cos(course)*travel,
        heading_deg:((s.heading_deg+turn)%360+360)%360,rudder_fraction:s.rudder_fraction+change,
        yaw_rate_deg_s:yaw,course_slip_deg:slip};
    }
    function advance(s,c,dt) {
      if (!(dt>0 && dt<=1) || ![-1,0,1,2,3,4].includes(c.telegraph) ||
          ![-2,-1,0,1,2].includes(c.rudder) || abs(s.rudder_fraction)>1.000001 ||
          ![s.x,s.north,s.speed_knots,s.rudder_fraction,s.heading_deg,s.engine_power,
            s.course_slip_deg,s.yaw_rate_deg_s].every(Number.isFinite))
        throw Error('valid bounded helm prediction required');
      let left=s.boost_remaining_s;
      if (left!=null && after) {
        if (!Number.isFinite(left) || left<0) throw Error('invalid boost countdown');
        if (left===0) return after.advance(s,c,dt);
        if (left<=dt) {
          const mid=advance({...s,boost_remaining_s:null},c,left);
          const field=mid.engine_power>=0 ? 'power_forward' : 'power_reverse';
          mid.engine_power*=after.parameters.propulsion[field]/p.propulsion[field];
          mid.boost_remaining_s=0;
          return dt-left>1e-9 ? after.advance(mid,c,dt-left) : mid;
        }
        left-=dt;
      }
      const count=max(1,Math.ceil(dt/fit.step-1e-10));
      for(let ix=0;ix<count;ix++) s=step(s,c,dt/count);
      return {...s,boost_remaining_s:left};
    }
    return {parameters:p,advance};
  }
  return {...assemble(base),identity};
}
module.exports={createHelmResponse};
