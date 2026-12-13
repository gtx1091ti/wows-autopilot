"""Host cleanup order and real stop feedback, without Windows or game input."""
import copy
from contextlib import ExitStack, redirect_stdout
from datetime import datetime, timedelta, timezone
import io
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

from tests import test_windows_input as input_fixtures
from tools import run_director_training as host
from wows_autopilot.stop_recovery import StopRecovery
from wows_autopilot.windows_input import BoundedInput
from wows_autopilot.world_state import WorldBuilder

ROOT = Path(__file__).resolve().parents[1]


class DirectorRecoveryHostTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        path = ROOT / 'evidence/telemetry/trials/director-training-20261205T104222Z/director-frames.jsonl'
        with path.open(encoding='utf-8') as stream:
            cls.base = json.loads(next(stream))
        cls.profile = json.loads((ROOT / 'output/live-motion-profile.json').read_text(encoding='utf-8'))

    def fixture(self):
        clock = input_fixtures.Clock()
        clock.now = 50.
        backend = input_fixtures.FakeBackend()
        pressed = set()
        backend.user = NS(GetAsyncKeyState=lambda key: 0x8000 if key in pressed else 0)
        raw = BoundedInput(backend, lambda: clock.now, clock.sleep)
        f = NS(clock=clock, backend=backend, raw=raw, pressed=pressed,
               utc_base=datetime(2026, 12, 6, tzinfo=timezone.utc), capture='recovery-host',
               context=(self.base['session'], self.base['battle_serial']), capture_elapsed_base=100.)
        f.plan = {'capture_id': f.capture, 'capture_limits': {'id': f.capture, 'wall_seconds': 300., 'samples': 600},
                  'stop_recovery_authorized': True, 'recovery_seconds': 120, 'max_recovery_inputs': 12,
                  'max_navigation_inputs': 90, 'minimum_ready_guns': 1}
        class SimDate(datetime):
            @classmethod
            def now(cls, tz=None):
                return f.utc_base+timedelta(seconds=f.clock.now-50.)
        f.date = SimDate
        return f

    def frame(self, f, index=0, *, gear=0, rudder=0, speed=0., angle=0.):
        frame = copy.deepcopy(self.base)
        frame['sequence'] = index+1
        frame['game_clock'] = 100.+index*.5
        frame['utc'] = (f.utc_base+timedelta(seconds=index*.5)).replace(tzinfo=None).isoformat(sep=' ')
        frame['probe_sampling'].update(capture_limits=f.plan['capture_limits'],
            capture_elapsed_wall_seconds=f.capture_elapsed_base+index*.5, capture_samples_before_frame=index)
        for row in frame['components']['global']['cruise']:
            if row['data']['type'] == 0:
                row['data'].update(state=gear, value=speed)
            elif row['data']['type'] == 1:
                row['data'].update(state=rudder, value=angle)
        return frame

    def recovery_call(self, f, source, *, frozen=False, outcome=None):
        values = [(1, 1, 2., .2), (0, 1, 1.5, .15), (0, 1, 1., .1),
                  (0, 0, .5, .02), (0, 0, .04, .005), (0, 0, .01, 0.)]
        def read(_):
            index = 0 if frozen else min(5, int((f.clock.now-50.)/.5+1e-6))
            gear, rudder, speed, angle = values[index]
            return self.frame(f, index, gear=gear, rudder=rudder, speed=speed, angle=angle)
        builder = WorldBuilder()
        factory = NS(from_observation=lambda world, frame, **kwargs:
                     StopRecovery.from_observation(world, frame, clock=lambda: f.clock.now, **kwargs))
        emitted, archive, seen = [], io.StringIO(), set()
        with ExitStack() as stack:
            stack.enter_context(patch.object(host, 'SOURCE', source))
            stack.enter_context(patch.object(host, 'read', side_effect=read))
            stack.enter_context(patch.object(host, 'datetime', f.date))
            stack.enter_context(patch.object(host.time, 'monotonic', side_effect=lambda: f.clock.now))
            stack.enter_context(patch.object(host.time, 'sleep', side_effect=f.clock.sleep))
            stack.enter_context(patch.object(host, 'WorldBuilder', return_value=NS(build=lambda frame:
                                builder.build(frame, f.date.now(timezone.utc)))))
            stack.enter_context(patch.object(host, 'StopRecovery', factory))
            status, last = host.recover_stop(f.raw, f.capture, f.context, f.plan,
                                             emitted.append, archive, seen, observe_outcome=outcome)
        return status, last, emitted, archive, seen

    def test_initial_stationary_validation_does_not_reject_authorized_running_phase(self):
        f = self.fixture()
        moving = self.frame(f, gear=1, rudder=1, speed=5., angle=.2)
        with patch.object(host, 'datetime', f.date):
            with self.assertRaisesRegex(ValueError, 'stationary'):
                host.validate_frame(moving, f.capture, f.context)
            self.assertEqual(host.validate_frame(moving, f.capture, f.context, require_stopped=False), f.context)

    def test_host_uses_real_recovery_until_two_fresh_stopped_frames(self):
        f = self.fixture()
        with tempfile.TemporaryDirectory() as tmp:
            status, last, emitted, archive, seen = self.recovery_call(f, Path(tmp))
            self.assertFalse((Path(tmp)/'pause.json').exists())
        self.assertTrue(status['stopped_observed'])
        self.assertEqual([r['key'] for r in status['input_receipts']], ['s', 'q'])
        self.assertEqual([r['source_sequence'] for r in status['stopped_evidence']], [5, 6])
        self.assertEqual(last['sequence'], 6)
        self.assertEqual(len(seen), 6)
        self.assertEqual(len(archive.getvalue().splitlines()), 6)
        self.assertTrue(all(e['kind']=='stop_recovery_observation' for e in emitted))

    def test_readonly_shot_feedback_failure_does_not_disable_braking(self):
        f = self.fixture()
        def unavailable(*args):
            raise ValueError('late ribbon unavailable')
        with tempfile.TemporaryDirectory() as tmp:
            status, _, emitted, _, _ = self.recovery_call(f, Path(tmp), outcome=unavailable)
        self.assertTrue(status['stopped_observed'])
        self.assertEqual(status['reserved_key_inputs'], 2)
        self.assertTrue(any(e['kind']=='recovery_shot_feedback_unavailable' for e in emitted))

    def test_frozen_observation_fails_without_blind_key_retries(self):
        f = self.fixture()
        with tempfile.TemporaryDirectory() as tmp:
            status, _, _, _, _ = self.recovery_call(f, Path(tmp), frozen=True)
        self.assertFalse(status['stopped_observed'])
        self.assertEqual(status['state'], 'failed')
        self.assertEqual(status['reserved_key_inputs'], 1)

    def test_paused_probe_never_produces_stopped_claim_or_input(self):
        f = self.fixture()
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp)/'pause.json').write_text('{}')
            status, _, _, _, _ = self.recovery_call(f, Path(tmp))
        self.assertFalse(status['stopped_observed'])
        self.assertIn('probe stopped', status['failure'])
        self.assertEqual(f.backend.events, [])

    def test_raw_foreground_check_failure_latches_even_after_focus_returns(self):
        f = self.fixture()
        f.backend.focused = False
        with self.assertRaisesRegex(RuntimeError, 'focus lost'):
            f.raw.check()
        f.backend.focused = True
        with tempfile.TemporaryDirectory() as tmp:
            status, _, _, _, _ = self.recovery_call(f, Path(tmp))
        self.assertFalse(status['stopped_observed'])
        self.assertIn('input stopped', status['failure'])
        self.assertEqual(f.backend.events, [])

    def run_host(self, reason='normal', recovered=True):
        f = self.fixture()
        f.capture_elapsed_base = 0.
        if reason=='automatic_hud':
            f.plan.update(automatic_hud_start=True,build='13699633',secondary_lock_authorized=False)
            f.plan['capture_limits']['purpose']='moving_aim_lab'
        if reason in ('full_limit','full_fire_budget','full_fire_budget_pending'):
            f.plan.update(training_profile='full_battle_training',full_battle_training_authorized=True,
                capture_limits={'id':f.capture,'purpose':'full_battle_training','wall_seconds':900.,'samples':1800},
                max_navigation_inputs=600)
        order = []
        original_stop = f.raw.stop
        def stop():
            order.append('raw_stop')
            original_stop()
        f.raw.stop = stop
        actor = NS(shots=[], active_shot=None, packets=0, checks=[], drain_events=lambda: [], observe_frame=lambda *a: None)
        f.runtime_step_calls=0
        weapons = NS(ui_schema={})
        fake_runtime = NS(world=NS(telegraph=0, rudder_command=0, speed_knots=0.,sequence=1),frame=self.frame(f),
            accepted_decisions=0, discarded_decisions=0, projections=0, decision=None,
            drain_events=lambda: [])
        def make_runtime(*args, **kwargs):
            if reason == 'escape':
                f.pressed.add(0x1B)
            if reason == 'focus':
                f.backend.focused = False
            return fake_runtime
        def step(*args, **kwargs):
            f.runtime_step_calls+=1
            if reason == 'strategy_error':
                raise ValueError('strategic model unavailable')
            if reason == 'natural_end':
                f.clock.now += .5
                (source/'pause.json').write_text('original probe terminal receipt')
                return
            if reason=='repeat_frame' and f.runtime_step_calls==1:
                f.clock.now+=.004
                return
            if reason in ('full_fire_budget','full_fire_budget_pending'):
                actor.shots=[{'number':i+1,'input_sequence_complete':i<19,'input_inserted':i<19} for i in range(20)]
                actor.active_shot=actor.shots[-1] if reason=='full_fire_budget_pending' and f.runtime_step_calls==1 else None
                f.clock.now+=.1
                return
            f.clock.now += 600. if reason=='full_limit' else 90.
        fake_runtime.step = step
        def halt(_):
            order.append('halt_inputs')
            f.pressed.clear()  # A released Escape must not re-enable recovery.
            f.backend.focused = True
        fake_runtime.halt_inputs = halt
        fake_runtime.close = lambda _: order.append('runtime_close')
        provider = NS(close=lambda: order.append('provider_close'))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root/'probe'
            source.mkdir()
            def read(path):
                name = Path(path).name
                if name == 'fire-control-live-trial-plan.json': return f.plan
                if name == 'live-window.json':
                    return {'hwnd': 123, 'pid': 456, 'executable': 'D:/Games/World_of_Warships/bin/13699633/bin64/WorldOfWarships64.exe',
                            'width': 3840, 'height': 2160,'dpi':144,'coordinate_space':'physical_client_pixels'}
                if name == 'director-hud-ready.json':
                    if reason=='automatic_hud':raise AssertionError('automatic HUD must not read a manual marker')
                    return {'capture_id': f.capture, 'session': f.context[0], 'battle_serial': f.context[1],
                            'hwnd': 123, 'observed_hud': True, 'secondary_off_observed': True}
                if name == 'snapshot.json':
                    current=self.frame(f)
                    if reason=='automatic_hud':
                        current['components']['global']['camera'][0]['data'].update(
                            observing=False,isTactical=False,isAnimating=False,
                            observedShipId=current['own_ship']['status']['vehicle_id'])
                        current['components']['global']['shipATBA']=[{'entity_id':current['own_ship']['uiId'],
                            'data':{'enabled':False}}]
                    return current
                if name == 'live-motion-profile.json': return self.profile
                if name == 'fields.json': return {'capture_limits': f.plan['capture_limits']}
                return None
            def recover(*args, **kwargs):
                order.append('recover_stop')
                self.assertFalse(f.raw.cancel.is_set())
                self.assertFalse((source/'pause.json').exists())
                return {'state': 'stopped' if recovered else 'failed', 'stopped_observed': recovered,
                        'failure': None if recovered else 'physical stop unconfirmed'}, self.frame(f)
            def terminal(*args,**kwargs):
                if reason=='natural_end' and (source/'pause.json').exists():
                    return {'recognized':True,'state':'battle_inactive_outcome_unverified',
                        'reasons':[],'fixture':'classifier contract tested separately'},self.frame(f,1)
                return None,None
            fire_scope = {'maximum_events': 0, 'maximum_clicks': 0, 'requested_clicks': 0}
            if reason in ('full_fire_budget','full_fire_budget_pending'):
                fire_scope={'maximum_events':20,'maximum_clicks':40,'requested_clicks':40}
            def bound_input(backend, *, independent_pulses):
                self.assertIs(backend, f.backend)
                self.assertIs(independent_pulses, False)
                return f.raw

            with ExitStack() as stack, redirect_stdout(io.StringIO()):
                for obj, name, value in ((host, 'ROOT', root), (host, 'SOURCE', source),
                    (host, 'datetime', f.date), (host, 'read', read), (host, 'sha', lambda _: 'sha'),
                    (host, 'source_hashes', lambda: {}), (host, 'validate_plan', lambda *a: (fire_scope, {})),
                    (host, 'load_shared_motion', lambda *a:(NS(parameters=host.MotionParameters(**self.profile['parameters'])),{'identity':{'fixture':'lifecycle-only'}})),
                    (host,'snapshot_sources',lambda *a:{}),(host,'finalize_archive',lambda *a:{}),
                    (host,'snapshot_installed_probe',lambda *a:{}),
                    (host,'publish_status',lambda *a:None),
                    (host,'BattleSandbox',lambda:NS(update=lambda *a,**k:{'source_frame':a[2].sequence})),
                    (host, 'ocean_public_map', lambda: {'mapName': host.MAP_NAME, 'widthKm': 36., 'heightKm': 36.}),
                    (host, 'Win32Backend', lambda _, **kwargs: f.backend), (host, 'BoundedInput', bound_input),
                    (host, 'load_main_pipeline', lambda *a, **k: (weapons, actor, NS())),
                    (host, 'DirectorTrainingBridge', lambda *a, **k: provider),
                    (host, 'CombatLoop', lambda *a, **k: NS()), (host, 'CombatRuntime', make_runtime),
                    (host, 'recover_stop', recover),(host,'observe_training_terminal',terminal)):
                    stack.enter_context(patch.object(obj, name, value))
                stack.enter_context(patch.object(host.time, 'monotonic', side_effect=lambda: f.clock.now))
                stack.enter_context(patch.object(host.time, 'sleep', side_effect=f.clock.sleep))
                full=reason in ('full_limit','full_fire_budget','full_fire_budget_pending')
                argv=['run_director_training.py','--execute','--navigation','--seconds','600' if full else '90']
                if full:argv.append('--full-battle')
                if reason in ('full_fire_budget','full_fire_budget_pending'):argv+=['--shots','20','--fire-mode','salvo']
                stack.enter_context(patch.object(host.sys,'argv',argv))
                report = host.main()
            self.assertTrue((source/'pause.json').exists())
            if reason=='natural_end':
                self.assertEqual((source/'pause.json').read_text(),'original probe terminal receipt')
                trial=root/'evidence/telemetry/trials'/f.capture
                self.assertTrue((trial/'terminal-frame.json').exists())
                self.assertTrue((trial/'terminal-receipts.json').exists())
        return report, order, f

    def test_normal_cleanup_recovers_before_worker_join_raw_stop_and_probe_pause(self):
        report, order, f = self.run_host()
        self.assertEqual(order, ['halt_inputs', 'recover_stop', 'runtime_close', 'raw_stop', 'provider_close'])
        self.assertTrue(report['stopped_observed'])
        self.assertTrue(f.raw.cancel.is_set())

    def test_confirmed_battle_inactive_skips_controls_cleanup_and_preserves_probe_receipt(self):
        report,order,f=self.run_host('natural_end')
        self.assertEqual(report['completion'],'battle_inactive_outcome_unverified')
        self.assertIsNone(report['failure'])
        self.assertTrue(report['battle_terminal']['recognized'])
        self.assertEqual(report['stop_recovery']['state'],'not_applicable_battle_inactive')
        self.assertFalse(report['stopped_observed'])
        self.assertEqual(order,['halt_inputs','runtime_close','raw_stop','provider_close'])
        self.assertEqual(f.backend.events,[])

    def test_storage_compression_is_deferred_for_unfinished_battle(self):
        with patch.object(host, 'compress_finished_battle') as compress:
            self.run_host('full_limit')
        compress.assert_not_called()

    def test_storage_failure_does_not_change_completed_battle_or_restart_inputs(self):
        with patch.object(host, 'compress_finished_battle', side_effect=OSError('disk compression unavailable')) as compress:
            report, order, f = self.run_host('natural_end')
        compress.assert_called_once()
        self.assertEqual(report['completion'], 'battle_inactive_outcome_unverified')
        self.assertIsNone(report['failure'])
        self.assertEqual(order, ['halt_inputs', 'runtime_close', 'raw_stop', 'provider_close'])
        self.assertEqual(f.backend.events, [])

    def test_automatic_hud_starts_on_current_structured_frame_without_manual_marker(self):
        report,_,f=self.run_host('automatic_hud')
        self.assertIsNone(report['failure'],report.get('last_hud_wait_reasons'))
        self.assertEqual(report['initial_hud_capture_elapsed_seconds'],0.)
        self.assertGreater(f.runtime_step_calls,0)

    def test_repeated_full_frame_keeps_fast_loop_running_without_rebuilding_world(self):
        report,_,f=self.run_host('repeat_frame')
        self.assertIsNone(report['failure'])
        self.assertEqual(report['completion'],'bounded_duration_complete')
        self.assertEqual(f.runtime_step_calls,2)

    def test_full_battle_limit_is_unfinished_and_does_not_park_under_enemy_fire(self):
        report,order,f=self.run_host('full_limit')
        self.assertEqual(report['completion'],'full_battle_limit_reached_unfinished')
        self.assertEqual(report['training_profile'],'full_battle_training')
        self.assertTrue(report['training_exit_required'])
        self.assertEqual(report['stop_recovery']['state'],'not_attempted_training_exit_required')
        self.assertFalse(report['stopped_observed'])
        self.assertNotIn('recover_stop',order)
        self.assertEqual(f.backend.events,[])

    def test_full_fire_attempt_budget_ends_unfinished_without_stationary_cleanup(self):
        report,order,f=self.run_host('full_fire_budget')
        self.assertEqual(report['completion'],'full_battle_fire_budget_exhausted_unfinished')
        self.assertIsNone(report['failure']);self.assertTrue(report['training_exit_required'])
        self.assertEqual(report['complete_fire_input_events'],19)
        self.assertEqual(report['reserved_fire_events_without_confirmed_input'],1)
        self.assertEqual(f.runtime_step_calls,1)
        self.assertNotIn('recover_stop',order);self.assertFalse(report['stopped_observed'])

    def test_full_fire_budget_waits_for_active_shot_outcome_before_exit(self):
        report,order,f=self.run_host('full_fire_budget_pending')
        self.assertEqual(report['completion'],'full_battle_fire_budget_exhausted_unfinished')
        self.assertEqual(f.runtime_step_calls,2)
        self.assertTrue(report['training_exit_required']);self.assertNotIn('recover_stop',order)

    def test_released_escape_and_restored_focus_cannot_restart_recovery(self):
        for reason in ('escape', 'focus'):
            with self.subTest(reason=reason):
                report, order, f = self.run_host(reason)
                self.assertNotIn('recover_stop', order)
                self.assertFalse(report['stopped_observed'])
                self.assertIn('cannot override', report['stop_recovery']['failure'])
                self.assertEqual(f.backend.events, [])

    def test_failed_recovery_does_not_fall_back_to_old_stationary_runtime_world(self):
        report, order, _ = self.run_host(recovered=False)
        self.assertIn('recover_stop', order)
        self.assertFalse(report['stopped_observed'])
        self.assertIn('physical stop unconfirmed', report['failure'])

    def test_non_input_strategy_failure_may_still_recover_using_separate_authority(self):
        report, order, _ = self.run_host('strategy_error')
        self.assertIn('recover_stop', order)
        self.assertTrue(report['stopped_observed'])
        self.assertIn('strategic model unavailable', report['failure'])


if __name__ == '__main__':
    unittest.main()
