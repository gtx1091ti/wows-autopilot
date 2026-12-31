"""Causal metric motion from calibrated target references, independent of input.

The optional final-shot speed relaxation is an explicitly approximate net-motion
model. It does not identify throttle, engine power, actual rudder or boost state.
"""
from collections import deque
from math import atan2,cos,sin,hypot,pi,isfinite,isclose,exp,ceil
import numpy as np
from .longitudinal_evidence import assess_longitudinal_change
from .vessel_motion import integrate
from .tracked_lead import ready as contact_ready

SPEED_SCALE=.0026854


class MotionFitRejected(ValueError):
    """The observations do not support a physically admissible endpoint estimate."""


SHORT_WINDOW_S=2.
SHORT_MIN_SPAN_S=1.75  # at most one old, expired .25 s projection at the start
SHORT_MIN_SAMPLES=10
SHORT_MAX_GAP_S=.5
MAX_SHORT_CORRECTION_KM=.010
BRIEF_FLIGHT_S=1.


def short_motion_fit(rows,cap):
    """Cold-start fit using only calibrated observations inside the last two seconds.

    Estimate the direction of travel at the weighted centre of the observation
    interval. Rotate it to the current heading and estimate speed change along
    that direction separately from the acceleration caused by turning.
    """
    if len(rows)<SHORT_MIN_SAMPLES or not isfinite(cap) or cap<=0:return None
    t=np.array([p['game_clock']-rows[-1]['game_clock'] for p in rows])
    if not SHORT_MIN_SPAN_S<=-t[0]<=SHORT_WINDOW_S+1.e-8:return None
    gaps=np.diff(t)
    if np.any(gaps<=0) or np.max(gaps)>SHORT_MAX_GAP_S:return None
    xy=np.array([p['position_km'] for p in rows])
    yaw=np.unwrap([p['heading_radians'] for p in rows])
    if not (np.isfinite(xy).all() and np.isfinite(yaw).all() and np.isfinite(t).all()):return None
    z=t-t.mean()
    omega=float(z@yaw/(z@z))
    v=z@xy/(z@z);speed=float(np.linalg.norm(v))
    if speed>cap*1.1 or abs(omega)>.3:return None
    a=-omega*t.mean()
    direction=np.array([v[0]*cos(a)+v[1]*sin(a),v[1]*cos(a)-v[0]*sin(a)])
    design=np.column_stack((np.ones(len(t)),t,.5*t*t))
    coefs=np.linalg.lstsq(design,xy,rcond=None)[0]
    residual=float(np.sqrt(np.mean(np.sum((design@coefs-xy)**2,axis=1))))
    if residual>.010:return None
    # A short fit may resolve the current longitudinal speed without showing
    # a reliable trend. Evaluate those two questions separately.
    accel=float(coefs[2]@direction/max(speed,1.e-6))
    curvature_scale=float(np.sqrt(np.linalg.inv(design.T@design)[2,2]))
    se=curvature_scale*max(residual,.0003)
    weight=1/(1+(se/(1.5*SPEED_SCALE))**2)
    delta=min(3*SPEED_SCALE,max(-3*SPEED_SCALE,accel))*weight
    current_speed=max(0.,min(cap,speed-delta*t.mean()))
    # The bow can rotate before the centre trajectory bends. Estimate curvature
    # from transverse displacement, not a guessed rudder setting. Within a
    # two-second arc it is noisy: constrain the correction between the measured
    # track tangent and the yaw-only extrapolation, weighted by lateral fit error.
    lateral=np.array([v[1],-v[0]])/max(speed,1.e-10)
    observed_rate=float(coefs[2]@lateral)/max(.01,speed)
    lateral_error=float(np.std((xy-design@coefs)@lateral))
    rate_noise=curvature_scale*max(.00025,lateral_error)/max(.01,speed)
    confidence_weight=1/(1+(rate_noise/(pi/90))**2)
    fraction=min(1.,max(0.,observed_rate/omega)) if abs(omega)>.0001 else 1.
    correction=omega*t.mean()*(1-fraction)*confidence_weight
    course=atan2(v[0],v[1])+a+correction
    velocity=[float(current_speed*sin(course)),float(current_speed*cos(course))]
    # Smooth only the extrapolation origin. The current measurement remains
    # unchanged, including its timestamp and the original screen calibration.
    origin=coefs[0]-xy[-1]
    origin*=min(1.,MAX_SHORT_CORRECTION_KM/max(float(np.linalg.norm(origin)),1.e-12))
    # Require agreement across disjoint halves and a derivative well above
    # longitudinal fit noise. No throttle or rudder command is inferred.
    along=np.array([sin(course),cos(course)])
    longitudinal=xy@along
    early=t<=t.mean()
    before_count=int(early.sum())
    supported=False
    if min(before_count,len(t)-before_count)>=3 and abs(delta)>=.2*SPEED_SCALE:
        def slope(mask):
            u=t[mask]-t[mask].mean()
            return float(u@longitudinal[mask]/(u@u))
        difference=slope(~early)-slope(early)
        trend=float(coefs[2]@along)
        noise=curvature_scale*max(.0003,float(np.std((xy-design@coefs)@along)))
        supported=bool(difference*trend>0 and trend*delta>0 and abs(trend)>=3*noise)
    return dict(model_kind='short_turn_endpoint',observed_at=rows[-1]['game_clock'],
        sequence=rows[-1]['sequence'],position_km=rows[-1]['position_km'],
        velocity_km_s=velocity,heading_radians=rows[-1]['heading_radians'],
        observed_track_curvature_rad_s=observed_rate,course_correction_rad=float(correction),
        projection_origin_offset_km=origin.tolist(),
        turn_rate_rad_s=omega,turn_rate_supported=True,net_longitudinal_acceleration_km_s2=delta if supported else 0.,
        acceleration_evidence=dict(state='short_consistent_trend' if supported else 'short_history_endpoint_only',
            acceleration_supported=supported,
            endpoint_speed_correction_knots=float((current_speed-speed)/SPEED_SCALE)),
        history_span_s=float(-t[0]),fit_residual_game_m=residual*1000,speed_cap_km_s=cap,
        history_qualification=dict(sample_count=len(rows),maximum_gap_s=float(max(gaps)),
            final_minimum_span_s=SHORT_MIN_SPAN_S,maximum_window_s=SHORT_WINDOW_S,statistical_confidence_claimed=False),
        actual_controls_known=False,final_fire_eligible=True,weapon_release_authorized=False,
        source='recent calibrated observations; turn and longitudinal speed change estimated separately')


class StructuredTargetMotion:
    def __init__(self,max_speed_knots,*,sample_period=.2,high_rate=False,rolling_only=False):
        if rolling_only and not high_rate:raise ValueError('rolling two-second observation requires high-rate samples')
        self.rolling_only=rolling_only
        if not .12<=sample_period<=.5:raise ValueError('bounded sampling interval required')
        self.sample_period=sample_period
        self.high_rate=high_rate
        # Time, not a 48-sample cap, defines the two-second window.
        # A 30 Hz stream otherwise never reaches the 1.75 s minimum.
        self.recent=deque(maxlen=256)
        if not isfinite(max_speed_knots) or not 1<=max_speed_knots<=70:raise ValueError('ship-specific speed bound required')
        self.max_speed=max_speed_knots*SPEED_SCALE;self.context=None;self.unit=None;self.rows=deque();self.latest=None

    def update(self,measurement,heading_radians,*,context,sequence,native_unit_km):
        clock=measurement['observed_game_clock'];position=measurement['position_native'];target=measurement['target_ui_id']
        if (len(context)!=2 or type(sequence) is not int or len(position)!=3 or not 0<native_unit_km<=1 or
            not all(isfinite(v) for v in (clock,heading_radians,native_unit_km,*position))):raise ValueError('finite bound target measurement required')
        key=(*context,target)
        if key!=self.context or self.unit is None or not isclose(native_unit_km,self.unit,rel_tol=1e-6):
            self.context=key;self.unit=native_unit_km;self.rows.clear();self.recent.clear();self.latest=None
        if self.latest and (sequence<=self.latest['sequence'] or clock<=self.latest['game_clock']):raise ValueError('measurement must advance')
        if self.latest and clock-self.latest['game_clock']>1:
            self.rows.clear();self.recent.clear()
        if self.rows:heading_radians=self.rows[-1]['heading_radians']+(heading_radians-self.rows[-1]['heading_radians']+pi)%(2*pi)-pi
        self.latest={'sequence':sequence,'game_clock':clock,'position_km':(position[0]*native_unit_km,position[2]*native_unit_km),
                     'heading_radians':heading_radians}
        if self.high_rate:
            self.recent.append(self.latest)
            while self.recent and clock-self.recent[0]['game_clock']>SHORT_WINDOW_S:self.recent.popleft()
        # The longer acceleration fit keeps its independent decimation policy.
        if not self.rows or clock-self.rows[-1]['game_clock']>=self.sample_period-1e-9:self.rows.append(self.latest)
        horizon=SHORT_WINDOW_S if self.rolling_only else 5.2
        while self.rows and clock-self.rows[0]['game_clock']>horizon:self.rows.popleft()

    def estimate(self,now_game_clock,*,allow_preaim=False):
        """Return the full model, or an explicitly preaim-only early estimate.

        Initial placement does not need an acceleration fit. Its short linear
        estimate is never evidence for a final shot or for future turn commands.
        The default retains the original full-model readiness requirement.
        """
        if self.latest is None or not 0<=now_game_clock-self.latest['game_clock']<=.25:raise ValueError('target motion measurement expired')
        rows=list(self.rows)
        if self.high_rate and (not rows or rows[-1]['game_clock']-rows[0]['game_clock']<4.5):
            state=short_motion_fit(list(self.recent),self.max_speed)
            if state is not None:
                return dict(state,context=self.context[:2],target_id=self.context[2])
            if self.rolling_only:
                # Never bridge a gap by promoting older observations.
                return self._early_preaim(rows) if allow_preaim else None
        if len(rows)<10 or rows[-1]['game_clock']-rows[0]['game_clock']<2-1e-9:
            return self._early_preaim(rows) if allow_preaim else None
        return self._fit_endpoint(rows)

    def with_map_history(self,map_track,now,flight_time,projected_state):
        """Extend a fresh projected track using registered earlier observations of this ship."""
        if (self.rolling_only or not projected_state or projected_state.get('model_kind')!='full_quadratic_endpoint' or
                type(flight_time) not in (int,float) or not 0<flight_time<=20 or
                self.latest is None or map_track.latest is None or self.context!=map_track.context or
                not isclose(self.unit,map_track.unit,rel_tol=1e-6) or
                not 0<=now-self.latest['game_clock']<=.25 or not 0<=now-map_track.latest['game_clock']<=.75):return None
        projected=list(self.rows);mapped=list(map_track.rows)
        if len(projected)<3 or len(mapped)<10:return None
        first=projected[0]['game_clock'];end=projected[-1]['game_clock']
        history=[r for r in mapped if end-5.2<=r['game_clock']<first-.1]
        overlap=[r for r in mapped if first<=r['game_clock']<=end]
        if (not history or end-history[0]['game_clock']<4.5 or len(overlap)<3 or
                overlap[-1]['game_clock']-overlap[0]['game_clock']<.9):return None
        times=[r['game_clock'] for r in projected];positions=np.array([r['position_km'] for r in projected]);stamps=[r['game_clock'] for r in overlap]
        aligned=np.column_stack([np.interp(stamps,times,positions[:,i]) for i in (0,1)])
        offsets=aligned-np.array([r['position_km'] for r in overlap]);translation=np.median(offsets,axis=0)
        error=float(np.max(np.linalg.norm(offsets-translation,axis=1))*1000)
        observed_yaw=np.array([r['heading_radians'] for r in overlap])
        projected_yaw=np.interp(stamps,times,[r['heading_radians'] for r in projected]);yaw_error=np.abs((observed_yaw-projected_yaw+pi)%(2*pi)-pi)
        if error>10. or float(np.max(yaw_error))>.1:return None
        prefix=[dict(r,position_km=(r['position_km'][0]+translation[0],r['position_km'][1]+translation[1])) for r in history]
        merged=prefix+projected
        if len(merged)<10 or any(b['game_clock']-a['game_clock']>1. for a,b in zip(merged,merged[1:])):return None
        # Frame and projection counters are independent. Preserve their clocks
        # and use a local ordinal only for the fit's ordered-sample check.
        headings=np.unwrap([r['heading_radians'] for r in merged]);rows=[dict(r,sequence=i,heading_radians=float(headings[i])) for i,r in enumerate(merged)]
        try:state=self._fit_endpoint(rows)
        except ValueError:return None
        if not state['final_fire_eligible'] or state['fit_residual_game_m']>10.:return None
        independent=displacement(projected_state,flight_time,final=True)
        merged_forecast=displacement(state,flight_time,final=True)
        disagreement=1000*hypot(independent[0]-merged_forecast[0],independent[1]-merged_forecast[1])
        if disagreement>10.:return None
        state.update(source='calibrated projection endpoint with registered earlier visible map positions',
            map_history={'target_id':self.context[2],'source_frame':map_track.latest['sequence'],'projection_tick':self.latest['sequence'],
                'map_samples':len(history),'projection_samples':len(projected),'overlap_samples':len(overlap),
                'maximum_registration_residual_m':error,'projection_span_s':end-first,
                'forecast_comparison_seconds':flight_time,'forecast_disagreement_m':disagreement})
        return state

    def _fit_endpoint(self,rows):
        epoch=self.latest['game_clock'];t=np.array([r['game_clock']-epoch for r in rows]);positions=np.array([r['position_km'] for r in rows])
        design=np.column_stack((np.ones(len(t)),t,.5*t*t))
        coefficients=np.linalg.lstsq(design,positions,rcond=None)[0];velocity=coefficients[1];speed=float(np.linalg.norm(velocity))
        if speed>self.max_speed*1.1:raise MotionFitRejected('motion fit exceeds configured ship speed envelope')
        recent=[r for r in rows if epoch-r['game_clock']<=2]
        times=np.array([r['game_clock']-epoch for r in recent]);yaw=np.array([r['heading_radians'] for r in recent])
        turn=float(np.polyfit(times,yaw,1)[0]);acceleration=float(velocity@coefficients[2]/speed) if speed>1e-7 else 0.
        if abs(turn)>.3 or abs(acceleration)>.02:raise MotionFitRejected('unresolved motion fit')
        evidence=assess_longitudinal_change(rows)
        span=float(t[-1]-t[0])
        return {'context':self.context[:2],'target_id':self.context[2],'sequence':self.latest['sequence'],'observed_at':epoch,
            'position_km':self.latest['position_km'],'velocity_km_s':velocity.tolist(),'heading_radians':self.latest['heading_radians'],
            'turn_rate_rad_s':turn,'net_longitudinal_acceleration_km_s2':acceleration,'speed_cap_km_s':self.max_speed,
            'history_span_s':span,'fit_residual_game_m':float(np.sqrt(np.mean(np.sum((design@coefficients-positions)**2,axis=1)))*1000),
            'acceleration_evidence':evidence,'source':'calibrated structural position; quadratic endpoint velocity; recent heading slope',
            'model_kind':'full_quadratic_endpoint','turn_rate_supported':True,
            'final_fire_eligible':span>=4.5,
            'history_qualification':{'sample_count':len(rows),'minimum_samples':10,'minimum_span_s':2.,
                                     'final_minimum_span_s':4.5,'statistical_confidence_claimed':False},
            'actual_controls_known':False,'weapon_release_authorized':False}

    def brief_projection_fit(self,now,flight_time):
        """Separate short-horizon fit. Never promote a map seed or stale history."""
        if (not self.high_rate or not self.latest or not 0<=now-self.latest['game_clock']<=.15
                or type(flight_time) not in (int,float) or not .1<=flight_time<=BRIEF_FLIGHT_S):
            return None
        rows=[r for r in self.recent if self.latest['game_clock']-r['game_clock']<=1.+1e-9]
        if len(rows)<5:return None
        span=rows[-1]['game_clock']-rows[0]['game_clock']
        gap=max(b['game_clock']-a['game_clock'] for a,b in zip(rows,rows[1:]))
        if span<flight_time or gap>.25:return None
        fit=self._early_preaim(rows)
        if fit is None:return None
        # Require a stable screen-derived track over both halves. A direction
        # reversal or a discontinuity must fall back to the normal estimator.
        middle=len(rows)//2
        def slope(a,b):
            return tuple((y-x)/(b['game_clock']-a['game_clock'])
                         for x,y in zip(a['position_km'],b['position_km']))
        left=slope(rows[0],rows[middle]);right=slope(rows[middle],rows[-1])
        jitter=hypot(left[0]-right[0],left[1]-right[1])*1000
        if jitter*flight_time>2.:return None
        t=np.array([r['game_clock']-rows[-1]['game_clock'] for r in rows])
        yaw=np.unwrap([r['heading_radians'] for r in rows])
        z=t-t.mean()
        rate=float(z@yaw/(z@z))
        if not isfinite(rate) or abs(rate)>.3:return None
        fit.update(model_kind='brief_projection_velocity',final_fire_eligible=True,
                   source='validated short-horizon projection velocity',turn_rate_rad_s=rate,
                   turn_rate_supported=True,acceleration_evidence=dict(
                       state='brief_projection_velocity',acceleration_supported=False))
        fit['history_qualification'].update(minimum_samples=5,maximum_gap_s=gap,
            velocity_disagreement_m_s=jitter,minimum_span_s=max(.4,flight_time))
        return fit

    def _early_preaim(self,rows):
        epoch=self.latest['game_clock']
        rows=[r for r in rows if epoch-r['game_clock']<=1.+1e-9]
        if len(rows)<3:return None
        span=rows[-1]['game_clock']-rows[0]['game_clock']
        if span<.4-1e-9:return None
        t=np.array([r['game_clock']-epoch for r in rows])
        positions=np.array([r['position_km'] for r in rows])
        design=np.column_stack((np.ones(len(t)),t))
        coefficients=np.linalg.lstsq(design,positions,rcond=None)[0]
        velocity=coefficients[1];speed=float(np.linalg.norm(velocity))
        residual=float(np.sqrt(np.mean(np.sum((design@coefficients-positions)**2,axis=1)))*1000)
        segment_speeds=np.linalg.norm(np.diff(positions,axis=0),axis=1)/np.diff(t)
        # A short baseline cannot distinguish a teleport, noise or fast changes
        # from useful velocity. Wait for more evidence rather than clip a fit.
        # The 2 m residual bound is an engineering guard, not calibrated certainty.
        if speed>self.max_speed*1.1 or np.any(segment_speeds>self.max_speed*1.1) or residual>2.:
            return None
        return {'context':self.context[:2],'target_id':self.context[2],
            'sequence':self.latest['sequence'],'observed_at':epoch,
            'position_km':self.latest['position_km'],'velocity_km_s':velocity.tolist(),
            'heading_radians':self.latest['heading_radians'],'turn_rate_rad_s':0.,
            'turn_rate_supported':False,'net_longitudinal_acceleration_km_s2':0.,
            'speed_cap_km_s':self.max_speed,'history_span_s':float(span),
            'fit_residual_game_m':residual,'model_kind':'short_window_constant_velocity',
            'final_fire_eligible':False,
            'history_qualification':{'sample_count':len(rows),'minimum_samples':3,
                'minimum_span_s':.4,'maximum_window_s':1.,'maximum_linear_residual_game_m':2.,
                'statistical_confidence_claimed':False},
            'acceleration_evidence':{'state':'preaim_history_only','acceleration_supported':False,
                'is_statistical_confidence':False,'weapon_release_authorized':False},
            'source':'short calibrated-position baseline; constant velocity for initial preaim only',
            'actual_controls_known':False,'weapon_release_authorized':False}


def final_history_ready(state,flight_time):
    if (state.get('final_fire_eligible') is not True or type(flight_time) not in (float,int)
            or not .1<=flight_time<=15):return False
    if state.get('model_kind')=='contact_trajectory':
        return contact_ready(state,flight_time)
    if state.get('model_kind')=='full_quadratic_endpoint':
        return state['history_span_s']>=4.5
    q=state.get('history_qualification') or {}
    if state.get('model_kind')=='brief_projection_velocity':
        return (flight_time<=BRIEF_FLIGHT_S and max(.4,flight_time)<=state['history_span_s']<=1.+1e-9
                and q.get('sample_count',0)>=5 and 0<q.get('maximum_gap_s',1.)<=.25
                and 0<=q.get('velocity_disagreement_m_s',float('inf'))*flight_time<=2.
                and 0<=state.get('fit_residual_game_m',float('inf'))<=2.)
    if state.get('model_kind')=='short_turn_endpoint':
        return (SHORT_MIN_SPAN_S<=state['history_span_s']<=SHORT_WINDOW_S+1.e-8 and
                q.get('sample_count',0)>=SHORT_MIN_SAMPLES and q.get('maximum_gap_s',1.)<=SHORT_MAX_GAP_S
                and state.get('fit_residual_game_m',float('inf'))<=10.)
    return False


def forecast_heading(state,seconds):
    """One future heading for region selection and the local-to-world transform."""
    heading=state['heading_radians']
    if state.get('model_kind')=='contact_trajectory':
        from math import expm1
        rate,sustained,tau=state['transport'][4:7]
        return heading+sustained*seconds-(rate-sustained)*tau*expm1(-seconds/tau)
    return heading+state['turn_rate_rad_s']*seconds


def displacement(state,seconds,*,final=False):
    if not isfinite(seconds) or not 0<=seconds<=20:raise ValueError('bounded prediction horizon required')
    if state.get('model_kind')=='contact_trajectory':
        # A fresh projection revalidates the same physical path used to
        # preaim. Changing trigger phase must not switch acceleration on.
        return integrate(*state['transport'],seconds)
    if final and state.get('model_kind')=='short_window_constant_velocity':
        raise ValueError('short-window preaim cannot supply a final-shot prediction')
    vx,vz=state['velocity_km_s'];speed=hypot(vx,vz);course=atan2(vx,vz);omega=state['turn_rate_rad_s']
    if state.get('model_kind')=='brief_projection_velocity':
        if seconds>BRIEF_FLIGHT_S:raise ValueError('short-horizon projection expired')
        return vx*seconds,vz*seconds
    # The centre track can lag a change in bow orientation. Limit the
    # long-horizon course extrapolation without changing the observed yaw.
    curvature=state.get('observed_track_curvature_rad_s')
    if state.get('model_kind')=='short_turn_endpoint' and curvature is not None and isfinite(curvature):
        disagreement=min(1.,abs(curvature-omega)/max(abs(omega),.005))
        horizon=min(1.,max(0.,(seconds-3.)/3.))
        omega*=1.-.1*horizon*disagreement
    evidence=state['acceleration_evidence'];a=state['net_longitudinal_acceleration_km_s2']
    if not final or not evidence.get('acceleration_supported'):a=0.
    cap=state['speed_cap_km_s']
    # Unknown future commands remain unknown. This nominal branch preserves the
    # observed net acceleration initially and relaxes it toward a bounded speed.
    # A turn-induced slowdown is not labeled as a throttle command.
    equilibrium=cap if a>0 else 0.
    tau=(equilibrium-speed)/a if a and (equilibrium-speed)*a>0 else None
    if state.get('model_kind')=='short_turn_endpoint' and a:
        # A one-second decay time bounds the change in speed even on a long
        # forecast. Never extrapolate a brief change all the way to top speed.
        tau=1.
        equilibrium=max(0.,min(cap,speed+a*tau))
    def speed_at(t):return equilibrium+(speed-equilibrium)*exp(-t/tau) if tau else speed
    if not seconds:return (0.,0.)
    steps=max(1,ceil(seconds/.04));dt=seconds/steps;x=z=0.
    for n in range(steps):
        t=(n+.5)*dt;v=speed_at(t);angle=course+omega*t;x+=v*sin(angle)*dt;z+=v*cos(angle)*dt
    return x,z


def forecast_offset(state,seconds,*,final=False):
    """Future position relative to the unfiltered observed position, in arena km."""
    dx,dn=displacement(state,seconds,final=final)
    if seconds and state.get('model_kind') in ('short_turn_endpoint','contact_trajectory'):
        x,n=state.get('projection_origin_offset_km',(0.,0.))
        shift=hypot(x,n)
        if not isfinite(shift) or shift>MAX_SHORT_CORRECTION_KM+1.e-9:
            raise ValueError('unbounded projection origin correction')
        # Limit the complete change relative to the same observed endpoint
        # and turn model. Bound both the origin and additional speed trend,
        # without allowing one to conceal a large opposite correction.
        if (state['model_kind']=='short_turn_endpoint' and final
                and state['acceleration_evidence'].get('acceleration_supported')):
            bx,bn=displacement(state,seconds)
            additional=hypot(dx-bx,dn-bn)
            if shift+additional>MAX_SHORT_CORRECTION_KM:
                scale=max(0.,MAX_SHORT_CORRECTION_KM-shift)/max(1.e-12,additional)
                dx=bx+(dx-bx)*scale
                dn=bn+(dn-bn)*scale
        dx+=x;dn+=n
    return dx,dn
