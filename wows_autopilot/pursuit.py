"""WP10 / C2: pursuit of a moving target (offline local planner).

Every decision re-solves a straight-line intercept against the current constant-velocity
estimate of the target and steers for the aim point (lead pursuit). The turn itself is
chosen with the calibrated motion model: for each allowed gear and rudder magnitude
(half or full) the planner simulates the turn onto the lead heading, the speed recovery
after it, and then the straight run, and takes the candidate with the earliest predicted
arrival inside the requested range. Turning radius and turning speed loss are therefore
optimised together instead of always using full rudder.

Gears come from the caller; in terrain the WP8 escape schedule supplies the highest gear
that still keeps a complete escape. Nothing here sends inputs.
"""
from math import atan2,degrees,hypot,isfinite
from .control_rollout import Controls

DT=.5
INPUT_DELAY_S=.12
SETTLE_DEG=2.
SETTLE_YAW_DEG_S=.5
RECOVER_KNOTS=.5
TURN_HORIZON_S=90.
RECOVER_HORIZON_S=40.
MAX_INTERCEPT_S=3600.
TRIM_DEG=10.
FULL_RUDDER_YAW_PER_KNOT=3.947/30.   # steady full-rudder yaw at 30 kn (v8 model) per knot


def signed(angle):return (angle+180)%360-180


def target_at(target,t):
    return target['x']+target.get('vx',0.)*t,target['north']+target.get('vn',0.)*t


def bearing(ax,an,bx,bn):return degrees(atan2(bx-ax,bn-an))%360


def intercept(x,n,speed_kms,target,range_km,t0=0.):
    """Earliest t >= 0 with |target(t0+t) - own| <= range + speed*t (straight line, speed reached).

    Returns (t, heading to the aim point) or (None, None) when the target cannot be reached."""
    def gap(t):
        tx,tn=target_at(target,t0+t);return hypot(tx-x,tn-n)-range_km-speed_kms*t
    if gap(0.)<=0:
        tx,tn=target_at(target,t0);return 0.,bearing(x,n,tx,tn)
    hi=1.
    while gap(hi)>0:
        hi*=2
        if hi>MAX_INTERCEPT_S:return None,None
    lo=0.
    for _ in range(40):
        mid=(lo+hi)/2
        if gap(mid)>0:lo=mid
        else:hi=mid
    tx,tn=target_at(target,t0+hi);return hi,bearing(x,n,tx,tn)


def straight_line_lower_bound(state,target,range_km,speed_kms):
    """Instant top speed on the optimal straight line from the initial position (no turn, no acceleration)."""
    return intercept(state.x,state.north,speed_kms,target,range_km)[0]


class PursuitPlanner:
    def __init__(self,model,*,gears=(4,),rudders=(1,2)):
        self.model=model;self.gears=tuple(gears);self.rudders=tuple(rudders)
        k=model.kinematics or {}
        self.scale=k.get('km_per_second_per_knot',model.parameters.km_per_second_per_knot)
        self.yaw_tau=k.get('yaw_tau_s',model.parameters.yaw_tau)

    def speed_kms(self,gear):return self.model.parameters.equilibrium_knots[gear+1]*self.scale

    def coast_deg(self,state):
        """Heading change still to come if the rudder is centred now: yaw lag plus the slow
        rudder return (rudder fraction decays at the actuator rate; steady yaw scales with
        rudder fraction and speed, FULL_RUDDER_YAW_PER_KNOT measured at full rudder)."""
        rf=state.rudder_fraction;rate=max(self.model.parameters.rudder_rate_per_second,1e-6)
        return state.yaw_rate_deg_s*self.yaw_tau+FULL_RUDDER_YAW_PER_KNOT*abs(state.speed_knots)*rf*abs(rf)/(2*rate)

    def steer(self,state,gear,magnitude,target,range_km,t):
        """Lead-pursuit capture: rudder by the residual after the predicted coast; counter-steer
        when the coast would overshoot; half rudder for the last TRIM_DEG."""
        _,heading=intercept(state.x,state.north,self.speed_kms(gear),target,range_km,t)
        if heading is None:heading=bearing(state.x,state.north,*target_at(target,t))
        error=signed(heading-state.heading_deg)
        residual=error-self.coast_deg(state)
        if abs(residual)<=SETTLE_DEG:return 0,error
        m=magnitude if abs(residual)>TRIM_DEG else 1
        return (m if residual>0 else -m),error

    def predict(self,state,current,target,range_km,gear,magnitude,t0=0.):
        """Predicted time to be inside range: simulated turn + speed recovery + straight run."""
        s=state;applied=current;t=0.;next_input=INPUT_DELAY_S;phase='turn'
        while t<TURN_HORIZON_S+RECOVER_HORIZON_S:
            tx,tn=target_at(target,t0+t)
            if hypot(tx-s.x,tn-s.north)<=range_km:return t
            want,error=self.steer(s,gear,magnitude,target,range_km,t0+t)
            settled=abs(error)<=SETTLE_DEG and abs(s.yaw_rate_deg_s)<=SETTLE_YAW_DEG_S and applied.rudder==0
            recovered=abs(s.speed_knots-self.model.parameters.equilibrium_knots[gear+1])<=RECOVER_KNOTS
            if settled and (recovered or t>=TURN_HORIZON_S):
                rest,_=intercept(s.x,s.north,self.speed_kms(gear),target,range_km,t0+t)
                return None if rest is None else t+rest
            if t>=next_input-1e-9:
                applied=_one_step(applied,Controls(gear,want));next_input=t+DT
            dt=min(DT,next_input-t);s=self.model.advance(s,applied,dt);t+=dt
        rest,_=intercept(s.x,s.north,self.speed_kms(gear),target,range_km,t0+t)
        return None if rest is None else t+rest

    def decide(self,state,current,target,range_km,t0=0.):
        options=[]
        for gear in self.gears:
            for magnitude in self.rudders:
                eta=self.predict(state,current,target,range_km,gear,magnitude,t0)
                options.append({'gear':gear,'rudder_magnitude':magnitude,'eta_s':eta})
        valid=[o for o in options if o['eta_s'] is not None]
        best=min(valid,key=lambda o:(o['eta_s'],-o['gear'],o['rudder_magnitude'])) if valid else max(options,key=lambda o:(o['gear'],o['rudder_magnitude']))
        want,error=self.steer(state,best['gear'],best['rudder_magnitude'],target,range_km,t0)
        return {'desired':Controls(best['gear'],want),'heading_error_deg':error,'choice':best,'options':options,
                'execute':False,'target_model':'constant_velocity_estimate'}


def _one_step(applied,desired):
    """Feedback executor: one telegraph step first, otherwise one latched rudder step, per frame."""
    if applied.telegraph!=desired.telegraph:
        return Controls(applied.telegraph+(1 if desired.telegraph>applied.telegraph else -1),applied.rudder)
    if applied.rudder!=desired.rudder:
        return Controls(applied.telegraph,applied.rudder+(1 if desired.rudder>applied.rudder else -1))
    return applied


def run_pursuit(model,state,current,target,range_km,policy,*,decision_s=1.,limit_s=900.,clearance_at=None):
    """Closed-loop pursuit. `policy(state, current, t) -> Controls` is called every `decision_s`.

    Returns arrival time, the minimum speed after the first minute (no-stop check), groundings
    and the trace length. The target follows its constant-velocity track (truth = estimate)."""
    s=state;applied=current;t=0.;next_input=INPUT_DELAY_S;next_decision=0.;desired=current
    min_speed_after_start=float('inf');grounded=0;stops=0;was_stopped=False
    while t<limit_s:
        tx,tn=target_at(target,t)
        if hypot(tx-s.x,tn-s.north)<=range_km:
            return {'arrived':True,'time_s':t,'min_speed_after_60s':min_speed_after_start,'groundings':grounded,'stops':stops}
        if t>=next_decision-1e-9:desired=policy(s,applied,t);next_decision=t+decision_s
        if t>=next_input-1e-9:applied=_one_step(applied,desired);next_input=t+DT
        dt=min(DT,next_input-t,next_decision-t) or DT
        s=model.advance(s,applied,dt);t+=dt
        if t>60:min_speed_after_start=min(min_speed_after_start,s.speed_knots)
        stopped=abs(s.speed_knots)<1.
        if stopped and not was_stopped:stops+=1
        was_stopped=stopped
        if clearance_at is not None and clearance_at(t,s)<0:grounded+=1
    return {'arrived':False,'time_s':None,'min_speed_after_60s':min_speed_after_start,'groundings':grounded,'stops':stops}


def pure_pursuit_policy(planner,target,range_km,gear=4,magnitude=2):
    """Baseline: steer for the target's current position (no lead), fixed gear and full rudder,
    with the same residual capture rule as the planner."""
    def policy(s,current,t):
        tx,tn=target_at(target,t);error=signed(bearing(s.x,s.north,tx,tn)-s.heading_deg)
        residual=error-planner.coast_deg(s)
        if abs(residual)<=SETTLE_DEG:return Controls(gear,0)
        m=magnitude if abs(residual)>TRIM_DEG else 1
        return Controls(gear,m if residual>0 else -m)
    return policy


def lead_policy(planner,target,range_km,gear=4,magnitude=2):
    """Baseline: lead pursuit with a fixed gear and rudder magnitude (no joint optimisation)."""
    def policy(s,current,t):
        want,_=planner.steer(s,gear,magnitude,target,range_km,t);return Controls(gear,want)
    return policy


def joint_policy(planner,target,range_km):
    def policy(s,current,t):return planner.decide(s,current,target,range_km,t)['desired']
    return policy
