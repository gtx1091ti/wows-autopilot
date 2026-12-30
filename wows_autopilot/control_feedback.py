"""Single-input feedback arbiter for discrete telegraph and latched rudder."""
from .control_rollout import Controls


THROTTLE_INTERVAL = .25
# Live input remains one step per fresh acknowledged control snapshot. The
# minimum pulse spacing is shorter than the 0.5 s observation period so that
# callback jitter cannot waste an entire frame after a successful ACK.
RUDDER_INTERVAL = .25
FORECAST_ACK_INTERVAL = .5

def available_controls(world,current,desired):
    jammed=getattr(world,'jammed_axes',())
    return Controls(current.telegraph if 'telegraph' in jammed else desired.telegraph,
                    current.rudder if 'rudder' in jammed else desired.rudder)

def next_axis(current,desired,jammed=()):
    """Which latched axis the next single input steps.

    Live battle 4 (2026-12-09): a fixed telegraph-first order let a flickering telegraph request
    (3/4 / full / stop every 0.5 s) starve the rudder for 35 s while the planner asked for full rudder;
    the hull held a broadside course and was sunk. The rudder now goes first. The telegraph keeps
    priority when braking or reversing (desired <= 0) and while getting under way (current <= 1/4:
    the rudder has little authority before the hull has way on).
    """
    telegraph=current.telegraph!=desired.telegraph and 'telegraph' not in jammed
    rudder=current.rudder!=desired.rudder and 'rudder' not in jammed
    if telegraph and rudder:
        return 'telegraph' if desired.telegraph<=0 or current.telegraph<=1 else 'rudder'
    return 'telegraph' if telegraph else 'rudder' if rudder else None

def navigation_interval(key):
    return THROTTLE_INTERVAL if key in ('w','s') else RUDDER_INTERVAL


class ControlFeedback:
    def __init__(self,timeout=3,*,recover_initial_throttle=False,replan_missed_input=False):
        self.timeout=timeout;self.pending=None
        self.departure_open=recover_initial_throttle
        self.departure_misses=0
        self.retry_not_before=0.
        self.last_departure_miss=None
        self.opening_retry=False
        self.last_unchanged_frame=None
        self.unchanged_frames=0
        self.replan_missed_input=replan_missed_input
        self.missed_frame=None

    def pending_command(self):
        pending = self.pending
        if pending is None:
            return None
        expected, sequence, sent = pending
        return self.pending_axis, expected, sequence, sent

    def acknowledge(self,current,frame_id,now,jammed_axes=()):
        if current!=Controls(0,0):self.departure_open=False
        if self.pending:
            expected,previous_frame,sent=self.pending
            if frame_id>previous_frame and (getattr(current,self.pending_axis)==getattr(expected,self.pending_axis) or self.pending_axis in jammed_axes):
                self.pending=None
                self.opening_retry=False
            else:
                if self.opening_retry and frame_id>previous_frame:
                    if current!=Controls(0,0):self.opening_retry=False
                    elif self.last_unchanged_frame is None or frame_id>self.last_unchanged_frame:
                        self.last_unchanged_frame=frame_id
                        self.unchanged_frames+=1
                if now-sent>=self.timeout:
                    if self.opening_retry and self.unchanged_frames>=3 and frame_id==self.last_unchanged_frame:
                        # Drop the unacknowledged request. The current planner
                        # and path check must select and authorize any next key.
                        self.departure_misses+=1
                        # The first confirmed miss is retried on the next valid
                        # proposal. Repeated misses yield time to the rest of
                        # the battle loop while the game still reports STOP.
                        delay=min(12., self.timeout*(self.departure_misses-1))
                        self.retry_not_before=now+delay
                        self.last_departure_miss={'sent_frame':previous_frame,'last_frame':frame_id,
                            'unchanged_frames':self.unchanged_frames,'misses':self.departure_misses,
                            'retry_delay_seconds':delay,'actual_telegraph':current.telegraph}
                        self.pending=None
                        self.opening_retry=False
                    elif self.replan_missed_input and frame_id>previous_frame:
                        self.pending=None;self.opening_retry=False
                        self.missed_frame=frame_id
                    else:raise RuntimeError('control input was not acknowledged')
        return self.pending is None

    def preview_key(self,current,desired,frame_id,now):
        """Use current acknowledgments, but do not reserve an unsent input."""
        if not self.acknowledge(current,frame_id,now):return None
        if self.missed_frame is not None and frame_id<=self.missed_frame:return None
        if self.departure_open and current.telegraph<desired.telegraph and now<self.retry_not_before:return None
        axis=next_axis(current,desired)
        if axis=='telegraph':key='w' if desired.telegraph>current.telegraph else 's'
        elif axis=='rudder':key='e' if desired.rudder>current.rudder else 'q'
        else:return None
        return key

    def submitted(self,key,current,desired,frame_id,now):
        """Record a successfully inserted one-step command, awaiting observation."""
        if self.pending is not None:raise ValueError('another control input awaits acknowledgment')
        proposed=self.preview_key(current,desired,frame_id,now)
        if proposed is None or proposed!=key:raise ValueError('control submission no longer matches proposal')
        if key in ('w','s'):expected=Controls(current.telegraph+(1 if key=='w' else -1),current.rudder)
        else:expected=Controls(current.telegraph,current.rudder+(1 if key=='e' else -1))
        self.pending=(expected,frame_id,now)
        self.pending_axis='telegraph' if key in ('w','s') else 'rudder'
        self.opening_retry=(self.departure_open and key=='w'
                            and current==Controls(0,0) and desired.telegraph==4)
        self.departure_open=self.opening_retry
        self.last_unchanged_frame=None
        self.unchanged_frames=0

    def next_key(self,current,desired,frame_id,now):
        """Legacy combined preview/submission API for existing bounded callers."""
        key=self.preview_key(current,desired,frame_id,now)
        if key:self.submitted(key,current,desired,frame_id,now)
        return key


def helm_axis(key):
    if key in ('w','s'):return 'telegraph'
    if key in ('q','e'):return 'rudder'
    raise ValueError('expected a helm key')


class ParallelHelmFeedback:
    """One confirmed-step stream per latched control; never predict a receipt."""
    def __init__(self):
        self.axes={axis:ControlFeedback(replan_missed_input=True) for axis in ('telegraph','rudder')}
        self.sent_from={}
        self.reconcile={}
        self.last_conflict={}
        # Only a new HUD detent proves the game is accepting controls.
        # SendInput success, elapsed time and a resized client do not.
        self.last_helm_ack_frame=-1
        self.unanswered={}
        self._unchanged={}
        self.last_sent={axis:float('-inf') for axis in self.axes}
        self.departure_open=True
        self.departure_misses=0
        self.last_departure_miss=None
        self._neutral_samples=0
        self._neutral_seq=-1
        self._interval_wakeup=None
        self._companion_wakeup=None

    def forget_activation_evidence(self):
        """Do not carry a stalled-input diagnosis across a manual handoff."""
        self.last_helm_ack_frame=-1
        self.unanswered.clear()
        self._unchanged.clear()
        self.departure_misses=0

    @staticmethod
    def axis_goal(current,desired,axis):
        return Controls(desired.telegraph,current.rudder) if axis=='telegraph' else Controls(current.telegraph,desired.rudder)

    def pending_commands(self):
        return [p for f in self.axes.values() if (p:=f.pending_command()) is not None]

    def pending_command(self):
        commands=self.pending_commands()
        return commands[0] if len(commands)==1 else None

    def acknowledge(self,current,frame_id,now,jammed_axes=()):
        # The helm has independent ACKs: a moving rudder does not confirm W.
        for axis,feedback in self.axes.items():
            actual=getattr(current,axis)
            previous=self.unanswered.get(axis)
            if previous and (actual!=previous['detent'] or now-previous['observed_at']>2*feedback.timeout):
                # A delayed detent or unrelated later command breaks the
                # chain of consecutive misses. Neither proves a current stall.
                del self.unanswered[axis]
            if type(actual) is not int or axis in jammed_axes:
                self._unchanged.pop(axis,None)
                self.unanswered.pop(axis,None)
                continue
            if axis in self.reconcile:
                prior_frame,prior_value=self.reconcile[axis]
                if frame_id>prior_frame:
                    if actual==prior_value:
                        del self.reconcile[axis]
                    else:
                        self.reconcile[axis]=(frame_id,actual)
                        feedback.missed_frame=frame_id
            command=feedback.pending_command()
            if not command or frame_id<=command[2]:
                continue
            _,expected,issued,stamp=command
            before=self.sent_from[axis]
            if actual==getattr(expected,axis) and actual!=before:
                self.last_helm_ack_frame=max(frame_id,self.last_helm_ack_frame)
                self.unanswered.clear()
                self._unchanged.pop(axis,None)
            elif actual==before:
                last,count=self._unchanged.get(axis,(issued,0))
                if frame_id>last:
                    count+=1
                    self._unchanged[axis]=(frame_id,count)
                if (count>=3 and now-stamp>=feedback.timeout and
                        issued>=self.last_helm_ack_frame and not self.departure_open):
                    prior=self.unanswered.get(axis)
                    if not prior or prior['sent_frame']!=issued:
                        self.unanswered[axis]=dict(sent_frame=issued,source_frame=frame_id,
                            detent=actual,observed_at=now,unchanged_frames=count,
                            misses=(prior['misses'] if prior else 0)+1)
            if actual in (before,getattr(expected,axis)):
                continue
            # A different detent contradicts the entire one-step forecast.
            # Require another stable sample before accepting a fresh order.
            feedback.pending=None
            feedback.missed_frame=frame_id
            self.unanswered.clear()
            self._unchanged.pop(axis,None)
            self.reconcile[axis]=(frame_id,actual)
            self.last_conflict[axis]=dict(axis=axis,source_frame=frame_id,sent_frame=issued,
                before=before,expected=getattr(expected,axis),observed=actual,elapsed=now-stamp)
        if current.telegraph!=0:self.departure_open=False
        throttle=self.axes['telegraph']
        pending=throttle.pending_command()
        if self.departure_open and pending and pending[1].telegraph==1 and 'telegraph' not in jammed_axes:
            _,_,sent_frame,stamp=pending
            if frame_id>max(sent_frame,self._neutral_seq):
                self._neutral_samples+=1
                self._neutral_seq=frame_id
            if self._neutral_samples>=3 and now-stamp>=1.5:
                self.departure_misses+=1
                self.last_departure_miss=dict(sent_frame=sent_frame,last_frame=frame_id,
                    unchanged_frames=self._neutral_samples,misses=self.departure_misses,actual_telegraph=0)
                throttle.pending=None
                throttle.missed_frame=frame_id
        states=[f.acknowledge(current,frame_id,now,jammed_axes) for f in self.axes.values()]
        return all(states)

    def keys(self,current,desired,frame_id,now):
        self.acknowledge(current,frame_id,now)
        keys=[]
        deadlines=[]
        self._interval_wakeup=None
        self._companion_wakeup=None
        for axis,f in self.axes.items():
            key=f.preview_key(current,self.axis_goal(current,desired,axis),frame_id,now)
            if not key:continue
            if now-self.last_sent[axis]>=navigation_interval(key):keys.append(key)
            else:deadlines.append(self.last_sent[axis]+navigation_interval(key))
        # Schedule a single re-evaluation, never a stored key or path permit.
        if deadlines and not keys:
            self._interval_wakeup=(frame_id,min(deadlines))
        elif deadlines:
            # A ready axis must not discard the other one's upcoming
            # observation check. Only arm it on successful reservation.
            self._companion_wakeup=(frame_id,min(deadlines),tuple(keys))
        return keys

    def take_interval_wakeup(self,frame_id,now):
        if self._interval_wakeup is None:return False
        source,due=self._interval_wakeup
        if source==frame_id and now<due:return False
        self._interval_wakeup=None
        return source==frame_id

    def preview_key(self,current,desired,frame_id,now):
        keys=self.keys(current,desired,frame_id,now)
        preferred=next_axis(current,desired)
        return next((key for key in keys if helm_axis(key)==preferred),keys[0] if keys else None)

    def submitted(self,key,current,desired,frame_id,now):
        axis=helm_axis(key)
        self._interval_wakeup=None
        self._unchanged.pop(axis,None)
        self.axes[axis].submitted(key,current,self.axis_goal(current,desired,axis),frame_id,now)
        companion=self._companion_wakeup
        if companion and companion[0]==frame_id and key in companion[2]:
            self._interval_wakeup=companion[:2]
        self._companion_wakeup=None
        self.sent_from[axis]=getattr(current,axis)
        self.last_sent[axis]=now
        if axis=='telegraph':
            self._neutral_samples=0
            self._neutral_seq=frame_id
