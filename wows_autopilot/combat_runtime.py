"""Slow tactical worker and fast structured fire control on one input owner."""
import time
from dataclasses import replace
from threading import get_ident
from math import isclose,isfinite,atan2,pi,radians
from .torpedo_hud import current_torpedo_options
from .torpedo_slot_exchange import TorpedoSlotExchange
from .training_torpedo_cycle import TrainingTorpedoCycle, review_for, can_enter, helm_allowed
from .world_state import WorldBuilder,component_rows
from .moving_aim_request import ProjectionExchange
from .fire_budget import main_reservations
from .tactical_worker import TacticalWorker
from .target_acquisition import TargetLockTimeout,locked_target_in_view,target_in_view
from .capture_projection import body_projection,scope_alignment
from .training_execution import ScopedTrainingInput, ObservationLeaseExpired
from .observation_expiry import ObservationExpired
from .windows_input import InputFocusUnavailable,OperatorTakeover
from .weapon_ui import decode_main_ui,weapon_subject
from .main_reload_observation import decode_main_reload
from .reload_view_cycle import DEFAULT_PREAIM_SECONDS
from .map_projection_calibration import MapProjectionCalibrator
from .static_map_dimensions import load_default_static_maps
from .viewport_contract import (hud_marker_ui, validate_stage_client_mapping, viewport_signature,
                                projection_stage_matches, same_full_viewport)
from .viewport_evidence import ViewportEvidence
from .camera_response import scope_pixels_per_count


def _scope_reference_key(reference):
    """Snapshot only the two calibration pairs and scalars used by the gain."""
    if not isinstance(reference,dict):return None
    size=reference.get('reference_stage_ui')
    gains=reference.get('pixels_per_count')
    if (not isinstance(size,(tuple,list)) or len(size)!=2 or
            not isinstance(gains,(tuple,list)) or len(gains)!=2):
        return None
    return (reference.get('schema'),reference.get('mode'),reference.get('reference_fov'),
            size[0],size[1],gains[0],gains[1])


SECONDARY_YIELD_AFTER_SECONDS=.5  # user rule 12-09: a ready priority lock waits at most ~0.5 s for main aim
SECONDARY_WANT_GRACE_SECONDS=2.  # one-frame dropouts of the wanted lock do not restart its wait
SECONDARY_DECLINED_REASONS=frozenset(('retain_confirmed_secondary_priority','attempts_pending_or_suppressed',
    'already_confirmed','secondary_lock_not_allowed','target_not_current_enemy','target_outside_window','stage_dimensions_unavailable'))

def _still_automatic(io):
    # A key toggle can arrive between two frame polls, including while
    # releasing keys for a focus refresh. Never act for the previous owner.
    control=getattr(io.raw,'operator_control',None)
    return control is None or control.ownership()==(False,io.raw.operator_epoch)


def camera_view_status(status,proposal,target_id,now,*,entering=False):
    # Keep a future opportunity in the plan, but do not zoom into an island
    # solely because the UI reopened early. Never extend the decision lease.
    left=(status or {}).get('remaining_seconds')
    early=bool(status and status.get('reason')=='available_unfired_guns'
               and type(left) in (int,float) and left>status.get('preaim_seconds',DEFAULT_PREAIM_SECONDS))
    if not (entering or early):return status
    issued,expires=proposal.get('issuedAt'),proposal.get('expiresAt')
    if not (all(type(t) in (int,float) and isfinite(t) for t in (issued,expires))
            and issued<=now<=min(expires,issued+1.5)):
        return status
    rows=(proposal.get('strategy') or {}).get('currentLineReview') or []
    row=next((r for r in rows if r.get('target')==str(target_id)),None)
    view=(row or {}).get('cameraNow') or {}
    if view.get('blocked') is True and (early or entering and view.get('screened') is True):
        return dict(status or {},phase='wide_reload',wide_reload=True,reason='early_view_behind_terrain')
    return status


def can_start_tracking(world,frame,target,reload_status,ui,countdown,*,require_ui=True):
    """Admit observation only. Never infer permission to fire from a turret angle."""
    status=reload_status or {}
    left=status.get('remaining_seconds')
    timely=not status.get('wide_reload') or (type(left) in (int,float) and
        0<=left<=status.get('preaim_seconds',DEFAULT_PREAIM_SECONDS)+2.)
    if not timely:return False
    if require_ui and ui and (ui.get('source_frame')!=world.sequence or ui.get('missing')):return False
    if not ui or ui.get('state')!='decoded_ui_observation':
        # The normal camera acquisition path is still usable with no timer.
        # This cannot enable pre-warming a known long reload.
        return not require_ui and not status.get('wide_reload')
    own=next((s for s in world.ships if s.own),None)
    a=getattr(own,'metric_xz_km',None);b=getattr(target,'metric_xz_km',None)
    if not a or not b:return False
    direction=atan2(b[0]-a[0],b[1]-a[1])
    yaws={g.get('id'):g.get('yaw') for g in component_rows(frame,'gun') if g.get('type')==0}
    timed=(countdown or {})
    seconds=timed.get('remaining_seconds_by_gun') or {}
    verified=(timed.get('unit_semantics_verified') is True and timed.get('source_frame')==world.sequence)
    for gun in ui.get('guns',[]):
        if gun.get('state_name') not in ('READY','RELOAD'):continue
        gid=gun['ui_gun_id'];yaw=yaws.get(gid)
        if gun['state_name']=='RELOAD':
            eta=seconds.get(gid,seconds.get(str(gid))) if verified else left
            if type(eta) not in (int,float) or not 0<=eta<=status.get('preaim_seconds',DEFAULT_PREAIM_SECONDS)+2.:continue
        if type(yaw) in (float,int) and isfinite(yaw):
            if abs((yaw-direction+pi)%(2*pi)-pi)<=radians(12):return True
        elif gun.get('aim_ready_from_ui') is True:return True
    return False


class CombatRuntime:
    knife_only=False
    close_quarters=False
    def __init__(self,controller,acquisition,capture_id,publish_request,reserve_shot,*,
                 allow_navigation=False,allow_auxiliary=False,allow_fire=False,fire_mode='single',clock=time.monotonic,
                 reload_view_cycle=None,reload_unit_validation=None,map_projection_calibration=False,require_viewport_binding=False,
                 allow_transient_view_return=False,resume_reader=None,activation_guard=None,reload_coverage=False,scope_contrast=False):
        if controller.main_executor is None and not self.knife_only:raise ValueError('shared main executor required')
        if fire_mode not in ('single','salvo'):raise ValueError('explicit runtime single/salvo mode required')
        self.training_gate=getattr(controller,'training_gate',None)
        self.helm_only=bool(self.training_gate and getattr(self.training_gate.scope,'allowed_actions',None)=={'navigation'})
        self.slot_trial=None
        self.main_shell=None
        self.main_mode=None
        if self.training_gate and 'main_fire_mode' in getattr(self.training_gate.scope,'allowed_actions',()):
            from .main_fire_mode import ModeFeedback
            if (not getattr(controller.main_executor.core,'sap_modes',()) or not allow_fire
                    or fire_mode!='salvo' or not getattr(controller.weapons,'require_fast_weapon',False)):
                raise ValueError('switchable training battery with fast main evidence required')
            self.main_mode=ModeFeedback()
        if self.training_gate and 'main_he' in getattr(self.training_gate.scope,'allowed_actions',()):
            from .main_ammunition import MainHESelection
            self.main_shell=MainHESelection(controller.main_executor.core.battery_parameter)
        self._slot_recheck=None
        self.torpedo_cycle=None
        if not self.knife_only and not self.close_quarters and self.training_gate and 'weapon_selection' in getattr(self.training_gate.scope,'allowed_actions',()):
            if not getattr(controller,'independent_controls',False):
                raise ValueError('weapon slot trial requires independent helm and camera dispatch')
            self.slot_trial=TorpedoSlotExchange()
            if 'torpedo_trial' in self.training_gate.scope.allowed_actions:
                self.torpedo_cycle=TrainingTorpedoCycle()
                provider=getattr(controller,'decision_provider',None)
                if provider is not None:provider.torpedo_posture_authorized=True
        self.controller=controller;self.actor=controller.main_executor;self.acquisition=acquisition
        self.capture_id=capture_id;self.publish=publish_request;self.reserve=reserve_shot
        self.observation_subject=None
        selector=getattr(getattr(self.actor,'core',None),'select_observation',None)
        if callable(selector):selector(None)
        self.allow_navigation=allow_navigation;self.allow_auxiliary=allow_auxiliary;self.allow_fire=allow_fire
        self.fire_mode=fire_mode
        if self.actor is not None and hasattr(self.actor,'timed_salvos'):
            self.actor.timed_salvos=bool(allow_fire and fire_mode=='salvo' and
                getattr(controller.weapons,'require_fast_weapon',False))
            if hasattr(self.actor,'poll_reload_edge'):
                self.actor.poll_reload_edge=self.actor.timed_salvos
        if reload_coverage:
            from .training_profile import ASYMMETRIC, FULL, RAPID
            from .reload_coverage import RapidSalvoCoverage
            scope=getattr(self.training_gate,'scope',None)
            if (not self.actor or not getattr(self.actor,'timed_salvos',False) or
                    getattr(scope,'_profile',None) not in (FULL,RAPID,ASYMMETRIC) or
                    'fire' not in scope.allowed_actions):
                raise ValueError('reload coverage requires a scoped battery salvo')
            self.actor.reload_coverage=RapidSalvoCoverage(combined=True)
        elif self.actor is not None and hasattr(self.actor,'reload_coverage'):
            self.actor.reload_coverage=None
        arena=getattr(controller,'arena',None)
        declared_arena=dict(arena,source=arena.get('source','caller_supplied_arena_dimensions')) if isinstance(arena,dict) else None
        self.clock=clock;self.worker=TacticalWorker(controller,clock);self.builder=WorldBuilder(map_dimensions=declared_arena,
            static_maps=load_default_static_maps())
        self.exchange=ProjectionExchange(capture_id);self.owner=None;self.closed=False
        self.world=self.frame=self.decision=None;self.identity=None;self.submitted_identity=None
        self.anchor_game=self.anchor_mono=None;self.context=None;self.target_context=None;self.mode=None
        self._scope_entry_pending=False
        self._scope_return_start=self._scope_return_cost=None
        self.lock=None;self.events=[];self.accepted_decisions=0;self.discarded_decisions=0;self.projections=0
        self.viewport_discarded_jobs=0
        self.frame_timing={}
        self._late_identity=None
        self._missed_orders=0
        self._stage='observation'
        self.reload_view=reload_view_cycle if reload_view_cycle is not None else getattr(acquisition,'reload_cycle',None)
        self.reload_unit_validation=reload_unit_validation
        self.controller.reload_unit_validation=reload_unit_validation
        self.reload_status=None;self._reload_ui=None;self._reload_observation=None;self._next_reload_projection=0.
        self.map_calibrator=MapProjectionCalibrator(capture_id) if map_projection_calibration else None
        self.map_calibration=None;self._pending_map_proof=None
        self.require_viewport_binding=require_viewport_binding
        self.lens=None
        if (require_viewport_binding and allow_fire and self.training_gate
                and getattr(self.training_gate.scope,'battle_binding',None) and self.actor is not None):
            from .scope_steps import ScopeSteps
            self.lens=ScopeSteps(trial=scope_contrast)
            self.training_gate.lens=self.lens
        self.viewport_mapping=None;self._viewport_signature=None;self._scope_response_signature=None
        self._verified_wide_fov=None
        self.viewport_evidence=ViewportEvidence()
        self._waiting_for_new_lease=False
        self._discard_through_sequence=-1
        self._error_streak=0;self._last_error_at=-1e9;self.recovered_errors=0
        self._secondary_want=None;self._secondary_blockers_reported=None;self._secondary_declined=None
        self._lock_retry_after=0.
        self._scope_gap=None
        self._motion_sample=None
        self.input_handoff=None
        self._operator_return=None
        self._operator_helm_only=False
        self._returned_vehicle=None
        self.allow_transient_view_return=allow_transient_view_return
        self.resume_reader=resume_reader
        self.activation_guard=activation_guard
        self._activation_tried=False
        self._stalled_at_ack=None
        self._stall_recoveries=0
        self._normal_view_count=0
        self._transient_view=False;self._last_normal_frame=-1
        self._secondary_budget_reported=False
        if getattr(controller,'decision_provider',None) is not None and self.training_gate is None:
            raise ValueError('foundation runtime requires bounded training scope')

    def _secondary_budget_available(self):
        check=getattr(self.training_gate,'secondary_available',None)
        if check is None:return True
        available=check()
        if not available and not self._secondary_budget_reported and self.allow_auxiliary:
            self._secondary_budget_reported=True
            self.events.append({'kind':'secondary_lock_budget_degraded',
                'source_frame':self.world.sequence if self.world else None,
                'main_and_navigation_continue':True,'additional_secondary_clicks_allowed':False})
        return available

    def _select_observation(self,subject,now,reason):
        if subject==getattr(self,'observation_subject',None):return
        old=self.observation_subject
        self.observation_subject=subject
        self.exchange.pending=None
        self._next_reload_projection=0.
        selector=getattr(getattr(self.actor,'core',None),'select_observation',None)
        if callable(selector):selector(subject)
        self.events.append(dict(kind='motion_observation_switch',game_clock=now,
            target_id=subject[-1] if subject else None,previous_id=old[-1] if old else None,reason=reason))

    def _own_input(self):
        identity=get_ident()
        if self.owner is None:self.owner=identity
        if identity!=self.owner:raise RuntimeError('combat runtime called from another input thread')

    def _source_age(self):
        if self.world is None or self.anchor_mono is None:return 0.
        return self.anchor_game-self.world.game_clock+self.clock()-self.anchor_mono

    def _current_sample(self,stage):
        """An execution stall may consume a sample after the host's initial age check."""
        self._stage=stage
        if self.training_gate is None:return True
        if self._late_identity==self.identity:return False
        cutoff=getattr(self.training_gate.scope,'max_source_age',.75)
        age=self._source_age()
        if 0<=age<=cutoff:return True
        self._late_identity=self.identity
        self.frame_timing.update(expired_stage=stage,age_ms=round(age*1000,2))
        raise ObservationExpired('latest source expired before '+stage)

    def _missed_plan(self,reason,sequence):
        self.discarded_decisions+=1
        self._missed_orders+=1
        timing=getattr(self.worker,'last_timing',None) or {}
        self.events.append(dict(kind='tactical_result_expired',reason=reason,source_frame=sequence,
            observed_frame=self.world.sequence,consecutive=self._missed_orders,
            timing=timing if timing.get('source_frame')==sequence else None))

    def step(self,frame,projection_packet,io,*,now_utc=None):
        try:
            return self._step(frame,projection_packet,io,now_utc=now_utc)
        except OperatorTakeover:
            io.release_all()
            self.events.append({'kind':'manual_input_blocked','source_frame':self.world.sequence if self.world else None})
        except InputFocusUnavailable:
            self._transient_view=False
            self._normal_view_count=0
            self.suspend_inputs(io,'waiting for game focus')
            self.events.append({'kind':'input_focus_wait','source_frame':self.world.sequence if self.world else None})
        except ObservationExpired as error:
            io.check()
            if getattr(self.controller,'execution_failed',False) or getattr(self.actor,'stopped',False):
                self.recover_from_error(io,error);return None
            if self.knife_only or self.close_quarters:
                self.knife_view.discard()
            if self.actor is not None:
                self.actor.pause_for_order_refresh()
                self.acquisition.trajectory.halt();self.acquisition.route=None
            self.exchange.pending=None;self._waiting_for_new_lease=True
            self.events.append(dict(kind='waiting_for_fresh_order',reason=str(error),stage=self._stage,
                source_frame=self.world.sequence if self.world else None,age_ms=round(self._source_age()*1000,2)))
        except Exception as error:
            # User ruling (feedback.md 33): the model must be able to take over any mid-battle state, so one failed
            # decision or input only discards that decision. Exit only for operator stop, a closed runtime or
            # a changed capture; everything else is recovered and the next frame replans.
            if self._fatal_error(io,error):raise
            self.recover_from_error(io,error)

    @staticmethod
    def _own_view(frame,camera):
        vehicle=(frame.get('own_ship',{}).get('status') or {}).get('vehicle_id')
        return (type(vehicle) is int and vehicle>0 and camera.get('observedShipId')==vehicle and
                camera.get('isTactical') is False)

    def _operator_view(self,world,frame,cameras,own,io):
        """An explicit return is valid for our ship only. Free look owns the lens, not the helm."""
        if self._operator_return is None and self._returned_vehicle is None:return
        camera=cameras[0] if len(cameras)==1 else {}
        previous=self.input_handoff or {}
        if (not own or not own.alive or not own.hp or own.hp<=0 or
                previous.get('reason') not in (None,'observing_camera') or
                not self._own_view(frame,camera) or type(camera.get('observing')) is not bool or
                type(camera.get('isAnimating')) is not bool or
                self._returned_vehicle not in (None,camera['observedShipId']) or
                (self._operator_return is not None and world.sequence<self._operator_return)):
            self._operator_return=None
            self._returned_vehicle=None
            self._operator_helm_only=False
            self._normal_view_count=0
            return False
        if self._operator_return is None:
            # The user returned control for the rest of this ship's life, not
            # for a single free-look transition. A later right drag still owns
            # the lens until the normal view is back. Ordinary zoom is untouched.
            if not camera['observing']:return
            self.suspend_inputs(io,'operator own-ship free look')
            if self.training_gate is not None:self.training_gate.discard_decision()
            self._discard_through_sequence=max(self._discard_through_sequence,world.sequence-1)
            self.decision=self.target_context=self.lock=None
            self._waiting_for_new_lease=True
            self._operator_return=world.sequence
            self._normal_view_count=0
        if previous:
            self.input_handoff=None
            self._transient_view=False
        self._returned_vehicle=camera['observedShipId']
        stable=not camera['observing'] and not camera['isAnimating'] and 0<=world.age_seconds<=.75
        if stable and self._operator_helm_only:
            if world.sequence!=self._last_normal_frame+1:self._normal_view_count=0
            self._last_normal_frame=world.sequence
            self._normal_view_count+=1
            stable=self._normal_view_count>=2
        elif not stable:
            self._normal_view_count=0
        if stable:
            # A plan started in free look cannot authorize a weapon or camera operation.
            if self._operator_helm_only:
                self._discard_through_sequence=max(self._discard_through_sequence,world.sequence-1)
                self._waiting_for_new_lease=True
                if self.training_gate is not None:self.training_gate.discard_decision()
                self.decision=None;self.exchange.pending=None
                self.events.append(dict(kind='operator_view_restored',source_frame=world.sequence,
                                        handback_frame=self._operator_return))
            self._operator_return=None
            self._operator_helm_only=False
            self._normal_view_count=0
        elif not self._operator_helm_only:
            self._operator_helm_only=True
            self.events.append(dict(kind='operator_navigation_restored',source_frame=world.sequence,
                                    handback_frame=self._operator_return))
        return True

    def _can_resume(self,world,frame,cameras,own):
        handoff=self.input_handoff
        if handoff['reason']!='observing_camera':return False
        if not own or not own.alive or not own.hp or own.hp<=0:
            self._transient_view=False;self._normal_view_count=0
            return False
        if (len(cameras)!=1 or cameras[0].get('observing') is not False or not self._own_view(frame,cameras[0])
                or not 0<=world.age_seconds<=.75 or world.sequence<=handoff['source_frame']):
            self._transient_view=False;self._normal_view_count=0
            return False
        if cameras[0].get('isAnimating') is not False:
            # The first normal frame after free look may still be animating.
            # Don't count it as ready, and don't confuse an animation with an owner switch.
            self._normal_view_count=0
            return False
        if world.sequence!=self._last_normal_frame+1:self._normal_view_count=0
        self._last_normal_frame=world.sequence
        self._normal_view_count+=1
        if self._normal_view_count<2:return False
        transient=(self._transient_view and world.sequence<=handoff['source_frame']+5 and
                   0<world.game_clock-handoff['game_clock']<=3.)
        request=self.resume_reader() if self.resume_reader and not transient else None
        explicit=(isinstance(request,dict) and request.get('capture_id')==self.capture_id and
            request.get('context')==list(self.context) and request.get('handoff_frame')==handoff['source_frame']
            and type(request.get('requested_frame')) is int and
            handoff['source_frame']<=request['requested_frame']<world.sequence<=request['requested_frame']+20)
        if not (explicit or transient):return False
        # Drain a pre-handoff planning job without accepting its result. A busy
        # worker must never mutate the newly reanchored observations.
        if self.worker.future is not None:
            if not self.worker.future.done():return False
            try:self.worker.poll()
            except Exception as error:
                self.events.append({'kind':'discarded_handoff_job','reason':str(error)[:160]})
        provider=getattr(self.controller,'decision_provider',None)
        if provider is not None:
            provider.cached=None
            provider.commitment=None
        if self.training_gate is not None:self.training_gate.discard_decision()
        self._discard_through_sequence=world.sequence-1
        self.decision=None;self.submitted_identity=None;self.target_context=None
        self._waiting_for_new_lease=True;self._lock_retry_after=0.
        self._scope_gap=None
        self._secondary_want=None;self._secondary_blockers_reported=None
        self.exchange.pending=None;self._reload_ui=None;self.reload_status=None
        if self.acquisition is not None:self.acquisition.reset()
        self.events.append({'kind':'input_owner_returned','source_frame':world.sequence,
            'handoff_frame':handoff['source_frame'],'reason':'explicit_return' if explicit else 'transient_own_view'})
        self.input_handoff=None;self._normal_view_count=0;self._transient_view=False
        return True

    def _restore_departure_focus(self,io):
        if self.activation_guard is None or self._activation_tried or not self.allow_navigation:return False
        feedback=self.controller.feedback
        world=self.world
        if (not feedback.departure_open or feedback.departure_misses<2 or world.telegraph!=0 or
                world.speed_knots is None or abs(world.speed_knots)>=.5 or world.jammed_axes or
                self.input_handoff is not None or self.training_gate is None or
                not self.decision or self.decision.get('state')!='approach' or
                self.decision.get('navigation',{}).get('control',{}).get('telegraph',0)<=0 or
                not self.activation_guard() or not _still_automatic(io)):return False
        camera=component_rows(self.frame,'camera')
        if len(camera)!=1 or camera[0].get('observing') is not False or not self._own_view(self.frame,camera[0]):
            return False
        self._activation_tried=True
        self.suspend_inputs(io,'unacknowledged departure: restore game activation')
        self.training_gate.discard_decision()
        self.decision=None;self.submitted_identity=self.identity
        self._discard_through_sequence=world.sequence
        self._waiting_for_new_lease=True
        event=dict(kind='departure_activation',source_frame=world.sequence,misses=feedback.departure_misses)
        self.events.append(event)
        io.check()
        if _still_automatic(io) and self.activation_guard():
            event.update(io.raw.backend.refresh_game_activation())
        return True

    def _restore_stalled_controls(self,io):
        """A live HWND and valid DPI do not prove the game consumed input.

        Require repeated, separately submitted one-step failures AFTER
        a confirmed helm response. Never infer failure just from a resize
        or from unchanged speed. Do not replay either missed command.
        """
        if not self.activation_guard or not self.allow_navigation or not self.training_gate:
            return False
        fb=self.controller.feedback
        misses=getattr(fb,'unanswered',None)
        if not misses or self._stall_recoveries>=2:return False
        ack=fb.last_helm_ack_frame
        if (ack<0 or self._stalled_at_ack==ack or self.input_handoff is not None
                or self._operator_helm_only or self._operator_return is not None
                or not self.decision or self.decision.get('state')=='dead'
                or self.world.jammed_axes or getattr(self.world,'damaged_axes',())):
            return False
        stalled={axis:q for axis,q in misses.items()
                 if q['misses']>=2 and q['sent_frame']>=ack and q['source_frame']<=self.world.sequence}
        if not stalled:return False
        camera=component_rows(self.frame,'camera')
        own=next((s for s in self.world.ships if s.own),None)
        if (not own or not own.alive or not own.hp or own.hp<=0
                or not 0<=self.world.age_seconds<=.75 or len(camera)!=1
                or camera[0].get('observing') is not False
                or camera[0].get('isAnimating') is not False
                or not self._own_view(self.frame,camera[0]) or not self.activation_guard()
                or not _still_automatic(io)):
            return False
        self.suspend_inputs(io,'unanswered helm after confirmed gameplay')
        self.training_gate.discard_decision()
        self.decision=None;self.submitted_identity=self.identity
        self._discard_through_sequence=self.world.sequence
        self._waiting_for_new_lease=True
        self._stalled_at_ack=ack
        self._stall_recoveries+=1
        event=dict(kind='helm_activation',source_frame=self.world.sequence,
                   last_ack_frame=ack,missed=stalled,recovery=self._stall_recoveries)
        self.events.append(event)
        io.check()
        if _still_automatic(io) and self.activation_guard():
            event.update(io.raw.backend.refresh_game_activation())
        return True

    def _step(self,frame,projection_packet,io,*,now_utc=None):
        self._own_input()
        if self.closed:raise ValueError('combat runtime closed')
        if self.training_gate is not None and (getattr(self.controller,'training_gate',None) is not self.training_gate or
                not isinstance(io,ScopedTrainingInput) or io.gate is not self.training_gate):
            raise ValueError('runtime requires its original scoped training input owner')
        if frame and (frame.get('probe_sampling',{}).get('capture_limits') or {}).get('id')!=self.capture_id:
            raise ValueError('runtime capture changed; cached observation cannot authorize input')
        io.check();mono=self.clock();new_frame=False
        if frame and (frame.get('probe_sampling',{}).get('capture_limits') or {}).get('id')==self.capture_id:
            identity=(frame['session'],frame['battle_serial'],frame['sequence'])
            if identity!=self.identity:
                world=self.builder.build(frame,now_utc)
                if self.context is None:self.context=identity[:2]
                if identity[:2]!=self.context:raise ValueError('runtime battle changed')
                self.world,self.frame,self.identity=world,frame,identity
                self._stage='observation'
                self.frame_timing=dict(source_frame=world.sequence,received_ms=round(world.age_seconds*1000,2))
                cruise=(frame.get('probe_sampling') or {}).get('cruise_transition')
                if cruise:
                    self.frame_timing['cruise_transition']=cruise
                self.anchor_mono=self.clock();self.anchor_game=world.game_clock+world.age_seconds
                own=next((s for s in world.ships if s.own and s.entity_id==world.own_id),None)
                if self.input_handoff is None and own is not None and (own.alive is False or own.hp==0):
                    self.suspend_inputs(io,'own ship destroyed; continue battle observation')
                    self.input_handoff={'source_frame':world.sequence,'game_clock':world.game_clock,
                        'reason':'own_ship_destroyed','remaining_battle_read_only':True}
                    self.events.append({'kind':'own_ship_destroyed',**self.input_handoff})
                    self.decision=None;self.lock=None;self.reload_status=None
                cameras=component_rows(frame,'camera')
                invalid_return=self._operator_view(world,frame,cameras,own,io) is False
                if (self.input_handoff is None and not self._operator_helm_only and
                        (invalid_return or len(cameras)==1 and cameras[0].get('observing') is True)):
                    # Immediately yield inputs. A single own-ship free-look frame
                    # during an automatic task differs from a switch of owner.
                    self._normal_view_count=0;self._last_normal_frame=-1
                    self._transient_view=not invalid_return and self.allow_transient_view_return and self._own_view(frame,cameras[0])
                    if self.training_gate is not None:self.training_gate.discard_decision()
                    self.suspend_inputs(io,'observed camera owner changed')
                    self.input_handoff={'source_frame':world.sequence,'game_clock':world.game_clock,
                        'reason':'observing_camera','remaining_battle_read_only':not bool(self.resume_reader or self._transient_view),
                        'context':list(self.context),'own_vehicle_id':(frame.get('own_ship',{}).get('status') or {}).get('vehicle_id')}
                    self.events.append({'kind':'input_owner_released',**self.input_handoff})
                    self.decision=None;self.lock=None;self.reload_status=None
                if self.input_handoff is not None:
                    if self.input_handoff['source_frame']==world.sequence:return
                    if not self._can_resume(world,frame,cameras,own):return
                    projection_packet=None
                if self.require_viewport_binding:self._observe_viewport(frame)
                self.lock=None if self._operator_helm_only or self.actor is None else self.controller.weapons.main_lock_decoder.observe(frame)
                if self.training_gate is not None:
                    self.training_gate.observe(world,frame,self.anchor_game,self.anchor_mono)
                new_frame=True
        if self.world is None or self.input_handoff is not None:return
        now_game=self.anchor_game+self.clock()-self.anchor_mono
        if now_game-self.world.game_clock>1:
            if not self._waiting_for_new_lease:
                self.suspend_inputs(io,'waiting for fresh battle observation')
                self._waiting_for_new_lease=True
                self.events.append({'kind':'full_observation_wait','source_frame':self.world.sequence})
            return
        if now_game<self.world.game_clock:raise ValueError('future runtime observation')
        if not self._current_sample('observation'):return
        if new_frame:
            self.observe_own_motion(self.world)
            if getattr(self.controller,'independent_controls',False):
                for event in self.controller.update_resource_observation(self.world,self.frame,self.clock()):
                    self.events.append({'kind':'support_acknowledgment',**event})
                for conflict in getattr(self.controller.feedback,'last_conflict',{}).values():
                    if conflict['source_frame']==self.world.sequence:
                        self.events.append(dict(kind='helm_receipt_conflict',**conflict))
                if self._restore_departure_focus(io) or self._restore_stalled_controls(io):return
            core=getattr(self.actor,'core',None)
            previous_ammo=getattr(core,'ammo_id',None)
            if getattr(core,'ammunition_profiles',None) and core.observe_ammunition(self.frame) is True:
                self.actor.interrupt('observed main ammunition changed')
                if (getattr(core,'sap_modes',None) and self.reload_view is not None
                        and core.surface_round and previous_ammo!=core.ammo_id):
                    self.reload_view.change_main_mode(self.world,self.actor.shots,core.surface_round.reload_s)
                self.events.append(dict(kind='main_ammunition_rebound',source_frame=self.world.sequence,
                                        ammo_id=core.ammo_id,ammo_type=core.ammo_type))
            if isinstance(getattr(core,'fixed_profiles',None),dict) and core.fixed_profiles:
                self.actor.set_release_blocker('fixed_round',
                    'selected projectile unavailable' if core.impact_wait else None)
            if self.main_mode:
                waiting=self.main_mode.observe(core,self.frame,now_game,self.events)
                self.actor.set_release_blocker('main_fire_mode',
                    'awaiting confirmed mode' if waiting else None)
            observe_world=getattr(core,'observe_world',None)
            if callable(observe_world):observe_world(self.world,self.frame,now_game)
            observe_ranges=getattr(self.controller,'observe_live_weapon_ranges',None)
            if callable(observe_ranges):observe_ranges(self.world,self.frame,now_game)
        if self.knife_only:
            return self.drive_knife(io,projection_packet,new_frame,now_utc)
        self._observe_main_feedback(new_frame,now_game)
        self._stage='decision'
        try:
            result=self.worker.poll()
        except ObservationExpired:
            # The job may belong to an older observation than the frame polling it.
            # Drop only that result, then submit the latest frame in this same pass.
            timing=getattr(self.worker,'last_timing',None) or {}
            self._missed_plan('planning_source_expired',timing.get('source_frame'))
            result=None
        except TimeoutError as error:
            timing=getattr(self.worker,'last_timing',None) or {}
            self.events.append(dict(kind='tactical_worker_timeout',source_frame=timing.get('source_frame',self.world.sequence),
                observed_frame=self.world.sequence,reason=str(error),timing=timing))
            result=None
        if self.worker.future is None and self._pending_map_proof is not None:
            self.controller.builder.accept_map_projection_calibration(self._pending_map_proof)
            self._pending_map_proof=None
        if result is not None:
            world=result['world']
            if (world.source_session,world.battle_serial)!=self.context:raise ValueError('worker returned another battle')
            proposal=(result.get('foundation') or {}).get('proposal')
            proposal_expired=proposal is not None and not proposal['issuedAt']<=now_game<=min(
                proposal['expiresAt'],proposal['issuedAt']+1.5)
            obsolete=(world.sequence<=self._discard_through_sequence or
                      proposal is not None and proposal.get('sourceSequence',world.sequence)<=self._discard_through_sequence)
            if obsolete or not 0<=now_game-world.game_clock<=1.5 or proposal_expired:
                self._missed_plan('superseded' if obsolete else 'proposal_expired' if proposal_expired
                                  else 'observation_expired',world.sequence)
            else:
                if self.training_gate is not None:self.training_gate.accept(result)
                self._stage='execution'
                self.decision=result;self.accepted_decisions+=1;self._missed_orders=0
                self.frame_timing['planner']=getattr(self.worker,'last_timing',None)
                # No prepare task is running now. Execute uses fresh control and
                # screen data before the next worker task may be submitted.
                action=None
                torpedo_review=current_torpedo_options(self.frame,proposal,now_game)
                torpedo_target=self._torpedo_target(result,proposal)
                slot_pending=self._slot_owns_view() or (
                    self.slot_trial is not None and self.slot_trial.phase=='idle'
                    and (self.torpedo_cycle is None or can_enter(self.frame,proposal,torpedo_target,
                        now=now_game,world=self.world,clicks_left=self._torpedo_clicks_left()))
                    and any(item['target']==torpedo_target
                            for item in (torpedo_review or {}).get('options',())))
                acquisition_busy=self.mode in ('acquire','wide_reload') and (
                    getattr(self.acquisition.trajectory,'key',None) is not None or getattr(self.acquisition,'zoom',None) is not None)
                camera_busy=acquisition_busy or self.actor.moving or self.actor.pending is not None
                # Helm keys do not move the aiming camera. Keep the same input
                # owner, but do not postpone hull-cycle countersteer until an
                # aiming stroke/final lead happens to finish. Dispatch revokes
                # the final fire candidate without cancelling that stroke.
                navigation_allowed_now=self.allow_navigation
                # Keep steering the slot's own updated posture. Do not accept
                # unrelated pursuit orders during a release or pending receipt.
                if (navigation_allowed_now and not self._operator_helm_only and self._torpedo_mode_active()
                        and not helm_allowed(proposal,torpedo_target,self.torpedo_cycle)):
                    navigation_allowed_now=False
                    self.events.append({'kind':'helm_held_for_torpedo_mode','source_frame':world.sequence})
                consumed=getattr(self.controller,'executed_frame',None)==self.identity
                if (self.allow_navigation or self.allow_auxiliary) and (not consumed or getattr(self.controller,'independent_controls',False)):
                    execution_started=self.clock()
                    try:
                        action=self.controller.execute(result,io,execution_started,
                            current_world=replace(self.world,age_seconds=now_game-self.world.game_clock),current_frame=self.frame,
                            allow_navigation=navigation_allowed_now,allow_auxiliary=self.allow_auxiliary and not self._operator_helm_only,
                            navigation_only=self._operator_helm_only,
                            resource_only='navigation' if self.helm_only or self._operator_helm_only else 'non_view' if slot_pending else None,
                            allow_secondary_lock=not self._operator_helm_only and not slot_pending and self._secondary_budget_available() and self._secondary_click_ready())
                    finally:
                        self.frame_timing.update(execution_ms=round(1000*(self.clock()-execution_started),2),
                                                 resources_ms=dict(result.get('execution_resource_ms',{})))
                        CombatRuntime._record_helm_expiry(self,result,'execution')
                    if not self._current_sample('after_execution'):return
                # The helm and consumables can consume time or invalidate this lease.
                # Recheck the clock and ownership after their inputs have completed.
                if not self._operator_helm_only and self.slot_trial is not None and self.training_gate.current(result):
                    self._advance_slot_trial(io,proposal,self.training_gate.times()['now_game'])
                if torpedo_review is not None:
                    self.events.append({'kind':'torpedo_weapon_options',**torpedo_review})
                self.events.append({'kind':'tactical_decision','source_frame':world.sequence,
                    'focus_id':result.get('focus_id'),'navigation':result.get('navigation'),'input':action,
                    # Battle 9: no record showed why the new target was never marked. Diagnostics only.
                    'support_reason':getattr(getattr(self.controller,'support',None),'last_secondary_reason',None),
                    'discrete_input_deferred_already_consumed_frame':consumed and not getattr(self.controller,'independent_controls',False),
                    'ordinary_navigation_deferred_for_camera':False,
                    'navigation_camera_coexistence':bool(camera_busy and navigation_allowed_now)})
                if action and action['kind']=='camera_track':
                    self.acquisition.reset();self.exchange.pending=None;self.mode=None
        # User rule 12-09 (live battles 11-12): the secondary priority is an independent control. Battle 12
        # (4794-4809 s): the lock for 40795 was ready for 15 s but main aim sent 199 camera strokes in 16 s and a
        # click was only tried when a planner result arrived, so the idle-camera condition never coincided. Now every
        # fresh frame reviews the accepted priority order; once it has waited SECONDARY_YIELD_AFTER_SECONDS the main
        # camera yields (no new strokes, geometric lead kept) until the next still frame, where the marker is clicked.
        if (not self._operator_helm_only and getattr(self.controller,'independent_controls',False) and self.allow_auxiliary and new_frame
                and self.decision is not None and self.training_gate.current(self.decision)):
            self.controller.execute(self.decision,io,self.clock(),current_frame=self.frame,
                current_world=replace(self.world,age_seconds=now_game-self.world.game_clock),
                allow_navigation=False,allow_auxiliary=True,allow_secondary_lock=False,resource_only='consumables')
        slot_busy=self._operator_helm_only or self._slot_owns_view()
        cycle=getattr(self,'torpedo_cycle',None)
        if not self._operator_helm_only and cycle is not None and cycle.target is not None:
            owned=(self.slot_trial.phase=='torpedo_selected' and not self.slot_trial.cancelled and
                   self.decision is not None and self.training_gate.current(self.decision))
            if owned:
                # 2026-12-12: the cycle used to advance only when a new plan was accepted (about one
                # camera correction per 1.5 s, one 56-count jump each). Every fresh frame now re-solves
                # the 2-D firing solution and corrects the same smooth stroke; the plan only has to be
                # recent, the bearing is recomputed from the current launcher centres.
                if new_frame and result is None:
                    proposal=((self.decision.get('foundation') or {}).get('proposal'))
                    self._advance_slot_trial(io,proposal,now_game)
                cycle.tick_camera(io,self.frame,now_game)
            else:
                cycle.camera.halt()
        now_game=self.anchor_game+self.clock()-self.anchor_mono
        yielding=False if slot_busy else self._secondary_priority_step(io,now_game,new_frame)
        # A marker click can own the camera, not the latched helm. A new
        # full sample still has to pass the same leases and route review.
        independent=getattr(self.controller,'independent_controls',False)
        if result is None and (not yielding or independent) and self.worker.future is None and not self._waiting_for_new_lease:
            if new_frame or (getattr(self.controller,'independent_controls',False)
                    and self.controller.feedback.take_interval_wakeup(self.world.sequence,self.clock())):
                self._continue_navigation_after_ack(io,self.anchor_game+self.clock()-self.anchor_mono)
        if (self.worker.future is None and self.submitted_identity!=self.identity
                and not self._receipt_only_until_regular_plan(now_game)):
            if not self._current_sample('submission'):return
            self.frame_timing['submission_age_ms']=round(1000*self._source_age(),2)
            feedback=next(({'target':str(shot['target_id']),'at':shot['input_game_clock']}
                for shot in reversed(self.actor.shots) if shot.get('input_inserted') and shot.get('reload_transition_verified')
                and tuple(shot['context'])==self.context),None)
            options={'execution_feedback':feedback} if feedback is not None else {}
            if self.worker.submit(self.frame,self.clock(),now_utc,self._motion_sample,**options):self.submitted_identity=self.identity
        if self.close_quarters:
            return self._gunboat_weapons(io,projection_packet,new_frame,now_utc,yielding,slot_busy)
        return self._drive_main_battery(io,projection_packet,new_frame,yielding=yielding,slot_busy=slot_busy)

    def _drive_main_battery(self,io,projection_packet,new_frame,*,yielding=False,slot_busy=False):
        """Common ammo, observation and view handoff after independent hull controls."""
        shell_wait=False
        if self.main_shell is not None and not slot_busy:
            budget=self.training_gate.scope.budget
            current=self.decision is not None and self.training_gate.current(self.decision)
            ready=self.main_shell.update(self.frame,self._reload_ui,self.anchor_game+self.clock()-self.anchor_mono,
                may_press=current and not yielding,send=io.select_main_he,events=self.events,
                budget=budget['limits']['main_he_keys']-budget['reserved']['main_he_keys'],
                helm_ack_frame=getattr(self.controller.feedback,'last_helm_ack_frame',None))
            shell_wait=not ready or self.actor.core.ammo_id!=self.main_shell.he_id
            if shell_wait:
                if self.mode=='aim':
                    self.actor.interrupt('waiting for confirmed main HE shell')
                    self.mode=None;self.exchange.pending=None
                # Only a bound main battery may track through an AP -> HE
                # handoff. Unknown/torpedo mode must not inherit its camera.
                if self.main_shell.status=='awaiting_battery':return
        if self.helm_only or self.decision is None or yielding or slot_busy:return
        return self._drive_main_view(io,projection_packet,new_frame,shell_wait=shell_wait)

    def _keep_scope_points(self,shot,subject,after):
        return bool(subject and self.mode=='aim' and
                    getattr(self.actor,'poll_reload_edge',False) and
                    shot.get('input_sequence_complete') and
                    subject==(*tuple(shot['context']),shot.get('target_id')) and
                    self.exchange.after_press(subject,after))

    def _other_bank_seconds(self,now_game):
        query=getattr(self.actor,'other_bank_seconds',None)
        if self.mode!='aim' or not self.observation_subject or not callable(query):
            return None
        return query(self.observation_subject,now_game,self.reload_view.preaim_seconds)

    def _shot_observation(self,now_game):
        # A short reload is already inside the next tracking window. Drop
        # every pre-shot projection and the old trigger, but don't force
        # another two-second cold start on the same visible contact.
        cycle=self.reload_view.cycle if self.reload_view else None
        subject=self.observation_subject
        shot=self.actor.shots[-1] if self.actor.shots else None
        if (cycle and subject and shot and cycle['shot'][-1]==shot['number'] and
                subject==(*tuple(shot['context']),shot.get('target_id')) and
                ((isinstance(cycle.get('estimate'),(int,float)) and
                  cycle['estimate']<=self.reload_view.preaim_seconds+2.) or
                 self._other_bank_seconds(now_game) is not None)):
            # Progress feedback may arrive after the next bank's fresh
            # placement. A live calibration stream discards all pre-press
            # readings. Other requests must postdate the last press.
            request=self.exchange.pending
            last=shot.get('last_input_game_clock')
            if self._keep_scope_points(shot,subject,last):
                return
            if not (shot.get('timed_salvo') and isinstance(request,dict) and
                    request.get('context')==subject and isinstance(last,(int,float)) and
                    isinstance(request.get('issued_at'),(int,float)) and
                    last<request['issued_at']<=now_game):
                self.exchange.pending=None
            return
        self.exchange.pending=None
        self._select_observation(None,now_game,'shot_sent')

    def _observe_main_feedback(self,new_frame,now_game):
        """Observe shots and reloads even while another weapon owns the view."""
        schema=getattr(self.controller.weapons,'ui_schema',None)
        if new_frame and schema is not None:
            self._reload_ui=decode_main_ui(self.frame,schema)
            # Delayed shell/ribbon outcomes must continue while the view is
            # wide, while no target is selected, and while main aim is paused.
            observe_feedback=getattr(self.actor,'observe_frame',None)
            if callable(observe_feedback):observe_feedback(self.world,self.frame,self._reload_ui,now_game)
            if self.reload_view is not None:
                # Refresh only the scheduling estimate. READY/aim and the
                # same-gun countdown proof remain independent fire checks.
                proof=getattr(getattr(getattr(self.controller,'decision_provider',None),
                                      'fleet_models',None),'proof',None)
                if proof and proof.get('armament'):
                    from .fleet_loadout import fire_profile
                    profile=fire_profile(proof,self.frame)
                    self.reload_view.nominal=profile['mainPeriod']
                self._reload_observation=decode_main_reload(self.frame,schema,now_game,
                    unit_validation=self.reload_unit_validation,
                    formal_ui=getattr(self.controller.weapons.main_lock_decoder,'formal_ui',None))
                if proof and proof.get('armament'):
                    self._reload_observation['fitted_period_s']=profile['mainPeriod']
        if self.reload_view is not None:
            before=(self.reload_view.cycle or {}).get('shot')
            self.reload_view.observe_shots(self.actor.shots,self.world,now_game)
            if (self.reload_view.cycle or {}).get('shot')!=before:
                self._shot_observation(now_game)
            reopen=getattr(self.actor,'reload_view_should_preaim',None)
            focus=(self.decision or {}).get('focus_id')
            current_lock=(focus is not None and self.lock is not None and self.lock.semantics_verified
                and self.lock.source_frame==self.world.sequence and self.lock.target_id==focus
                and self.lock.context==self.world.source_session+'/'+str(self.world.battle_serial))
            maintaining=bool(current_lock and self.mode=='aim' and self.actor.shots and
                             self.actor.shots[-1].get('target_id')==focus)
            self.reload_status=self.reload_view.observe(self.world,self._reload_ui,now_game,
                reload_observation=self._reload_observation,maintaining_scope=maintaining,
                return_cost=getattr(self,'_scope_return_cost',None) if maintaining and
                    getattr(self,'target_context',None)==(self.world.source_session,self.world.battle_serial,focus) else None,
                ready_reopen_allowed=bool(current_lock and self._reload_ui and callable(reopen)
                    and reopen(self._reload_ui,now_game)))
            if maintaining and self.reload_status.get('wide_reload'):
                spare=self._other_bank_seconds(now_game)
                if spare is not None:
                    self.reload_status=dict(self.reload_status,phase='scope_preaim',wide_reload=False,
                        reason='other_aligned_fast_bank',remaining_seconds=spare,
                        remaining_source='fast_camera_clock',real_countdown_used=False,
                        weapon_release_authorized=False)
            self.actor.reload_placement_window=bool(self.reload_status.get('phase')=='scope_preaim' and
                isinstance(self.reload_status.get('remaining_seconds'),(int,float)) and
                0<self.reload_status['remaining_seconds']<=.8)

    def _switch_main_mode(self,io,preparation):
        control=self.main_mode
        if not control or not self.allow_fire or self.actor.release_blockers:return False
        from .main_fire_mode import mode_intent
        from .windows_input import InputPreconditionRejected
        gate=self.training_gate
        if (not gate.current(self.decision) or control.pending is not None
                or main_reservations(self.actor)>=self.actor.max_shots):
            return False
        budget=gate.scope.budget
        if budget['reserved']['main_mode_keys']>=budget['limits']['main_mode_keys']:return False
        # The motor may already have resolved a newer final point from
        # this exact measurement. It takes precedence over rolling preaim.
        def read(now):
            actor=self.actor
            pending=actor.pending or (actor._staged[1] if actor._staged else None)
            lead=(pending or preparation).get('lead') or {}
            return mode_intent(actor.core,self.frame,self.world,preparation,lead,now)
        intent=read(gate.times()['now_game'])
        if (not control.may_request(intent) or gate.accepted_focus!=intent['context'][2]):
            return False
        def check(now):
            return (not self.actor.release_blockers and control.may_request(intent)
                    and read(now)==intent and _still_automatic(io))
        def armed(now):
            control.sent(intent,now)
            self.actor.set_release_blocker('main_fire_mode','awaiting confirmed mode')
        try:
            io.select_main_mode(intent,check=check,armed=armed)
        except InputPreconditionRejected as exc:
            self.events.append(dict(kind='main_mode_unavailable',source_frame=self.world.sequence,
                                    reason=str(exc)))
        return control.pending is not None

    def _insert_main_candidate(self,io,now_game):
        if self.actor.candidate is None or not self.allow_fire:
            return False
        previous_count=len(self.actor.shots)
        self.controller.commit_main(io,self.reserve,fire_mode=self.fire_mode)
        if self.reload_view is not None:
            self.reload_view.observe_shots(self.actor.shots,self.world,
                self.anchor_game+self.clock()-self.anchor_mono)
        if not any(s.get('input_inserted') for s in self.actor.shots[previous_count:]):
            return False
        # For a predicted ready edge, wait for the new per-gun reload
        # receipt before changing the view.
        shot=self.actor.shots[-1]
        completed=self.anchor_game+self.clock()-self.anchor_mono
        if not self._keep_scope_points(shot,self.observation_subject,completed):
            self.exchange.pending=None
        if not shot.get('timed_salvo'):
            self._shot_observation(completed)
        # A ready salvo returns before the usual request path. Renew only
        # after both presses and only if we kept this exact live subject.
        if self.exchange.pending is not None and self.observation_subject:
            self._renew_scope_points(self.observation_subject,completed)
        return True

    def _drive_main_view(self,io,projection_packet,new_frame,*,shell_wait=False):
        """Acquire and fire only at the accepted target. Never requests helm or target selection."""
        if not self._current_sample('camera'):return
        now_game=self.anchor_game+self.clock()-self.anchor_mono
        decision=self.decision;report=decision.get('weapon_preparation') or {};view=report.get('view_task')
        if self.training_gate is not None and not self.training_gate.current(decision):
            if not self._waiting_for_new_lease:
                self.actor.pause_for_order_refresh()
                self.acquisition.trajectory.halt()
                self.acquisition.route=None
                self.exchange.pending=None
                self._waiting_for_new_lease=True
            self._observe_during_order_gap(projection_packet,now_game,new_frame)
            return
        self._waiting_for_new_lease=False
        order=next((o for o in report.get('orders',[]) if o['weapon']=='main'),None)
        # A sector hold withholds main fire, but the same visible strategic
        # target still needs to be acquired in wide view for its priority mark.
        proposal=(decision.get('foundation') or {}).get('proposal') or {}
        selected=weapon_subject(proposal)
        mark=next((o for o in report.get('orders',[]) if o['weapon']=='secondary'
            and o.get('action') in ('priority_lock','keep_priority') and o.get('target_id') is not None
            and str(o['target_id'])==str(selected) and now_game<=o['expires_at']),None)
        observe_mark=bool(mark and order and order.get('action')=='hold' and order['target_id'] is None
            and not view and decision.get('focus_id') is None)
        hold_reason=(proposal.get('diagnostics') or {}).get('mainHoldReason')
        range_hold=hold_reason in ('outside_main_range','persistent_target_obstruction')
        if order and order['target_id'] is not None and getattr(self.controller,'use_live_weapon_ranges',False):
            ranges=getattr(self.controller,'live_weapon_range_observation',{}) or {}
            limit=ranges.get('main_range_km')
            subject=next((s for s in self.world.ships if s.entity_id==order['target_id']),None)
            range_hold=(limit is None or subject is None or subject.distance_km is None or subject.distance_km>limit)
        watch=(proposal.get('strategy') or {}).get('watchBearing') or {}
        idle=order and order.get('action')=='hold' and order.get('target_id') is None and not view
        if ((range_hold or idle) and not observe_mark and decision['state']!='dead' and order
                and now_game<=order['expires_at'] and 0<=now_game-decision['world'].game_clock<=1.5):
            self._select_observation(None,now_game,'idle_or_unavailable')
            if self.mode!='travel_wide':
                self.actor.interrupt(hold_reason or 'outside current weapon range');self.acquisition.reset();self.exchange.pending=None
                self.mode='travel_wide';self.target_context=None
                self.events.append({'kind':'camera_phase','phase':self.mode,'target_id':None,'game_clock':now_game})
            camera=component_rows(self.frame,'camera')[0]
            if watch:
                self.acquisition.watch_bearing(camera,watch.get('heading'),io,self.clock(),self.world.sequence)
            else:
                self.acquisition.trajectory.halt()
                self.acquisition.return_to_wide(camera,io,self.clock(),'close_scope_for_transit',self.world.sequence)
            return
        if (decision['state']=='dead' or order is None or
            (not observe_mark and (not view or view['weapon']!='main' or order['target_id'] is None))
            or not 0<=now_game-decision['world'].game_clock<=1.5 or now_game>order['expires_at']):
            self._select_observation(None,now_game,'no_main_order')
            if self.actor.moving or self.actor.pending or self.actor.candidate:self.actor.interrupt('global main order unavailable')
            self.acquisition.reset();self.exchange.pending=None;self.mode=None
            return
        target_id=mark['target_id'] if observe_mark else order['target_id']
        target=next((s for s in self.world.ships if s.entity_id==target_id and s.alive),None)
        if target is None:
            self._select_observation(None,now_game,'contact_lost')
            self.actor.interrupt('selected target disappeared');self.acquisition.reset();self.exchange.pending=None;return
        target_context=(*self.context,target_id)
        if target_context!=self.target_context:
            self.actor.synchronize(target_context,now_game);self.acquisition.reset();self.exchange.pending=None
            self.target_context=target_context;self.mode=None;self._lock_retry_after=0.
            self._scope_return_start=self._scope_return_cost=None
            self._scope_gap=None
        camera=component_rows(self.frame,'camera')[0]
        lens=getattr(self,'lens',None)
        if lens and not observe_mark:
            lens.prepare(self,target,camera)
        # Canada, Duncan 598-637 s: reopening a 3 s mark window every 8 s
        # discarded the uninterrupted observation history. Mark
        # retries belong to BattleSupport. They never request a zoom change.
        # Never interrupt a locked aim for a coarse sector forecast. While
        # wide, prepare the motion history without zooming into a closed lane.
        self.reload_status=camera_view_status(self.reload_status,proposal,target_id,now_game,
            entering=self.mode not in ('aim','acquire') and not camera.get('isBinocular'))
        retry_wide=now_game<self._lock_retry_after
        motion_state=getattr(getattr(self,'_motion_sample',None),'state',None)
        speed_warming=getattr(motion_state,'speed_source',None) in ('hud_provisional','short_fit')
        tracking=(not observe_mark and (self.observation_subject==target_context or
            can_start_tracking(self.world,self.frame,target,self.reload_status,
                               getattr(self,'_reload_ui',None),getattr(self,'_reload_observation',None),
                               require_ui=self.require_viewport_binding)))
        self._select_observation(target_context if tracking else None,now_game,
                                 'preparing_attack' if tracking else 'waiting_for_battery')
        if shell_wait or not tracking or speed_warming or retry_wide or observe_mark or self.reload_status and self.reload_status['wide_reload']:
            if self.mode!='wide_reload':
                self.actor.interrupt('target lock recovery' if retry_wide else 'strategic target wide observation' if observe_mark else 'shot reload wide view')
                self.acquisition.reset();self.acquisition.bind(target_context,self.clock())
                self.exchange.pending=None;self.mode='wide_reload';self._next_reload_projection=0.
                self.events.append({'kind':'camera_phase','phase':'wide_reload','target_id':target_id,
                    'game_clock':now_game,'reload_view':dict(self.reload_status or {}),'main_held_for_sector':observe_mark,
                    'awaiting_position_speed':speed_warming,'awaiting_main_he':shell_wait})
            self._track_reload_wide(target_id,projection_packet,io,now_game,new_frame)
            return
        verified=(self.lock is not None and self.lock.semantics_verified and self.lock.target_id==target_id
                and self.lock.source_frame==self.world.sequence
                and self.lock.context==self.world.source_session+'/'+str(self.world.battle_serial))
        scoped=camera.get('isBinocular') is True and not camera.get('isAnimating')
        if (lens and scoped and not observe_mark and
                lens.adjust(self,io,target,now_game,camera)):
            return
        # View bounds are for acquiring a different contact. Once the
        # current contact is verified, a nameplate crossing the screen
        # edge is not a lock change. A new target resets mode above.
        continuing=self.mode=='aim'
        in_view=None
        if scoped and not continuing:
            in_view=(locked_target_in_view(self.world,self.frame,target_id)
                or (self.mode=='acquire' and getattr(self.acquisition,'visible_scope_sample',None)
                    ==(target_context,self.world.sequence)))
        locked=verified and scoped and (continuing or in_view)
        if (self.mode=='aim' and not locked and camera.get('isBinocular') is True
                and (self.lock is None or verified)):
            # A missing/ambiguous HUD row must immediately invalidate input,
            # but don't switch FOV on that same observation.
            gap=self._scope_gap
            if gap is None or gap[0]!=target_context:
                self._scope_gap=(target_context,self.world.sequence,now_game)
                self.actor.interrupt('awaiting scope confirmation')
                self.exchange.pending=None
                self.events.append(dict(kind='scope_confirmation_gap',source_frame=self.world.sequence,
                    target_id=target_id,verified=verified,in_view=in_view,animating=camera.get('isAnimating'),
                    marker=getattr(target,'screen_xy',None)))
                return
            if gap[1]==self.world.sequence or now_game-gap[2]<.25:return
        self._scope_gap=None
        desired_mode='aim' if locked else 'acquire'
        if desired_mode!=self.mode:
            if desired_mode=='acquire':
                self._scope_return_start=now_game if self.mode=='wide_reload' else None
            elif locked and self._scope_return_start is not None:
                elapsed=now_game-self._scope_return_start
                self._scope_return_start=None
                if elapsed>0:self._scope_return_cost=elapsed
            self.exchange.pending=None;self.mode=desired_mode
            self._scope_entry_pending=locked
            if locked:
                if hasattr(self.acquisition,'confirm_scope'):self.acquisition.confirm_scope(target_context)
                self.acquisition.reset()
            else:
                self.actor.interrupt('acquiring global main target')
                self.acquisition.reset();self.acquisition.bind(target_context,self.clock())
            self.events.append({'kind':'camera_phase','phase':self.mode,'target_id':target_id,'game_clock':now_game,
                'verified_lock':verified,'in_view':in_view,'scoped':scoped,'marker':getattr(target,'screen_xy',None)})
        reply=self._accept_projection(projection_packet,now_game)
        if reply:self.projections+=1
        if locked:
            # Use fresh geometry before committing more of the previous
            # correction. The same tick still advances the original stroke
            # if the release checks have not already taken the shot.
            if self.allow_fire and getattr(self.actor,'poll_reload_edge',False):
                superseded=(new_frame or reply is not None or bool(projection_packet and
                    projection_packet.get('projection_tick')!=self.actor.last_observation_sequence))
                if self.actor.poll_trigger(target_context,self.world.sequence,now_game,superseded=superseded):
                    if self._insert_main_candidate(io,now_game):
                        return
            if reply is None:self.controller.tick_main(io,self.clock())
            if new_frame or reply is not None or self.exchange.pending is None:
                current=self.controller.refresh_main(decision,self.world,self.frame,reply,now_game,
                    anchor_game=self.anchor_game,anchor_monotonic=self.anchor_mono,
                    allow_final=self.allow_fire and main_reservations(self.actor)<self.actor.max_shots)
                if new_frame or reply is not None:
                    preparation=current.get('main_preparation') or {}
                    if self._scope_entry_pending and reply is not None:
                        alignment=scope_alignment(preparation,getattr(getattr(self.actor,'core',None),'model',None),
                                                  target_id,now_game)
                        if alignment:
                            self._scope_entry_pending=False
                            self.events.append(dict(kind='scope_alignment',target_id=target_id,
                                source_frame=self.world.sequence,game_clock=now_game,**alignment))
                    motion=preparation.get('motion') or {}
                    self.events.append({'kind':'main_preparation_observation','game_clock':now_game,
                        'source_frame':self.world.sequence,'target_id':target_id,
                        'projection_tick':reply['projection_tick'] if reply else None,
                        'state':preparation.get('state',current.get('state')),
                        'waiting_reasons':preparation.get('waiting_reasons') or preparation.get('reason'),
                        'motion_model':motion.get('model_kind'),'history_seconds':motion.get('history_span_s'),
                        'release_blockers':dict(getattr(self.actor,'release_blockers',{}))})
                if reply is not None and self.main_mode and self._switch_main_mode(io,preparation):
                    return
                if self._insert_main_candidate(io,now_game):
                    return
                if reply is not None:self.controller.tick_main(io,self.clock())
                request_decision=current.get('projection_decision')
            else:
                # Start warming up over the quiet part of a sensor period.
                # Never put a file publication in front of a scheduled tap.
                if (not projection_packet or
                        projection_packet.get('projection_tick')==self.exchange.pending.get('last_tick')):
                    self._renew_scope_points(target_context,now_game)
                request_decision=None
            coverage=getattr(self.actor,'reload_coverage',None)
            if coverage is not None:
                coverage.service(self,io,projection_packet)
        else:
            structural_reply=reply if reply and reply['decision'].get('include_target_reference') else None
            observation=self.actor.core.prepare(self.world,self.frame,target_id,structural_reply,None,None,now_game,observe_only=True)
            body_decision=self.acquisition.decision(self.world,self.frame,target_id,now_game)
            body_reply=reply if reply and not structural_reply else None
            if structural_reply:
                body_reply=body_projection(reply,observation.get('measurement'),body_decision,now_game)
            if new_frame or reply is not None or self.exchange.pending is None:
                try:
                    self.acquisition.observe(self.world,self.frame,target_id,body_reply,self.lock,io,now_game,self.clock())
                except TargetLockTimeout as error:
                    self.actor.interrupt('target lock unavailable')
                    self.acquisition.reset();self.exchange.pending=None;self.mode=None
                    self._lock_retry_after=now_game+2.
                    self.events.append({'kind':'target_lock_deferred','target_id':target_id,'game_clock':now_game,
                        'retry_after_game_clock':self._lock_retry_after,'reason':str(error)})
                    return
            self.acquisition.tick(io,self.clock())
            # The installed probe accepts at most six points. Use the calibrated
            # pose to project the body locally instead of requesting a seventh.
            request_decision=body_decision
            if (target_in_view(self.world,self.frame,target_id) and observation.get('projection_decision') is not None
                    and observation['state']!='acquisition_motion_unavailable'):
                request_decision=observation['projection_decision']
            if reply is not None:
                self.events.append({'kind':'acquisition_motion','target_id':target_id,'game_clock':now_game,
                    'state':observation['state'],'reason':observation.get('reason'),
                    'history_span_s':(observation.get('motion') or {}).get('history_span_s')})
        if request_decision is not None:
            stream=locked and self._streams_main_projection()
            if stream or self.exchange.pending is None:
                request=self.exchange.request(self.world,request_decision,now_game,stream=stream)
                if request is not None:self.publish(request)

    def _secondary_wanted(self,now_game):
        """The accepted priority-lock order, its live target and the marker on screen, or None."""
        if not (self.allow_auxiliary and self._secondary_budget_available() and self.training_gate is not None
                and self.decision is not None and self.training_gate.current(self.decision)):return None
        order=self.training_gate.accepted_secondary_order or {}
        if order.get('action')!='priority_lock' or now_game>order.get('expires_at',-1):return None
        target=next((s for s in self.world.ships if s.entity_id==order.get('target_id') and s.alive
            and s.screen_xy is not None and s.secondary_priority is not True),None)
        if target is None:return None
        stage=component_rows(self.frame,'stage')
        dims=stage[0] if len(stage)==1 else {}
        width,height=dims.get('width'),dims.get('height')
        if not width or not height:return None
        try:
            hud_marker_ui(target.screen_xy,dims)
        except ValueError:
            return None
        return target

    def _torpedo_target(self,decision,proposal):
        """Torpedo target = the strategy's designated target (user rule 2026-12-13), never the
        main-gun fire target. Training V: after the hull turned to bring the ready port side to bear,
        the Yamato left the committed main sector, the main fire target (focus_id) was None for frames
        909-975, and the stance that was ready from 921 to 963 was never entered. A running attempt
        keeps its own target."""
        cycle=getattr(self,'torpedo_cycle',None)
        if cycle is not None and getattr(cycle,'target',None) is not None:
            return str(cycle.target)
        trial=getattr(self,'slot_trial',None)
        if trial is not None and trial.phase not in ('idle','completed') and getattr(trial,'target',None) is not None:
            return str(trial.target)
        focus=((proposal or {}).get('strategy') or {}).get('focus')
        return str(focus) if focus is not None else None

    def _torpedo_clicks_left(self):
        budget=getattr(getattr(self.training_gate,'scope',None),'budget',None)
        if not isinstance(budget,dict):return None
        limit=budget['limits'].get('torpedo_clicks')
        return None if limit is None else limit-budget['reserved'].get('torpedo_clicks',0)

    def _torpedo_mode_active(self):
        trial=getattr(self,'slot_trial',None)
        return (getattr(self,'torpedo_cycle',None) is not None and trial is not None
                and trial.phase in ('waiting_torpedo','torpedo_selected'))

    def _slot_owns_view(self):
        trial=getattr(self,'slot_trial',None)
        if trial is None:
            return False
        if trial.phase=='unconfirmed':
            return not trial.original_view_confirmed(self.frame or {})
        return trial.phase in ('waiting_torpedo','torpedo_selected','waiting_main')

    def _slot_reentry_ready(self,proposal,target,detail):
        """After a failed arc, require a fresh, consecutive pair of usable plans."""
        prior=getattr(self,'_slot_recheck',None)
        if not prior or prior[0]!=target:return True
        seq=proposal.get('sourceSequence')
        if seq!=self.world.sequence:return False
        key=(detail.get('side'),tuple(sorted(detail.get('sideLaunchers') or ())))
        self._slot_recheck=(target,seq,key,proposal['expiresAt'])
        return prior[1]<seq and prior[2]==key and proposal['issuedAt']<=prior[3]

    def _advance_slot_trial(self,io,proposal,now_game):
        """Advance the selected training trial while navigation retains the helm."""
        trial=self.slot_trial
        if trial.phase in ('completed','operator_stop','context_changed'):
            return
        review=current_torpedo_options(self.frame,proposal,now_game)
        # A cached or expired proposal cannot initiate a switch. Once switched,
        # returning to the prior shell only needs the currently accepted scope.
        target=self._torpedo_target(self.decision,proposal)
        if trial.phase=='idle':
            def invalidate_recheck():
                previous=getattr(self,'_slot_recheck',None)
                if previous and (proposal or {}).get('sourceSequence')==self.world.sequence:
                    self._slot_recheck=(previous[0],self.world.sequence,None,None)
            if not any(item['target']==target for item in (review or {}).get('options',())):
                invalidate_recheck()
                return
            cycle=getattr(self,'torpedo_cycle',None)
            if cycle is not None:
                details=review_for(proposal,target)
                if not can_enter(self.frame,proposal,target,now=now_game,world=self.world,
                                 clicks_left=self._torpedo_clicks_left()):
                    invalidate_recheck()
                    return
                if not self._slot_reentry_ready(proposal,target,details):return
                self._slot_recheck=None
                cycle.begin(details,now_game)
                cycle.clicks_left=self._torpedo_clicks_left()
            self.actor.interrupt('training torpedo slot handoff')
            self.acquisition.reset()
            self.exchange.pending=None
            self.mode=None
        if trial.phase=='torpedo_selected':
            cycle=getattr(self,'torpedo_cycle',None)
            if cycle is not None and target==trial.target and not trial.cancelled:
                gain=self.acquisition.wide['axes']['x']['radians_per_count']
                counts=radians(1)/gain if gain>0 else 0.
                action=cycle.update(self.frame,proposal,now_game,io,counts,world=self.world)
                if action!='wait':
                    self.events.append(dict(kind='torpedo_cycle',source_frame=self.world.sequence,
                        action=action,reason=cycle.reason,target=trial.target,groups=cycle.group_limit,
                        clicked=list(cycle.clicked),confirmed_launchers=list(cycle.reloaded),
                        solution=cycle.solution,view_range=cycle.view_range))
                if action!='return':
                    return
                self._torpedo_exit_reason=cycle.reason
            target=None
        previous=trial.phase
        phase=io.advance_torpedo_slot(trial,target)
        if phase!=previous:
            self.events.append(dict(kind='torpedo_slot_trial',source_frame=self.world.sequence,
                                    previous=previous,phase=phase,target=trial.target))
        if phase=='completed':
            self.acquisition.reset()
            self.exchange.pending=None
            self.mode=None
            self.target_context=None
            # Repeatable: the next reloaded engagement starts from a fresh handoff and cycle.
            # User rule 2026-12-13: no retry timer. Re-entry is limited only by the entry legality
            # (can_enter, including the hull forecast under the current evasive or ordinary order).
            reason=getattr(self,'_torpedo_exit_reason',None)
            if reason in ('lost_or_blocked','posture_forecast_blocked','cycle_timeout','uncertain_target_turn'):
                self._slot_recheck=(trial.target,self.world.sequence,None,None)
            self.events.append(dict(kind='torpedo_mode_exit',source_frame=self.world.sequence,reason=reason))
            self._torpedo_exit_reason=None
            self.slot_trial=TorpedoSlotExchange()
            if getattr(self,'torpedo_cycle',None) is not None:
                self.torpedo_cycle=TrainingTorpedoCycle()

    def _record_helm_expiry(self,decision,stage):
        proof=decision.get('navigation',{}).pop('unsent_check',None)
        if proof is not None:
            self.events.append(dict(kind='navigation_check_expired',stage=stage,
                source_frame=proof['source_frame'],timing=proof,reason='no_axis_authorized'))

    def _receipt_only_until_regular_plan(self,now_game):
        """Use an extra transit receipt for input without reopening lane ranking.

        The next ordinary tick or earlier scene change always wins. This
        never waits for an expired plan or delays a combat observation.
        """
        if not ((self.frame.get('probe_sampling') or {}).get('cruise_transition')
                and self.decision and self.training_gate and self.training_gate.current(self.decision)
                and getattr(self.controller,'independent_controls',False)):
            return False
        previous=self.decision['world']
        # Do not schedule the very same intermediate snapshot once it
        # has grown old enough to cross .5 s. Only a later observation
        # makes a new transit plan useful; the live lease is still checked.
        if (not 0<self.world.game_clock-previous.game_clock<.5
                or now_game<self.world.game_clock or self.world.jammed_axes or self.frame.get('visible_torpedoes')):
            return False
        strategy=(((self.decision.get('foundation') or {}).get('proposal') or {}).get('strategy') or {})
        line=strategy.get('engagementLine') or {}
        account=line.get('account') or {}
        if (line.get('task')!='advance_current_line' or account.get('currentlyVisible')!=0
                or account.get('lastSeen')!=0 or self.world.collision_warning_level!=previous.collision_warning_level
                or self.decision['navigation'].get('execution_hold')):
            return False
        def picture(world):
            return {(v.entity_id,v.alive,v.hp if v.own else None)for v in world.ships}
        return picture(previous)==picture(self.world)

    def _continue_navigation_after_ack(self,io,now_game):
        """Use a fresh ACK to advance the still-current order before starting the next planning task."""
        decision=self.decision
        if not self.allow_navigation or decision is None or self.training_gate is None or not self.training_gate.current(decision):
            return
        proposal=((decision.get('foundation') or {}).get('proposal'))
        if CombatRuntime._torpedo_mode_active(self) and not helm_allowed(
                proposal,CombatRuntime._torpedo_target(self,decision,proposal),self.torpedo_cycle):
            return
        if ((self.controller.executed_frame==self.identity and not getattr(self.controller,'independent_controls',False))
                or self.world.jammed_axes or self.frame.get('visible_torpedoes')):
            return
        feedback=self.controller.feedback
        pending=feedback.pending_commands() if getattr(self.controller,'independent_controls',False) else [feedback.pending_command()]
        current=(self.world.telegraph,self.world.rudder_command)
        if not getattr(self.controller,'independent_controls',False) and not any(p and self.world.sequence>p[2] and current[0 if p[0]=='telegraph' else 1]==getattr(p[1],p[0]) for p in pending):return
        goal=decision['navigation']['control']
        if current==(goal['telegraph'],goal['rudder']):return
        previous=decision['world']
        # A changed contact picture, hull status or collision warning belongs to a new decision.
        def picture(world):
            return {(ship.entity_id,ship.alive,ship.hp if ship.own else None) for ship in world.ships}
        if previous.collision_warning_level!=self.world.collision_warning_level or picture(previous)!=picture(self.world):return
        started=self.clock()
        self._stage='ack_navigation'
        try:
            action=self.controller.execute(decision,io,started,
                current_world=replace(self.world,age_seconds=now_game-self.world.game_clock),current_frame=self.frame,
                allow_navigation=True,allow_auxiliary=False,allow_secondary_lock=False,navigation_only=True)
        finally:
            if hasattr(self,'frame_timing'):
                self.frame_timing.update(ack_review_ms=round(1000*(self.clock()-started),2),
                    ack_start_age_ms=round(1000*(now_game-self.world.game_clock),2))
            CombatRuntime._record_helm_expiry(self,decision,'ack_navigation')
        if action:self.events.append({'kind':'acknowledged_navigation_step','source_frame':self.world.sequence,
                                      'order_frame':previous.sequence,'input':action})

    def _secondary_priority_step(self,io,now_game,new_frame):
        """Review the priority lock every fresh frame; returns True while the main camera yields to it."""
        if getattr(self.controller,'independent_controls',False):
            # A priority click is opportunistic. It must never suspend or cancel
            # another owner's camera stroke, zoom, lead or shot candidate.
            cameras=component_rows(self.frame,'camera')
            reconcile=getattr(self.acquisition,'reconcile_view',None)
            if new_frame and len(cameras)==1 and callable(reconcile) and getattr(self.acquisition,'zoom',None) is not None:
                reconcile(cameras[0],self.clock(),self.world.sequence)
            if (self.allow_auxiliary and self.decision is not None
                    and self.training_gate.current(self.decision) and now_game-self.world.game_clock<=.15
                    and self._secondary_wanted(now_game) is not None and self._secondary_click_ready()):
                self.controller.execute(self.decision,io,self.clock(),current_frame=self.frame,
                    current_world=replace(self.world,age_seconds=now_game-self.world.game_clock),
                    allow_navigation=False,allow_auxiliary=True,allow_secondary_lock=True,resource_only='secondary_lock')
            return False
        target=self._secondary_wanted(now_game)
        mono=self.clock()
        # Live battle 13 (11342-11355 s): the want dropped out for single frames (lease handover, marker moving
        # during a zoom) and the wait restarted from 0 every time, so the 0.5 s yield never came and the lock
        # waited 13 s. The wait is continuous per target; only a different target or a gap over the grace resets it.
        if target is None:
            if self._secondary_want is not None and mono-self._secondary_want[2]>SECONDARY_WANT_GRACE_SECONDS:
                self._secondary_want=None
            return False
        if (self._secondary_want is None or self._secondary_want[0]!=target.entity_id or
                mono-self._secondary_want[2]>SECONDARY_WANT_GRACE_SECONDS):
            self._secondary_want=(target.entity_id,mono,mono)
        else:self._secondary_want=(target.entity_id,self._secondary_want[1],mono)
        waited=mono-self._secondary_want[1]
        # Live battle 15 (1388-1428 s): a zoom toggle was pending when the yield started. The zoom is only settled
        # inside acquisition steps, which the yield skips, so 'zoom_transition' never cleared, the click never came
        # and the main camera stood idle for 40 s. Every blocker must clear while yielding: settle the zoom from
        # the current camera row on each fresh frame.
        cameras=component_rows(self.frame,'camera')
        reconcile=getattr(self.acquisition,'reconcile_view',None)
        if new_frame and len(cameras)==1 and callable(reconcile) and getattr(self.acquisition,'zoom',None) is not None:
            reconcile(cameras[0],mono,self.world.sequence)
        blockers=self._secondary_click_blockers()
        if new_frame and not blockers and getattr(self.controller,'executed_frame',None)!=self.identity:
            self._secondary_declined=None
            action=self.controller.execute(self.decision,io,mono,
                current_world=replace(self.world,age_seconds=now_game-self.world.game_clock),
                current_frame=self.frame,allow_navigation=self.allow_navigation,allow_auxiliary=True,
                allow_secondary_lock=True)
            outcome=getattr(self.controller,'last_execution_outcome',None) or {}
            self.events.append({'kind':'fresh_frame_secondary_review','source_frame':self.world.sequence,
                'target_id':target.entity_id,'action':action,'waited_seconds':round(waited,2),
                'support_reason':getattr(getattr(self.controller,'support',None),'last_secondary_reason',None),
                'execution_outcome':{k:outcome.get(k) for k in ('state','reason')},
                'effective_age':now_game-self.world.game_clock})
            if action and action['kind']=='camera_track':
                self.acquisition.reset();self.exchange.pending=None;self.mode=None
            if action and action['kind']=='secondary_lock':self._secondary_want=None
            # Live battle 14 (387-414 s): the support layer declined the click (retaining a confirmed priority,
            # or awaiting/suppressing a previous attempt) while the runtime still saw an unmarked order target and
            # kept the main camera yielding for 10+ s. The support verdict is the single source of truth: a declined
            # review ends the yield until a later still-frame review says a click is due.
            # Live battle 15 (1432-1446 s): a review returned nothing with no recorded reason and the yield held the
            # main camera for 13 s. Any completed still-frame review that does not click ends the yield.
            # The only rejection the yield itself cures is "camera moved after the observation": keep yielding so the
            # next frame is captured after the last camera input. Everything else ends the yield.
            reason=getattr(getattr(self.controller,'support',None),'last_secondary_reason',None)
            camera_stale='camera changed after observation' in str(outcome.get('reason') or '')
            if (not action or action['kind']!='secondary_lock') and not camera_stale:
                self._secondary_declined=(target.entity_id,reason or outcome.get('state') or 'review_returned_no_click')
            return False
        if blockers!=self._secondary_blockers_reported:
            self._secondary_blockers_reported=blockers
            self.events.append({'kind':'secondary_click_blocked','target_id':target.entity_id,'game_clock':now_game,
                'blockers':list(blockers),'waited_seconds':round(waited,2)})
        # Yield: an imminent main release (frozen candidate) is never cancelled; otherwise stop starting strokes and
        # zoom toggles (returning True skips acquisition this step), so a running zoom/animation settles and the
        # next still frame clicks.
        declined=getattr(self,'_secondary_declined',None)
        if declined is not None and declined[0]==target.entity_id:return False
        if waited>=SECONDARY_YIELD_AFTER_SECONDS and self.actor.candidate is None:
            if self.actor.moving:self.actor.pause_for_order_refresh()
            if getattr(self.acquisition.trajectory,'key',None) is not None:self.acquisition.trajectory.halt()
            return True
        return False

    def _secondary_click_blockers(self):
        cameras=component_rows(self.frame,'camera')
        out=[]
        if len(cameras)!=1 or cameras[0].get('isAnimating') is not False:out.append('camera_animating')
        if getattr(self.acquisition.trajectory,'key',None) is not None:out.append('acquisition_stroke')
        if getattr(self.acquisition,'zoom',None) is not None:out.append('zoom_transition')
        if self.actor.moving:out.append('main_stroke')
        if self.actor.candidate is not None:out.append('main_release_imminent')
        return tuple(out)

    def _secondary_click_ready(self):
        """User rule 12-09 (live battle 11): the secondary priority is independent of the main-gun camera.

        A Ctrl+click on the ship marker does not move the camera, so it is allowed in scope or wide view whenever
        the frame's marker is current (checked by the caller's frame-age limit), the camera is not animating and
        no mouse stroke or shot is in flight. It no longer waits for the wide camera to centre the main target.
        """
        cameras=component_rows(self.frame,'camera')
        return (len(cameras)==1 and cameras[0].get('isAnimating') is False
            and getattr(self.acquisition.trajectory,'key',None) is None and getattr(self.acquisition,'zoom',None) is None
            and not self.actor.moving and getattr(self.actor,'candidate',None) is None and
            (getattr(self.controller,'independent_controls',False) or self.actor.pending is None))

    def _wide_mark_ready(self,decision,now_game):
        check=getattr(self.acquisition,'wide_mark_ready',None)
        order=next((o for o in (decision.get('weapon_preparation') or {}).get('orders',[])
            if o.get('weapon')=='secondary'),None)
        return bool(order and callable(check) and check(self.world,self.frame,order.get('target_id'),now_game))

    def _observe_during_order_gap(self,packet,now_game,new_frame):
        """Keep measuring the last visible subject; this path has no input owner."""
        if self.target_context is None or self.target_context[:2]!=self.context or self.observation_subject!=self.target_context:return
        target_id=self.target_context[2]
        if not target_in_view(self.world,self.frame,target_id):return
        if not any(s.entity_id==target_id and s.alive and not s.own for s in self.world.ships):return
        reply=self._accept_projection(packet,now_game)
        if reply is not None and not reply['decision'].get('include_target_reference'):reply=None
        if reply is None and not new_frame and self.exchange.pending is not None:return
        observed=self.actor.core.prepare(self.world,self.frame,target_id,reply,None,None,now_game,observe_only=True)
        decision=observed.get('projection_decision')
        if self.exchange.pending is None and decision is not None:
            request=self.exchange.request(self.world,decision,now_game)
            if request is not None:self.publish(request)

    def _track_reload_wide(self,target_id,projection_packet,io,now_game,new_frame):
        """Keep coarse current-body view; geometry/motion observation is passive."""
        reply=self._accept_projection(projection_packet,now_game)
        if reply:self.projections+=1
        self.acquisition.tick(io,self.clock())
        due=self.clock()>=self._next_reload_projection
        if not(new_frame or reply is not None or self.exchange.pending is None and due):return
        structural_reply=reply if reply and reply['decision'].get('include_target_reference') else None
        # observe_only updates kinematic history but never calls make_lead,
        # chooses impact regions, freezes a final lead or authorizes fire.
        warmup=self.observation_subject==(*self.context,target_id)
        observation=(self.actor.core.prepare(self.world,self.frame,target_id,structural_reply,
            None,None,now_game,observe_only=True) if warmup else {})
        body=self.acquisition.decision(self.world,self.frame,target_id,now_game)
        body_reply=reply if reply and structural_reply is None else None
        if structural_reply:
            body_reply=body_projection(reply,observation.get('measurement'),body,now_game)
        status=self.reload_status or {}
        remaining=status.get('remaining_seconds')
        preaim=status.get('preaim_seconds')
        # Spend the last ordinary wide-view review on elevation when possible.
        # A pending secondary designation still has its normal quiet window.
        align_pitch=(self._secondary_want is None and status.get('wide_reload') is True
            and status.get('real_countdown_used') is True and isinstance(remaining,(int,float))
            and isinstance(preaim,(int,float)) and 0<remaining-preaim<=1.2)
        self.acquisition.observe_wide(self.world,self.frame,target_id,body_reply,io,now_game,self.clock(),align_pitch)
        decision=body
        # Inactive tracking requests a single coarse camera point only.
        # When active, issue the next observation as soon as the previous one
        # is consumed; the probe already bounds publication to its fast tick.
        if structural_reply is not None:
            motion=observation.get('motion') or {}
            self.events.append(dict(kind='wide_motion_sample',game_clock=now_game,target_id=target_id,
                source_frame=self.world.sequence,warmup=warmup,state=observation.get('state'),
                reason=observation.get('reason'),history_span_s=motion.get('history_span_s'),
                fov_basis=(observation.get('measurement') or {}).get('fov_basis')))
        if (warmup and target_in_view(self.world,self.frame,target_id)
                and observation.get('state')!='acquisition_motion_unavailable'
                and observation.get('projection_decision') is not None):
            decision=observation['projection_decision']
        if self.exchange.pending is None and decision is not None and due:
            request=self.exchange.request(self.world,decision,now_game)
            if request is not None:
                self.publish(request)
                interval=0. if warmup else .15 if getattr(self.acquisition.trajectory,'key',None) is not None else .4
                self._next_reload_projection=self.clock()+interval

    def _renew_scope_points(self,context,now_game):
        if (not self._streams_main_projection() or getattr(self.actor,'_staged',None) is not None
                or getattr(self.actor,'candidate',None) is not None):
            return
        request=self.exchange.renew(self.world,context,now_game)
        if request is not None:self.publish(request)

    def _streams_main_projection(self):
        return bool(getattr(self,'mode',None)=='aim' and
                    getattr(getattr(self.controller,'weapons',None),'require_fast_weapon',False))

    def _accept_projection(self,packet,now_game):
        pending=self.exchange.pending
        if pending and self._streams_main_projection():
            reply=self.exchange.accept(packet or {},now_game,tracking_frame=self.world.sequence)
        else:
            reply=self.exchange.accept(packet or {},now_game) if pending else None
        if reply is not None and self.require_viewport_binding:
            # The projection callback reports width/height/scale but not
            # the unscaled dimensions. It may corroborate a full HUD mapping,
            # never replace it or initiate a new viewport generation.
            mapping=self.viewport_mapping
            if (mapping is None or self.frame.get('sequence')!=mapping['source_frame']
                    or self.frame.get('session')!=mapping['source_session']
                    or self.frame.get('battle_serial')!=mapping['battle_serial']):
                return None
            if not same_full_viewport(self.frame,self.controller.binding,mapping):
                current=validate_stage_client_mapping(self.frame,self.controller.binding)
                if viewport_signature(current)!=self._viewport_signature:return None
            ref=(reply.get('projection') or {}).get('target_reference') or {}
            if ref.get('state')=='observed' and not projection_stage_matches(ref.get('stage'),mapping):
                self.events.append(dict(kind='projection_viewport_mismatch',part='reference',
                                        source_frame=reply.get('source_frame')))
                return None
            components=(reply.get('own_weapon') or {}).get('components')
            if isinstance(components,dict):
                stages=component_rows({'components':components},'stage')
                if len(stages)!=1 or not projection_stage_matches(stages[0],mapping):
                    self.events.append(dict(kind='projection_viewport_mismatch',part='callback',
                                            source_frame=reply.get('source_frame')))
                    return None
                self._observe_camera_response({'sequence':mapping['source_frame'],'components':components},mapping)
            # At native 16:9, full client and fitted 16:9 are identical.
            if mapping['client_width_px']*9!=mapping['client_height_px']*16:
                self.viewport_evidence.observe(reply,mapping,defer=True)
            lens=getattr(self,'lens',None)
            if lens and self.mode=='aim':
                if not lens.confirms(reply,self.decision.get('focus_id')):return None
                if lens.proof is None:
                    lens.proof=(self.world.sequence,lens.level)
                    self.events.append(dict(kind='scope_projection_confirmed',level=lens.level,
                        source_frame=self.world.sequence,episode=lens.episode,angle=lens.fov[lens.level],
                        target=lens.subject,game_clock=reply['game_clock']))
                    if 'lens' in self.actor.release_blockers:self.actor.set_release_blocker('lens',None)
                lens.feedback(reply,self.events)
        if reply is not None and self.map_calibrator is not None:
            # While a replacement warms up, its predecessor can still supply
            # a new reading. Fit the exact coordinates that were observed.
            proof=self.map_calibrator.observe(packet,self.world,self.frame,now_game=now_game,
                                              expected_request=self.exchange.accepted_request)
            if proof.get('invalidates_previous_verification'):
                raise ValueError('verified map geometry contradicted by new projection')
            if proof.get('state')=='verified' and self.map_calibration is None:
                arena=getattr(self.controller,'arena',{})
                if any(arena.get(k) and abs(proof[k]/arena[k]-1)>.02 for k in ('width_km','height_km')):
                    raise ValueError('owned map projection contradicts declared navigation arena')
                self.builder.accept_map_projection_calibration(proof)
                self.map_calibration=proof;self._pending_map_proof=proof
                self.events.append({'kind':'map_projection_calibration_verified','calibration':proof})
        return reply

    def pause_for_operator(self,io):
        """Revoke pending inputs; keep observations and submitted-input receipts."""
        self._operator_return=None
        self._operator_helm_only=False
        self._returned_vehicle=None
        if self.main_shell is not None:self.main_shell.reset()
        if getattr(self.controller,'independent_controls',False):
            self.controller.feedback.forget_activation_evidence()
        self.suspend_inputs(io,'operator manual control')
        if self.training_gate is not None:self.training_gate.discard_decision()
        self.decision=self.target_context=self.lock=None
        self._waiting_for_new_lease=True
        self._secondary_want=self._secondary_blockers_reported=None
        self._reload_ui=self._reload_observation=self.reload_status=None
        self._next_reload_projection=0.
        self._lock_retry_after=0.

    def resume_from_operator(self,sequence,manual_through):
        """Reject work from the previous owner, including a just-completed job."""
        self._own_input()
        if self.closed:raise ValueError('combat runtime closed')
        if sequence<=manual_through:return False
        if self.worker.future is not None:
            if not self.worker.future.done():return False
            try:self.worker.poll()
            except Exception as error:
                self.events.append(dict(kind='discarded_handoff_job',reason=str(error)[:160]))
        provider=getattr(self.controller,'decision_provider',None)
        if provider is not None:
            provider.cached=None
            provider.commitment=None
        self._discard_through_sequence=max(self._discard_through_sequence,sequence-1)
        self.submitted_identity=None
        if self.allow_transient_view_return:
            self._operator_return=sequence
            self._normal_view_count=0
            self._last_normal_frame=-1
        return True

    def invalidate_viewport(self,io):
        """Drop all screen-bound work. Preserve the input owner and action history."""
        self.suspend_inputs(io,'viewport changed')
        if self.training_gate is not None:
            self.training_gate.discard_decision()
        if self.torpedo_cycle is not None:
            self.torpedo_cycle.camera.halt()
        self.decision=self.target_context=self.lock=None
        self._waiting_for_new_lease=True
        self._secondary_want=self._secondary_blockers_reported=None
        self._reload_ui=self._reload_observation=self.reload_status=None
        self._pending_map_proof=None
        self._next_reload_projection=0.
        self._lock_retry_after=0.
        self.viewport_mapping=None
        self._viewport_signature=self._scope_response_signature=None
        if getattr(self,'lens',None):
            self.lens.clear()
            self.acquisition.scope_response=None
        self._verified_wide_fov=None
        self._verified_scope_reference=None
        self.viewport_evidence.reset_viewport()

    def drain_viewport_worker(self):
        """No old computation may race an update of the controller binding."""
        self._own_input()
        if self.worker.future is None:return True
        if not self.worker.future.done():return False
        try:self.worker.poll()
        except Exception as error:
            self.events.append(dict(kind='viewport_discarded_job',reason=str(error)[:160]))
        # The old geometry was intentionally revoked. This job did not
        # necessarily miss a planning deadline.
        self.viewport_discarded_jobs+=1
        return True

    def accept_viewport(self,binding,sequence):
        self._own_input()
        if self.worker.future is not None or self.closed:
            raise RuntimeError('viewport owner not ready')
        old=self.controller.binding
        if (old.hwnd,old.pid,old.executable)!=(binding.hwnd,binding.pid,binding.executable):
            raise ValueError('viewport owner changed')
        self.controller.binding=binding
        if self.training_gate is not None:
            self.training_gate.discard_decision()
            self.training_gate.secondary_binding=None
        provider=getattr(self.controller,'decision_provider',None)
        if provider is not None:provider.cached=None
        self._discard_through_sequence=max(self._discard_through_sequence,sequence-1)
        self.submitted_identity=None

    def _observe_viewport(self,frame):
        previous=self.viewport_mapping
        if same_full_viewport(frame,self.controller.binding,previous):
            mapping=previous.copy()
            mapping['source_frame']=frame.get('sequence')
            mapping['source_session']=frame.get('session')
            mapping['battle_serial']=frame.get('battle_serial')
            self.viewport_mapping=mapping
            self._observe_camera_response(frame,mapping)
            return
        mapping=validate_stage_client_mapping(frame,self.controller.binding)
        signature=viewport_signature(mapping)
        if self._viewport_signature is not None and signature!=self._viewport_signature:
            raise ValueError('HUD viewport changed during active input; rebind required')
        if self._viewport_signature is None:
            self._viewport_signature=signature
            self.events.append({'kind':'viewport_mapping_verified',**mapping})
        self.viewport_mapping=mapping
        self._observe_camera_response(frame,mapping)

    def _observe_camera_response(self,frame,mapping):
        camera=component_rows(frame,'camera')
        if len(camera)!=1:raise ValueError('unique camera required for viewport binding')
        camera=camera[0]
        lens=getattr(self,'lens',None)
        if lens and 'session' in frame and camera.get('isBinocular') is False and not camera.get('isAnimating'):
            lens.observe_wide(frame.get('sequence'),self.events)
        if camera.get('isBinocular') is True and not camera.get('isAnimating'):
            stage=(mapping['stage_width_ui'],mapping['stage_height_ui'])
            previous=self._scope_response_signature
            angle=camera.get('frustumAngle')
            reference=getattr(self.actor,'scope_camera_reference',None)
            if lens and not lens.basis and 'session' not in frame:
                # A fast camera observation cannot establish an unknown
                # first magnification before the bound full HUD arrives.
                return
            if lens and lens.basis:
                scale=lens.observe(frame,mapping,reference,None,self.events)
                if scale is None:
                    if 'session' in frame and not lens.pending:
                        self.actor.set_release_blocker('lens','unverified binocular field')
                    return
                if previous is not None and stage==previous[0] and angle==previous[1] and scale==previous[2]:
                    return
                if previous is None or previous[1]!=angle:
                    self.actor.set_release_blocker('lens','awaiting post-step projection')
                    self.actor.cadence.vertical_ratios.clear()
                    self.acquisition.trajectory.halt()
                    self.exchange.pending=None
                if self.actor.moving or self.actor.pending or self.actor.candidate:return
                self.actor.cadence.trajectory.scale=scale
                self.actor.cadence.reference_scale=scale
                self.actor.cadence.tolerance=4.*lens.basis[2][0]/reference['pixels_per_count'][0]*lens.angular_scale()
                self.actor.core.ui_tolerance=self.actor.cadence.tolerance
                self._scope_response_signature=(stage,angle,scale)
                self.acquisition.scope_response=self._scope_response_signature
                self.events.append(dict(kind='scope_step_scale',source_frame=frame.get('sequence'),
                    level=lens.level,frustum_angle=angle,pixels_per_count=scale,
                    angular_tolerance_px=self.actor.cadence.tolerance))
                return
            if (previous is not None and stage==previous[0] and type(angle) in (int,float)
                    and angle==previous[1] and _scope_reference_key(reference)==self._verified_scope_reference):
                return
            wide=getattr(self,'_verified_wide_fov',None)
            if lens and lens.basis is None and 'session' in frame:
                from .scope_steps import maximum_fov
                base=maximum_fov(mapping,reference,wide)
                if type(angle) in (int,float) and base*1.015<angle<min(1.,base*4.):
                    # First observed lens may have been retained across
                    # battles. Never silently apply maximum sensitivity.
                    metadata=None
                    if mapping.get('logical_size_rounded'):
                        left,top,right,bottom=mapping['hud_rect_px']
                        metadata=dict(width=stage[0],height=stage[1],scale=mapping['ui_to_client_scale'],
                                      widthNotScaled=right-left,heightNotScaled=bottom-top)
                    initial=scope_pixels_per_count(stage,base,reference,stage_metadata=metadata,observed_wide_fov=wide)
                    if lens.cold_entry(stage,base,initial,angle):
                        self.actor.set_release_blocker('lens','unknown remembered magnification')
                        return
            if mapping.get('logical_size_rounded'):
                # A short projection can be the first stable binocular frame.
                # It omits physical dimensions and cannot replace the verified HUD.
                left,top,right,bottom=mapping['hud_rect_px']
                metadata=dict(width=stage[0],height=stage[1],scale=mapping['ui_to_client_scale'],
                              widthNotScaled=right-left,heightNotScaled=bottom-top)
                scale=scope_pixels_per_count(stage,angle,reference,stage_metadata=metadata,observed_wide_fov=wide)
            elif wide:
                scale=scope_pixels_per_count(stage,angle,reference,observed_wide_fov=wide)
            else:
                scale=scope_pixels_per_count(stage,angle,reference)
            if lens:lens.observe(frame,mapping,reference,scale,self.events)
            response=(stage,angle,scale)
            if previous is not None and (stage!=previous[0] or
                    not isclose(response[1],previous[1],rel_tol=5e-5,abs_tol=1e-9) or
                    any(not isclose(a,b,rel_tol=5e-5,abs_tol=1e-9) for a,b in zip(scale,previous[2]))):
                raise ValueError('scope response geometry changed during active input')
            if previous is None:
                self.actor.cadence.trajectory.scale=scale;self.actor.cadence.reference_scale=tuple(scale)
                reference=self.actor.scope_camera_reference
                gain_ratio=scale[0]/reference['pixels_per_count'][0]
                self.actor.cadence.tolerance=4.*gain_ratio
                if hasattr(self.actor,'core'):self.actor.core.ui_tolerance=self.actor.cadence.tolerance
                self._scope_response_signature=response
                self._verified_scope_reference=_scope_reference_key(reference)
                self.events.append({'kind':'scope_response_reference_applied','source_frame':frame.get('sequence'),
                    'stage_ui':stage,'frustum_angle':camera['frustumAngle'],'pixels_per_count':scale,
                    'physical_client_size_used_as_gain':False,'new_window_response_live_verified':False})
        elif (getattr(self,'_verified_wide_fov',None) is None and self._scope_response_signature is None
              and camera.get('isBinocular') is False and camera.get('isAnimating') is False
              and not camera.get('observing') and not camera.get('isTactical')):
            # Establish the encoding once per binding, including short samples.
            # False means indistinguishable or unknown, not a new sensitivity.
            width,height=mapping['client_width_px'],mapping['client_height_px']
            angle=camera.get('frustumAngle')
            self._verified_wide_fov=False
            if (width*9!=height*16 and type(angle) in (int,float)
                    and isclose(angle,radians(40)*width/height,rel_tol=5e-5,abs_tol=1e-9)
                    and not isclose(angle,radians(40)*16/9,rel_tol=1e-4,abs_tol=1e-9)):
                self._verified_wide_fov=angle

    def drain_events(self):
        events,self.events=self.events,[]
        if self.knife_only:
            events.extend(self.controller.decision_provider.salvos.drain())
            if self.actor is None:return events
        events.extend(self.actor.drain_events())
        events.extend({'kind':'acquisition',**e} for e in self.acquisition.events)
        self.acquisition.events=[]
        if self.reload_view is not None:events.extend(self.reload_view.drain_events())
        return events

    FATAL_ERROR_MARKERS=('training scope revoked','combat runtime closed','runtime capture changed',
        'another input thread','scoped training input owner','runtime requires its original')

    def _fatal_error(self,io,error):
        if self.closed:return True
        gate=self.training_gate
        if gate is not None and getattr(getattr(gate,'scope',None),'revoked',False):return True
        cancel=getattr(getattr(io,'raw',None),'cancel',None)
        if cancel is not None and cancel.is_set():return True
        text=str(error)
        return any(marker in text for marker in self.FATAL_ERROR_MARKERS)

    def recover_from_error(self,io,error):
        """Discard the failed decision/input and replan from the next frame; never leave the battle."""
        import traceback
        self._select_observation(None,getattr(self,'anchor_game',None),'internal_error')
        self.decision=None
        self._discard_through_sequence=self.world.sequence if self.world is not None else -1
        if self.training_gate is not None:self.training_gate.discard_decision()
        try:io.release_all()
        except Exception:pass
        if self.knife_only:
            self.knife_view.discard()
        if self.actor is not None:
            self.actor.interrupt('recovered after internal error')
            self.actor.stopped=False
            self.acquisition.reset()
        self.controller.execution_failed=False
        self.exchange.pending=None;self.mode=None
        self.submitted_identity=self.identity;self._waiting_for_new_lease=True
        self._secondary_want=None;self._secondary_blockers_reported=None
        now=self.clock()
        streak=self._error_streak if now-self._last_error_at<5. else 0
        self._error_streak=streak+1;self._last_error_at=now;self.recovered_errors+=1
        self.events.append({'kind':'runtime_error_recovered','error':str(error)[:400],'type':type(error).__name__,
            'streak':self._error_streak,'total':self.recovered_errors,
            'source_frame':self.world.sequence if self.world else None,
            'traceback':traceback.format_exc()[-2000:]})

    def halt_inputs(self,io):
        """Stop combat IO immediately; do not wait for a slow planner."""
        self._own_input()
        try:
            if not self.closed:
                self.closed=True
                if self.knife_only:self.knife_view.discard()
                if self.actor is not None:self.actor.stop();self.acquisition.reset()
        finally:io.release_all()

    def observe_own_motion(self,world):
        motion=getattr(self.controller,'motion',None)
        if motion is None or not any(s.own and s.alive and s.hp!=0 for s in world.ships):
            self._motion_sample=None
            return
        sample=self._motion_sample
        if sample is not None and getattr(sample,'sequence',None)==world.sequence:
            sample.for_world(world)
            return
        self._motion_sample=motion.sample(world)
        self.controller.execution_motion_sample=self._motion_sample

    def suspend_inputs(self,io,reason):
        """Release the actuator during a bounded lifecycle wait, without replanning."""
        self._own_input()
        if self.closed:raise ValueError('combat runtime closed')
        if getattr(self,'slot_trial',None) is not None:
            # Losing focus or fresh frames pauses input. Keep the slot receipt
            # alive so resuming restores the original weapon before main aim.
            if self.slot_trial.phase in ('waiting_torpedo','torpedo_selected','waiting_main','unconfirmed'):
                self.slot_trial.cancelled=True
        self._select_observation(None,getattr(self,'anchor_game',None),reason)
        if self.knife_only:
            self.knife_view.discard()
        if self.actor is not None:
            self.actor.interrupt(reason)
            self.acquisition.reset()
        self.exchange.pending=None;self.mode=None
        io.release_all()

    def close(self,io):
        try:self.halt_inputs(io)
        finally:self.worker.close()
