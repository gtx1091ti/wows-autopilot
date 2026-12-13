import json
from pathlib import Path
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

from tests import test_telemetry_probe as fixtures


class AsymmetricCaptureTests(unittest.TestCase):
    def test_reconnect_waits_for_shown_event_before_starting_serial_zero_capture(self):
        with tempfile.TemporaryDirectory() as directory:
            self.configure(directory)
            path=Path(directory)/'fields.json'
            config=json.loads(path.read_text());config['wait_for_battle_shown']=True
            path.write_text(json.dumps(config))
            scope=self.load(directory)
            self.assertTrue(scope['ALIVE'][0])
            self.assertIsNone(scope['CAPTURE_STARTED'][0])
            self.assertFalse((Path(directory)/'snapshot.json').exists())
            scope['battle_shown']();scope['tick']()
            result=json.loads((Path(directory)/'snapshot.json').read_text())
            self.assertEqual(result['battle_serial'],1)
            self.assertTrue(scope['ALIVE'][0])

    def test_successive_staged_battles_share_one_loaded_module_and_idle_without_sampling(self):
        from tools.run_director_training import next_battle_fields
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);running=set();shown=set();quit_hooks=set();ribbons=set();active=[False]
            events=NS(onBattleShown=shown.add,onBattleQuit=quit_hooks.add,onGotRibbon=ribbons.add,
                cancel=lambda handler:[group.discard(handler) for group in (shown,quit_hooks,ribbons)])
            def register(fn):running.add(fn);return fn
            polls=set()
            def periodic(seconds,fn):polls.add(fn);return fn
            callbacks=NS(perTick=register,perTime=periodic,cancel=lambda h:(running.discard(h),polls.discard(h)))
            def fire(handlers):
                for fn in list(handlers):fn()
            def fields(identity,paused):
                config=dict(next_battle_fields(paused,identity),revision=identity,record_battle_journal=True,
                    capture_limits={'id':identity,'purpose':'asymmetric_battle','wall_seconds':90,'samples':80})
                (root/'fields.json').write_text(json.dumps(config));return config
            # Starting at port with sampling paused is supported after upgrading.
            fields('prior',{});(root/'pause.json').write_text('{}')
            scope=fixtures.TelemetryProbeTests().load(directory,NS(isBattleStarted=lambda:active[0]),callbacks=callbacks,events=events)
            self.assertFalse(running);self.assertFalse(ribbons);self.assertEqual(len(shown),1)
            for serial,identity in enumerate(('first','second','third'),1):
                paused=json.loads((root/'paused-status.json').read_text());self.assertEqual(paused['event_rearm_protocol'],1)
                cfg=fields(identity,paused)
                fire(shown);self.assertFalse(running)  # persistent pause still wins
                (root/'pause.json').unlink();active[0]=True
                bad=dict(cfg,arm_next_battle=dict(cfg['arm_next_battle'],previous_session='foreign'))
                (root/'fields.json').write_text(json.dumps(bad));fire(shown);self.assertFalse(running)
                (root/'fields.json').write_text(json.dumps(cfg));fire(shown)
                self.assertEqual(len(running),1);self.assertEqual(len(ribbons),1)
                self.assertEqual(scope['BATTLE_SERIAL'][0],serial);self.assertEqual(scope['CAPTURE_SAMPLES'][0],1)
                self.assertEqual(scope['CAPTURE_LIMITS'][0]['id'],identity)
                if serial==2:
                    scope['stop_sampling']('persistent_pause_requested')
                    # A repeated shown event before leaving a stopped live battle
                    # cannot create another capture, even if the next ID is staged.
                    paused=json.loads((root/'paused-status.json').read_text());fields('third',paused)
                    (root/'pause.json').unlink();fire(shown);self.assertFalse(running)
                    (root/'pause.json').write_text(json.dumps(paused))
                active[0]=False;fire(quit_hooks)
                self.assertFalse(running);self.assertFalse(ribbons);self.assertEqual(len(shown),1)
                self.assertEqual(self._journal_count(root,identity),1)
            scope['onDel']();self.assertFalse(shown);self.assertFalse(quit_hooks)

    def test_paused_probe_takes_over_the_running_battle_on_explicit_marker(self):
        # feedback.md 33: a new capture can start in a battle that is already running (mid-battle takeover).
        import time as _time
        from unittest.mock import patch as _patch
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);running=set();polls=set();shown=set();quit_hooks=set();active=[True];clock=[1000.]
            events=NS(onBattleShown=shown.add,onBattleQuit=quit_hooks.add,onGotRibbon=lambda fn:None,
                cancel=lambda handler:[group.discard(handler) for group in (shown,quit_hooks)])
            def register(fn):running.add(fn);return fn
            def periodic(seconds,fn):polls.add(fn);return fn
            callbacks=NS(perTick=register,perTime=periodic,cancel=lambda h:(running.discard(h),polls.discard(h)))
            base={'revision':'prior','record_battle_journal':True,'enable_event_rearm':True,
                  'capture_limits':{'id':'prior','purpose':'asymmetric_battle','wall_seconds':90,'samples':80}}
            (root/'fields.json').write_text(json.dumps(base));(root/'pause.json').write_text('{}')
            with _patch('time.monotonic',lambda:clock[0]):
                scope=fixtures.TelemetryProbeTests().load(directory,NS(isBattleStarted=lambda:active[0]),callbacks=callbacks,events=events)
                self.assertFalse(running);self.assertEqual(len(polls),1)
                poll=next(iter(polls))
                # Emulate the embedded client with no time.monotonic attribute.
                scope['time']=NS(clock=lambda:clock[0])
                session=json.loads((root/'paused-status.json').read_text())['session']
                cfg=dict(base,revision='takeover',capture_limits=dict(base['capture_limits'],id='takeover'),
                    arm_current_battle={'previous_session':session,'previous_capture_id':None,'capture_id':'takeover'})
                (root/'fields.json').write_text(json.dumps(cfg))
                poll();self.assertFalse(running)  # persistent pause still wins
                (root/'pause.json').unlink();clock[0]+=.5;poll();self.assertFalse(running)  # throttled to 1 s
                bad=dict(cfg,arm_current_battle=dict(cfg['arm_current_battle'],previous_session='foreign'))
                (root/'fields.json').write_text(json.dumps(bad));clock[0]+=1;poll();self.assertFalse(running)
                (root/'fields.json').write_text(json.dumps(cfg));clock[0]+=1;poll()
                self.assertEqual(len(running),1);self.assertFalse(polls)
                self.assertEqual(scope['CAPTURE_LIMITS'][0]['id'],'takeover');self.assertEqual(scope['BATTLE_SERIAL'][0],1)
                scope['stop_sampling']('persistent_pause_requested')
                self.assertFalse(running);self.assertEqual(len(polls),1)

    @staticmethod
    def _journal_count(root,identity):
        return len((root/('journal-'+identity+'-full.jsonl')).read_text().splitlines())

    def configure(self, folder, *, purpose='asymmetric_battle', seconds=2100, samples=4200):
        limits={'id':'asymmetric-test','purpose':purpose,'wall_seconds':seconds,'samples':samples}
        (Path(folder)/'fields.json').write_text(json.dumps({'revision':1,'capture_limits':limits}))
        return limits

    def load(self, folder, battle=None):
        return fixtures.TelemetryProbeTests().load(folder,battle or NS(isBattleStarted=lambda:True))

    def test_exact_wall_limit_is_monotonic_and_stops_on_frozen_game_clock(self):
        clock=[0.]
        with tempfile.TemporaryDirectory() as tmp,patch('time.monotonic',lambda:clock[0]):
            limits=self.configure(tmp);scope=self.load(tmp)
            self.assertEqual(scope['CAPTURE_LIMITS'][0],limits)
            first=(Path(tmp)/'snapshot.json').read_bytes()
            clock[0]=2100.;scope['tick']()
            self.assertFalse(scope['ALIVE'][0])
            self.assertEqual((Path(tmp)/'snapshot.json').read_bytes(),first)

    def test_sample_boundary_stops_before_extra_frame_and_reload_cannot_reuse(self):
        with tempfile.TemporaryDirectory() as tmp,patch('time.monotonic',lambda:0.):
            self.configure(tmp);scope=self.load(tmp)
            scope['CAPTURE_SAMPLES'][0]=scope['SEQUENCE'][0]=4199
            scope['snapshot']()
            self.assertEqual(scope['CAPTURE_SAMPLES'][0],4200);self.assertFalse(scope['ALIVE'][0])
            final=(Path(tmp)/'snapshot.json').read_bytes();scope['snapshot']()
            self.assertEqual((Path(tmp)/'snapshot.json').read_bytes(),final)
            (Path(tmp)/'pause.json').unlink()
            self.assertFalse(self.load(tmp)['ALIVE'][0])

    def test_reconfiguration_only_tightens_original_deadline_and_samples(self):
        clock=[0.]
        with tempfile.TemporaryDirectory() as tmp,patch('time.monotonic',lambda:clock[0]):
            self.configure(tmp,seconds=600,samples=1200);scope=self.load(tmp);clock[0]=100.
            scope['configure_capture']({'id':'asymmetric-test','purpose':'asymmetric_battle','wall_seconds':2100,'samples':4200})
            self.assertEqual(scope['CAPTURE_LIMITS'][0]['wall_seconds'],600)
            self.assertEqual(scope['CAPTURE_LIMITS'][0]['samples'],1200)
            self.assertEqual(scope['CAPTURE_STARTED'][0],0.)
            clock[0]=600.;self.assertTrue(scope['capture_expired']())

    def test_existing_training_capture_cannot_relabel_itself_as_asymmetric(self):
        for old in ('field_capture','moving_aim_lab','full_battle_training'):
            with self.subTest(old=old),tempfile.TemporaryDirectory() as tmp,patch('time.monotonic',lambda:0.):
                self.configure(tmp,purpose=old,seconds=90,samples=180);scope=self.load(tmp)
                scope['configure_capture']({'id':'asymmetric-test','purpose':'asymmetric_battle','wall_seconds':2100,'samples':4200})
                self.assertFalse(scope['ALIVE'][0])
                self.assertEqual(json.loads((Path(tmp)/'paused-status.json').read_text())['reason'],'capture_purpose_changed')

    def test_over_quota_new_or_old_purpose_fails_before_sampling(self):
        for purpose,seconds,samples in (('asymmetric_battle',2101,4200),('asymmetric_battle',2100,4201),
                ('full_battle_training',2100,4200),('field_capture',2100,4200)):
            with self.subTest(purpose=purpose,seconds=seconds,samples=samples),tempfile.TemporaryDirectory() as tmp:
                self.configure(tmp,purpose=purpose,seconds=seconds,samples=samples);scope=self.load(tmp)
                self.assertFalse(scope['ALIVE'][0]);self.assertFalse((Path(tmp)/'snapshot.json').exists())

    def test_slow_collection_does_not_publish_after_asymmetric_deadline(self):
        clock=[0.]
        def slow():clock[0]=2101.;return []
        with tempfile.TemporaryDirectory() as tmp,patch('time.monotonic',lambda:clock[0]):
            self.configure(tmp);scope=self.load(tmp,NS(isBattleStarted=lambda:True,getAllShips=slow))
            self.assertFalse(scope['ALIVE'][0]);self.assertEqual(scope['CAPTURE_SAMPLES'][0],0)
            self.assertFalse((Path(tmp)/'snapshot.json').exists())


if __name__=='__main__':unittest.main()
