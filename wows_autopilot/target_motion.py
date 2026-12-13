"""Causal motion estimates from structured map positions; no camera or OCR inputs."""
from dataclasses import dataclass
from collections import deque
from math import atan2,sin,cos,hypot,pi,radians,isfinite

MODELS=('constant_velocity','constant_acceleration','constant_turn','accelerating_turn')

def slope(rows,index):
    t=sum(r[0] for r in rows)/len(rows);v=sum(r[index] for r in rows)/len(rows)
    denominator=sum((r[0]-t)**2 for r in rows)
    return sum((r[0]-t)*(r[index]-v) for r in rows)/denominator if denominator>1e-12 else 0.

@dataclass(frozen=True)
class MotionEstimate:
    context: tuple
    target_id: int
    source_frame: int
    observed_at: float
    position_km: tuple
    velocity_km_s: tuple
    acceleration_km_s2: tuple | None
    heading_radians: float | None
    turn_rate_rad_s: float | None
    fit_span_seconds: float
    sample_count: int
    selected_model: str
    model_scores_m: dict
    steady_velocity_km_s: tuple | None=None

    def velocity_for(self,model=None):
        model=model or self.selected_model
        if model in ('constant_velocity','constant_turn') and self.steady_velocity_km_s is not None:
            return self.steady_velocity_km_s
        return self.velocity_km_s

    @property
    def coordinated_turn_radius_km(self):
        speed=hypot(*self.velocity_for())
        if self.turn_rate_rad_s is None or abs(self.turn_rate_rad_s)<1e-5 or speed<1e-5:return None
        return speed/abs(self.turn_rate_rad_s)

    def displacement(self,seconds,model=None):
        if not isfinite(seconds) or seconds<0:raise ValueError('nonnegative prediction horizon required')
        model=model or self.selected_model
        if model not in MODELS:raise ValueError('unknown motion model')
        vx,vz=self.velocity_for(model)
        if model=='constant_velocity':return vx*seconds,vz*seconds
        if model=='constant_acceleration':
            if self.acceleration_km_s2 is None:raise ValueError('acceleration unavailable')
            ax,az=self.acceleration_km_s2
            return vx*seconds+.5*ax*seconds**2,vz*seconds+.5*az*seconds**2
        if self.turn_rate_rad_s is None:raise ValueError('turn rate unavailable')
        speed=hypot(vx,vz);omega=self.turn_rate_rad_s;course=atan2(vx,vz)
        acceleration=0.
        if model=='accelerating_turn':
            if self.acceleration_km_s2 is None:raise ValueError('acceleration unavailable')
            if speed>1e-8:acceleration=(vx*self.acceleration_km_s2[0]+vz*self.acceleration_km_s2[1])/speed
        # Tangential acceleration only; turning already accounts for centripetal change.
        t=min(seconds,-speed/acceleration) if acceleration<0 else seconds
        if abs(omega)<1e-5:
            distance=speed*t+.5*acceleration*t*t
            return distance*sin(course),distance*cos(course)
        end=course+omega*t
        x=speed*(cos(course)-cos(end))/omega+acceleration*(-t*cos(end)/omega+(sin(end)-sin(course))/omega**2)
        z=speed*(sin(end)-sin(course))/omega+acceleration*(t*sin(end)/omega+(cos(end)-cos(course))/omega**2)
        return x,z

    def at(self,seconds,model=None):
        dx,dz=self.displacement(seconds,model)
        return self.position_km[0]+dx,self.position_km[1]+dz

    def heading_at(self,seconds):
        if self.heading_radians is None:return None
        return self.heading_radians+(self.turn_rate_rad_s or 0)*seconds


class TargetMotionEstimator:
    def __init__(self,window_seconds=4,max_gap=2,*,stable_constant_velocity=False,scoring_horizon=2):
        if not isfinite(scoring_horizon) or not 1<=scoring_horizon<=10:raise ValueError('invalid motion scoring horizon')
        self.window=window_seconds;self.max_gap=max_gap;self.context=None;self.tracks={};self.pending={};self.scores={};self.sequence=None
        self.stable_constant_velocity=stable_constant_velocity;self.scoring_horizon=scoring_horizon

    def update(self,world):
        context=(world.source_session,world.battle_serial,world.map_name,world.mode)
        if context!=self.context:
            self.context=context;self.tracks={};self.pending={};self.scores={};self.sequence=None
        if self.sequence is not None and world.sequence<=self.sequence:raise ValueError('motion observation must advance')
        self.sequence=world.sequence
        own=next((s for s in world.ships if s.own),None)
        current={s.entity_id:s for s in world.ships if own and s.team_id!=own.team_id and s.alive and s.map_xy and s.metric_xz_km is not None}
        for store in (self.tracks,self.pending,self.scores):
            for identity in list(store):
                if identity not in current:del store[identity]
        if not world.map_width_km or not world.map_height_km:return {}
        estimates={}
        for identity,ship in current.items():
            rows=self.tracks.setdefault(identity,deque());clock=world.game_clock
            if rows and not 0<clock-rows[-1][0]<=self.max_gap:
                rows.clear();self.pending.pop(identity,None);self.scores.pop(identity,None)
            # Velocity uses a fixed map origin. Differencing moving own-ship
            # anchors would mix asynchronous own/world UI updates into enemy motion.
            position=(ship.map_xy[0],-ship.map_xy[1])
            yaw=radians(ship.heading_degrees) if ship.heading_degrees is not None else None
            if yaw is not None and rows and rows[-1][3] is not None:yaw=rows[-1][3]+(yaw-rows[-1][3]+pi)%(2*pi)-pi
            rows.append((clock,*position,yaw))
            while rows and clock-rows[0][0]>self.window:rows.popleft()
            old=self.pending.setdefault(identity,deque());scores=self.scores.setdefault(identity,{})
            while old and clock-old[0][0]>=self.scoring_horizon:
                stamp,p0,estimate,dimensions=old.popleft();dt=clock-stamp
                if dt>self.scoring_horizon+self.max_gap:continue
                for model in MODELS:
                    try:dx,dz=estimate.displacement(dt,model)
                    except ValueError:continue
                    error=hypot(dx-(position[0]-p0[0])*dimensions[0],dz-(position[1]-p0[1])*dimensions[1])*1000
                    prior,count=scores.get(model,(error,0));scores[model]=(.8*prior+.2*error,count+1)
            if len(rows)<4 or clock-rows[0][0]<1:continue
            history=[(r[0],r[1]*world.map_width_km,r[2]*world.map_height_km,r[3]) for r in rows]
            velocity=(slope(history,1),slope(history,2));regression_velocity=velocity;acceleration=None
            if len(rows)>=6:
                midpoint=len(history)//2;left,right=history[:midpoint],history[midpoint:]
                gap=sum(r[0] for r in right)/len(right)-sum(r[0] for r in left)/len(left)
                acceleration=tuple((slope(right,i)-slope(left,i))/gap for i in (1,2))
                # Regression velocity belongs near the window midpoint; advance
                # it to the current observation with the estimated acceleration.
                age=clock-sum(r[0] for r in history)/len(history)
                velocity=tuple(velocity[i]+acceleration[i]*age for i in (0,1))
            yaw_rows=[r for r in history if r[3] is not None]
            omega=slope(yaw_rows,3) if len(yaw_rows)>=4 else None
            steady_velocity=None
            if self.stable_constant_velocity:
                # A constant-speed hypothesis must not inherit noisy tangential
                # acceleration obtained by differencing two short regressions.
                # Rotate the fitted velocity from its mean epoch to the current
                # epoch using observed yaw rate; retain CA velocity separately.
                angle=(omega or 0)*(clock-sum(r[0] for r in history)/len(history))
                vx,vz=regression_velocity
                steady_velocity=(vx*cos(angle)+vz*sin(angle),-vx*sin(angle)+vz*cos(angle))
            selected='constant_velocity';eligible={m:v for m,(v,n) in scores.items() if n>=8}
            if self.stable_constant_velocity:
                # This experimental profile evaluates only the two smoothed
                # candidates. Raw acceleration remains observable but is not a
                # validated alternative to a stable constant-speed fit yet.
                eligible={m:v for m,v in eligible.items() if m in ('constant_velocity','constant_turn')}
            if selected in eligible:
                best=min(eligible,key=eligible.get)
                if eligible[best]+3<eligible[selected]:selected=best
            if selected in ('constant_acceleration','accelerating_turn') and acceleration is None:selected='constant_velocity'
            if selected in ('constant_turn','accelerating_turn') and omega is None:selected='constant_velocity'
            estimate=MotionEstimate(context,identity,world.sequence,clock,ship.metric_xz_km,velocity,acceleration,yaw,omega,
                clock-history[0][0],len(history),selected,{m:round(v,4) for m,(v,n) in scores.items()},steady_velocity)
            old.append((clock,position,estimate,(world.map_width_km,world.map_height_km)));estimates[identity]=estimate
        return estimates
