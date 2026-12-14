"""Low-rate preaim decisions with independent, uninterrupted mouse trajectories."""
from collections import deque
from math import hypot,isfinite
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

class CadencedAim:
    def __init__(self,interval=.8,tolerance_pixels=4):
        if not isfinite(interval) or not .8<=interval<=5:raise ValueError('invalid preaim interval')
        if not isfinite(tolerance_pixels) or tolerance_pixels<=0:raise ValueError('invalid preaim tolerance')
        self.interval=interval;self.tolerance=tolerance_pixels;self.trajectory=CameraTrajectory()
        self.key=None;self.generation=0;self.state='idle';self.next_review=0.;self.last_sequence=None
        self.decision_times=[]
        self.reference_scale=tuple(self.trajectory.scale);self.vertical_ratios=deque(maxlen=5);self.stroke=None

    def vertical_ratio(self):
        if not self.vertical_ratios:return 1.
        low,high=VERTICAL_RATIO_LIMITS
        return max(low,min(high,median(self.vertical_ratios)))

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
        if key!=self.key:
            self.trajectory.halt();self.key=key;self.state='holding';self.next_review=now;self.last_sequence=None
        if self.last_sequence is not None and sequence<=self.last_sequence:return {'state':'duplicate_observation'}
        self.last_sequence=sequence
        if self.state!='moving':self._measure_stroke(key,error,captured_at)
        if self.state=='moving':
            # At close range the game's lock itself can finish a placement.
            # Never cancel on a sample taken before our last committed packet.
            if (close_final and self.trajectory.history and
                    captured_at>=self.trajectory.history[-1][0] and hypot(*error)<=self.tolerance):
                self.trajectory.halt()
                self.state='holding';self.stroke=None;self.next_review=now
                return {'state':'observed_close_alignment','next_review_at':now}
            self.trajectory.observe((key,self.generation),sequence,error,captured_at,now,calibrate=False)
            return {'state':'finish_current_trajectory','next_review_at':self.next_review}
        # A final correction must use a measurement taken after the last
        # stroke. Keep the normal .8 s cadence everywhere else.
        if close_final and self.stroke and self.stroke['finished_at'] is not None and captured_at<self.stroke['finished_at']:
            return {'state':'waiting_post_stroke','next_review_at':self.next_review}
        if now<self.next_review:return {'state':'native_lock_hold','next_review_at':self.next_review}
        self.next_review=now+(.18 if close_final else self.interval)
        if hypot(*error)<=self.tolerance:return {'state':'inside_deadband','next_review_at':self.next_review}
        self.generation+=1;self.state='moving';self.decision_times.append(now)
        prior=vertical_prior_factor(range_native);ratio=self.vertical_ratio()
        self.trajectory.scale=(self.reference_scale[0],self.reference_scale[1]*prior*ratio)
        result=self.trajectory.observe((key,self.generation),sequence,error,captured_at,now,calibrate=False)
        self.stroke={'key':key,'error':tuple(error),'counts':tuple(self.trajectory.goal),'prior':prior,'finished_at':None}
        return dict(result,state='new_preaim_trajectory',generation=self.generation,next_review_at=self.next_review,
                    vertical_pixels_per_count=self.trajectory.scale[1],vertical_prior_factor=prior,
                    vertical_measured_ratio=ratio,vertical_samples=len(self.vertical_ratios),range_native=range_native)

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

    def halt(self):
        self.trajectory.halt();self.key=None;self.state='idle';self.last_sequence=None;self.stroke=None
