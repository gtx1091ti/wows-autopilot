"""One explicit camera placement followed by a strictly input-free hold."""
from math import isfinite
from .camera_trajectory import CameraTrajectory

class LockedAimPlacement:
    def __init__(self,hold_seconds=12):
        if not isfinite(hold_seconds) or not 3<=hold_seconds<=30:raise ValueError('invalid hold duration')
        self.hold_seconds=hold_seconds;self.trajectory=CameraTrajectory();self.key=None
        self.state='idle';self.hold_started=None;self.packets=0;self.hold_packets=None

    def observe(self,key,sequence,error,captured_at,now):
        if key!=self.key:
            if self.state not in ('idle','complete'):raise ValueError('placement changed before hold completed')
            self.key=key;self.state='moving';self.hold_started=None;self.hold_packets=None
            self.trajectory.halt()
        if self.state=='moving':
            return self.trajectory.observe(key,sequence,error,captured_at,now,calibrate=False)
        return {'state':'hold_without_input','elapsed_seconds':now-self.hold_started,
                'observed_error_only':list(error)}

    def step(self,now):
        if self.state!='moving':return None
        delta=self.trajectory.step(now)
        if self.trajectory.key is None:raise ValueError('single placement observation expired')
        if delta:return delta
        if self.trajectory.finished(now):
            self.state='holding';self.hold_started=now;self.hold_packets=self.packets
            self.trajectory.halt()
        return None

    def committed(self,delta,now):
        if self.state!='moving':raise ValueError('mouse input forbidden while holding')
        self.trajectory.committed(delta,now);self.packets+=1

    def completed(self,now):
        if self.state=='holding' and now-self.hold_started>=self.hold_seconds:
            if self.packets!=self.hold_packets:raise ValueError('hold input count changed')
            self.state='complete'
        return self.state=='complete'

    def halt(self):
        self.trajectory.halt();self.state='stopped'
