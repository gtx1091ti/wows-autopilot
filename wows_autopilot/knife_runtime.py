"""Torpedo-only duty. Reuse the original capture, input gate, worker and lifecycle."""
from dataclasses import replace
import json
from math import isfinite
from .combat_runtime import CombatRuntime
from .knife_director import KnifeDirector
from .knife_view import KnifeView
from .observation_expiry import ObservationExpired


class KnifeRuntime(CombatRuntime):
    knife_only=True

    def __init__(self, controller, acquisition, *args, **kwargs):
        gate=controller.training_gate
        provider=controller.decision_provider
        if (not isinstance(provider,KnifeDirector) or provider.kit is None or not gate
                or not controller.independent_controls or controller.main_executor is not None
                or controller.weapons is not None or acquisition is not None or kwargs.get('allow_fire')
                or not {'camera','navigation','torpedo_trial','weapon_selection'}<=gate.scope.allowed_actions
                or gate.scope.allowed_actions & {'fire','main_he','secondary_lock'}):
            raise ValueError('knife runtime requires exclusive scoped torpedo duty')
        cal=json.loads((provider.root/'output/wide-camera-response-calibration.json').read_bytes())
        scale=cal['axes']['x']['radians_per_count']
        if cal['mode']!='wide' or str(cal['build'])!='13699633' or not isfinite(scale) or scale<=0:
            raise ValueError('invalid wide camera calibration')
        self.knife_view=KnifeView(provider,1./scale)
        super().__init__(controller,acquisition,*args,**kwargs)

    def _observe_camera_response(self,frame,mapping):
        # Wide yaw uses angular counts, not pixels. The shared viewport
        # contract still checks the actual stage and current client rectangle.
        return None

    def suspend_inputs(self,io,reason):
        self.controller.decision_provider.salvos.interrupt()
        return super().suspend_inputs(io,reason)

    def resume_from_operator(self,sequence,manual_through):
        if not super().resume_from_operator(sequence,manual_through):
            return False
        self.knife_view.discard()
        self.controller.decision_provider.reset_route()
        return True

    def _current_order(self,order):
        if not order or not self.training_gate.current(order):
            return False
        knife=order['foundation']['proposal']['strategy']['knife']
        inv=self.controller.decision_provider.salvos.snapshot()
        spent=knife['phase']=='ram' or knife['reason']=='spent_seek_large'
        if inv.generation!=knife['generation']:
            return False
        if knife.get('measurementError') and not spent:
            return True
        return inv.ram==spent and (not spent or self.controller.decision_provider.salvos.last>=self.world.game_clock)

    def drive_knife(self,io,packet,new_frame,now_utc):
        """One fresh decision per whole frame, continuous independent sight updates."""
        gate=self.training_gate
        now=gate.times()['now_game']
        fresh=self.knife_view.observe(self,packet,new_frame,now_utc)
        self._stage='knife_decision'
        try:
            result=self.worker.poll()
        except (ObservationExpired,TimeoutError) as error:
            self._missed_plan(str(error),self.world.sequence)
            result=None
        if result is not None:
            source=result['world']
            if (source.source_session,source.battle_serial)!=self.context:
                raise ValueError('knife worker returned another battle')
            proposal=(result.get('foundation') or {}).get('proposal')
            if (not proposal or source.sequence<=self._discard_through_sequence or
                    not proposal['issuedAt']<=now<=proposal['expiresAt']):
                self._missed_plan('stale_knife_order',source.sequence)
            else:
                gate.accept(result)
                self.decision=result
                self.accepted_decisions+=1
                self._waiting_for_new_lease=False
                self.frame_timing['planner']=getattr(self.worker,'last_timing',None)
                if self._current_order(result):
                    self._stage='knife_navigation'
                    action=self.controller.execute(result,io,self.clock(),current_frame=self.frame,
                        current_world=replace(self.world,age_seconds=gate.times()['now_game']-self.world.game_clock),
                        allow_navigation=self.allow_navigation,allow_auxiliary=self.allow_auxiliary,
                        allow_secondary_lock=False,resource_only='non_view')
                    self._record_helm_expiry(result,'execution')
                    self.events.append(dict(kind='tactical_decision',source_frame=source.sequence,
                        focus_id=result['focus_id'],navigation=result['navigation'],input=action,
                        knife=proposal['strategy']['knife']))
        if result is None and self._current_order(self.decision) and not self._waiting_for_new_lease:
            if new_frame and self.allow_auxiliary:
                self.controller.execute(self.decision,io,self.clock(),current_frame=self.frame,
                    current_world=replace(self.world,age_seconds=gate.times()['now_game']-self.world.game_clock),
                    allow_navigation=False,allow_auxiliary=True,allow_secondary_lock=False,
                    resource_only='consumables')
            if self.worker.future is None and (new_frame or
                    self.controller.feedback.take_interval_wakeup(self.world.sequence,self.clock())):
                self._continue_navigation_after_ack(io,gate.times()['now_game'])
        if self.worker.future is None and self.submitted_identity!=self.identity:
            if not self._current_sample('submission'):
                return
            if self.worker.submit(self.frame,self.clock(),now_utc,self._motion_sample):
                self.submitted_identity=self.identity
        if self._current_order(self.decision) and not self._waiting_for_new_lease:
            self.knife_view.tick_view(self,io,fresh,new_frame)
