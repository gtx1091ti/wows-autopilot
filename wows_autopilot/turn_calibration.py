"""Open-water measurement schedule; no steering model participates in scoring."""
from collections import deque
from statistics import median

from .control_rollout import Controls
from .heading_trial import HeadingTrial


SCHEDULE=((2,0,42),(2,-2,58),(2,2,64),(2,0,20),(3,-2,78),(3,0,31),
          (4,0,42),(4,2,72),(4,-2,73),(4,0,46),(3,2,73))
STAGES=tuple((gear,rudder) for gear,rudder,_ in SCHEDULE)
A2_SCHEDULE=((2,0,40),(3,2,90),(4,0,50),(3,-2,90),(4,-2,65),(3,-2,90),(3,0,50),(3,2,90))


class TurnCalibration(HeadingTrial):
    def __init__(self,parameters,kinematics,*,schedule=SCHEDULE,offline_score=False):
        super().__init__(parameters,kinematics)
        self.samples=deque()
        self.plateau=[]
        self.start_clock=None
        self.best=[]
        self.schedule=schedule;self.offline_score=offline_score

    def update(self,world,own,frame=None):
        state,current=self.observe(world,own)
        now=world.game_clock
        if self.start_clock is None:
            self.start_clock=now
        elapsed=now-self.start_clock
        end=sum(stage[2] for stage in self.schedule[:self.index+1])
        if self.index<len(self.schedule) and elapsed>=end:
            self.finish_stage()
        if self.index==len(self.schedule):
            return 'stop',Controls(0,0),{'stages_complete':True}
        desired=Controls(*self.schedule[self.index][:2])
        if state.obstructed:
            raise RuntimeError('obstructed during open-water calibration')
        if self.offline_score:
            return 'turn_calibration',desired,dict(stage=self.index,plateau_score='offline_10s_fit')
        # Compute yaw and speed trends from observations only. Two adjacent
        # three-second arcs reduce the effect of single-frame position noise.
        self.samples.append((now,state))
        while len(self.samples)>2 and self.samples[1][0]<=now-6:
            self.samples.popleft()
        a,first=self.samples[0]
        ready=(now-a>=6 and current==desired and state.speed_source=='five_point'
               and abs(state.rudder_fraction-desired.rudder/2)<.025)
        yaw=None
        if ready:
            b,mid=min(self.samples,key=lambda pair:abs(pair[0]-(now-3)))
            angle=lambda p,q:(q.heading_deg-p.heading_deg+180)%360-180
            previous=angle(first,mid)/(b-a);yaw=angle(mid,state)/(now-b)
            ready=(abs(state.speed_knots-first.speed_knots)/(now-a)<.05 and abs(yaw-previous)/3<.05
                   and (abs(yaw)<.12 if desired.rudder==0 else yaw*desired.rudder/2>.25))
        if ready:
            self.plateau.append((now,state.speed_knots,yaw,state.x,state.north,state.heading_deg))
        else:
            self.plateau.clear()
        stable=now-self.plateau[0][0] if self.plateau else 0.
        review=dict(stage=self.index,stable_seconds=stable,observed_yaw=yaw)
        if len(self.plateau)>1 and (not self.best or stable>self.best[-1][0]-self.best[0][0]):
            self.best=list(self.plateau)
        return 'turn_calibration',desired,review

    def finish_stage(self):
        import math
        gear,rudder,_=self.schedule[self.index]
        segment=self.best
        result=dict(stage=self.index,gear=gear,rudder=rudder,stable_seconds=0,qualified=False)
        if self.offline_score:
            result=dict(stage=self.index,gear=gear,rudder=rudder,plateau_score='offline_10s_fit')
        if len(segment)>=2:
            duration=segment[-1][0]-segment[0][0]
            distance=sum(math.hypot(b[3]-a[3],b[4]-a[4]) for a,b in zip(segment,segment[1:]))
            rotation=sum((b[5]-a[5]+180)%360-180 for a,b in zip(segment,segment[1:]))
            result.update(first_clock=segment[0][0],last_clock=segment[-1][0],stable_seconds=duration,
                          qualified=duration>=(40 if rudder else 5),
                          median_speed_kn=median(r[1] for r in segment),angular_speed_deg_s=rotation/duration,
                          radius_km=distance/math.radians(abs(rotation)) if rudder and rotation else None)
        self.results.append(result);self.events.append(dict(kind='turn_stage_completed',**result))
        self.index+=1;self.samples.clear();self.plateau.clear();self.best=[]
