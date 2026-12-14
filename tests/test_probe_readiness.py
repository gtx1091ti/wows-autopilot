"""No game I/O. Exercise the paused startup and the automatic queue boundary."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import solver
from tests import test_telemetry_probe as probe
from tools import prepare_asymmetric_battle as prepare, run_asymmetric_battle as runner
from tools import run_director_training as host
from wows_autopilot.probe_readiness import check_live_rearm, require_rearm


class ProbeReadinessTests(TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.source=self.root/'PnFMods/TelemetryProbe'
        self.source.mkdir(parents=True)
        self.task=self.source.parent/'AutoTask/auto-task.json'
        self.task.parent.mkdir()
        self.task.write_text(json.dumps(dict(session='2026-12-14 01:37:04.848000')))
        self.digest=host.sha(prepare.ROOT/'sandbox/TelemetryProbe/Main.py')
        self.receipt=dict(state='paused',event_rearm_protocol=1,loaded_source_sha256=self.digest,
                          sampling_callback_registered=False,session='2026-12-14 01:37:04.649000')

    def test_installer_enables_rearm_even_before_first_capture(self):
        solver.install_probe_files(self.root,{},prepare.ROOT/'sandbox',False)
        scope=probe.TelemetryProbeTests().load(str(self.source))
        self.assertTrue(scope['EVENT_REARM'][0])
        self.assertFalse(scope['ALIVE'][0])
        receipt=json.loads((self.source/'paused-status.json').read_bytes())
        self.assertEqual(receipt['event_rearm_protocol'],1)
        self.assertFalse(receipt['sampling_callback_registered'])

    def test_bare_template_prevents_auto_queue_and_takeover_before_any_write(self):
        raw=(prepare.ROOT/'sandbox/TelemetryProbe/fields.json').read_bytes()
        (self.source/'fields.json').write_bytes(raw)
        (self.source/'pause.json').write_bytes(b'{}')
        scope=probe.TelemetryProbeTests().load(str(self.source))
        self.assertFalse(scope['EVENT_REARM'][0])
        (self.source/'paused-status.json').write_text(json.dumps(dict(self.receipt,event_rearm_protocol=None)))
        with patch.object(host,'SOURCE',self.source),patch.object(runner.subprocess,'run') as launch, \
                patch.object(prepare,'await_binding') as wait,patch.object(Path,'write_text') as write:
            for flags in (['--next-battle','--auto-queue'],['--take-over']):
                with self.assertRaisesRegex(ValueError,'唤醒'):
                    runner.main(['--execute',*flags])
            launch.assert_not_called()
            wait.assert_not_called()
            write.assert_not_called()
        self.assertEqual((self.source/'fields.json').read_bytes(),raw)
        self.assertEqual((self.source/'pause.json').read_bytes(),b'{}')

    def test_wrong_protocol_fingerprint_or_sampling_state_rejected(self):
        require_rearm(self.receipt,self.digest)
        for change in (dict(event_rearm_protocol=True),dict(event_rearm_protocol=2),
                       dict(loaded_source_sha256='stale'),dict(sampling_active=True),
                       dict(sampling_callback_registered=True),dict(session=None)):
            with self.subTest(change=change),self.assertRaises(ValueError):
                require_rearm(dict(self.receipt,**change),self.digest)

    def test_recheck_detects_replaced_stage_and_restarted_client(self):
        for prior in (None,dict(id='previous')):
            receipt=dict(self.receipt,capture_limits=prior)
            (self.source/'paused-status.json').write_text(json.dumps(receipt))
            fields=dict(host.next_battle_fields(receipt,'new'),revision='new')
            def check(stage):
                return check_live_rearm(self.source,self.digest,capture='new',fields=stage)
            self.assertEqual(check(fields),receipt)
            for change in (dict(revision='foreign'),dict(enable_event_rearm=False),
                           dict(arm_next_battle=dict(fields['arm_next_battle'],previous_session='other'))):
                with self.assertRaises(ValueError):
                    check(dict(fields,**change))
        self.task.write_text(json.dumps(dict(session='2026-12-14 01:45:00')))
        with self.assertRaisesRegex(ValueError,'会话'):
            check(fields)
