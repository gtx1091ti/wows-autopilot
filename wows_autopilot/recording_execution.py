"""Recording-only bridge through the same dispatcher as the native controller.

No caller-supplied IO backend is accepted. Historical records should use preview
only; submit is for explicitly synthetic acknowledgment/actuation experiments.
"""
from copy import deepcopy


class RecordingIO:
    native_input=False
    def __init__(self):self.actions=[];self.available=True
    def check(self):
        if not self.available:raise RuntimeError('recording input availability revoked')
    def key_pulse(self,key,**kwargs):self.check();self.actions.append({'kind':'key','key':key,'simulated':True})
    def click(self,position=None,**kwargs):
        self.check()
        if kwargs.get('before_press'):kwargs['before_press']()
        self.actions.append({'kind':'click','position':position,'ctrl':kwargs.get('ctrl',False),'simulated':True})
    def aim_step(self,dx,dy):self.check();self.actions.append({'kind':'move_relative','delta':[dx,dy],'simulated':True})


class RecordingExecutionAdapter:
    native_input=False
    def __init__(self,controller):self.controller=controller;self._io=RecordingIO();self.previews=[]
    @property
    def actions(self):return deepcopy(self._io.actions)
    def record_preview(self,plan):
        row={k:deepcopy(v) for k,v in plan.items() if k not in ('world','current','desired')}
        self.previews.append(row);return row
    def preview(self,decision,now,**kwargs):
        plan=self.controller.preview_execution(decision,now,**kwargs);self.record_preview(plan);return plan
    def submit(self,decision,now,**kwargs):
        plan=self.preview(decision,now,**kwargs)
        return self.controller._dispatch_execution(plan,self._io,now)

    def submit_ammunition(self,action,world,frame,now_game,*,clock_game=None):
        """Only record the declared key sequence; actual ACK must arrive later."""
        feedback=getattr(self.controller,'ammunition_feedback',None)
        if feedback is None:raise ValueError('ammunition confirmation not configured')
        identity=(world.source_session,world.battle_serial,world.sequence)
        if self.controller.executed_frame==identity:raise ValueError('input already consumed this frame')
        if getattr(self.controller,'execution_failed',False):raise ValueError('recording execution stopped')
        self._io.check()
        feedback.submitted(action,world,frame,now_game)
        actor=self.controller.main_executor
        if actor is not None:actor.set_release_blocker('ammunition','pending_or_unvalidated_ammunition')
        self.controller.executed_frame=identity
        receipt={'kind':'recorded_ammunition_sequence','request_id':action['request_id'],
            'requested_pulses':action['presses'],'confirmed_recorded_pulses':0,'native_inputs':0,
            'selection_acknowledged':False,'sequence_complete':False}
        try:
            for _ in range(action['presses']):
                checked=now_game if clock_game is None else clock_game()
                feedback.validate_pending_input(action,world,frame,checked)
                self._io.key_pulse(action['key']);receipt['confirmed_recorded_pulses']+=1
        except Exception as error:
            receipt.update(error=str(error),partial=receipt['confirmed_recorded_pulses']>0)
            self.controller.execution_failed=True;self.controller.last_execution_outcome=deepcopy(receipt)
            raise
        receipt['sequence_complete']=True;self.controller.last_execution_outcome=deepcopy(receipt)
        return receipt
