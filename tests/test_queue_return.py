"""Combine captured dock fields with replayed transitions. No desktop input."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import Mock, patch
import json
import os

from tools import prepare_asymmetric_battle as prepare, run_asymmetric_battle as runner
from wows_autopilot.continuation import Continuation
from wows_autopilot.queue_return import QueueReturn, QueueReturned


class QueueReturnTests(TestCase):
    def setUp(self):
        self.fields=json.loads((Path(__file__).parent/'fixtures/port-mode-switch-13699633.json').read_bytes())['fields']
        self.origin=dict(session=0.,serial=1,seq=10,issued_at=99.)
        self.monitor=QueueReturn.create(self.origin)

    def sample(self,seq,phase='port',*,change=None):
        f=deepcopy(self.fields)
        flags=f['port_routes']['flags']
        flags.update(balancer=phase=='queue',port=phase=='port',main=phase=='port',
                     battle_type_chooser_show=False,battle_type_chooser_hide=phase=='port')
        if phase=='loading':f['windowManager']['rows'][0]['windows']['top']='LoadingBattle'
        if phase=='waiting':f['windowManager']['rows'][0]['windows']['top']='WaitingWindow'
        if phase=='preparing':f['preparing_for_battle']=True
        changed=seq if change is None else change
        return dict(session=0.,schema=1,read_only=True,in_battle=False,battle_serial=1,seq=seq,at=95+seq*.5,
                    changes=[dict(seq=changed,at=95+changed*.5,fields=f)])

    def feed(self,s):
        return self.monitor.observe(s,now=s['at']+.05,build='13699633')

    def test_recorded_leave_queue_does_not_end_on_a_transient_return(self):
        fixture=json.loads((Path(__file__).parent/'fixtures/port-queue-return-13699633.json').read_bytes())
        self.monitor=QueueReturn.create(dict(session=0.,serial=0,seq=155,issued_at=85.))
        for seq,at,port,main,balancer,preparing,windows,denials in fixture['changes']:
            fields=deepcopy(fixture['fields'])
            fields['port_routes']['flags'].update(port=port,main=main,balancer=balancer)
            fields['preparing_for_battle']=preparing
            fields['windowManager']['rows'][0]['windows']['count']=windows
            fields['battleType']['rows'][0]['denials']['count']=denials
            sample=dict(schema=1,session=0.,read_only=True,seq=seq,at=at,
                        in_battle=False,battle_serial=fixture['serial'],
                        changes=[dict(seq=seq,at=at,fields=fields)])
            self.assertIsNone(self.feed(sample))
        # State changes finish at 166. Simulate fresh heartbeats of that
        # unchanged page and a duplicate read of the first one.
        self.assertIsNone(self.feed(dict(sample,seq=167,at=at+.51)))
        self.assertIsNone(self.feed(dict(sample,seq=167,at=at+.51)))
        self.assertEqual(self.feed(dict(sample,seq=168,at=at+1.03)),
                         dict(match_seq=164,dock_seq=166,confirmed_seq=168))

    def test_queue_then_three_independent_dock_samples(self):
        self.assertIsNone(self.feed(self.sample(12,'queue')))
        self.assertIsNone(self.feed(self.sample(14)))
        self.assertIsNone(self.feed(self.sample(14)))
        self.assertIsNone(self.feed(self.sample(15,change=14)))
        self.assertEqual(self.feed(self.sample(16,change=14)),dict(match_seq=12,dock_seq=14,confirmed_seq=16))
        self.assertIsNone(self.feed(self.sample(17,change=14)))

    def test_real_queue_to_battle_route_sequence_does_not_confirm_a_return(self):
        # Cycle 20: balancer disappeared at 412, waiting 433, loading 434.
        for seq,phase in ((340,'queue'),(344,'queue'),(412,'gap'),(433,'waiting'),(434,'loading')):
            self.assertIsNone(self.feed(self.sample(seq,phase)))
        self.assertTrue(self.monitor.finished)
        for seq in range(435,445):
            self.assertIsNone(self.feed(self.sample(seq,change=435)))

    def test_no_cancellation_from_transient_port_stale_or_unverified_context(self):
        for case in ('never_matched','old_match','session','serial','entered','preparing','frozen','menu','group'):
            with self.subTest(case=case):
                self.monitor=QueueReturn.create(self.origin)
                if case!='never_matched':
                    self.feed(self.sample(12,'queue',change=8 if case=='old_match' else 12))
                self.assertIsNone(self.feed(self.sample(13)))
                for seq in range(14,19):
                    s=self.sample(seq,change=13)
                    if case=='session':s['session']=8
                    if case=='serial':s['battle_serial']=2
                    if case=='entered':s['in_battle']=True
                    if case=='preparing':s['changes'][0]['fields']['preparing_for_battle']=True
                    if case=='frozen':s['at']=101.5
                    if case=='menu':s['changes'][0]['fields']['port_routes']['flags']['research']=True
                    if case=='group':s['changes'][0]['fields']['division']='unknown'
                    self.assertIsNone(self.feed(s))
        self.assertIsNone(QueueReturn.create(dict(self.origin,seq=True)))
        self.assertIsNone(QueueReturn.create(None))

    def test_reconnection_is_not_a_queue_cancellation(self):
        for case in ('direct','between_polls','evicted','before_issue'):
            with self.subTest(case=case):
                self.monitor=QueueReturn.create(self.origin)
                self.feed(self.sample(12,'queue'))
                offline=self.sample(13)
                offline['changes'][0]['fields']['loginProgress']['rows'][0]['isConnected']=False
                if case=='direct':self.feed(offline)
                dock=self.sample(14)
                if case=='between_polls':dock['changes'][:0]=offline['changes']
                if case=='evicted':dock['last_disconnect_seq']=13
                if case=='before_issue':dock['last_disconnect_seq']=9
                self.assertIsNone(self.feed(dock))
                self.assertIsNone(self.feed(self.sample(15,change=14)))
                result=self.feed(self.sample(16,change=14))
                self.assertEqual(result is not None,case=='before_issue')

    def test_direct_continuation_stops_when_matching_returns_to_port(self):
        request=Continuation(('client',1),99.,self.sample(10),800)
        flow=Mock(build='13699633')
        for s in (self.sample(12,'queue'),self.sample(13),self.sample(14,change=13),self.sample(15,change=13)):
            flow.read.return_value=(s,None)
            result=request.poll(dict(session='client',battle_seq=1,in_battle=False,at=s['at']),flow,
                                now=s['at']+.1,monotonic=30)
            self.assertEqual(result,'returned_to_port' if s['seq']==15 else 'waiting')

    def test_valid_but_different_ship_in_battle_rejects_the_queue_receipt(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            folder=root/'evidence/telemetry/trials/asymmetric-battle-test'
            folder.mkdir(parents=True)
            (root/'evidence/live-window.json').write_text('{}')
            (root/'stage.json').write_text(json.dumps(dict(stage='capture_staged',capture_id=folder.name,deployed=True)))
            (folder/'port-queue-attempt.json').write_text(json.dumps(dict(
                state='reserved',capture_id=folder.name,selected_ship_id=3319740208)))
            (root/'snapshot.json').write_text(json.dumps(dict(session='session',battle_serial=1,sequence=9,
                battle_started=True,probe_sampling={'capture_limits':{'id':folder.name}})))
            hud=dict(ready=True,marker={'own_parameter_id':4074714928})
            with patch.object(prepare,'ROOT',root),patch.object(prepare.host,'SOURCE',root), \
                    patch.object(prepare.host,'validate_installed_sources'),patch.object(prepare,'WindowBinding'), \
                    patch.object(prepare,'Win32Backend') as backend,patch.object(prepare,'load_default_static_maps'), \
                    patch.object(prepare,'component_rows',return_value=[{}]),patch.object(prepare,'staged_hud',return_value=hud), \
                    patch.object(prepare,'bind_frame') as bind:
                backend.return_value.after_client_reload.return_value=backend.return_value
                backend.return_value.assert_target=Mock()
                with self.assertRaisesRegex(ValueError,'selected ship card'):
                    prepare.await_binding(root/'stage.json',1)
                bind.assert_not_called()
                backend.return_value.assert_target.assert_not_called()

    def test_staged_preflight_return_never_binds_or_sends_input(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            plan=root/'stage.json'
            (root/'output').mkdir()
            folder=root/'evidence/telemetry/trials/asymmetric-battle-test'
            folder.mkdir(parents=True)
            (root/'evidence/live-window.json').write_text('{}')
            plan.write_text(json.dumps(dict(stage='capture_staged',capture_id=folder.name,deployed=True)))
            (folder/'port-queue-attempt.json').write_text(json.dumps(dict(
                state='reserved',origin=self.origin,capture_id=folder.name)))
            views=iter([self.sample(12,'queue'),self.sample(13),self.sample(14,change=13),self.sample(15,change=13)])
            flow=Mock(build='13699633')
            flow.read.side_effect=lambda **kw:(next(views),None)
            with patch.object(prepare,'ROOT',root),patch.object(prepare.host,'SOURCE',root), \
                    patch.object(prepare.host,'validate_installed_sources'),patch.object(prepare,'WindowBinding'), \
                    patch.object(prepare,'Win32Backend') as backend,patch.object(prepare,'load_default_static_maps'), \
                    patch.object(prepare.PortFlow,'installed',return_value=flow),patch.object(prepare,'save_binding') as save, \
                    patch.object(prepare.time,'time',side_effect=[101.1,101.6,102.1,102.6]), \
                    patch.object(prepare.time,'monotonic',side_effect=range(100)),patch.object(prepare.time,'sleep'):
                with self.assertRaises(QueueReturned):
                    prepare.await_binding(plan,80)
            save.assert_not_called()
            backend.return_value.send.assert_not_called()

    def test_race_with_probe_preserves_original_reservation(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            identity='asymmetric-battle-20261214T000123Z'
            folder=root/'evidence/telemetry/trials'/identity
            folder.mkdir(parents=True)
            (root/'output').mkdir()
            data=dict(capture_id=identity,state='reserved',origin=self.origin)
            reserve=folder/'port-queue-attempt.json'
            reserve.write_text(json.dumps(data))
            (root/'output/asymmetric-battle-staged-plan.json').write_text(json.dumps(dict(capture_id=identity)))
            (root/'fields.json').write_text(json.dumps(dict(capture_limits=dict(id=identity))))
            (root/'paused-status.json').write_text(json.dumps(dict(state='paused',sampling_active=False)))
            (root/'capture-used.json').write_text(json.dumps(dict(id=identity)))
            with patch.object(runner,'ROOT',root),patch.object(runner.host,'SOURCE',root), \
                    patch.dict(os.environ,WOWS_REPLAY_ONLY='1'):
                with self.assertRaises(ValueError):
                    runner.finish_returned_attempt(identity,self.origin)
                self.assertEqual(json.loads(reserve.read_bytes()),data)
                self.assertFalse((root/'pause.json').exists())
                (root/'capture-used.json').write_text(json.dumps(dict(id='previous')))
                runner.finish_returned_attempt(identity,self.origin)
                self.assertFalse(folder.exists())
                self.assertEqual(json.loads((root/'pause.json').read_bytes())['capture_id'],identity)

    @skipUnless(os.name=='nt','Windows service')
    def test_return_ends_daemon_without_counting_or_scheduling_retry(self):
        from tools import auto_task_daemon as daemon
        with TemporaryDirectory() as tmp,patch.object(daemon,'STOP',Path(tmp)/'stop'):
            d=daemon.Daemon.__new__(daemon.Daemon)
            d.child=Mock(pid=10)
            d.child.poll.return_value=0
            d.child_kind='next_battle'
            d.stop_sent=None
            d.task=dict(completed=0,count=2)
            d.child_log=Path(tmp)/'run.log'
            d.child_log.write_text(json.dumps(dict(completion='matchmaking_returned')))
            d.note=Mock()
            d.end_task=Mock()
            d.reap(None)
            d.end_task.assert_called_once()
            self.assertEqual(d.task['completed'],0)
            self.assertIsNone(d.child)
