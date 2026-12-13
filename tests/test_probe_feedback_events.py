"""Exact pending probe with fake APIs only; never touches the installed client."""
import hashlib,json,tempfile,unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch
from tests import test_telemetry_probe as fixtures


class ProbeFeedbackTests(unittest.TestCase):
    def test_pause_receipts_keep_the_load_time_digest(self):
        with tempfile.TemporaryDirectory() as tmp:
            source=Path(__file__).resolve().parents[1]/'sandbox/TelemetryProbe/Main.py'
            loaded=source.read_bytes()
            path=Path(tmp)/'Main.py'
            path.write_bytes(loaded)
            (Path(tmp)/'pause.json').write_text('{}')
            scope=fixtures.TelemetryProbeTests().load(tmp)
            expected=hashlib.sha256(loaded).hexdigest()
            for data in (b'', b'abc', b'x'*55, b'x'*56, b'x'*64):
                self.assertEqual(scope['probe_sha256'](data),hashlib.sha256(data).hexdigest())
            receipt=Path(tmp)/'paused-status.json'
            self.assertEqual(json.loads(receipt.read_text())['loaded_source_sha256'],expected)
            path.write_bytes(b'changed after load')
            scope['stop_sampling']('test')
            self.assertEqual(json.loads(receipt.read_text())['loaded_source_sha256'],expected)

    def load(self,tmp,clock,*,seconds=20,tail_seconds=3,tail_frames=6,active=None,post_seconds=0):
        active=active or [True];registered={};reads=[]
        def register(name):return lambda fn:registered.update({name:fn})
        events=NS(cancel=lambda fn:None,**{name:register(name) for name in
            ('onBattleShown','onBattleQuit','onBattleEnd','onBattleStatsReceived','onReceiveShellInfo','onReceiveDamagesOnShip')})
        config={'revision':'feedback-fixture','capture_limits':{'id':'feedback-fixture','wall_seconds':seconds,'samples':40},
                'record_battle_journal':True,'capture_feedback_events':True,'terminal_tail':{'wall_seconds':tail_seconds,'max_frames':tail_frames}}
        config['post_battle_event_seconds']=post_seconds
        (Path(tmp)/'fields.json').write_text(json.dumps(config))
        hub=NS(getEntityCollections=lambda name:reads.append(name) or [],getSingleEntity=lambda name:None)
        scope=fixtures.TelemetryProbeTests().load(tmp,NS(isBattleStarted=lambda:active[0],getAllShips=lambda:[]),hub,events=events)
        return scope,registered,reads,active

    def test_event_registration_bounded_buffer_and_explicit_loss(self):
        clock=[0.]
        with tempfile.TemporaryDirectory() as tmp,patch('time.monotonic',lambda:clock[0]):
            scope,events,reads,_=self.load(tmp,clock)
            for i in range(140):events['onReceiveShellInfo'](10,20,30,i,0,100,(1,2,3))
            capture=scope['feedback_snapshot']()
            self.assertEqual(len(capture['events']),128);self.assertEqual(capture['dropped'],12)
            self.assertEqual(capture['events'][0]['sequence'],13)
            scope['snapshot']();self.assertEqual(scope['FEEDBACK_EVENTS'],[])
            packet=json.loads((Path(tmp)/'snapshot.json').read_text())
            self.assertEqual(packet['battle_feedback']['received'],140)

    def test_unknown_objects_and_recursive_payloads_are_not_traversed(self):
        clock=[0.]
        class Opaque:
            def __repr__(self):raise AssertionError('must not inspect repr')
        with tempfile.TemporaryDirectory() as tmp,patch('time.monotonic',lambda:clock[0]):
            scope,events,_,_=self.load(tmp,clock);cycle=[];cycle.append(cycle)
            events['onBattleStatsReceived']({'deep':cycle,'object':Opaque(),'long':'x'*10000})
            event=scope['FEEDBACK_EVENTS'][-1]
            self.assertTrue(event['payload_truncated']);self.assertLess(len(json.dumps(event)),4096)

    def test_tail_uses_wall_clock_only_and_collects_only_terminal_fields(self):
        clock=[0.];active=[True]
        with tempfile.TemporaryDirectory() as tmp,patch('time.monotonic',lambda:clock[0]):
            scope,events,reads,_=self.load(tmp,clock,active=active)
            first_samples=scope['CAPTURE_SAMPLES'][0];clock[0]=1.;active[0]=False
            events['onBattleEnd']();reads[:]=[]
            events['onBattleStatsReceived']({'winnerTeamId':1})
            scope['tick']();self.assertEqual(set(reads),{'battleState'})
            clock[0]=2.;events['onBattleEnd']();scope['tick']()
            self.assertEqual(scope['TERMINAL_STARTED'][0],1.)
            clock[0]=4.;scope['tick']()
            self.assertFalse(scope['ALIVE'][0]);self.assertEqual(scope['CAPTURE_SAMPLES'][0],first_samples)
            status=json.loads((Path(tmp)/'paused-status.json').read_text())
            self.assertEqual(status['reason'],'terminal_tail_complete')
            self.assertEqual(status['terminal_feedback']['frames'],2)
            rows=[json.loads(l) for l in (Path(tmp)/'terminal-journal-feedback-fixture.jsonl').read_text().splitlines()]
            self.assertTrue(any(e['event']=='onBattleStatsReceived' for r in rows for e in r['battle_feedback']['events']))

    def test_inactivity_also_enters_tail_and_frame_cap_is_hard(self):
        clock=[0.];active=[True]
        with tempfile.TemporaryDirectory() as tmp,patch('time.monotonic',lambda:clock[0]):
            scope,events,_,_=self.load(tmp,clock,tail_frames=2,active=active)
            active[0]=False;clock[0]=1.;scope['snapshot']()
            self.assertTrue(scope['ALIVE'][0]);clock[0]=1.5;scope['tick']()
            self.assertFalse(scope['ALIVE'][0]);self.assertEqual(scope['TERMINAL_FRAMES'][0],2)

    def test_tail_never_extends_capture_deadline_and_honors_pause(self):
        for pause in (False,True):
            clock=[0.]
            with self.subTest(pause=pause),tempfile.TemporaryDirectory() as tmp,patch('time.monotonic',lambda:clock[0]):
                scope,events,_,_=self.load(tmp,clock,seconds=2)
                clock[0]=1.8;events['onBattleEnd']();scope['tick']()
                if pause:(Path(tmp)/'pause.json').write_text('{}')
                else:clock[0]=2.
                scope['tick']();self.assertFalse(scope['ALIVE'][0])
                reason=json.loads((Path(tmp)/'paused-status.json').read_text())['reason']
                self.assertEqual(reason,'persistent_pause_requested' if pause else 'capture_limit_reached')
                count=scope['FEEDBACK_COUNTS']['received'];events['onReceiveDamagesOnShip'](1,[100])
                self.assertEqual(count,scope['FEEDBACK_COUNTS']['received'])

    def test_terminal_journal_is_archived_with_its_capture_binding(self):
        from wows_autopilot.battle_archive import collect_probe_journal
        clock=[0.]
        with tempfile.TemporaryDirectory() as tmp,tempfile.TemporaryDirectory() as out,patch('time.monotonic',lambda:clock[0]):
            scope,events,_,_=self.load(tmp,clock,tail_frames=2)
            clock[0]=1.;events['onBattleEnd']();scope['tick']();clock[0]=1.5;scope['tick']()
            result=collect_probe_journal(tmp,out,'feedback-fixture')
            self.assertEqual(result['checks']['terminal']['rows'],2)
            self.assertTrue(result['checks']['terminal']['ordered_and_bound'])
            self.assertTrue((Path(out)/'probe-terminal-feedback.jsonl').exists())

    def test_active_configuration_cannot_extend_the_terminal_tail(self):
        clock=[0.]
        with tempfile.TemporaryDirectory() as tmp,patch('time.monotonic',lambda:clock[0]):
            scope,events,_,_=self.load(tmp,clock)
            config=json.loads((Path(tmp)/'fields.json').read_text());config['revision']='changed';config['terminal_tail']['wall_seconds']=15
            (Path(tmp)/'fields.json').write_text(json.dumps(config));scope['snapshot']()
            self.assertFalse(scope['ALIVE'][0])
            self.assertEqual(json.loads((Path(tmp)/'paused-status.json').read_text())['reason'],'feedback_configuration_changed_during_capture')

    def test_slow_terminal_read_cannot_publish_after_tail_deadline(self):
        clock=[0.]
        with tempfile.TemporaryDirectory() as tmp,patch('time.monotonic',lambda:clock[0]):
            scope,events,_,_=self.load(tmp,clock)
            clock[0]=1.;events['onBattleEnd']()
            def slow(name):clock[0]=4.;return []
            scope['dataHub'].getEntityCollections=slow;scope['tick']()
            self.assertFalse(scope['ALIVE'][0]);self.assertEqual(scope['TERMINAL_FRAMES'][0],0)

    def test_collision_key_contract_against_real_uncollected_archive(self):
        from wows_autopilot.collision_state import collision_danger_snapshot
        root=Path(__file__).resolve().parents[1]
        capture=root/'evidence/telemetry/trials/island-terrain-trial-20261207T010134Z'
        with (capture/'probe-journal-full.jsonl').open(encoding='utf8') as stream:
            rows=[json.loads(l) for l in stream]
        self.assertEqual(len(rows),307)
        self.assertTrue(all(collision_danger_snapshot(r)['state']=='component_not_collected' for r in rows))
        with tempfile.TemporaryDirectory() as tmp:
            scope,_,_,_=self.load(tmp,[0.])
            scope['FRAME_COLLECTIONS'].clear()
            got=scope['structured_components']([])['global']
            self.assertEqual(got['collisionDanger'],[])
            self.assertEqual(set(rows[0]['components']['global'])-set(got),{'terrainAim'})
            self.assertEqual(set(got)-set(rows[0]['components']['global']),{'collisionDanger'})
            scope['constants'].UiComponents.collisionDanger='collisionDanger'
            class Entity(dict):
                id=10
            scope['FRAME_COLLECTIONS']['collisionDanger']=[Entity(collisionDanger=NS(state=3,other=1))]
            self.assertEqual(scope['structured_components']([])['global']['collisionDanger'],[{'entity_id':10,'data':{'state':3}}])
            del scope['FRAME_COLLECTIONS']['collisionDanger']
            scope['FRAME_COLLECTION_ERRORS']['collisionDanger']='test lookup error'
            self.assertIn('error',scope['structured_components']([])['global']['collisionDanger'])

    def test_vectors_and_bounded_array_only_read_discovered_allowlisted_values(self):
        class Vector3:
            x,y,z=1.,2.,3.
        class Damage:
            damage=19.5
            attackerId=73
            @property
            def privateData(self):raise AssertionError('unlisted field read')
            def __repr__(self):raise AssertionError('repr called')
        class PyArrayDataInstance:
            def __len__(self):return 40
            def __getitem__(self,index):
                if index>=32:raise AssertionError('array scan exceeded limit')
                return Damage()
        with tempfile.TemporaryDirectory() as tmp:
            scope,events,_,_=self.load(tmp,[0.])
            events['onReceiveShellInfo'](Vector3())
            self.assertEqual(scope['FEEDBACK_EVENTS'][-1]['payload']['args'][0],dict(x=1.,y=2.,z=3.))
            events['onReceiveDamagesOnShip'](123,PyArrayDataInstance())
            ev=scope['FEEDBACK_EVENTS'][-1];a=ev['payload']['args'][1]
            self.assertTrue(ev['payload_truncated']);self.assertEqual(a['length'],40)
            self.assertEqual(len(a['items']),32)
            self.assertTrue(all(i['fields']=={'attackerId':73,'damage':19.5} for i in a['items']))
            self.assertIn('damage',scope['feedback_snapshot']()['damage_item_shapes']['Damage']['allowlisted_names'])

    def test_late_allowlisted_names_survive_bounded_discovery_sample(self):
        values = {'field%02d' % i: i for i in range(55)}
        expected = {'type':7, 'vehicleId':11, 'weaponId':13, 'sourceId':17, 'shooterId':19}
        values.update(expected)
        class Damage:pass
        obj = Damage()
        for key,value in values.items():setattr(obj,key,value)
        # The complete dir() also exceeds the old 128-name prefix.
        for i in range(140):setattr(obj,'_private%03d'%i,None)
        class PyArrayDataInstance(list):pass
        with tempfile.TemporaryDirectory() as tmp:
            scope,events,_,_=self.load(tmp,[0.])
            events['onReceiveDamagesOnShip'](123,PyArrayDataInstance([obj,values,{'attackerId':23}]))
            payload=scope['FEEDBACK_EVENTS'][-1]['payload']['args'][1]
            self.assertEqual([r['fields'] for r in payload['items']],[expected,expected,{'attackerId':23}])
            shapes=scope['feedback_snapshot']()['damage_item_shapes']
            for tag in ('Damage','dict'):
                shape=shapes[tag]
                self.assertEqual(set(shape['allowlisted_names']),set(expected))
                self.assertEqual(shape['other_names'],['field%02d'%i for i in range(32)])
                self.assertEqual(shape['public_name_count'],60)

    def test_fixed_mapping_discovery_key_and_value_limits(self):
        class FixedDict:
            def __init__(self,data,fail=False):self._data=data;self._fail=fail;self._access=[]
            def keys(self):
                if self._fail:raise ValueError('keys unavailable')
                return list(self._data)
            def has_key(self,key):return key in self._data
            def __len__(self):return len(self._data)
            def __getitem__(self,key):
                self._access.append(key);return self._data[key]
            def getFieldNameForIndex(self,i):
                assert i<64
                return list(self._data)[i]
            def items(self):raise AssertionError('items called')
            def values(self):raise AssertionError('values called')
        class Broken(FixedDict):
            def getFieldNameForIndex(self,i):raise ValueError('unavailable')
        class PyArrayDataInstance(list):pass
        for fallback in (False,True):
            with self.subTest(fallback=fallback),tempfile.TemporaryDirectory() as tmp:
                scope,events,_,_=self.load(tmp,[0.])
                archive=Path(__file__).resolve().parents[1]/'evidence/telemetry/trials/wp1b-m-20261207T031504Z/mapping-measurements.json'
                real=json.loads(archive.read_bytes())['damage'][0]['fields']
                fields=dict(real,weaponId=13,extra=[1,2],playerName='hidden',label='x'*100)
                item=FixedDict(fields,fallback)
                events['onReceiveDamagesOnShip'](123,PyArrayDataInstance([item]))
                ev=scope['FEEDBACK_EVENTS'][-1]
                self.assertEqual(ev['payload']['args'][1]['items'][0]['fields'],
                    real)
                self.assertEqual(item._access,['damage','vehicleID'])
                shape=scope['DAMAGE_ITEM_SHAPES']['FixedDict']
                self.assertEqual(shape['public_name_count'],6)
                self.assertEqual(set(shape['allowlisted_names']),{'damage','vehicleID'})
                self.assertIn('weaponId',shape['other_names'])
        with tempfile.TemporaryDirectory() as tmp:
            scope,events,_,_=self.load(tmp,[0.])
            many=FixedDict({'f%02d'%i:i for i in range(70)},True)
            events['onReceiveDamagesOnShip'](123,PyArrayDataInstance([many,Broken({},True)]))
            ev=scope['FEEDBACK_EVENTS'][-1];item=ev['payload']['args'][1]['items'][0]
            self.assertEqual(item['fields'],{});self.assertTrue(ev['payload_truncated'])
            self.assertEqual(many._access,[]);self.assertEqual(scope['DAMAGE_ITEM_SHAPES']['FixedDict']['public_name_count'],70)
            broken=Broken({'failed':1},True)
            events['onReceiveDamagesOnShip'](123,PyArrayDataInstance([broken]))
            self.assertTrue(scope['FEEDBACK_EVENTS'][-1]['payload']['args'][1]['items'][0]['unavailable'])

    def test_late_stats_are_archived_without_polling_battle_components(self):
        from tools.summarize_feedback_capture import summarize
        clock=[0.]
        with tempfile.TemporaryDirectory() as tmp,patch('time.monotonic',lambda:clock[0]):
            scope,events,reads,_=self.load(tmp,clock,seconds=90,tail_frames=1,post_seconds=60)
            clock[0]=1.;events['onBattleEnd']();scope['tick']()
            self.assertEqual(scope['TERMINAL_FRAMES'][0],1)
            full=scope['CAPTURE_SAMPLES'][0];reads[:]=[]
            clock[0]=55.;events['onBattleStatsReceived']({'winnerTeamId':1});scope['tick']()
            self.assertTrue(scope['ALIVE'][0]);self.assertEqual(reads,[])
            clock[0]=61.;scope['tick']()
            self.assertFalse(scope['ALIVE'][0]);self.assertEqual(scope['CAPTURE_SAMPLES'][0],full)
            receipt=json.loads((Path(tmp)/'paused-status.json').read_bytes())
            self.assertEqual(receipt['reason'],'post_battle_event_window_complete')
            (Path(tmp)/'read-only-watch-summary.json').write_text(json.dumps({'pause_receipt':receipt}))
            result=summarize(Path(tmp));self.assertEqual(result['events']['onBattleStatsReceived'],1)
            self.assertEqual(result['new_events_in_pause_receipt'],1)

    def test_event_callback_at_deadline_and_pause_during_listen(self):
        for pause in (True,False):
            clock=[0.]
            with tempfile.TemporaryDirectory() as tmp,patch('time.monotonic',lambda:clock[0]):
                scope,events,_,_=self.load(tmp,clock,seconds=90,tail_frames=1,post_seconds=60)
                clock[0]=1.;events['onBattleEnd']();scope['tick']()
                clock[0]=30. if pause else 61.
                if pause:(Path(tmp)/'pause.json').write_text('{}')
                events['onBattleStatsReceived'](1)
                self.assertFalse(scope['ALIVE'][0]);self.assertEqual(scope['FEEDBACK_COUNTS']['received'],1)

    def test_end_event_does_not_invent_port_return_for_rearming(self):
        clock=[0.]
        with tempfile.TemporaryDirectory() as tmp,patch('time.monotonic',lambda:clock[0]):
            scope,events,_,_=self.load(tmp,clock,tail_frames=1)
            clock[0]=1.;events['onBattleEnd']();scope['tick']()
            self.assertFalse(scope['RETURNED_TO_PORT'][0])
            scope['battle_quit']();self.assertTrue(scope['RETURNED_TO_PORT'][0])


if __name__=='__main__':unittest.main()
