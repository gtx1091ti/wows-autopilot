"""Fixed game-clock deadlines and candidate continuation; never issues inputs."""
from dataclasses import dataclass,replace
from math import isfinite
from .control_rollout import Controls


@dataclass(frozen=True)
class MainShotEvidence:
    context: str
    source_frame: int
    observed_at: float
    target_id: object
    ammo_id: int
    shot_id: str
    source: str


class ManeuverContinuity:
    def __init__(self,context,issued_at,window):
        if not context or not isfinite(issued_at):raise ValueError('battle context and game-clock origin required')
        self.context=context;self.issued_at=issued_at;self.window=window
        self.fire_opens_at=issued_at+window.earliest_s;self.fire_closes_at=issued_at+window.latest_s
        self.recover_by=issued_at+window.recovery_by_s
        self.last_frame=None;self.last_time=None;self.recovery_only=not window.seek_fire
        self.program=None;self.program_at=None;self.shot_id=None;self.invalidated=False

    def observe(self,context,frame,now,*,shot=None,cancel_attack=False):
        if self.invalidated or context!=self.context:
            self.invalidated=True;raise ValueError('maneuver battle context changed')
        if type(frame) is not int or not isfinite(now) or now<self.issued_at:raise ValueError('invalid maneuver observation')
        if self.last_frame is not None and (frame<=self.last_frame or now<=self.last_time):raise ValueError('new ordered frame and clock required')
        self.last_frame=frame;self.last_time=now
        # Caller supplies a validated per-main-battery shot event, not a key
        # press, secondary hit, or aggregate damage counter. Decoder still TBD.
        if shot is not None:
            if (shot.context!=context or shot.source_frame!=frame or shot.observed_at!=now or
                shot.target_id!=self.window.target_id or shot.ammo_id!=self.window.ammo_id or not shot.shot_id or not shot.source):
                raise ValueError('shot evidence does not match maneuver observation')
            self.shot_id=shot.shot_id;self.recovery_only=True
        if cancel_attack or now>=self.fire_closes_at:self.recovery_only=True
        if now>=self.recover_by:return None
        if self.recovery_only:
            return replace(self.window,earliest_s=0,latest_s=0,recovery_by_s=self.recover_by-now,seek_fire=False)
        return replace(self.window,earliest_s=max(0,self.fire_opens_at-now),latest_s=self.fire_closes_at-now,
                       recovery_by_s=self.recover_by-now)

    def remember(self,decision,now):
        if self.invalidated or now!=self.last_time or now>=self.recover_by:raise ValueError('no current maneuver observation')
        if decision.get('state')!='candidate_selected':raise ValueError('selected maneuver candidate required')
        report=decision.get('engagement',{}).get('main_fire_window',{})
        if (report.get('window_id')!=self.window.window_id or report.get('target_id')!=self.window.target_id or
            report.get('ammo_id')!=self.window.ammo_id or report.get('seek_fire') is not (not self.recovery_only) or
            report.get('relative_deadlines',{}).get('recovery_by_s')!=self.recover_by-now):
            raise ValueError('candidate does not match current fixed deadlines')
        self.program=tuple((Controls(**row['controls']),row['seconds']) for row in decision['program'])
        if not self.program or any(not isfinite(d) or d<=0 for _,d in self.program):raise ValueError('invalid maneuver program')
        self.program_at=now

    def remaining(self,now):
        if self.invalidated or self.program is None or now>=self.recover_by:return None
        if not isfinite(now) or now<self.program_at:raise ValueError('invalid continuation clock')
        elapsed=now-self.program_at;result=[]
        for control,duration in self.program:
            if elapsed>=duration:elapsed-=duration;continue
            result.append((control,duration-elapsed));elapsed=0
        return result or None

    def describe(self):
        return {'context':self.context,'window_id':self.window.window_id,'fire_opens_at':self.fire_opens_at,
                'fire_closes_at':self.fire_closes_at,'recover_by':self.recover_by,'recovery_only':self.recovery_only,
                'confirmed_shot_id':self.shot_id,'invalidated':self.invalidated,
                'weapon_release_authorized':False,'input_sent':False}
