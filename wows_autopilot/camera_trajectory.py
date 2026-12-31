"""Independent timed mouse trajectory with bounded, smoothly applied corrections."""
from math import hypot,sqrt,isfinite

def ease(u):
    u=max(0.,min(1.,u));return u*u*u*(10+u*(-15+6*u))

class CameraTrajectory:
    @classmethod
    def main_view(cls, **kwargs):
        """Both main-camera owners use the same time scale, in input counts.

        Keep the original projection gains, easing and 80-count packet cap.
        The torpedo camera and calibration experiments use the standard curve.
        """
        curve=cls(**kwargs)
        curve.main_timing(calibrated_close=False)
        return curve

    def main_timing(self,*,calibrated_close,tracking=False):
        """Switch only between strokes, without replacing the viewport calibration."""
        if self.key is not None:raise ValueError('cannot retime an active camera stroke')
        self.max_speed,self.max_acceleration,self.min_duration=(
            (1100.,6500.,.12) if calibrated_close else (1240.,8300.,.04 if tracking else .10))
        # On a fresh, tracked sight only microscopic corrections are shorter:
        # above 14.36 counts the same acceleration bound already exceeds .1 s.

    def __init__(self,pixels_per_count=(1.2628,.523),max_speed=1100.,max_acceleration=6500.,
                 correction_per_observation=12.,total_correction=60.,max_age=.85):
        self.min_duration=.12
        self.scale=pixels_per_count;self.max_speed=max_speed;self.max_acceleration=max_acceleration
        self.correction_limit=correction_per_observation;self.total_limit=total_correction;self.max_age=max_age
        self.halt()

    def duration_for(self,distance):
        return max(self.min_duration,1.875*distance/self.max_speed,
                   sqrt(5.78*distance/self.max_acceleration))

    def feedback_slot(self, distance, period, age, margin):
        """First attainable sample and easing duration, without issuing input."""
        if distance>12. or not 0.<period<=.15:
            return None
        shortest=max(2./120.,1.875*distance/(self.max_speed*.8))
        for samples in (1,2):
            budget=samples*period-age-margin-.003
            if budget+1./120.>=shortest:
                return samples*period,max(shortest,budget)
        return None

    def fit_feedback(self, period, age, margin):
        """Finish a small *new* stroke before an independent eligible reading.

        A correction that ends just before a camera sample invalidates that
        sample. Only shorten the easing clock when its original integer
        endpoint can be reached at low speed before a better feedback slot.
        No step of a wide turn, closing shot or running stroke is retimed.
        """
        if self.key is None or self.sent != [0,0] or self.started!=self.last_tick:
            return self.duration
        slot=self.feedback_slot(hypot(*self.goal),period,age,margin)
        if slot:
            # First interval now. The actual post-input time is independently
            # checked on a new camera read, even if a callback arrived early.
            self.sample_lead=1./120.
            self.duration=min(self.duration,slot[1])
        return self.duration

    def halt(self):
        self.key=None;self.goal=(0.,0.);self.sent=[0,0];self.offset=[0.,0.];self.offset_target=[0.,0.]
        self.offset_velocity=[0.,0.];self.history=[];self.last_observation=None;self.last_sequence=None
        self.started=None;self.duration=0.;self.last_tick=None;self.corrections=0;self.finish_planned=False
        self.sample_lead=0.

    def observe(self,key,sequence,error_pixels,captured_at,now,*,calibrate=True,finish_planned=False):
        if not all(isfinite(v) for v in (*error_pixels,captured_at,now)):raise ValueError('finite trajectory observation required')
        if not 0<=now-captured_at<=self.max_age:return {'state':'stale_observation'}
        observed=tuple(error_pixels[i]/self.scale[i] for i in (0,1))
        if key!=self.key:
            self.halt();self.key=key;self.goal=observed;self.started=now;self.last_tick=now
            self.finish_planned=bool(finish_planned)
            distance=hypot(*observed)
            self.duration=self.duration_for(distance)
            self.history=[(captured_at,(0,0))]
            state='trajectory_started'
        else:
            if self.last_sequence is not None and sequence<=self.last_sequence:return {'state':'duplicate_observation'}
            if not calibrate:
                # Fresh observations keep the input watchdog alive. They do not
                # revise the endpoint of a deliberately single-placement test.
                self.last_observation=captured_at;self.last_sequence=sequence
                return {'state':'observed_without_correction','started_at':self.started,
                        'base_displacement_counts':self.goal,'correction_target_counts':tuple(self.offset_target)}
            at_capture=(0,0)
            for stamp,counts in self.history:
                if stamp>captured_at:break
                at_capture=counts
            # Compare at the observation epoch, not against the current cursor:
            # already emitted post-capture input must not be applied a second time.
            desired_endpoint=tuple(at_capture[i]+observed[i] for i in (0,1))
            for i in (0,1):
                residual=desired_endpoint[i]-self.goal[i]-self.offset_target[i]
                change=max(-self.correction_limit,min(self.correction_limit,residual))
                self.offset_target[i]=max(-self.total_limit,min(self.total_limit,self.offset_target[i]+change))
            self.corrections+=1;state='bounded_correction'
        self.last_observation=captured_at;self.last_sequence=sequence
        return {'state':state,'duration_seconds':self.duration,'started_at':self.started,
                'base_displacement_counts':self.goal,'correction_target_counts':tuple(self.offset_target)}

    def step(self,now):
        if self.key is None or self.last_observation is None:return None
        # Live battle 14 (372-386 s): a 1230-count wide turn needs ~1.9 s, but the watchdog halted it 0.85 s after the
        # last projection, so it advanced in fragments for 14 s. The planned stroke may finish its own duration;
        # staleness only stops it after that (corrections still need fresh observations).
        if now-self.last_observation>self.max_age and not (self.finish_planned and now<=self.started+self.duration):
            self.halt();return None
        dt=now-self.last_tick
        first_interval=self.sample_lead and len(self.history)==1 and self.last_tick==self.started
        if dt<0 or (dt<1/120 and not first_interval):return None
        dt=min(dt,.04);self.last_tick=now
        for i in (0,1):
            gap=self.offset_target[i]-self.offset[i]
            desired=max(-80.,min(80.,gap*12.))
            change=max(-500.*dt,min(500.*dt,desired-self.offset_velocity[i]))
            self.offset_velocity[i]+=change
            movement=self.offset_velocity[i]*dt
            if abs(movement)>abs(gap) and movement*gap>=0:movement=gap;self.offset_velocity[i]=0.
            self.offset[i]+=movement
        fraction=ease((now-self.started+self.sample_lead)/self.duration)
        desired=tuple(round(self.goal[i]*fraction+self.offset[i]) for i in (0,1))
        delta=tuple(max(-80,min(80,desired[i]-self.sent[i])) for i in (0,1))
        return delta if any(delta) else None

    def committed(self,delta,now):
        for i in (0,1):self.sent[i]+=delta[i]
        self.history.append((now,tuple(self.sent)))
        # Retain one baseline before the oldest usable observation.
        while len(self.history)>2 and self.history[1][0]<now-2:del self.history[0]

    def finished(self,now):
        return self.key is not None and now>=self.started+self.duration and all(abs(self.offset_target[i]-self.offset[i])<.6 for i in (0,1))

    def correction_exhausted(self,now):
        return self.finished(now) and any(abs(v)>=self.total_limit-.01 for v in self.offset_target)
