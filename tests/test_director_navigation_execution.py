"""Actual strategic execution chain; synthetic perturbations are labelled.

Stored observations supply realistic schema/identities. Modified controls,
obstacles and torpedoes below exercise guards, not replayed battle outcomes.
All IO is an in-memory sink with no operating-system backend.
"""
import copy
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import shutil
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock

from wows_autopilot.combat_loop import CombatLoop
from wows_autopilot.control_rollout import Controls, MotionParameters
from wows_autopilot.director_training_bridge import DirectorTrainingBridge
from wows_autopilot.main_factory import load_main_pipeline
from wows_autopilot.navigation_validation import validate_navigation
from wows_autopilot.training_execution import TrainingExecutionGate
from wows_autopilot.training_scope import BoundedTrainingScope
from wows_autopilot.world_state import WorldBuilder, component_rows

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT/'evidence/telemetry/trials/director-training-20261205T103222Z/director-frames.jsonl'


def real_frame():
    with SOURCE.open(encoding='utf-8') as stream:
        for line in stream:
            frame = json.loads(line)
            own = frame['own_ship']
            if any(s.get('alive') and s.get('teamId') != own['teamId'] for s in frame['visible_ships']):
                return frame
    raise AssertionError('recorded visible-target fixture unavailable')


def public_map():
    return {'mapName': 'IDS_SPACES/00_CO_OCEAN', 'calibrationId': 'test-recorded-ocean-36',
        'source': 'explicit Ocean geometry for execution guard test; not live route validation',
        'frame': 'centered_east_north_km', 'widthKm': 36., 'heightKm': 36.,
        'obstacles': [], 'searchWaypoints': [{'x': 0., 'n': 0.}]}


class RecordingIO:
    def __init__(self):
        self.events = []

    def check(self):
        pass

    def release_all(self):
        pass

    def stop(self):
        pass

    def key_pulse(self, key, duration=.06):
        self.events.append({'kind': 'recorded_key', 'key': key, 'duration': duration})

    def aim_step(self, dx, dy):
        self.events.append({'kind': 'recorded_mouse', 'dx': dx, 'dy': dy})

    def click_with_progress(self, **kwargs):
        raise AssertionError('these guard tests must never reach a fire backend')


@unittest.skipUnless(shutil.which('node'), 'actual director worker requires Node')
class DirectorNavigationExecutionTests(unittest.TestCase):
    def fixture(self, *, desired=Controls(2, -1), with_torpedo=False, independent=False):
        frame = real_frame()
        # The archived UI predates the weaponController field. Supply a synthetic
        # main selection so the navigation-only hold tests exercise that contract.
        vehicles = frame['components']['global']['selfVehicle']
        assert len(vehicles) == 1 and vehicles[0]['entity_id'] == frame['own_ship']['uiId']
        vehicles[0]['data']['weapon_controller'] = {'selectedWeapon': 0}
        # This fixture replays a stored context and has no client authority.
        capture = frame['probe_sampling']['capture_limits']['id']
        clock = NS(now=50.)
        scope = BoundedTrainingScope(capture_id=capture, session=frame['session'], battle_serial=frame['battle_serial'],
            build='13699633', own_parameter_id=4074714928, own_entity_id=frame['own_ship']['uiId'],
            map_name='IDS_SPACES/00_CO_OCEAN', start_monotonic=50., duration_seconds=20,
            allowed_actions=('camera', 'navigation', 'fire'), fire_modes=('single',),
            max_navigation_inputs=8, max_fire_events=1, max_clicks=1)
        gate = TrainingExecutionGate(scope, clock=lambda: clock.now)
        provider = DirectorTrainingBridge(ROOT, public_map(), interval=1.)
        self.addCleanup(provider.close)
        weapons, actor, _ = load_main_pipeline(ROOT, max_shots=1, clock=lambda: clock.now)
        map_value = public_map()
        profile = json.loads((ROOT/'output/live-motion-profile.json').read_text())
        params = MotionParameters(**profile['parameters'])
        validations = []
        def validate(w, f, motion, control, torpedoes, now, **kwargs):
            result = validate_navigation(w, f, motion, control, params, map_value, torpedoes, now, **kwargs)
            validations.append(result)
            return result
        controller = CombatLoop(profile, {'map': map_value['mapName'], 'build': '13699633', 'scenario': 'ST_Test',
            'width_km': 36., 'height_km': 36.}, ROOT/'assets/parameters/13699633', NS(width=3840, height=2160),
            lambda x, n: not .5 < x < 35.5 or not .5 < n < 35.5, weapon_coordinator=weapons, main_executor=actor,
            decision_provider=provider, training_gate=gate, navigation_validator=validate, independent_controls=independent)
        controller.planner.decide = Mock(side_effect=AssertionError('legacy planner replaced joint director'))
        if with_torpedo:
            own = frame['own_ship']
            frame['visible_torpedoes'] = [{'uiId': 777, 'shotId': 888, 'ownerTeamId': 1-own['teamId'],
                'position': dict(own['position']), 'type': 0}]
        utc = datetime.fromisoformat(frame['utc']).replace(tzinfo=timezone.utc)
        decision = controller.prepare(frame, clock.now, utc, planning_only=True)
        if desired is not None:
            # Explicit synthetic strategic order for testing the actuator
            # contract. No claim that the director chose these controls.
            proposal = decision['foundation']['proposal']
            proposal['execution']['steeringProposal'] = {'gear': desired.telegraph, 'rudder': desired.rudder}
            proposal['tactical']['gear'] = desired.telegraph
            decision['navigation']['control'] = {'telegraph': desired.telegraph, 'rudder': desired.rudder}
        gate.observe(decision['world'], frame, frame['game_clock'], clock.now)
        gate.accept(decision)
        raw = RecordingIO()
        return NS(frame=frame, decision=decision, current_world=decision['world'], current_frame=frame,
            controller=controller, gate=gate, scope=scope, actor=actor, provider=provider, raw=raw,
            io=gate.wrap(raw), clock=clock, map=map_value, validations=validations)

    def execute(self, f):
        return f.controller.execute(f.decision, f.io, f.clock.now, current_world=f.current_world,
            current_frame=f.current_frame, allow_navigation=True, allow_auxiliary=False)

    def test_bound_marker_step_reaches_navigation_without_mutating_world(self):
        from wows_autopilot.motion_observer import MotionSample
        f=self.fixture()
        w=f.current_world
        own=next(s for s in w.ships if s.own)
        angle=(own.heading_degrees+1)%360
        state=replace(f.decision['motion'],heading_deg=angle)
        f.controller.execution_motion_sample=MotionSample(w.source_session,w.battle_serial,
            w.sequence,w.game_clock,state,Controls(w.telegraph,w.rudder_command),1.)
        self.execute(f)
        self.assertAlmostEqual(f.validations[-1]['observed_motion']['heading_deg'],angle)
        self.assertNotEqual(own.heading_degrees,angle)

    def test_navigation_cutoff_rechecked_immediately_before_press(self):
        f=self.fixture()
        def delayed(key, duration, *, before_press):
            f.clock.now = f.gate.navigation_cutoff
            before_press()
            self.fail("late key reached backend")
        f.raw.key_pulse=delayed
        f.gate.navigation_cutoff=f.clock.now+.01
        self.assertIsNone(self.execute(f))
        self.assertIsNone(f.controller.feedback.pending)
        self.assertEqual(f.controller.last_execution_outcome['state'],'navigation_deferred_for_handoff')

    def synthetic_latest(self, f, *, elapsed=.5, controls=Controls(0, 0)):
        latest = copy.deepcopy(f.frame)
        latest['sequence'] += int(elapsed*10)+1
        latest['game_clock'] += elapsed
        stamp = datetime.fromisoformat(latest['utc'])+timedelta(seconds=elapsed)
        latest['utc'] = stamp.isoformat(sep=' ')
        for row in latest['components']['global']['cruise']:
            if row['data']['type'] == 0:
                row['data']['state'] = controls.telegraph
            elif row['data']['type'] == 1:
                row['data']['state'] = controls.rudder
        latest_world = WorldBuilder().build(latest, stamp.replace(tzinfo=timezone.utc))
        f.clock.now = 50.+elapsed
        f.gate.observe(latest_world, latest, latest['game_clock'], f.clock.now)
        f.current_world, f.current_frame = latest_world, latest
        return latest_world

    def obstacle_at_own(self, f):
        own = next(s for s in f.current_world.ships if s.own)
        # The ship overlaps the near rim. Accelerating penetrates it further;
        # an obstacle centered exactly on own would permit escape in any direction.
        from math import radians,sin,cos
        angle=radians(own.heading_degrees)
        f.map['obstacles'] = [{'x': own.map_xy[0]*36-18+.2*sin(angle),
            'n': (1-own.map_xy[1])*36-18+.2*cos(angle), 'radiusKm': .35}]

    def test_fresh_ack_advances_live_order_once_with_a_new_path_check(self):
        from wows_autopilot.combat_runtime import CombatRuntime
        f=self.fixture(desired=Controls(4,2))
        self.assertEqual(self.execute(f)['key'],'w')
        expected=f.controller.feedback.pending_command()[1]
        world=self.synthetic_latest(f,elapsed=.48,controls=expected)
        rt=NS(allow_navigation=True,decision=f.decision,training_gate=f.gate,controller=f.controller,world=world,
              frame=f.current_frame,identity=(world.source_session,world.battle_serial,world.sequence),
              clock=lambda:f.clock.now,events=[])
        count=len(f.validations)
        CombatRuntime._continue_navigation_after_ack(rt,f.io,world.game_clock)
        CombatRuntime._continue_navigation_after_ack(rt,f.io,world.game_clock)
        self.assertEqual(len(f.validations),count+1)
        self.assertEqual([e['input']['key'] for e in rt.events],['w'])

    def test_acknowledgment_does_not_override_fresh_navigation_veto(self):
        from wows_autopilot.combat_runtime import CombatRuntime
        f=self.fixture(desired=Controls(4,2))
        self.assertEqual(self.execute(f)['key'],'w')
        world=self.synthetic_latest(f,elapsed=.48,controls=Controls(1,0))
        self.obstacle_at_own(f)
        rt=NS(allow_navigation=True,decision=f.decision,training_gate=f.gate,controller=f.controller,world=world,
              frame=f.current_frame,identity=(world.source_session,world.battle_serial,world.sequence),
              clock=lambda:f.clock.now,events=[])
        CombatRuntime._continue_navigation_after_ack(rt,f.io,world.game_clock)
        self.assertEqual(rt.events,[])
        self.assertFalse(f.validations[-1]['allowed'])

    def test_no_repeat_before_ack_or_on_new_torpedo_observation(self):
        from wows_autopilot.combat_runtime import CombatRuntime
        f=self.fixture(desired=Controls(4,2))
        self.assertEqual(self.execute(f)['key'],'w')
        world=self.synthetic_latest(f,elapsed=.48,controls=Controls(0,0))
        rt=NS(allow_navigation=True,decision=f.decision,training_gate=f.gate,controller=f.controller,world=world,
              frame=f.current_frame,identity=(world.source_session,world.battle_serial,world.sequence),
              clock=lambda:f.clock.now,events=[])
        CombatRuntime._continue_navigation_after_ack(rt,f.io,world.game_clock)
        rt.world=replace(world,telegraph=1)
        rt.frame=dict(f.current_frame,visible_torpedoes=[{'uiId':7}])
        CombatRuntime._continue_navigation_after_ack(rt,f.io,world.game_clock)
        self.assertEqual(rt.events,[])

    def test_early_ack_rechecks_same_frame_after_interval(self):
        from wows_autopilot.combat_runtime import CombatRuntime
        for obstacle in (False,True):
            f=self.fixture(desired=Controls(4,0),independent=True)
            def pulses(keys,before,after):
                for k in keys:
                    before(k);f.raw.key_pulse(k);after(k)
            f.raw.helm_pulses=pulses
            self.assertEqual(self.execute(f)['keys'],['w'])
            world=self.synthetic_latest(f,elapsed=.193,controls=Controls(1,0))
            self.assertIsNone(self.execute(f))
            feedback=f.controller.feedback
            self.assertFalse(feedback.take_interval_wakeup(world.sequence,50.249))
            f.clock.now=50.251
            self.assertTrue(feedback.take_interval_wakeup(world.sequence,f.clock.now))
            self.assertFalse(feedback.take_interval_wakeup(world.sequence,f.clock.now))
            if obstacle:self.obstacle_at_own(f)
            rt=NS(allow_navigation=True,decision=f.decision,training_gate=f.gate,controller=f.controller,world=world,
                  frame=f.current_frame,identity=(world.source_session,world.battle_serial,world.sequence),
                  clock=lambda:f.clock.now,events=[])
            CombatRuntime._continue_navigation_after_ack(rt,f.io,world.game_clock+.058)
            self.assertEqual([r['key'] for r in f.raw.events],['w'] if obstacle else ['w','w'])

    def test_helm_after_slow_independent_secondary_projects_up_to_real_check_start(self):
        # 41_Conquest observations 695, 777 and 795. The Ctrl+click finished
        # after ~170-256 ms. The old code timestamped a new helm check at
        # the beginning of that click and then never allowed its key.
        for delay in (.17035,.2563,.21104):
            with self.subTest(delay=delay):
                f=self.fixture(desired=Controls(4,2),independent=True)
                def pulses(keys,before,after):
                    for k in keys:
                        before(k);f.raw.key_pulse(k);after(k)
                f.raw.helm_pulses=pulses
                f.clock.now+=delay
                self.assertEqual(self.execute(f)['keys'],['w','e'])
                self.assertAlmostEqual(f.validations[-1]['observation_age_seconds'],delay)
                self.assertEqual(f.validations[-1]['source_sequence'],f.current_world.sequence)
                self.assertEqual([x['key'] for x in f.raw.events],['w','e'])

    def test_stale_observation_does_not_get_retimestamped_into_a_fresh_helm_check(self):
        f=self.fixture(desired=Controls(4,2),independent=True)
        f.clock.now+=.751
        self.assertIsNone(self.execute(f))
        self.assertEqual(f.validations,[])
        self.assertEqual(f.raw.events,[])

    def test_expiry_before_group_authorization_is_local_and_never_issues_a_key(self):
        from wows_autopilot.combat_runtime import CombatRuntime
        f=self.fixture(desired=Controls(4,2),independent=True)
        validate=f.controller.navigation_validator
        def overloaded(*args,**kwargs):
            path=validate(*args,**kwargs)
            f.clock.now+=.16
            return path
        f.controller.navigation_validator=overloaded
        f.raw.helm_pulses=Mock(side_effect=AssertionError('input after expiry'))
        self.assertIsNone(self.execute(f))
        self.assertEqual(f.controller.last_execution_outcome['state'],'navigation_expired_before_authorization')
        self.assertIsNone(f.gate.navigation_permit)
        self.assertEqual(f.scope.budget['reserved']['navigation_inputs'],0)
        self.assertTrue(f.gate.current(f.decision))
        self.assertFalse(f.controller.feedback.pending_commands())
        rt=NS(events=[])
        CombatRuntime._record_helm_expiry(rt,f.decision,'execution')
        self.assertEqual(rt.events[0]['timing']['keys'],['w','e'])
        self.assertEqual(rt.events[0]['timing']['elapsed_ms'],160.)
        self.assertEqual(rt.events[0]['kind'],'navigation_check_expired')
        # Never retry against the same stale check. A fresh frame can advance.
        self.assertIsNone(self.execute(f))
        self.assertEqual(len(f.validations),1)
        f.controller.navigation_validator=validate
        self.synthetic_latest(f)
        def pulses(keys,before,after):
            for k in keys:
                before(k);f.raw.key_pulse(k);after(k)
        f.raw.helm_pulses=pulses
        self.assertEqual(self.execute(f)['keys'],['w','e'])
        self.assertEqual(len(f.validations),2)

    def test_new_marker_ack_cannot_convert_a_keep_order_into_a_click(self):
        f=self.fixture(desired=Controls(0,0),independent=True)
        old=f.decision['world']
        f.gate.accepted_secondary_order=dict(weapon='secondary',action='keep_priority',
            source_frame=old.sequence,target_id=f.decision['focus_id'])
        self.synthetic_latest(f)
        f.controller.support.propose=Mock(side_effect=AssertionError('no new priority order'))
        plan=f.controller.preview_execution(f.decision,f.clock.now,current_world=f.current_world,
            current_frame=f.current_frame,allow_navigation=False,resource='secondary_lock')
        self.assertIsNone(plan['action'])
        self.assertEqual(f.controller.support.last_secondary_reason,'await_fresh_priority_lock')
        self.assertTrue(f.gate.current(f.decision))

    def test_formal_helm_posts_two_steps_and_advances_only_acknowledged_axis(self):
        f=self.fixture(desired=Controls(4,2),independent=True)
        from wows_autopilot.motion_dynamics import ShipMotionModel
        f.controller.dynamics=ShipMotionModel(f.controller.params)
        def pulses(keys,before,after):
            for k in keys:
                before(k);f.raw.key_pulse(k);f.clock.now+=.004;after(k)
        f.raw.helm_pulses=pulses
        action=self.execute(f)
        self.assertEqual(action['keys'],['w','e'])
        receipts=[r for r in f.gate.input_events if r.get('kind')=='navigation_key']
        self.assertEqual([r['key'] for r in receipts],action['keys'])
        self.assertNotIn('sent_step_forecast',receipts[0])
        issued=receipts[-1]['sent_step_forecast']
        self.assertEqual(issued['controls'],{'telegraph':1,'rudder':1})
        self.assertEqual([s['sent_game_clock'] for s in issued['steps']],[r['now_game'] for r in receipts])
        self.assertEqual(issued['sent_game_clock'],receipts[-1]['now_game'])
        self.assertEqual(len(issued['points']),21)
        for r in receipts:
            self.assertEqual(r['timing_source'],'native_key_down_returned')
            self.assertAlmostEqual(r['now_monotonic']-r['attempted_monotonic'],.004)
        self.assertEqual(f.scope.budget['reserved']['navigation_inputs'],2)
        self.assertEqual(len(f.controller.feedback.pending_commands()),2)
        self.assertTrue({'parallel_together','parallel_only_w','parallel_only_e','parallel_late_w','parallel_late_e'}
                        <= {b['mode'] for b in f.validations[-1]['trajectories']})
        self.synthetic_latest(f,elapsed=.48,controls=Controls(1,0))
        self.assertEqual(self.execute(f)['keys'],['w'])
        self.assertIsNone(self.execute(f))
        self.assertEqual([v['key'] for v in f.raw.events],['w','e','w'])
        self.assertEqual(len(f.controller.feedback.pending_commands()),2)

    def test_other_axis_can_wake_after_dispatch_on_same_verified_receipt(self):
        for blocked in (False,True):
            f=self.fixture(desired=Controls(4,2),independent=True)
            held=['rudder']
            f.raw.held_helm_axes=lambda:tuple(held)
            def pulses(keys,before,after):
                for key in keys:
                    before(key);f.raw.key_pulse(key);after(key)
            f.raw.helm_pulses=pulses
            self.assertEqual(self.execute(f)['keys'],['w'])
            held.clear()
            w=self.synthetic_latest(f,elapsed=.223,controls=Controls(1,0))
            self.assertEqual(self.execute(f)['keys'],['e'])
            fb=f.controller.feedback
            self.assertFalse(fb.take_interval_wakeup(w.sequence,50.249))
            f.clock.now=50.251
            self.assertTrue(fb.take_interval_wakeup(w.sequence,f.clock.now))
            if blocked:self.obstacle_at_own(f)
            self.execute(f)
            self.assertEqual([r['key'] for r in f.raw.events],['w','e'] if blocked else ['w','e','w'])
            self.assertIsNone(self.execute(f))
            self.assertEqual(len(fb.pending_commands()),1 if blocked else 2)
            if not blocked:
                self.assertEqual(f.validations[-1].get('authorized_axis_keys'),['w'])

    def test_busy_helm_axis_is_filtered_before_validation_and_reservation(self):
        for held, free, key in [('telegraph','rudder','e'), ('rudder','telegraph','w')]:
            with self.subTest(held=held):
                f=self.fixture(desired=Controls(4,2), independent=True)
                f.raw.held_helm_axes=lambda:frozenset([held])
                def pulses(keys,before,after):
                    for k in keys:
                        before(k)
                        f.raw.key_pulse(k)
                        after(k)
                f.raw.helm_pulses=pulses
                action=self.execute(f)
                self.assertEqual(action['keys'],[key])
                self.assertEqual(f.validations[-1]['authorized_axis_keys'],[key])
                self.assertEqual(f.scope.budget['reserved']['navigation_inputs'],1)
                self.assertEqual([p[0] for p in f.controller.feedback.pending_commands()],[free])

    def test_expiry_before_second_axis_preserves_first_receipt_and_owner(self):
        f=self.fixture(desired=Controls(4,2),independent=True)
        def expire_second(keys,before,after):
            before('w')
            f.raw.key_pulse('w')
            after('w')
            f.clock.now+=.2
            before('e')
        f.raw.helm_pulses=expire_second
        self.assertIsNone(self.execute(f))
        self.assertEqual([v['key'] for v in f.raw.events],['w'])
        self.assertEqual(f.controller.last_execution_outcome['submitted_axes'],['telegraph'])
        self.assertFalse(f.controller.execution_failed)
        self.assertEqual(f.scope.budget['reserved']['navigation_inputs'],1)

    def test_partial_helm_error_does_not_lose_first_or_resend_uncertain_second(self):
        f=self.fixture(desired=Controls(4,2),independent=True)
        def partial(keys,before,after):
            before('w');f.raw.key_pulse('w');after('w')
            before('e');raise RuntimeError('ambiguous second key-down')
        f.raw.helm_pulses=partial
        with self.assertRaisesRegex(RuntimeError,'ambiguous second'):
            self.execute(f)
        self.assertEqual(len(f.controller.feedback.pending_commands()),2)
        self.assertEqual([v['key'] for v in f.raw.events],['w'])
        self.assertEqual(f.scope.budget['reserved']['navigation_inputs'],2)

    def test_actual_director_order_reaches_preview_without_retargeting(self):
        f = self.fixture(desired=None)
        original = copy.deepcopy(f.decision['foundation']['proposal'])
        action = self.execute(f)
        self.assertTrue(f.decision['foundation']['director_used'])
        self.assertEqual(f.decision['foundation']['proposal'], original)
        self.assertEqual(str(f.decision['focus_id']), original['execution']['fireTarget'])
        self.assertTrue(f.validations[-1]['allowed'])
        if action:
            self.assertEqual(action['kind'], 'navigation')
            self.assertEqual(action['key'], f.validations[-1]['proposed_key'])

    def test_direct_scoped_navigation_requires_current_path_permit(self):
        f = self.fixture()
        with self.assertRaisesRegex(ValueError, 'navigation permit'):
            f.io.key_pulse('w')
        self.assertEqual(f.raw.events, [])
        self.assertEqual(f.scope.budget['reserved']['navigation_inputs'], 0)

    def test_map_binding_checks_original_observation_before_arena_rescaling_or_input(self):
        f=self.fixture()
        f.current_world=replace(f.current_world,map_width_km=35.9963,map_height_km=35.9963)
        seen=[]
        def binding_guard(world,frame):
            seen.append((world.map_width_km,world.map_height_km,world.sequence))
            raise ValueError('synthetic frozen map transform changed')
        f.controller.navigation_map_validator=binding_guard
        with self.assertRaisesRegex(ValueError,'frozen map transform changed'):self.execute(f)
        self.assertEqual(seen,[(35.9963,35.9963,f.current_world.sequence)])
        self.assertEqual(f.validations,[])
        self.assertEqual(f.raw.events,[])
        self.assertEqual(f.scope.budget['reserved']['navigation_inputs'],0)

    def test_raw_unwrapped_io_cannot_execute_a_strategic_decision(self):
        f = self.fixture()
        with self.assertRaisesRegex(ValueError, 'scoped training input owner'):
            f.controller.execute(f.decision, f.raw, f.clock.now, current_world=f.current_world,
                current_frame=f.current_frame, allow_navigation=True, allow_auxiliary=False)
        self.assertEqual(f.raw.events, [])

    def test_latest_controls_choose_rudder_instead_of_repeating_old_throttle(self):
        f = self.fixture(desired=Controls(2, -1))
        self.synthetic_latest(f, controls=Controls(2, 0))
        action = self.execute(f)
        self.assertEqual(action['key'], 'q')
        self.assertEqual(f.raw.events[0]['key'], 'q')
        self.assertEqual(f.controller.feedback.pending[0], Controls(2, -1))
        self.assertEqual(f.controller.feedback.pending[1], f.current_world.sequence)
        self.assertEqual(f.validations[-1]['observed_controls'], {'telegraph': 2, 'rudder': 0})
        self.assertEqual(f.decision['current'], Controls(0, 0))

    def test_pure_path_hold_blocks_helm_but_preserves_independent_fire_checks(self):
        f = self.fixture()
        original = copy.deepcopy(f.decision['foundation']['proposal'])
        self.obstacle_at_own(f)
        self.assertIsNone(self.execute(f))
        self.assertTrue(f.decision['navigation']['execution_hold'])
        self.assertIsNone(f.provider.cached)
        self.assertNotIn('navigation_clearance', f.actor.release_blockers)
        f.gate.require('fire',io=f.io,fire_mode='single')
        self.assertEqual(f.raw.events, [])
        self.assertEqual(f.decision['foundation']['proposal'], original)
        self.assertEqual(str(f.decision['focus_id']), original['execution']['fireTarget'])

    def test_path_hold_keeps_the_secondary_priority_click(self):
        # Live battle 15 (1433-1459 s): every secondary click was dropped while a path hold stood.
        f = self.fixture()
        self.obstacle_at_own(f)
        lock = {'kind': 'secondary_lock', 'target_id': 7, 'point': [10, 10], 'camera_view': 'wide', 'reason': 'test'}
        f.controller.support.propose = lambda *a, **k: dict(lock)
        plan = f.controller.preview_execution(f.decision, f.clock.now, current_world=f.current_world,
            current_frame=f.current_frame, allow_navigation=True, allow_auxiliary=True, allow_secondary_lock=True)
        self.assertEqual(plan['state'], 'navigation_guard_hold')
        self.assertEqual(plan['action'], lock)
        self.assertEqual(f.raw.events, [])

    def test_valid_no_key_observation_clears_prior_hold_without_sending_input(self):
        f = self.fixture(desired=Controls(0, 0))
        self.obstacle_at_own(f)
        self.execute(f)
        self.assertNotIn('navigation_clearance', f.actor.release_blockers)
        f.map['obstacles'] = []
        self.assertIsNone(self.execute(f))
        self.assertFalse(f.decision['navigation']['execution_hold'])
        self.assertNotIn('navigation_clearance', f.actor.release_blockers)
        self.assertTrue(f.validations[-1]['allowed'])
        self.assertIsNone(f.validations[-1]['proposed_key'])
        f.gate.require('fire', io=f.io, fire_mode='single')
        self.assertEqual(f.raw.events, [])

    def test_inputs_wait_for_actual_new_control_observation_and_one_second_interval(self):
        f = self.fixture(desired=Controls(2, 0))
        self.assertEqual(self.execute(f)['key'], 'w')
        self.synthetic_latest(f, elapsed=.5, controls=Controls(0, 0))
        self.assertIsNone(self.execute(f))
        self.assertIsNotNone(f.controller.feedback.pending)
        self.assertEqual(len(f.raw.events), 1)
        # Synthetic ACK is deliberately separate from unchanged history.
        self.synthetic_latest(f, elapsed=1., controls=Controls(1, 0))
        self.assertEqual(self.execute(f)['key'], 'w')
        self.assertEqual(len(f.raw.events), 2)
        self.assertEqual(f.scope.budget['reserved']['navigation_inputs'], 2)
        self.assertEqual(f.controller.feedback.pending[0], Controls(2, 0))

    def test_validation_latency_defers_next_pulse_without_aborting_training(self):
        # The pre-dispatch timestamp precedes the actual gate reservation by
        # the path-check cost. A faster second validation can therefore arrive
        # too early if the controller starts its 1 s interval before the gate.
        for first_delay, later_delay in ((.005, .002), (.003, .002)):
            with self.subTest(first_validation_ms=first_delay*1000, later_validation_ms=later_delay*1000):
                f = self.fixture(desired=Controls(2, 0))
                original_validate = f.controller.navigation_validator
                elapsed = iter((first_delay, later_delay, later_delay))
                def delayed_validation(*args):
                    result = original_validate(*args)
                    f.clock.now += next(elapsed)
                    return result
                f.controller.navigation_validator = delayed_validation
                submitted_at = []
                original_key = f.raw.key_pulse
                def record_input_time(key, duration=.06):
                    submitted_at.append(f.clock.now)
                    return original_key(key, duration)
                f.raw.key_pulse = record_input_time

                self.assertEqual(self.execute(f)['key'], 'w')
                self.assertAlmostEqual(submitted_at[0], 50.+first_delay)
                # ACK is a synthetic observation, not an effect assigned to a
                # stored frame. The next decision occurs 1 s after old pretime.
                self.synthetic_latest(f, elapsed=.25, controls=Controls(1, 0))
                self.assertIsNone(self.execute(f))
                self.assertFalse(f.controller.execution_failed)
                self.assertEqual(len(submitted_at), 1)
                self.assertEqual(f.scope.budget['reserved']['navigation_inputs'], 1)

                f.clock.now = 50.25+first_delay+.0001
                age = f.clock.now-50.25
                f.current_world = replace(f.current_world, age_seconds=age)
                f.gate.observe(f.current_world, f.current_frame,
                    f.current_world.game_clock+age, f.clock.now)
                self.assertEqual(self.execute(f)['key'], 'w')
                self.assertFalse(f.controller.execution_failed)
                self.assertEqual(len(submitted_at), 2)
                self.assertGreaterEqual(submitted_at[1]-submitted_at[0], .25)
                self.assertEqual(f.scope.budget['reserved']['navigation_inputs'], 2)

    def test_unknown_new_torpedo_does_not_freeze_the_strategic_helm(self):
        # Live battle 15: an unresolved torpedo velocity froze every helm change for 26 s. It is recorded as an
        # observation gap; the strategic order is executed and the legacy planner is never consulted.
        f = self.fixture(with_torpedo=True)
        self.assertNotIn('foundation_safety_override', f.decision['navigation'])
        action = self.execute(f)
        self.assertEqual(action['kind'], 'navigation')
        self.assertFalse(f.decision['navigation']['execution_hold'])
        gaps = [g['kind'] for g in f.validations[-1].get('observation_gaps', [])]
        self.assertIn('observed_torpedo_velocity_unresolved', gaps)
        self.assertEqual(len(f.raw.events), 1)


if __name__ == '__main__':
    unittest.main()
