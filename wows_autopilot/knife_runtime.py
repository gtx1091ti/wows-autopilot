"""Knife duty. Torpedo sight, helm and ship depth charges share one battle lease."""
from dataclasses import replace
import json
from math import isfinite
from .combat_runtime import CombatRuntime
from .fire_budget import main_reservations
from .knife_director import KnifeDirector
from .knife_view import KnifeView
from .knife_gunnery import needs_torpedo_view
from .knife_depth import submarines, drop_gap
from .weapon_ui import observed_weapon_mode
from .world_state import component_rows
from .control_rollout import Controls
from .windows_input import InputPreconditionRejected
from .observation_expiry import ObservationExpired


def pass_body(decision):
    strategy=decision['foundation']['proposal']['strategy']
    return strategy.get('knife') or strategy.get('closeEncounter') or {}


class PassWeapons:
    """Both DD roles hand the one camera to the same calibrated sight."""
    def _init_sight(self,provider):
        cal=json.loads((provider.root/'output/wide-camera-response-calibration.json').read_bytes())
        scale=cal['axes']['x']['radians_per_count']
        if cal['mode']!='wide' or str(cal['build'])!='13699633' or not isfinite(scale) or scale<=0:
            raise ValueError('invalid wide camera calibration')
        self.knife_view=KnifeView(provider,1./scale)

    def _wants_torpedoes(self,decision,now):
        body=pass_body(decision)
        inventory=self.knife_view.director.salvos.snapshot()
        return bool(inventory.pending or (self._torpedo_clicks_left() and
            needs_torpedo_view(body,inventory,decision.get('focus_id'),now,held=self._view_bank)))

    def _can_fire_guns(self,decision,now):
        """Repeat the handoff check at each individual mouse-down."""
        if (decision is not self.decision or not self.allow_fire or self._view_bank is not None or
                self.input_handoff or self._operator_helm_only or self._waiting_for_new_lease or
                not self._current_order(decision) or self._wants_torpedoes(decision,now)):
            return False
        body=pass_body(decision)
        return (body.get('mainTarget') is not None and body['mainTarget']==decision['focus_id']
                and observed_weapon_mode(self.frame)==0)

    def _yield_guns(self,now,reason):
        self._select_observation(None,now,reason)
        if self.mode is not None or self.actor.moving or self.actor.pending or self.actor.candidate:
            self.actor.interrupt(reason)
            self.acquisition.reset()
        self.target_context=self.mode=self.exchange.pending=None
        self._scope_gap=None
        self._lock_retry_after=0.

    def _drive_weapon(self,io,packet,fresh,new_frame):
        """One view writer per tick. Steering and depth charges run first."""
        if self._operator_helm_only or self.input_handoff or not self._current_sample('knife_camera'):
            return
        gate=self.training_gate
        now=gate.times()['now_game']
        decision=self.decision
        body=pass_body(decision)
        camera=component_rows(self.frame,'camera')
        if len(camera)!=1:return
        camera=camera[0]
        slot=observed_weapon_mode(self.frame)
        want=self._wants_torpedoes(decision,now)
        if want:
            bank=(decision.get('focus_id'),body.get('side'))
            if self._view_bank!=bank:
                self.events.append(dict(kind='knife_view_owner',owner='torpedo',target=bank[0],
                    side=bank[1],source_frame=self.world.sequence,game_clock=now))
            self._view_bank=bank
            self._yield_guns(now,'torpedo preparation')
            if not self.acquisition.return_to_wide(camera,io,self.clock(),'knife_return_to_wide',self.world.sequence):
                return
            self.knife_view.tick_view(self,io,fresh,new_frame)
            return
        if self._view_bank is not None:
            self.events.append(dict(kind='knife_view_owner',owner='main',target=decision.get('focus_id'),
                                    source_frame=self.world.sequence,game_clock=now))
            self._view_bank=None
            self.knife_view.clear_motion()
        # Never interpret key delivery as a weapon switch. Wait for the
        # original HUD and any fresher launcher packet to agree.
        sight=self.knife_view.sight
        if fresh and sight is not None and sight.slot!=slot:
            return
        if slot!=0:
            self._yield_guns(now,'waiting for main battery')
            if (slot!=2 or camera.get('isAnimating') is not False or camera.get('observing')
                    or camera.get('isTactical') or self._last_main_slot is not None and
                    (self.world.sequence==self._last_main_slot[0] or now-self._last_main_slot[1]<1.15)):
                return
            def check(stamp):
                return (decision is self.decision and self._current_order(decision) and
                        not self._wants_torpedoes(decision,stamp))
            io.knife_restore_main(check=check)
            self._last_main_slot=(self.world.sequence,now)
            return
        self._last_main_slot=None
        if main_reservations(self.actor)>=self.actor.max_shots and self.actor.active_shot is None:
            self._yield_guns(now,'main battery budget consumed')
            self.acquisition.return_to_wide(camera,io,self.clock(),'knife_gun_budget_spent',self.world.sequence)
            return
        if now-self.knife_view.last_slot<.52:
            return
        self._stage='knife_support_fire'
        self._drive_main_battery(io,packet,new_frame)


class KnifeRuntime(PassWeapons,CombatRuntime):
    knife_only=True

    def __init__(self, controller, acquisition, *args, **kwargs):
        gate=controller.training_gate
        provider=controller.decision_provider
        armed=bool(kwargs.get('allow_fire'))
        parts=(controller.main_executor,controller.weapons,acquisition)
        if (not isinstance(provider,KnifeDirector) or provider.kit is None or not gate
                or not controller.independent_controls or provider.support_fire!=armed
                or any((part is not None)!=armed for part in parts)
                or not {'camera','navigation','torpedo_trial','weapon_selection'}<=gate.scope.allowed_actions
                or gate.scope.allowed_actions & {'fire','main_he','secondary_lock'}!=(
                    {'fire','main_he'} if armed else set())):
            raise ValueError('knife runtime requires torpedo duty and matching optional main battery')
        self._init_sight(provider)
        self.depth=provider.depth if 'depth_charge' in gate.scope.allowed_actions else None
        self._view_bank=None
        self._last_main_slot=None
        super().__init__(controller,acquisition,*args,**kwargs)
        if armed:
            gate.knife_main_check=self._can_fire_guns

    def _observe_camera_response(self,frame,mapping):
        # Wide yaw uses angular counts, not pixels. The shared viewport
        # contract still checks the actual stage and current client rectangle.
        if self.actor is not None:
            return super()._observe_camera_response(frame,mapping)

    def suspend_inputs(self,io,reason):
        self.controller.decision_provider.salvos.interrupt()
        self._view_bank=None
        self._last_main_slot=None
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
        spent=knife.get('ramInventory',knife['phase']=='ram' or knife['reason']=='spent_seek_large')
        if inv.generation!=knife['generation']:
            return False
        if knife.get('measurementError') and not spent:
            return True
        return inv.ram==spent and (not spent or self.controller.decision_provider.salvos.last>=self.world.game_clock)

    def _drop_depth(self,io):
        gate=self.training_gate
        depth=self.depth
        intent=gate.accepted_depth
        if (not intent or intent.get('state')!='drop' or depth.pending
                or gate.depth_reserved==gate.lease.source_sequence
                or self._operator_helm_only or self.input_handoff or not self.allow_auxiliary
                or self.world.sequence!=intent['source'] or not self._current_sample('depth_charge')):
            return
        budget=gate.scope.budget
        if budget['reserved']['depth_charge_keys']>=budget['limits']['depth_charge_keys']:
            return
        d=self.controller.decision_provider
        w=self.world
        if (d.field_binding.source!='field' or d.water is None or not self._motion_sample
                or w.rudder_command is None or w.telegraph is None):
            return
        cmd=Controls(w.telegraph,w.rudder_command)
        model=d.fleet_models.for_world(w)[0]
        def check(now):
            sub=next((s for s in submarines(w,self.frame) if s.uid==intent['submarine']
                      and s.parameter==intent['parameter']),None)
            return (not depth.pending and self.world is w and gate.current(self.decision)
                    and gate.frame is self.frame and d.field_binding.source=='field' and sub is not None
                    and drop_gap(depth.battery,sub,w,self._motion_sample.state,cmd,model,d.water,now) is not None)
        try:
            io.depth_charge(intent,check=check)
        except InputPreconditionRejected as error:
            self.events.append(dict(kind='depth_charge_rejected',reason=str(error)[:160]))
            return
        key=intent['binding']
        depth.pending=((key['weapon'],key['mount']),intent['submarine'],gate.times()['now_game'],False)

    def drive_knife(self,io,packet,new_frame,now_utc):
        """One fresh decision per whole frame, continuous independent sight updates."""
        gate=self.training_gate
        now=gate.times()['now_game']
        if new_frame and self.depth:
            receipt=self.depth.receipt(self.world,self.frame)
            if receipt:
                self.events.append(receipt)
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
        if self.actor is not None:
            self._observe_main_feedback(new_frame,gate.times()['now_game'])
        if self._current_order(self.decision) and not self._waiting_for_new_lease:
            if self.depth and result is not None:
                self._drop_depth(io)
            if self.actor is not None:
                self._drive_weapon(io,packet,fresh,new_frame)
            else:
                self.knife_view.tick_view(self,io,fresh,new_frame)


class GunboatRuntime(PassWeapons,CombatRuntime):
    """Run the normal director and fire loop until a bound opportunity arises."""
    close_quarters=True

    def __init__(self,controller,acquisition,*args,**kwargs):
        from .gunboat_encounter import CloseEncounters
        duty=getattr(controller.decision_provider,'close_encounters',None)
        gate=controller.training_gate
        if (not isinstance(duty,CloseEncounters) or not controller.independent_controls or
                not gate or not gate.scope.battle_binding or not kwargs.get('allow_fire') or
                not kwargs.get('allow_navigation') or not acquisition or
                not {'camera','navigation','fire','main_he','weapon_selection','torpedo_trial'}
                <=gate.scope.allowed_actions):
            raise ValueError('explicit, bounded gunboat encounter role required')
        self._init_sight(duty)
        self._view_bank=None
        self._last_main_slot=None
        super().__init__(controller,acquisition,*args,**kwargs)
        gate.knife_main_check=self._can_fire_guns

    def _current_order(self,order):
        return bool(order and self.training_gate.current(order))

    def _can_fire_guns(self,decision,now):
        return (decision is self.decision and self.allow_fire and self._view_bank is None and
                not self.input_handoff and not self._operator_helm_only and not self._waiting_for_new_lease
                and self._current_order(decision) and not self._wants_torpedoes(decision,now)
                and observed_weapon_mode(self.frame)==0)

    def suspend_inputs(self,io,reason):
        self.knife_view.director.salvos.interrupt()
        self.knife_view.discard()
        self._view_bank=self._last_main_slot=None
        return super().suspend_inputs(io,reason)

    def resume_from_operator(self,sequence,manual_through):
        if not super().resume_from_operator(sequence,manual_through):return False
        self.knife_view.director.reset()
        self.knife_view.discard()
        return True

    def _gunboat_weapons(self,io,packet,new_frame,now_utc,yielding,slot_busy):
        d=self.knife_view.director
        current=self._current_order(self.decision)
        body=pass_body(self.decision) if current else None
        changing=bool(self._view_bank or d.salvos.snapshot().pending or observed_weapon_mode(self.frame)==2)
        if body or changing:
            fresh=self.knife_view.observe(self,packet,new_frame,now_utc) if d.kit else False
            self.events.extend(d.salvos.drain())
            if not current or self._waiting_for_new_lease:return
            if changing or self._wants_torpedoes(self.decision,self.training_gate.times()['now_game']):
                return self._drive_weapon(io,packet,fresh,new_frame)
        if self.knife_view.last_slot>0 and self.training_gate.times()['now_game']-self.knife_view.last_slot<.52:
            return
        return self._drive_main_battery(io,packet,new_frame,yielding=yielding,slot_busy=slot_busy)
