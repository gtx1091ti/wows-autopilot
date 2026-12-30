"""Low-rate preaim decisions with independent, uninterrupted mouse trajectories."""
from collections import deque
from math import hypot,isfinite,sqrt
from statistics import median
from .camera_trajectory import CameraTrajectory

# Live 2026-12-09 (battle 3): the scope's vertical response grows as the aimed range shrinks
# (0.42 px/count at ~445 native, 0.85-0.95 at ~135). The fixed reference gain made the vertical
# loop gain exceed 2 at close range: a +/-30..100 px limit cycle ("camera jumping up and down").
# Prior: reference_y*(range/445)^-0.61 fitted on 63 completed battle-3 strokes; then each completed
# stroke's measured response corrects it by a robust median ratio.
VERTICAL_REFERENCE_RANGE_NATIVE=445.
VERTICAL_RANGE_EXPONENT=-.61
VERTICAL_PRIOR_FACTOR_LIMITS=(.8,2.6)
VERTICAL_RATIO_LIMITS=(.6,1.6)
VERTICAL_MEASURE_MIN_COUNTS=12.

def vertical_prior_factor(range_native):
    if range_native is None or not isfinite(range_native) or range_native<=0:return 1.
    low,high=VERTICAL_PRIOR_FACTOR_LIMITS
    return max(low,min(high,(range_native/VERTICAL_REFERENCE_RANGE_NATIVE)**VERTICAL_RANGE_EXPONENT))

class _CloseVerticalResponse:
    """Estimate excess vertical response only at the near limit of the range prior.

    For each possible observation lag fit error = a + drift*t - gain*counts.
    Center, then subtract the linear-in-time component of each signal. A target
    translating on its own or a single monotone correction cannot authorize
    this fit. Positions are cumulative *committed* input, never requested input.
    """
    LAGS=(0.,.016,.032,.048)

    def __init__(self):
        self.samples=deque(maxlen=32)
        self.commands=deque(maxlen=96)
        self.clear()

    def clear(self):
        self.samples.clear()
        self.commands.clear()
        self.sent=0
        self.gain=None
        self.distance=None

    def committed(self,dy,now):
        if self.samples and dy:
            self.sent+=dy
            self.commands.append((now,self.sent))

    def observe(self,error,stamp,distance):
        if self.samples and (not 0.<stamp-self.samples[-1][0]<=.20 or
                not .5<=distance/self.distance<=1.4):
            self.clear()
        if not self.samples:
            self.distance=distance
        while self.samples and stamp-self.samples[0][0]>.75:
            self.samples.popleft()
        positions=tuple(next((s for t,s in reversed(self.commands) if t<=stamp-lag),0)
                        for lag in self.LAGS)
        self.samples.append((stamp,error,positions))

    def resolve(self,base):
        """Remove linear target drift. Require measurable movement both ways.

        The lag is an observation parameter, never an extra control delay.
        No in-flight endpoint is changed. Never increase movement authority.
        """
        n=len(self.samples)
        if n<6 or self.samples[-1][0]-self.samples[0][0]<.18:
            return self.gain
        t0=sum(s[0] for s in self.samples)/n
        e0=sum(s[1] for s in self.samples)/n
        dt=[t-t0 for t,_,_ in self.samples]
        de=[e-e0 for _,e,_ in self.samples]
        tt=sum(t*t for t in dt)
        te=sum(t*e for t,e in zip(dt,de))
        ee=sum(e*e for e in de)-te*te/tt
        if ee<=n*4.:
            return self.gain
        best=None
        for j in range(len(self.LAGS)):
            counts=[p[j] for _,_,p in self.samples]
            up=down=0
            for a,b in zip(counts,counts[1:]):
                up+=max(0,b-a)
                down+=max(0,a-b)
            if min(up,down)<VERTICAL_MEASURE_MIN_COUNTS:
                continue
            avg=sum(counts)/n
            c=[x-avg for x in counts]
            tc=sum(t*x for t,x in zip(dt,c))
            cc=sum(x*x for x in c)-tc*tc/tt
            if cc<VERTICAL_MEASURE_MIN_COUNTS**2:continue
            ce=sum(e*x for e,x in zip(de,c))-tc*te/tt
            gain=-ce/cc
            residual=ee-gain*gain*cc
            if gain>0 and (best is None or residual<best[0]):
                best=(residual,gain)
        if best and best[0]<=.10*ee:
            # A new, well-observed nominal response retires a previous fit.
            if 1.30*base<best[1]<=3.*base:
                self.gain=best[1]
            elif .70*base<=best[1]<=1.15*base:
                self.gain=None
        return self.gain


class CadencedAim:
    def __init__(self,interval=.8,tolerance_pixels=4):
        if not isfinite(interval) or not .8<=interval<=5:raise ValueError('invalid preaim interval')
        if not isfinite(tolerance_pixels) or tolerance_pixels<=0:raise ValueError('invalid preaim tolerance')
        self.interval=interval;self.tolerance=tolerance_pixels;self.trajectory=CameraTrajectory()
        self.key=None;self.generation=0;self.state='idle';self.next_review=0.;self.last_sequence=None
        self.decision_times=[]
        self.near_vertical=_CloseVerticalResponse()
        self.close_drift=deque(maxlen=3)
        self.close_scale=None
        self.reference_scale=tuple(self.trajectory.scale);self.vertical_ratios=deque(maxlen=5);self.stroke=None

    def vertical_ratio(self):
        if not self.vertical_ratios:return 1.
        low,high=VERTICAL_RATIO_LIMITS
        return max(low,min(high,median(self.vertical_ratios)))

    def _sample_stroke(self,error,captured_at):
        if not self.stroke or not self.stroke.get('close'):return
        # Pair observations with commands already visible at the time
        # of capture. Nothing here changes an in-progress trajectory.
        prior=next((p for t,p in reversed(self.trajectory.history) if t<=captured_at),None)
        if prior is None:return
        dt=captured_at-self.stroke['capture']
        if 0<dt<=.42:self.stroke['samples'].append((dt,prior,error))

    def _stroke_fit(self,stroke,i,dt,error):
        # In a smooth stroke cursor speed varies, while short-term
        # target drift is roughly linear. Separate those two sources of
        # screen displacement only when the fit is well conditioned.
        gain=stroke['scale'][i]
        start=stroke['error'][i]
        sent=stroke['applied'][i]
        baseline=(error[i]-start+sent*gain)/dt
        if len(stroke['samples'])>=2 and abs(sent)>=5:
            rows=[(t,c[i],z[i]-start) for t,c,z in stroke['samples']]
            rows.append((dt,sent,error[i]-start))
            tt=tn=nn=te=ne=0.
            for t,n,e in rows:
                tt+=t*t
                tn+=t*n
                nn+=n*n
                te+=t*e
                ne+=n*e
            det=tt*nn-tn*tn
            if det>tt*nn*.004:
                g=(tn*te-tt*ne)/det
                v=(nn*te-tn*ne)/det
                if (.70*gain<=g<=1.30*gain and
                        max(abs(t*v-n*g-e) for t,n,e in rows)<=1.5):
                    return v,g
        if abs(baseline)*dt<=1+.18*abs(sent*gain) and not self.close_drift:
            baseline=0.
        return baseline,gain

    def _observe_close_drift(self,stroke,error,captured_at):
        # The reticle follows the locked ship, not a fixed point on a
        # rotating hull. Estimate only drift left after our own movement.
        dt=captured_at-stroke['capture']
        if not .06<=dt<=.42 or hypot(*stroke['error'])>100:
            self.close_drift.clear()
            self.close_scale=None
            return
        dx,scale=zip(*(self._stroke_fit(stroke,i,dt,error) for i in (0,1)))
        if hypot(*dx)>240:
            self.close_drift.clear()
            self.close_scale=None
            return
        self.close_scale=scale
        self.close_drift.append(dx)

    def _close_goal(self,error,age):
        if not self.close_drift or age>.12:return error
        velocity=tuple(median(u[i] for u in self.close_drift) for i in (0,1))
        if hypot(*velocity)<12 or sum(e*v for e,v in zip(error,velocity))<=0:return error
        # Intercept at stroke completion plus the next observed game frame.
        # No change to the shot gate, input speed or acceleration limits.
        goal=error
        for _ in range(3):
            counts=hypot(*(v/g for v,g in zip(goal,self.trajectory.scale)))
            dt=max(.12,1.875*counts/self.trajectory.max_speed,
                   sqrt(5.78*counts/self.trajectory.max_acceleration))
            horizon=min(.33,age+dt+.025)
            goal=tuple(error[i]+max(-38.,min(38.,v*horizon)) for i,v in enumerate(velocity))
        return goal

    def _measure_stroke(self,key,error,captured_at):
        stroke=self.stroke
        if stroke is None or stroke['finished_at'] is None or captured_at<stroke['finished_at']:return
        self.stroke=None
        if key!=stroke['key'] or abs(stroke['counts'][1])<VERTICAL_MEASURE_MIN_COUNTS:return
        measured=(stroke['error'][1]-error[1])/stroke['counts'][1]
        ratio=measured/(self.reference_scale[1]*stroke['prior'])
        # Reject strokes disturbed by a target/lead jump; they are not a response measurement.
        if .4<=ratio<=2.5:self.vertical_ratios.append(ratio)

    def observe(self,key,sequence,error,captured_at,now,range_native=None,*,close_final=False):
        if not all(isfinite(v) for v in (*error,captured_at,now)) or not 0<=now-captured_at<=self.trajectory.max_age:
            raise ValueError('stale or invalid preaim observation')
        if key!=self.key or not close_final or (self.stroke and
                captured_at-self.stroke.get('capture',captured_at)>.45):
            self.close_drift.clear()
            self.close_scale=None
        key_changed=key!=self.key
        if key_changed:
            self.stroke=None
            self.trajectory.halt();self.key=key;self.state='holding';self.next_review=now;self.last_sequence=None
        if self.last_sequence is not None and sequence<=self.last_sequence:return {'state':'duplicate_observation'}
        self.last_sequence=sequence
        prior=vertical_prior_factor(range_native)
        if key_changed or not close_final or prior!=VERTICAL_PRIOR_FACTOR_LIMITS[1]:
            self.near_vertical.clear()
        if close_final and prior==VERTICAL_PRIOR_FACTOR_LIMITS[1]:
            self.near_vertical.observe(error[1],captured_at,range_native)
        if self.state!='moving' and self.stroke and self.stroke.get('close') and close_final:
            if self.stroke['finished_at'] is not None and captured_at>=self.stroke['finished_at']:
                self._observe_close_drift(self.stroke,error,captured_at)
                self.stroke=None
        elif self.state!='moving':self._measure_stroke(key,error,captured_at)
        if self.state=='moving':
            if close_final:self._sample_stroke(error,captured_at)
            # At close range the game's lock itself can finish a placement.
            # Never cancel on a sample taken before our last committed packet.
            if (close_final and self.trajectory.history and
                    captured_at>=self.trajectory.history[-1][0] and hypot(*error)<=self.tolerance and
                    # A transient alignment during a measured oscillation
                    # can vanish before the existing post-input shot check.
                    ((not self.close_drift and self.near_vertical.gain is None) or
                     captured_at>=self.trajectory.history[-1][0]+.03)):
                self.trajectory.halt()
                self.state='holding';self.stroke=None;self.next_review=now
                return {'state':'observed_close_alignment','next_review_at':now}
            self.trajectory.observe((key,self.generation),sequence,error,captured_at,now,calibrate=False)
            return {'state':'finish_current_trajectory','next_review_at':self.next_review}
        # A final correction must use a measurement taken after the last
        # stroke. Keep the normal .8 s cadence everywhere else.
        if close_final and self.stroke and self.stroke['finished_at'] is not None and captured_at<self.stroke['finished_at']:
            return {'state':'waiting_post_stroke','next_review_at':self.next_review}
        if not close_final and now<self.next_review:return {'state':'native_lock_hold','next_review_at':self.next_review}
        self.next_review=now+self.interval
        if hypot(*error)<=self.tolerance:return {'state':'inside_deadband','next_review_at':self.next_review}
        self.generation+=1;self.state='moving';self.decision_times.append(now)
        ratio=self.vertical_ratio()
        vertical=self.reference_scale[1]*prior*ratio
        calibrated=self.near_vertical.resolve(vertical) if self.near_vertical.samples else None
        if calibrated and calibrated>vertical:
            vertical=calibrated
            # Earlier residuals conflate the gain error with target motion.
            if self.close_scale:
                if self.close_scale[1]<.7*vertical:
                    self.close_drift=deque(((x,0.) for x,_ in self.close_drift),maxlen=3)
                # Preserve horizontal tracking. The multi-stroke vertical fit
                # separates lag and drift better than a single endpoint.
                self.close_scale=(self.close_scale[0],vertical)
        base=(self.reference_scale[0],vertical)
        self.trajectory.scale=(tuple(max(.7*g,min(1.3*g,q)) for g,q in zip(base,self.close_scale))
                               if close_final and self.close_scale else base)
        goal=self._close_goal(error,now-captured_at) if close_final else error
        result=self.trajectory.observe((key,self.generation),sequence,goal,captured_at,now,calibrate=False)
        self.stroke={'key':key,'error':tuple(error),'counts':tuple(self.trajectory.goal),'prior':prior,'finished_at':None,
                     'capture':captured_at,'close':close_final,'scale':self.trajectory.scale,'applied':[0,0],'samples':deque(maxlen=32) if close_final else None}
        if close_final:result['drift_ui']=[g-e for g,e in zip(goal,error)]
        return dict(result,state='new_preaim_trajectory',generation=self.generation,next_review_at=self.next_review,
                    vertical_pixels_per_count=self.trajectory.scale[1],vertical_prior_factor=prior,
                    vertical_measured_ratio=ratio,vertical_samples=len(self.vertical_ratios),range_native=range_native,
                    close_response=calibrated)

    def step(self,now):
        if self.state!='moving':return None
        delta=self.trajectory.step(now)
        if self.trajectory.key is None:
            self.halt()
            return None
        if delta:return delta
        if self.trajectory.finished(now):
            self.trajectory.halt();self.state='holding'
            if self.stroke is not None:self.stroke['finished_at']=now
        return None

    def committed(self,delta,now):
        if self.state!='moving':raise ValueError('no active preaim trajectory')
        self.trajectory.committed(delta,now)
        self.near_vertical.committed(delta[1],now)
        if self.stroke and self.stroke.get('close'):
            for i in (0,1):self.stroke['applied'][i]+=delta[i]

    def halt(self):
        self.near_vertical.clear()
        self.close_drift.clear()
        self.close_scale=None
        self.trajectory.halt();self.key=None;self.state='idle';self.last_sequence=None;self.stroke=None
