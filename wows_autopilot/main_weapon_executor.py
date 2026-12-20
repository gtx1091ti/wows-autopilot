"""Continuous main-camera execution and bounded shot state, independent of planning.

The owner calls tick frequently and observe only for new structural projections.
No input is sent by observation. Fire insertion needs an explicit commit with a
reservation callback and is checked again immediately before mouse-down.
"""
import time
from copy import deepcopy
from math import hypot, isfinite
from .cadenced_aim import CadencedAim
from .structured_target_motion import BRIEF_FLIGHT_S
from .observation_expiry import ObservationExpired
from .windows_input import InputPreconditionRejected,InputFocusUnavailable
from .main_fire_policy import MainFirePolicy, observed_battery, number


class MainWeaponExecutor:
    def __init__(self, core, *, max_shots=0, minimum_shot_gap=0., minimum_ready_guns=1, clock=time.monotonic):
        if type(max_shots) is not int or not 0 <= max_shots <= 200:
            raise ValueError('bounded main-shot allowance required')
        if not isfinite(minimum_shot_gap) or not 0 <= minimum_shot_gap <= 120:
            raise ValueError('bounded shot interval required')
        if type(minimum_ready_guns) is not int or not 1 <= minimum_ready_guns <= 8:
            raise ValueError('minimum ready guns must be an integer from 1 to 8')
        self.core, self.max_shots, self.minimum_shot_gap, self.clock = core, max_shots, minimum_shot_gap, clock
        self.minimum_ready_guns = minimum_ready_guns
        self.reload_placement_window=False
        self.cadence = CadencedAim(.8)
        self.context = None
        self.pending = self.candidate = self.active_shot = None
        self.last_input = clock()
        self.shots, self.checks, self.events = [], [], []
        self.attempts, self.packets = 0, 0
        self.waiting_reason = None
        self.last_observation_sequence = None
        self.last_frame = None
        self.stopped = False
        self.lease_expires_monotonic = None
        self.final_not_before = float('-inf')
        self.last_helm_completed = float('-inf')
        self.release_blockers = {}
        self.fire_policy = MainFirePolicy()
        self.fire_policy_report = None
        self._feedback_frames = {}
        self._fire_observation_pending = {}
        self._unacknowledged_inputs = {}
        self._navigation_camera_key = None

    @property
    def active_shot(self):
        """Compatibility view: any pending outcome, not a mechanical reload lock."""
        return self._inflight_shots[0] if getattr(self,'_inflight_shots',None) else None

    @active_shot.setter
    def active_shot(self,value):
        self._inflight_shots=[] if value is None else [value]

    @property
    def inflight_shots(self):
        return tuple(self._inflight_shots)

    def _register_inflight(self,shot):
        for previous in self._inflight_shots:
            if previous is shot:continue
            if (tuple(previous['context'])==tuple(shot['context']) and
                    shot['input_game_clock']<=previous['input_game_clock']+previous['flight_time_s']+3):
                previous.setdefault('overlapping_shot_numbers',[]).append(shot['number'])
                shot.setdefault('overlapping_shot_numbers',[]).append(previous['number'])
                previous['ribbon_attribution_exclusive']=False
                shot['ribbon_attribution_exclusive']=False
        if not any(s is shot for s in self._inflight_shots):self._inflight_shots.append(shot)
        if shot.get('input_inserted'):
            self.fire_policy.confirmed_input()
            # Each turret owns its receipt. An early RELOAD edge for one
            # gun cannot make another gun's pre-click READY frame reusable.
            receipt=shot.get('input_progress') or {}
            complete=(not receipt.get('transport_outcome_unverified',True) and
                      not receipt.get('release_outcome_unverified',True) and
                      receipt.get('mouse_downs_confirmed')==receipt.get('mouse_ups_confirmed')==
                      receipt.get('completed_clicks') and (receipt.get('completed_clicks') or 0)>0)
            self._fire_observation_pending[shot['number']]={'context':tuple(shot['context']),
                'gun_ids':set(shot['aimed_ready_guns_before']), 'ready':{}, 'shot':shot,
                'balanced_input':complete,'after':shot.get('last_input_game_clock') or shot['input_game_clock']}

    def _acknowledge_fired_guns(self,ui,now_game):
        states=self._gun_states(ui)
        stamp=ui.get('weapon_observed_at',ui.get('observed_at'))
        if not states or not number(stamp) or not 0<=now_game-stamp<=.75:return
        if not self._fire_observation_pending:return
        checked=observed_battery(ui)
        frame=ui.get('source_frame')
        for number_,pending in list(self._fire_observation_pending.items()):
            ctx=pending['context']
            if ui.get('context')!=ctx[0]+'/'+str(ctx[1]) or stamp<=pending['after']:continue
            for gun in tuple(pending['gun_ids']):
                identity=(*ctx,gun)
                if states.get(gun)=='RELOAD':
                    pending['gun_ids'].remove(gun)
                    self._unacknowledged_inputs.pop(identity,None)
                    continue
                # Canada #13 and #14: both input sequences completed, yet
                # 0, 256 and 512 stayed READY through hundreds of new frames.
                # Age alone never clears a pending trigger. Require independent
                # observations of a complete battery for this battle.
                if not (pending['balanced_input'] and checked and type(frame) is int and
                        frame>(pending['shot'].get('check') or {}).get('frame',-1) and gun in checked['loaded']):
                    pending['ready'].pop(gun,None)
                    continue
                prev=pending['ready'].get(gun)
                if prev and (frame<=prev[0] or stamp<=prev[1]):continue
                if not prev or stamp-prev[1]>.85:
                    first,count=stamp,1
                else:
                    first,count=prev[2],prev[3]+1
                pending['ready'][gun]=(frame,stamp,first,count)
                misses=self._unacknowledged_inputs.get(identity,0)
                if count<3 or stamp-first<1. or stamp-pending['after']<min(6.,2.+2.*misses):continue
                self._unacknowledged_inputs[identity]=misses+1
                pending['gun_ids'].remove(gun)
                # Close the old observation, not the flight or the budget.
                # A later reload must not be credited to this old request.
                shot=pending['shot']
                shot.setdefault('ready_without_reload',{})[str(gun)]=dict(source_frame=frame,
                    game_clock=stamp,observations=count,elapsed_seconds=stamp-pending['after'])
                self.events.append(dict(kind='main_ready_without_reload',number=number_,gun=gun,
                    source_frame=frame,game_clock=stamp,observations=count,weapon_release_authorized=False))
                self.candidate=None
            if not pending['gun_ids']:self._fire_observation_pending.pop(number_)

    def refresh_fire_policy(self,proposal,world,ui,now_game,*,target_id,order_expires_at,reload_observation=None):
        self.synchronize((world.source_session,world.battle_serial,target_id),now_game)
        self._acknowledge_fired_guns(ui,now_game)
        unconfirmed={i for p in self._fire_observation_pending.values() for i in p['gun_ids']}
        before=self.fire_policy_report
        report=self.fire_policy.refresh(proposal,world,ui,now_game,target_id=target_id,
            order_expires_at=order_expires_at,reload_observation=reload_observation,unconfirmed_gun_ids=unconfirmed)
        if before is not None and before['revision']!=report['revision']:
            # Readiness policy is not a new camera destination. Keep the
            # continuous stroke/frozen lead for this target, but require a
            # fresh candidate under the new policy. A reserved old candidate
            # still fails its immutable revision/set checks before mouse-down.
            self.candidate=None
            self.events.append({'kind':'main_fire_policy_changed','revision':report['revision'],
                'previous_minimum_ready_guns':before['minimum_ready_guns'],
                'minimum_ready_guns':report['minimum_ready_guns'],
                'retained_final_lead':self.pending is not None,'continuous_trajectory_preserved':self.moving})
        self.fire_policy_report=report
        return deepcopy(report)

    def reload_view_should_preaim(self,ui,now_game):
        """Camera scheduling only; one remaining loaded mount may be useful."""
        battery=observed_battery(ui)
        stamp=ui.get('weapon_observed_at',ui.get('observed_at')) if isinstance(ui,dict) else None
        if (battery is None or not number(stamp) or not 0<=now_game-stamp<=.75 or self.context is None or
                ui.get('context')!=self.context[0]+'/'+str(self.context[1])):return False
        self._acknowledge_fired_guns(ui,now_game)
        unconfirmed={i for p in self._fire_observation_pending.values() for i in p['gun_ids']}
        return not self.release_blockers and any(i not in unconfirmed for i in battery['aimed'])

    @staticmethod
    def _gun_ids(values):
        if not isinstance(values, (list, tuple)) or any(type(v) is not int or v < 0 for v in values):
            raise ValueError('explicit UI main gun identities required')
        return tuple(sorted(set(values)))

    @staticmethod
    def _policy_identity(policy):
        return (policy['revision'],tuple(policy['context']),policy['target_id'],policy['side'],
                policy['mode'],policy['minimum_ready_guns'],tuple(policy['operational_gun_ids']))

    @staticmethod
    def _gun_states(ui):
        """None means legacy aggregate-only data; {} means unavailable full UI."""
        if 'guns' not in ui:
            return None
        if ui.get('state') != 'decoded_ui_observation' or not isinstance(ui['guns'], list):
            return {}
        states = {}
        names = {1: 'READY', 2: 'WORK', 3: 'RELOAD', 4: 'SWITCHING_AMMO', 5: 'RELOAD_STOPPED',
                 6: 'CHARGE', 7: 'CRITICAL', 8: 'DESTROYED', 9: 'SWITCHING_CRITICAL',
                 10: 'DISABLED', 11: 'BROKEN', 12: 'OVERHEATED'}
        for gun in ui['guns']:
            identity = gun.get('ui_gun_id')
            if type(identity) is not int or identity < 0 or identity in states:
                return {}
            code, name = gun.get('state_code'), gun.get('state_name')
            states[identity] = name if type(code) is int and names.get(code) == name else None
        return states

    def _check_candidate_battery(self, candidate, frozen_ids=None):
        expected = candidate.get('minimum_ready_guns')
        policy=candidate.get('fire_policy')
        required=policy['minimum_ready_guns'] if policy else self.minimum_ready_guns
        if (type(self.minimum_ready_guns) is not int or not 1 <= self.minimum_ready_guns <= 8 or expected!=required or
                policy and (self.fire_policy_report is None or policy['revision']!=self.fire_policy_report['revision'] or
                            not self.fire_policy_report['may_prepare_final'] or
                            candidate.get('constructor_minimum_ready_guns')!=self.minimum_ready_guns or
                            candidate.get('fire_policy_identity')!=self._policy_identity(policy) or
                            candidate.get('fire_policy_identity')!=self._policy_identity(self.fire_policy_report))):
            raise ValueError('main battery readiness policy changed')
        aimed = self._gun_ids(candidate.get('aimed_ready_guns', ()))
        loaded = self._gun_ids(candidate.get('ready_guns', ()))
        if len(aimed) < expected or not set(aimed) <= set(loaded):
            raise ValueError('insufficient aimed and loaded main guns')
        if policy and tuple(candidate.get('frozen_aimed_gun_ids',()))!=aimed:
            raise ValueError('policy candidate gun set changed')
        if frozen_ids is not None and aimed != frozen_ids:
            raise ValueError('frozen aimed main gun set changed')
        return aimed

    def _observe_reload_feedback(self, shot, ui, world):
        states = self._gun_states(ui)
        before = shot.get('gun_states_before')
        if before is None and states is None:
            # Compatibility for old aggregate-only recording adapters. This is
            # explicitly not a verified reload edge or evidence of guns fired.
            changed = bool(set(shot['ready_guns_before']) - set(ui.get('ready_ui_gun_ids', [])))
            if changed:
                shot['reload_transition_observed'] = True
                shot['legacy_ready_set_change_unverified'] = True
                shot['reload_feedback_status'] = 'legacy_ready_set_change_unverified'
            return
        if states is None or not states:
            shot['reload_feedback_status'] = 'per_gun_ui_missing_or_unbound'
            return
        for identity in shot['loaded_guns_before']:
            key = str(identity)
            row = shot['gun_reload_feedback'][key]
            row['latest_observed_state'] = states.get(identity)
            row['latest_observed_frame'] = world.sequence
            if key in (shot.get('ready_without_reload') or {}):continue
            if (before is not None and before.get(key) == 'READY' and states.get(identity) == 'RELOAD' and
                    world.game_clock > shot['input_game_clock'] and not row['reload_transition_verified']):
                row.update(reload_transition_verified=True, first_reload_frame=world.sequence,
                           first_reload_game_clock=world.game_clock)
        observed = sorted(int(key) for key, row in shot['gun_reload_feedback'].items() if row['reload_transition_verified'])
        shot['reload_guns_observed'] = observed
        shot['reload_transition_verified'] = bool(observed)
        if observed:
            shot['reload_transition_observed'] = True
        expected = shot['aimed_ready_guns_before']
        shot['all_expected_aimed_guns_entered_reload'] = bool(expected) and set(expected) <= set(observed)
        shot['all_loaded_guns_entered_reload'] = bool(shot['loaded_guns_before']) and set(shot['loaded_guns_before']) <= set(observed)
        shot['reload_feedback_status'] = 'per_gun_reload_edges_observed' if observed else 'no_verified_per_gun_reload_edge'

    def set_release_blocker(self, owner, reason=None):
        """Keep rolling observation separate from permission to insert a shot."""
        if not isinstance(owner,str) or not owner:raise ValueError('named release blocker owner required')
        if reason is None:self.release_blockers.pop(owner,None)
        else:
            if not isinstance(reason,str) or not reason:raise ValueError('release blocker reason required')
            if self.release_blockers.get(owner)!=reason:self.interrupt('release blocked: '+owner)
            self.release_blockers[owner]=reason

    @property
    def moving(self):
        return self.cadence.state == 'moving'

    def drain_events(self):
        events, self.events = self.events, []
        return events

    def synchronize(self, context, now_game):
        """Call before preparing a new target so no old frozen lead is supplied."""
        if self.stopped:
            raise ValueError('main executor stopped')
        context = tuple(context)
        if len(context) != 3 or context[2] is None or not isfinite(now_game):
            raise ValueError('battle and target identity required')
        if self.context != context:
            if self.context is not None and self.context[:2]!=context[:2]:
                self._fire_observation_pending.clear()
                self._unacknowledged_inputs.clear()
            self.cadence.halt()
            self.pending = self.candidate = None
            self.last_observation_sequence = None
            self.attempts = 0
            self.context = context
            self.lease_expires_monotonic = None
        # A motion mismatch on the old frozen point already failed the release
        # check. Replan on new evidence at any range, without interrupting
        # the camera stroke or discarding a valid point on mere UI delay.
        failed=set(self.waiting_reason or ())
        disproved=self.pending is not None and (
            bool(failed & {'motion_consistent','impact_region_consistent'}) or
            ('fresh_flight_time' in failed and
             0<self.pending['lead'].get('flight_time_s',float('inf'))<=BRIEF_FLIGHT_S))
        if self.pending and (disproved or now_game-self.pending['lead']['observed_at'] > 1.1):
            alignment_failures={'aim_error','hoop_ray','motion_consistent','impact_region_consistent',
                                'complete_trajectory','trajectory'}
            counted=bool(alignment_failures.intersection(self.waiting_reason or ()))
            self.events.append({'kind': 'final_cancelled', 'reason': self.waiting_reason, 'at': now_game,
                                'counted_alignment_failure':counted,
                                'classification':'alignment_not_converged' if counted else 'observation_or_release_wait'})
            # feedback.md 33: an aged final lead is refreshed from the next observation; the camera keeps
            # tracking (no halt) and there is no give-up/cool-down after repeated attempts.
            self.pending = self.candidate = None
            if counted:self.attempts += 1
        return self.pending['lead'] if self.pending else None

    def pause_for_order_refresh(self):
        """Carry only the geometric lead; it needs a new observation to fire."""
        self.candidate=None
        self.cadence.halt()
        self.lease_expires_monotonic=None
        self._navigation_camera_key=None
        if self.pending:self.pending.pop('stroke_key',None)
        self.events.append({'kind':'main_order_gap','retained_geometric_lead':self.pending is not None})

    def interrupt(self, reason):
        """Another view owner or an emergency invalidates the pending shot."""
        navigation=reason=='navigation input'
        if navigation:
            # A sequence of rudder keys must not start/cancel a final placement
            # between every pair of keys. Rolling preaim can continue smoothly.
            self.final_not_before=self.clock()+.65
        if not navigation or self.pending is not None:
            self.cadence.halt()
        self.pending = self.candidate = None
        if not navigation:self.lease_expires_monotonic = None
        self.last_input = self.clock()
        self.events.append({'kind': 'main_interrupted', 'reason': reason})
        self._navigation_camera_key = None

    def on_navigation_input(self):
        """Require fresh geometry after a helm pulse; retain the target-relative lead."""
        had_final=self.pending is not None or self.candidate is not None
        self.candidate=None
        self.last_helm_completed=self.clock()
        self.last_input=self.clock()
        self._navigation_camera_key=self.cadence.key
        self.events.append({'kind':'navigation_invalidated_main_release','had_final_solution':had_final,
            'retained_geometric_lead':self.pending is not None,
            'continuous_trajectory_preserved':self.moving,'target_context':self.context,
            'requires_projection_after_monotonic':self.last_helm_completed})

    def stop(self):
        self.interrupt('executor stopped')
        self.stopped = True

    def tick(self, io, now_monotonic=None):
        if self.stopped:
            return None
        now = self.clock() if now_monotonic is None else now_monotonic
        if self.lease_expires_monotonic is not None and now > self.lease_expires_monotonic:
            self.interrupt('global main order expired')
            return None
        delta = self.cadence.step(now)
        if delta:
            io.aim_step(*delta)
            self.last_input = self.clock()
            self.cadence.committed(delta, self.last_input)
            self.packets += 1
            self.events.append({'kind': 'mouse', 'monotonic': self.last_input, 'delta': delta})
        return delta

    def _collect_shot_feedback(self, shot, world, frame, ui, *, collect_health=True):
        identity = (world.source_session, world.battle_serial, world.sequence)
        if (frame['session'], frame['battle_serial'], frame['sequence']) != identity:
            raise ValueError('shot feedback world/frame mismatch')
        if tuple(shot['context']) != identity[:2]:
            raise ValueError('battle changed during shot observation')
        key=(tuple(shot['context']),shot['number'])
        if identity != self._feedback_frames.get(key):
            self._feedback_frames[key]=identity
            self.last_frame = identity
            target = next((s for s in world.ships if s.entity_id == shot['target_id']), None)
            if collect_health and (target is None or target.hp is None):
                shot['hp_observation_incomplete'] = True
            elif collect_health:
                shot['minimum_hp_after'] = min(shot['minimum_hp_after'], target.hp)
            self._observe_reload_feedback(shot, ui, world)
            seen = {r['sequence'] for r in shot['ribbon_events']}
            for ribbon in (frame.get('ribbon_capture') or {}).get('events', []):
                if (ribbon['sequence'] not in seen and shot['input_game_clock'] <= ribbon['game_clock'] <=
                        shot['input_game_clock']+shot['flight_time_s']+3):
                    shot['ribbon_events'].append(ribbon)
                    seen.add(ribbon['sequence'])

    def observe_frame(self, world, frame, ui, now_game):
        """Collect delayed hit feedback separately from camera target changes."""
        if (frame['session'], frame['battle_serial'], frame['sequence']) != (world.source_session,world.battle_serial,world.sequence):
            raise ValueError('shot feedback world/frame mismatch')
        if now_game-world.game_clock>1:
            raise ObservationExpired('shot feedback expired')
        if not 0 <= now_game-world.game_clock <= 1:
            raise ValueError('shot feedback expired')
        self._acknowledge_fired_guns(ui,now_game)
        for shot in tuple(self._inflight_shots):
            self._collect_shot_feedback(shot,world,frame,ui)
            if now_game >= shot['input_game_clock']+shot['flight_time_s']+3:
                shot['observed_hp_loss'] = shot['hp_before']-shot['minimum_hp_after']
                shot['pure_main_damage_established']=False
                shot['feedback_observed_game_clock']=now_game
                shot['feedback_source_frame']=world.sequence
                self.events.append({'kind': 'shot_outcome', **deepcopy(shot)})
                self._inflight_shots.remove(shot)
                self._feedback_frames.pop((tuple(shot['context']),shot['number']),None)

    def finalize_terminal_observation(self, world, frame, ui, terminal):
        """Close one pending outcome from an already validated battle end.

        No input backend is accepted and no firing freshness is renewed. A dead
        target with unavailable health remains unavailable; death is not HP=0.
        """
        if (terminal.get('recognized') is not True or terminal.get('state')!='battle_inactive_outcome_unverified' or
                tuple(terminal.get('context',()))!=(world.source_session,world.battle_serial) or
                terminal.get('last_sequence')!=world.sequence or
                terminal.get('capture_id')!=(frame.get('probe_sampling',{}).get('capture_limits') or {}).get('id') or
                frame.get('game_clock')!=world.game_clock):
            raise ValueError('bound original terminal observation required for shot finalization')
        shot=self.active_shot
        if shot is None:return None
        if not isfinite(world.game_clock) or world.game_clock<shot['input_game_clock']:
            raise ValueError('terminal shot observation precedes input')
        deadline=shot['input_game_clock']+shot['flight_time_s']+3
        # A late terminal snapshot must not add later health loss to the
        # original shot window. Ribbon admission remains bounded by that window.
        self._collect_shot_feedback(shot,world,frame,ui,collect_health=world.game_clock<=deadline)
        target=next((s for s in world.ships if s.entity_id==shot['target_id']),None)
        raw=next((s for s in frame.get('visible_ships',[]) if s.get('uiId')==shot['target_id']),{})
        health=(frame.get('components',{}).get('visible_entities',{}).get(str(shot['target_id']),{}).get('health') or {})
        raw_alive=raw.get('alive')
        dead=(type(raw_alive) in (bool,int) and raw_alive==0 or health.get('isAlive') is False or
              target is not None and target.hp==0)
        shot.update(observed_hp_loss=shot['hp_before']-shot['minimum_hp_after'],
            observed_hp_loss_is_lower_bound=True,pure_main_damage_established=False,
            outcome_source='bound_battle_terminal_observation',outcome_truncated_by_battle_end=True,
            feedback_deadline_game_clock=deadline,feedback_window_elapsed_at_terminal=world.game_clock>=deadline,
            terminal_frame_sequence=world.sequence,terminal_game_clock=world.game_clock,
            feedback_observed_game_clock=world.game_clock,feedback_source_frame=world.sequence,
            terminal_target_death_observed=bool(dead),terminal_target_hp=target.hp if target is not None else None,
            terminal_target_hp_unavailable=target is None or target.hp is None,terminal_read_only=True)
        self.events.append({'kind':'shot_outcome',**deepcopy(shot)})
        self._inflight_shots.remove(shot)
        self._feedback_frames.pop((tuple(shot['context']),shot['number']),None)
        self.pending=self.candidate=None
        self.cadence.halt()
        return deepcopy(shot)

    def finalize_terminal_observations(self,world,frame,ui,terminal):
        outcomes=[]
        while self.active_shot is not None:
            outcomes.append(self.finalize_terminal_observation(world,frame,ui,terminal))
        return outcomes

    def observe(self, preparation, world, frame, ui, sequence, now_game, *,
                anchor_game, anchor_monotonic, allow_final=True, release_deadline_game_clock=None):
        """Plan a bounded stroke or final placement, without sending input."""
        allow_final=allow_final and not self.release_blockers
        self.synchronize((*preparation['context'], preparation['target_id']), now_game)
        self.candidate = None
        if release_deadline_game_clock is not None:
            if not isfinite(release_deadline_game_clock):raise ValueError('finite global release deadline required')
            allow_final = allow_final and now_game <= release_deadline_game_clock
            self.lease_expires_monotonic = anchor_monotonic+release_deadline_game_clock-anchor_game
        if self.last_observation_sequence is not None and sequence <= self.last_observation_sequence:
            raise ValueError('executor projection must advance')
        self.last_observation_sequence = sequence
        if preparation['state'] != 'structured_aim_ready':
            if preparation['state']=='waiting_for_fast_weapon_observation':
                self.waiting_reason=['fast_weapon_observation']
                self.cadence.halt()
                return preparation
            if preparation['state'] != 'warming_motion_history':
                self.interrupt('main preparation unavailable: '+preparation['state'])
            return preparation
        state, measurement = preparation['motion'], preparation['measurement']
        weapon=preparation.get('weapon_observation')
        if weapon is not None and (ui.get('weapon_observation_id')!=weapon.get('observation_id') or
                                  ui.get('weapon_observed_at')!=weapon.get('observed_at')):
            self.waiting_reason=['fast_weapon_ui_binding']
            self.cadence.halt()
            return dict(preparation,state='waiting_for_fast_weapon_observation',waiting_reasons=self.waiting_reason)
        flight, part = preparation['flight_time_game_s'], preparation['lead']['aim_part']
        loaded_ids = self._gun_ids(ui.get('ready_ui_gun_ids', ()))
        aimed_ids = tuple(i for i in self._gun_ids(ui.get('ui_ready_and_aimed_gun_ids', ())) if i in loaded_ids)
        if type(self.minimum_ready_guns) is not int or not 1 <= self.minimum_ready_guns <= 8:
            raise ValueError('minimum ready guns must be an integer from 1 to 8')
        policy=self.fire_policy_report
        minimum=policy['minimum_ready_guns'] if policy else self.minimum_ready_guns
        if policy:
            permitted=set(policy['ready_aligned_gun_ids'])
            aimed_ids=tuple(i for i in aimed_ids if i in permitted)
        battery_ready = len(aimed_ids)>=minimum and (policy is None or policy['may_prepare_final'])
        if allow_final and not battery_ready:
            self.waiting_reason = ['insufficient_aimed_ready_guns']
        if not allow_final and self.pending is not None:
            self.interrupt('final window cancelled')
            preparation = self.core.project_solution(preparation,
                self.core.make_lead(preparation, flight, aim_part=part), now_game)
        mono = self.clock()
        # Pending lead is frozen by the caller before preparing this observation.
        # It is not silently replaced by a newer world-space position.
        if self.pending and preparation['lead'] != self.pending['lead']:
            raise ValueError('executor frozen lead replaced during final placement')
        if (allow_final and self.pending is None and (self.active_shot is None or policy is not None) and
                mono >= self.final_not_before and
                anchor_monotonic+(measurement['read_started_game_clock']-anchor_game)>self.last_helm_completed and
                state.get('final_fire_eligible',state['history_span_s'] >= 4.5) and
                (battery_ready or self.reload_placement_window) and
                (not self.shots or now_game-self.shots[-1]['input_game_clock'] >= self.minimum_shot_gap)):
            final_lead=self.core.make_lead(preparation, flight, final=True, aim_part=part,reselect=True)
            if final_lead is not None:
                final_preparation=self.core.project_solution(preparation,final_lead,now_game)
                shift=hypot(*(a-b for a,b in zip(final_preparation['error_ui_pixels'],preparation['error_ui_pixels'])))
                # An in-flight preaim stroke can finish the final placement if
                # the fresh final point lies inside its existing aim deadband.
                # The actual post-stroke projection still gates mouse-down.
                observed_alignment=(flight<=BRIEF_FLIGHT_S and
                    hypot(*final_preparation['error_ui_pixels'])<=self.cadence.tolerance and
                    anchor_monotonic+(measurement['read_started_game_clock']-anchor_game)>self.last_input)
                if self.moving and shift>self.cadence.tolerance and not observed_alignment:
                    final_lead=None
            if final_lead is not None:
                continued_key=self.cadence.key if self.moving else None
                self.pending = {'lead': final_lead, 'at': now_game}
                if continued_key is not None:self.pending['stroke_key']=continued_key
                self.waiting_reason=None
                if continued_key is None:self.cadence.halt()
                preparation = final_preparation
                self.events.append({'kind': 'final_plan', 'at': now_game, 'lead': self.pending['lead'],
                                    'continued_preaim_stroke':continued_key is not None,
                                    'before_battery_ready':not battery_ready,
                                    'motion': state, 'armor_selection': preparation.get('armor_selection')})
        lead, error = preparation['lead'], preparation['error_ui_pixels']
        mono = self.clock()
        age = now_game-measurement['observed_game_clock']
        cadence_key=(self.context, 'final' if self.pending else 'preaim')
        if self.pending and self.pending.get('stroke_key') is not None:cadence_key=self.pending['stroke_key']
        if self.pending is None and self._navigation_camera_key is not None and self.cadence.key==self._navigation_camera_key:
            # Keeping the old stroke key also preserves its .8s review cadence.
            # A key is camera bookkeeping, never final-shot permission.
            cadence_key=self._navigation_camera_key
        else:self._navigation_camera_key=None
        camera,point=measurement.get('camera_center_native'),measurement.get('position_native')
        range_native=(hypot(camera[0]-point[0],camera[2]-point[2]) if isinstance(camera,(list,tuple)) and
                      isinstance(point,(list,tuple)) and len(camera)==3 and len(point)==3 else None)
        close_final=self.pending is not None and 0<flight<=BRIEF_FLIGHT_S
        if close_final and self.cadence.state!='moving':
            # Never interpret a newly selected hull anchor as target drift.
            cadence_key=(self.context,'final',lead['aim_part'])
        elif close_final and self.cadence.key is not None:
            cadence_key=self.cadence.key
        action = self.cadence.observe(cadence_key,
                                     sequence, error, mono-age, mono, range_native=range_native,
                                     close_final=close_final)
        self.events.append({'kind': 'aim', 'at': now_game, 'frame': world.sequence,
            'measurement': measurement, 'motion': state, 'lead': lead, 'error_ui_pixels': error,
            'cadence': action, 'controller_state': self.cadence.state,
            'battery_readiness': {'minimum_ready_guns': minimum,'fire_policy':deepcopy(policy),
                                  'loaded_gun_ids': list(loaded_ids), 'aimed_ready_gun_ids': list(aimed_ids),
                                  'minimum_satisfied': battery_ready}})
        if self.pending:
            release = self.core.check_release(preparation, world, frame, flight, now_game,
                trajectory_complete=not self.moving,
                settled_seconds=anchor_monotonic+(measurement['read_started_game_clock']-anchor_game)-self.last_input,
                final_started_at=self.pending['at'], ready_gun_ids=aimed_ids)
            release['conditions']['minimum_aimed_ready_guns'] = battery_ready
            release['conditions']['post_helm_projection'] = (
                anchor_monotonic+(measurement['read_started_game_clock']-anchor_game)>self.last_helm_completed)
            release['battery_readiness'] = {'minimum_ready_guns': minimum,'fire_policy':deepcopy(policy),
                'loaded_gun_ids': list(loaded_ids), 'aimed_ready_gun_ids': list(aimed_ids)}
            self.waiting_reason = [k for k, v in release['conditions'].items() if not v]
            self.events.append({'kind': 'release_check', 'at': now_game, 'aim_part':lead.get('aim_part'), **release})
            if not self.waiting_reason:
                freshness = self.core.freshness(preparation, world, anchor_game, anchor_monotonic)
                age_check = freshness.assess(self.clock())
                if not age_check['locally_current']:
                    self.events.append({'kind': 'release_deferred', 'freshness': age_check})
                else:
                    check = {'at': now_game, 'frame': world.sequence,
                             'signed_error_ui': list(error),
                             'aim_error_ui_pixels': hypot(*error),
                             'hoop_ray_error_ui_pixels': release['hoop_ray_error_ui_pixels']}
                    self.checks.append(check)
                    target = next(s for s in world.ships if s.entity_id == self.context[2])
                    if target.hp is None:
                        raise ValueError('shot baseline HP unavailable')
                    self.candidate = {'freshness': freshness, 'target': target, 'flight': flight,
                        'lead': lead, 'at': now_game, 'check': check,
                        'ready_guns': list(loaded_ids), 'aimed_ready_guns': list(aimed_ids),
                        'minimum_ready_guns': minimum,'constructor_minimum_ready_guns':self.minimum_ready_guns,
                        'fire_policy':deepcopy(policy),
                        'fire_policy_identity':self._policy_identity(policy) if policy else None,
                        'frozen_aimed_gun_ids':tuple(aimed_ids),
                        'gun_states_before': self._gun_states(ui),
                        'release_deadline_game_clock':min(release_deadline_game_clock if release_deadline_game_clock is not None else float('inf'),policy['expires_at']) if policy else release_deadline_game_clock,
                        'ribbon_registered': (frame.get('ribbon_capture') or {}).get('registered', False)}
        return preparation

    def commit(self, io, reserve, *, fire_mode='single'):
        """One-use fire insertion. reserve must durably record before returning."""
        if fire_mode not in ('single', 'salvo'):
            raise ValueError('explicit single or salvo fire mode required')
        if self.release_blockers:raise ValueError('main release blocked: '+', '.join(sorted(self.release_blockers)))
        precise_input = getattr(io, 'double_click' if fire_mode == 'salvo' else 'click_with_progress', None)
        if fire_mode == 'salvo' and not callable(precise_input):
            raise ValueError('atomic double-click input capability required for salvo')
        if self.stopped or self.candidate is None or self.pending is None:
            raise ValueError('no current final-shot candidate')
        if (self.active_shot is not None and self.fire_policy_report is None) or len(self.shots) >= self.max_shots:
            raise ValueError('shot allowance unavailable')
        candidate, self.candidate = self.candidate, None
        aimed_ids = self._check_candidate_battery(candidate)
        if candidate['lead'] != self.pending['lead'] or candidate['target'].entity_id != self.context[2]:
            raise ValueError('shot candidate context changed')
        # Default double click: .04 s first hold + .04 s gap + .04 s
        # scheduling margin. Check the complete insertion horizon before a
        # durable reservation. A fresh first click alone is not enough.
        horizon = .12 if fire_mode == 'salvo' else 0.
        mono = self.clock()
        preflight = candidate['freshness'].assess(mono+horizon)
        reasons = ['insufficient_'+name+'_headroom' for name in preflight['expired_or_future']]
        if self.lease_expires_monotonic is not None and mono+horizon > self.lease_expires_monotonic:
            reasons.append('insufficient_global_monotonic_lease_headroom')
        deadline = candidate['release_deadline_game_clock']
        if deadline is not None and preflight['checked_game_clock'] > deadline:
            reasons.append('insufficient_global_game_lease_headroom')
        if reasons:
            self.waiting_reason = reasons
            self.events.append({'kind': 'release_deferred', 'reason': 'complete_click_sequence_not_current',
                'fire_mode': fire_mode, 'required_headroom_seconds': horizon,
                'deferred_reasons': reasons, 'freshness_at_sequence_horizon': preflight,
                'reservation_consumed': False})
            return None
        fire_context, fire_lead = tuple(self.context), deepcopy(candidate['lead'])
        requested_clicks = 2 if fire_mode == 'salvo' else 1
        shot = {'number': len(self.shots)+1, 'context': self.context[:2], 'target_id': self.context[2],
            'input_game_clock': candidate['at'], 'flight_time_s': candidate['flight'],
            'hp_before': candidate['target'].hp, 'minimum_hp_after': candidate['target'].hp,
            'aim_part': candidate['lead']['aim_part'], 'ribbon_events': [],
            'ammo_id':getattr(self.core,'ammo_id',None),'ammo_type':getattr(self.core,'ammo_type',None),
            'aim_longitudinal_m':((candidate['lead'].get('impact_selection') or {}).get('anchor_m') or [None]*3)[2],
            'impact_aspect_degrees':((candidate['lead'].get('impact_selection') or {}).get('impact_pose') or {}).get('aspect_degrees'),
            'signed_error_ui': (candidate.get('check') or {}).get('signed_error_ui'),
            'aim_height_m': candidate['lead'].get('aim_height_m'),
            'aim_offset_native': list(candidate['lead'].get('offset_native_world') or ()),
            'impact_selection':candidate['lead'].get('impact_selection'),
            'ribbon_capture_registered': candidate['ribbon_registered'],
            'ready_guns_before': list(candidate['ready_guns']),
            'ready_guns_before_semantics': 'Compatibility alias of loaded_guns_before; not proof of aim alignment.',
            'loaded_guns_before': list(candidate['ready_guns']), 'aimed_ready_guns_before': list(aimed_ids),
            'minimum_ready_guns': candidate['minimum_ready_guns'],
            'fire_policy':deepcopy(candidate.get('fire_policy')),
            'ribbon_attribution_exclusive':False,
            'gun_states_before': ({str(k): v for k, v in candidate['gun_states_before'].items()}
                                  if candidate['gun_states_before'] is not None else None),
            'gun_reload_feedback': {str(i): {'loaded_before': True, 'aimed_ready_before': i in aimed_ids,
                'reload_transition_verified': False, 'latest_observed_state': None} for i in candidate['ready_guns']},
            'reload_transition_observed': False, 'reload_transition_verified': False,
            'reload_guns_observed': [], 'all_expected_aimed_guns_entered_reload': False,
            'all_loaded_guns_entered_reload': False, 'legacy_ready_set_change_unverified': False,
            'reload_feedback_status': 'awaiting_post_input_per_gun_observation',
            'reload_feedback_semantics': 'A READY-to-RELOAD state transition after input, not projectile count or double-click semantics proof.',
            'input_inserted': False, 'input_sequence_complete': False, 'input_partial': False,
            'input_press_checks': [], 'last_input_game_clock': None,
            'fire_mode': fire_mode, 'requested_clicks': requested_clicks,
            'input_progress': {'requested_clicks': requested_clicks, 'mouse_down_attempts': 0,
                               'mouse_downs_confirmed': 0, 'mouse_ups_confirmed': 0,
                               'completed_clicks': 0, 'sequence_complete': False,
                               'transport_outcome_unverified': False, 'release_outcome_unverified': False},
            'fire_semantics': 'double_left_click_request' if fire_mode == 'salvo' else 'single_left_click_request',
            'gun_count_verified_from_input': False, 'check': candidate['check']}
        # A reservation remains consumed even if the subsequent input fails.
        try:
            reserve(shot)
        except Exception:
            self.stop()
            raise
        self.shots.append(shot)
        self.events.append({'kind': 'shot_reserved', **deepcopy(shot)})
        def validate_press():
            # An explicit actor stop is not a recoverable planning veto.
            if self.stopped:raise RuntimeError('main executor stopped before mouse-down')
            if self.release_blockers:raise ValueError('main release blocked before mouse-down: '+', '.join(sorted(self.release_blockers)))
            self._check_candidate_battery(candidate, aimed_ids)
            if len(shot['input_press_checks']) >= requested_clicks:
                raise ValueError('reserved click count exhausted before mouse-down')
            if (self.pending is None or tuple(self.context) != fire_context or
                    self.pending['lead'] != fire_lead or candidate['lead'] != fire_lead or
                    candidate['target'].entity_id != fire_context[2]):
                raise ValueError('shot candidate context changed before mouse-down')
            mono = self.clock()
            if self.lease_expires_monotonic is not None and mono > self.lease_expires_monotonic:
                raise ValueError('global main order expired before mouse-down')
            shot['input_freshness'] = candidate['freshness'].require_current(mono)
            deadline = candidate['release_deadline_game_clock']
            if deadline is not None and shot['input_freshness']['checked_game_clock'] > deadline:
                raise ValueError('global main order expired before mouse-down')
            shot['decision_game_clock'] = candidate['at']
            checked_game_clock = shot['input_freshness']['checked_game_clock']
            shot['input_press_checks'].append({'click': len(shot['input_press_checks'])+1,
                                               'checked_game_clock': checked_game_clock})
            if len(shot['input_press_checks']) == 1:
                shot['input_game_clock'] = checked_game_clock
        def before_press():
            try:
                validate_press()
            except ValueError as error:
                # No backend input has occurred for this press. Preserve the
                # distinction from transport/focus/operator errors so navigation
                # can continue after an expired or invalidated firing solution.
                raise InputPreconditionRejected(str(error)) from error
        def update_input_receipt():
            receipt = shot['input_progress']
            shot['input_inserted'] = receipt['mouse_downs_confirmed'] > 0
            shot['input_sequence_complete'] = bool(receipt['sequence_complete'])
            shot['input_partial'] = shot['input_inserted'] and not shot['input_sequence_complete']
            if receipt['mouse_downs_confirmed'] and shot['input_press_checks']:
                index = min(receipt['mouse_downs_confirmed'], len(shot['input_press_checks']))-1
                shot['last_input_game_clock'] = shot['input_press_checks'][index]['checked_game_clock']
        try:
            if callable(precise_input):
                precise_input(before_press=before_press, progress=shot['input_progress'])
                receipt = shot['input_progress']
                if (receipt['mouse_down_attempts'] != requested_clicks or receipt['mouse_downs_confirmed'] != requested_clicks or
                        receipt['mouse_ups_confirmed'] != requested_clicks or receipt['completed_clicks'] != requested_clicks or
                        not receipt['sequence_complete']):
                    raise ValueError('input backend did not confirm the reserved click sequence')
            else:
                # Existing single-click recording adapters remain compatible.
                # Without progress callbacks, an exception cannot establish
                # whether a backend inserted input before failing.
                def legacy_before_press():
                    before_press()
                    shot['input_progress']['mouse_down_attempts'] += 1
                io.click(before_press=legacy_before_press)
                shot['input_progress'].update(mouse_downs_confirmed=1, completed_clicks=1, sequence_complete=True,
                                              release_confirmation_available=False)
        except Exception as error:
            receipt = shot['input_progress']
            if not callable(precise_input) and receipt['mouse_down_attempts']:
                receipt['transport_outcome_unverified'] = True
            update_input_receipt()
            shot['input_error'] = str(error)
            if shot['input_inserted'] or receipt['transport_outcome_unverified']:
                self._register_inflight(shot)
            if isinstance(error,InputFocusUnavailable) and not receipt['transport_outcome_unverified'] and not receipt['release_outcome_unverified']:
                self.interrupt('waiting for game focus')
                self.events.append({'kind':'shot_input_deferred_for_focus',**deepcopy(shot)})
                raise
            if (isinstance(error, InputPreconditionRejected) and not self.stopped and
                    not receipt['transport_outcome_unverified'] and not receipt['release_outcome_unverified'] and
                    callable(getattr(io, 'check', None))):
                try:
                    # A simultaneous focus loss, F12, or revoked input owner
                    # takes precedence. Never reset cancellation to recover.
                    io.check()
                except Exception as continuation_error:
                    shot['continuation_error'] = str(continuation_error)
                    self.events.append({'kind': 'shot_input_failed', **deepcopy(shot)})
                    self.stop()
                    raise continuation_error from error
                shot.update(input_deferral_reason=str(error), reservation_consumed=True,
                            retry_same_sequence_allowed=False, input_owner_available=True)
                self.interrupt('main input precondition rejected')
                self.last_frame = None
                self.events.append({'kind': 'shot_input_deferred', **deepcopy(shot)})
                return shot
            self.events.append({'kind': 'shot_input_failed', **deepcopy(shot)})
            # A hard stop must not erase a shot already inserted. Read-only
            # feedback remains available even when the owner is cancelled.
            self.stop()
            raise
        update_input_receipt()
        self.events.append({'kind': 'shot_input', **deepcopy(shot)})
        self._register_inflight(shot)
        self.pending, self.attempts = None, 0
        self.last_frame = None
        self.cadence.halt()
        return shot
