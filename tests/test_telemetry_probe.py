import json
import builtins
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch


class TelemetryProbeTests(unittest.TestCase):
    def test_ribbon_buffer_is_bounded_and_stops_with_capture(self):
        clock=[0.]
        with tempfile.TemporaryDirectory() as directory,patch('time.monotonic',lambda:clock[0]):
            self.configure_limit(directory)
            scope=self.load(directory,NS(isBattleStarted=lambda:True))
            for i in range(130):scope['ribbon_received'](17)
            self.assertEqual(len(scope['RIBBON_EVENTS']),128)
            self.assertEqual(scope['RIBBON_EVENTS'][-1]['ribbon_id'],17)
            self.assertEqual(scope['RIBBON_EVENTS'][0]['sequence'],3)
            clock[0]=2.;scope['ribbon_received'](15)
            self.assertFalse(scope['ALIVE'][0])
            self.assertEqual(scope['RIBBON_EVENTS'][-1]['sequence'],130)

    def test_capture_visible_enemy_wait_is_bounded_and_defers_full_collection(self):
        clock=[0.];ships=[]
        own=NS(teamId=1)
        with tempfile.TemporaryDirectory() as directory,patch('time.monotonic',lambda:clock[0]):
            self.configure_limit(directory)
            path=Path(directory)/'fields.json';config=json.loads(path.read_text())
            config['capture_limits'].update(start_when='visible_enemy',wait_wall_seconds=10)
            path.write_text(json.dumps(config))
            scope=self.load(directory,NS(isBattleStarted=lambda:True,getSelfPlayerShip=lambda:own,getAllShips=lambda:ships))
            self.assertFalse((Path(directory)/'snapshot.json').exists())
            self.assertIsNone(scope['CAPTURE_STARTED'][0])
            clock[0]=9.;ships.append(NS(teamId=2,uiId=9,isAlive=lambda:True))
            # The start condition alone does not perform a full snapshot.
            self.assertTrue(scope['capture_start_ready']())
            self.assertTrue(scope['start_capture']())
            self.assertEqual(scope['CAPTURE_STARTED'][0],9.)
            clock[0]=10.;self.assertFalse(scope['capture_expired']())
            clock[0]=11.;self.assertTrue(scope['capture_expired']())

    def test_capture_visible_enemy_wait_stops_on_frozen_clock_and_cannot_restart(self):
        clock=[0.]
        with tempfile.TemporaryDirectory() as directory,patch('time.monotonic',lambda:clock[0]):
            self.configure_limit(directory)
            path=Path(directory)/'fields.json';config=json.loads(path.read_text())
            config['capture_limits'].update(start_when='visible_enemy',wait_wall_seconds=10)
            path.write_text(json.dumps(config))
            scope=self.load(directory,NS(isBattleStarted=lambda:True))
            clock[0]=10.;scope['tick']()
            self.assertFalse(scope['ALIVE'][0])
            self.assertEqual(scope['CAPTURE_SAMPLES'][0],0)
            self.assertEqual(json.loads((Path(directory)/'paused-status.json').read_text())['reason'],'visible_enemy_wait_timeout')
            (Path(directory)/'pause.json').unlink()
            scope=self.load(directory,NS(isBattleStarted=lambda:True))
            self.assertFalse(scope['ALIVE'][0])

    def configure_limit(self,directory,seconds=2,samples=10,identity='offline-trial',revision=1):
        (Path(directory)/'fields.json').write_text(json.dumps({'revision':revision,
            'capture_limits':{'id':identity,'wall_seconds':seconds,'samples':samples}}))

    def test_capture_motion_batch_tracks_real_ticks_without_catch_up_or_cross_battle_rows(self):
        with tempfile.TemporaryDirectory() as directory,patch('time.monotonic',lambda:0.):
            self.configure_limit(directory)
            scope=self.load(directory,NS(isBattleStarted=lambda:True))
            ship=NS(getPosition=lambda:NS(x=1.,z=-2.))
            scope['battle'].getSelfPlayerShip=lambda:ship
            sample=scope['sample_own_motion'];take=scope['take_motion_batch']
            sample(0.)
            self.assertEqual(take()['rows'],[])
            scope['OWN_MOTION_ENABLED'][0]=True
            for hz in (65,60,30):
                scope['OWN_MOTION'].update(last=None,next=None)
                batches=[]
                for j in range(hz):
                    sample(j/hz)
                    if j==hz//2:batches.append(take())
                batches.append(take())
                self.assertEqual(sum(b['ticks'] for b in batches),hz)
                rows=[r for batch in batches for r in batch['rows']]
                self.assertEqual(len(rows),min(60,hz))
                self.assertEqual(len(set(r[0] for r in rows)),len(rows))
                self.assertTrue(all(r[1:]==[1.,-2.] for r in rows))
                if hz==30:self.assertGreater(sum(b['missed'] for b in batches),0)
            for j in range(130):sample(2+j/60.)
            self.assertEqual(len(take()['rows']),40)
            sample(10.)
            scope['reset_capture_state']()
            self.assertEqual(take()['rows'],[])
            self.assertFalse(scope['OWN_MOTION_ENABLED'][0])

    def test_wall_deadline_stops_even_when_game_clock_is_frozen(self):
        clock=[0.]
        with tempfile.TemporaryDirectory() as directory,patch('time.monotonic',lambda:clock[0]):
            self.configure_limit(directory)
            scope=self.load(directory,NS(isBattleStarted=lambda:True))
            snapshot=(Path(directory)/'snapshot.json').read_bytes()
            clock[0]=2.;scope['tick']()
            self.assertFalse(scope['ALIVE'][0])
            self.assertEqual((Path(directory)/'snapshot.json').read_bytes(),snapshot)
            status=json.loads((Path(directory)/'paused-status.json').read_text())
            self.assertEqual(status['reason'],'capture_limit_reached')
            self.assertTrue((Path(directory)/'pause.json').exists())

    def test_sample_cap_stops_without_extra_snapshot_and_survives_reload(self):
        with tempfile.TemporaryDirectory() as directory,patch('time.monotonic',lambda:0.):
            self.configure_limit(directory,samples=2)
            scope=self.load(directory,NS(isBattleStarted=lambda:True));scope['snapshot']()
            self.assertEqual(scope['CAPTURE_SAMPLES'][0],2);self.assertFalse(scope['ALIVE'][0])
            snapshot=(Path(directory)/'snapshot.json').read_bytes();scope['snapshot']()
            self.assertEqual((Path(directory)/'snapshot.json').read_bytes(),snapshot)
            # A module restart cannot silently repeat the same one-shot capture,
            # even if someone removed only the pause marker.
            (Path(directory)/'pause.json').unlink()
            reloaded=self.load(directory,NS(isBattleStarted=lambda:True))
            self.assertFalse(reloaded['ALIVE'][0]);self.assertEqual(reloaded['SEQUENCE'][0],0)
            self.assertTrue((Path(directory)/'pause.json').exists())

    def test_sampling_starts_in_battle_and_port_wait_does_not_collect(self):
        clock=[0.];active=[False]
        with tempfile.TemporaryDirectory() as directory,patch('time.monotonic',lambda:clock[0]):
            self.configure_limit(directory)
            scope=self.load(directory,NS(isBattleStarted=lambda:active[0]))
            self.assertFalse((Path(directory)/'snapshot.json').exists())
            clock[0]=100.;active[0]=True;scope['snapshot']()
            self.assertEqual(scope['CAPTURE_STARTED'][0],100.)
            self.assertEqual(scope['CAPTURE_SAMPLES'][0],1)

    def test_config_change_cannot_extend_or_remove_active_limits(self):
        clock=[0.]
        with tempfile.TemporaryDirectory() as directory,patch('time.monotonic',lambda:clock[0]):
            self.configure_limit(directory)
            scope=self.load(directory,NS(isBattleStarted=lambda:True))
            self.configure_limit(directory,seconds=90,samples=180,revision=2)
            scope['snapshot']();self.assertEqual(scope['CAPTURE_LIMITS'][0]['wall_seconds'],2)
            (Path(directory)/'fields.json').write_text(json.dumps({'revision':3}))
            clock[0]=2.;scope['snapshot']();self.assertFalse(scope['ALIVE'][0])

    def test_slow_collection_cannot_publish_a_frame_after_deadline(self):
        clock=[0.]
        def slow_ships():clock[0]=3.;return []
        with tempfile.TemporaryDirectory() as directory,patch('time.monotonic',lambda:clock[0]):
            self.configure_limit(directory)
            scope=self.load(directory,NS(isBattleStarted=lambda:True,getAllShips=slow_ships))
            self.assertFalse(scope['ALIVE'][0]);self.assertEqual(scope['CAPTURE_SAMPLES'][0],0)
            self.assertFalse((Path(directory)/'snapshot.json').exists())

    def test_invalid_limits_clock_reversal_and_battle_exit_stop_sampling(self):
        with tempfile.TemporaryDirectory() as directory:
            self.configure_limit(directory,seconds=91)
            scope=self.load(directory,NS(isBattleStarted=lambda:True))
            self.assertFalse(scope['ALIVE'][0]);self.assertFalse((Path(directory)/'snapshot.json').exists())
        for event in ('clock_reversal','battle_quit','battle_shown'):
            clock=[5.]
            with tempfile.TemporaryDirectory() as directory,patch('time.monotonic',lambda:clock[0]):
                self.configure_limit(directory);scope=self.load(directory,NS(isBattleStarted=lambda:True))
                if event=='clock_reversal':clock[0]=4.;scope['tick']()
                else:scope[event]()
                self.assertFalse(scope['ALIVE'][0]);self.assertTrue((Path(directory)/'pause.json').exists())

    def test_reload_command_does_not_renew_capture_budget(self):
        with tempfile.TemporaryDirectory() as directory,patch('time.monotonic',lambda:0.):
            self.configure_limit(directory);scope=self.load(directory,NS(isBattleStarted=lambda:True))
            (Path(directory)/'maintenance.json').write_text(json.dumps({'action':'reload_self'}))
            scope['LAST_TICK'][0]=-1;scope['tick']()
            self.assertFalse(scope['ALIVE'][0])
            self.assertEqual(json.loads((Path(directory)/'paused-status.json').read_text())['reason'],'reload_during_bounded_capture')

    def test_full_trial_never_exceeds_180_samples(self):
        clock=[0.]
        with tempfile.TemporaryDirectory() as directory,patch('time.monotonic',lambda:clock[0]):
            self.configure_limit(directory,seconds=90,samples=180)
            scope=self.load(directory,NS(isBattleStarted=lambda:True))
            scope['utils'].getTimeFromGameStart=lambda:100+clock[0]
            for sample in range(1,181):
                clock[0]=sample*.5;scope['tick']()
            self.assertEqual(scope['CAPTURE_SAMPLES'][0],180)
            self.assertEqual(scope['SEQUENCE'][0],180)
            self.assertFalse(scope['ALIVE'][0])
            status=json.loads((Path(directory)/'paused-status.json').read_text())
            self.assertEqual(status['captured_samples'],180)

    def test_port_progress_is_opt_in_and_reads_only_own_account_and_shared_loot_entity(self):
        class Entity(dict):pass
        account=Entity(accountSimple=NS(dbId=123,isSelfPlayer=True),accountStatus=NS(inBattle=False,online=True),accountRealm=NS(realm='fixture'))
        account.id=10
        loot=Entity(lootboxConfigComponent=NS(prices=[2000,12500,37000],maxBought=3),
                    lootboxStorageComponent=NS(lootExp=3240,boughtToday=0,dropAt=1800000000,inStorage=99))
        loot.id=20
        names=('accountSimple','accountStatus','accountRealm','lootboxConfigComponent','lootboxStorageComponent')
        calls=[]
        def collection(name):
            calls.append(name)
            return [account] if name=='accountSelf' else [loot] if name=='lootboxConfigComponent' else []
        with tempfile.TemporaryDirectory() as directory:
            scope=self.load(directory,NS(isBattleStarted=lambda:False),NS(getEntityCollections=collection,getSingleEntity=lambda name:None),NS(**{name:name for name in names}))
            self.assertNotIn('accountSelf',calls)
            (Path(directory)/'fields.json').write_text(json.dumps({'revision':1,'include_port_progress':True}))
            scope['snapshot']()
            data=json.loads((Path(directory)/'snapshot.json').read_text())['port_progress']
            self.assertEqual(data['storage']['lootExp'],3240);self.assertEqual(data['config']['prices'],[2000,12500,37000])
            self.assertEqual(data['lootbox_ui_entity_id'],20);self.assertEqual(data['account']['dbId'],123)

    def test_persistent_pause_skips_sampling_and_registration(self):
        with tempfile.TemporaryDirectory() as directory:
            (Path(directory)/'pause.json').write_text('{}')
            scope=self.load(directory)
            self.assertFalse(scope['ALIVE'][0]);self.assertIsNone(scope['HANDLE'])
            self.assertEqual(scope['SEQUENCE'][0],0)
            self.assertFalse((Path(directory)/'snapshot.json').exists())
            self.assertFalse((Path(directory)/'trace.jsonl').exists())
            status=json.loads((Path(directory)/'paused-status.json').read_text())
            self.assertEqual(status['state'],'paused')
            self.assertFalse(status['sampling_callback_registered'])
            scope['tick']()
            self.assertEqual(scope['SEQUENCE'][0],0)

    def load(self, directory, battle=None, data_hub=None, components=None, *, callbacks=None, events=None):
        callbacks = callbacks or NS(perTick=lambda fn: 1, cancel=lambda handle: None)
        events = events or NS(onBattleShown=lambda fn: None, onBattleQuit=lambda fn: None, cancel=lambda fn: None)
        utils = NS(getModDir=lambda: directory, getGameVersion=lambda: 'test',
                   isFile=lambda path: Path(path).is_file(),
                   getTimeFromGameStart=lambda: 100, timeNowUTC=lambda: 'test-time',
                   jsonEncode=json.dumps, jsonDecode=json.loads, logInfo=lambda text: None)
        scope = dict(utils=utils, callbacks=callbacks, events=events, unicode=str, long=int,
                     battle=battle or NS(), dataHub=data_hub or NS(getSingleEntity=lambda name: None),
                     ui=NS(), constants=NS(UiComponents=components or NS()))
        # Exact whitelist reported by the real ModsAPI loader during the trial.
        allowed={'xml','copy','struct','Keys','Math','datetime','re','math','time','array','SpatialUI'}
        def restricted_import(name,*args,**kwargs):
            if name.split('.')[0] not in allowed:raise ImportError('module not allowed by ModsAPI: '+name)
            return builtins.__import__(name,*args,**kwargs)
        scope['__builtins__']=dict(vars(builtins),__import__=restricted_import)
        source = Path(__file__).resolve().parents[1] / 'sandbox/TelemetryProbe/Main.py'
        exec(compile(source.read_bytes(), str(source), 'exec'), scope)
        return scope

    def test_missing_interfaces_report_unavailable_without_fabricated_ship(self):
        with tempfile.TemporaryDirectory() as directory:
            self.load(directory)
            value = json.loads((Path(directory)/'snapshot.json').read_text())
            self.assertIsNone(value['own_ship'])
            self.assertFalse(value['api_available']['getSelfPlayerShip'])
            self.assertEqual(value['visible_ships'], [])

    def test_documented_health_is_serialized_but_private_name_is_not(self):
        health = NS(health=76100,maxHealth=76100,regenerationHealth=0,regenPerUsage=1000,
                    regenNum=4,regenWorkTime=28,regenWorkTimeLeft=0)
        ship = NS(uiId=10,teamId=1,isPlayer=True,subtype='Battleship',isBot=False,
                  playerName='DO_NOT_EXPORT_NAME',isAlive=lambda:True,getHealthData=lambda:health,
                  getConsumablesState=lambda:[NS(icon='hydro',num=2,currentState=2,endTime=120)],
                  getArtilleryModulesState=lambda:[],getTorpedoesModulesState=lambda:[])
        with tempfile.TemporaryDirectory() as directory:
            self.load(directory,NS(getSelfPlayerShip=lambda:ship,getAllShips=lambda:[ship]))
            raw=(Path(directory)/'snapshot.json').read_text()
            self.assertNotIn('DO_NOT_EXPORT_NAME',raw)
            value=json.loads(raw)
            self.assertEqual(value['own_ship']['health']['health'],76100)
            self.assertEqual(value['own_ship']['consumables'][0]['num'],2)

    def test_sampler_is_throttled_and_unload_disables_it(self):
        with tempfile.TemporaryDirectory() as directory:
            scope=self.load(directory)
            scope['tick']()
            self.assertEqual(scope['SEQUENCE'][0],1)
            scope['onDel']()
            scope['LAST_TICK'][0]=-1
            scope['tick']()
            self.assertEqual(scope['SEQUENCE'][0],1)

    def test_fire_control_ids_and_vectors_do_not_imply_reload_ready(self):
        vector=NS(x=1,y=2,z=3)
        battle=NS(getSelectedAmmoId=lambda kind:100+kind,getAmmoParams=lambda identity:NS(id=identity,bulletSpeed=835),
                  getSelfHoopRanging=lambda:NS(isReady=True,gunPos=vector,gunDir=vector,hitPos=vector),
                  getAmmoModifiers=lambda:NS(artilleryKruppMultiplier=1,GMPenetrationCoeffHE=1.25))
        with tempfile.TemporaryDirectory() as directory:
            scope=self.load(directory,battle);result=scope['fire_control_snapshot']()
            self.assertEqual(result['selected_ammo_ids'],{'main':100,'torpedoes':102})
            self.assertEqual(result['hoop']['gunPos'],{'x':1.,'y':2.,'z':3.})
            self.assertTrue(result['hoop']['isReady'])
            self.assertFalse(result['reload_readiness_verified'])

    def test_normal_sampling_omits_discovery_metadata_and_duplicate_trace(self):
        with tempfile.TemporaryDirectory() as directory:
            self.load(directory)
            frame=json.loads((Path(directory)/'snapshot.json').read_text())
            self.assertNotIn('component_shapes',frame)
            self.assertFalse(frame['probe_sampling']['diagnostics_enabled'])
            self.assertFalse((Path(directory)/'trace.jsonl').exists())

    def test_diagnostics_and_trace_require_explicit_bounded_configuration(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'fields.json'
            path.write_text(json.dumps({'revision':1,'include_diagnostics':True,'trace_limit':1}))
            scope=self.load(directory)
            frame=json.loads((Path(directory)/'snapshot.json').read_text())
            self.assertIn('component_shapes',frame)
            trace=Path(directory)/'trace.jsonl';before=trace.read_bytes()
            scope['snapshot']()
            self.assertEqual(trace.read_bytes(),before)
            path.write_text(json.dumps({'revision':2,'trace_limit':99999}))
            scope['snapshot']()
            self.assertFalse(scope['DIAGNOSTICS'][0]);self.assertEqual(scope['TRACE_LIMIT'],0)

    def test_entity_cache_is_per_snapshot_and_binding_changes_are_observed(self):
        from collections import Counter
        counts=Counter();linked_ship=NS(id=100)
        avatar=NS(id=7,teamId=1,ship=NS(ref={'ship':linked_ship}))
        class Entity(dict):id=7
        entity=Entity(avatar=avatar)
        def collection(name):
            counts[name]+=1
            return [entity] if name=='avatar' else []
        hub=NS(getEntityCollections=collection,getSingleEntity=lambda name:None)
        with tempfile.TemporaryDirectory() as directory:
            scope=self.load(directory,data_hub=hub,components=NS(avatar='avatar',ship='ship'))
            self.assertEqual(counts['avatar'],1)
            self.assertEqual(scope['ship_parameter_binding'](7)['parameter_id'],100)
            linked_ship.id=200
            scope['snapshot']()
            self.assertEqual(counts['avatar'],2)
            self.assertEqual(scope['ship_parameter_binding'](7)['parameter_id'],200)
            hub.getEntityCollections=lambda name:[]
            scope['snapshot']()
            self.assertIn('unavailable',scope['ship_parameter_binding'](7))

    def test_health_is_shared_within_frame_and_refreshed_next_frame(self):
        calls=[];hp=[100]
        def health():calls.append(hp[0]);return NS(health=hp[0],maxHealth=100)
        ship=NS(uiId=10,teamId=1,isPlayer=True,subtype='Battleship',isBot=False,
                isAlive=lambda:True,getHealthData=health,getPosition=lambda:None)
        with tempfile.TemporaryDirectory() as directory:
            scope=self.load(directory,NS(getSelfPlayerShip=lambda:ship,getAllShips=lambda:[ship]))
            self.assertEqual(calls,[100])
            hp[0]=50;scope['snapshot']()
            result=json.loads((Path(directory)/'snapshot.json').read_text())
            self.assertEqual(calls,[100,50])
            self.assertEqual(result['own_ship']['health']['health'],50)
            self.assertEqual(result['visible_ships'][0]['health']['health'],50)

    def test_transient_collection_failure_is_retried_next_snapshot(self):
        calls=[];fail=[True]
        def collection(name):
            if name=='avatar':
                calls.append(name)
                if fail[0]:raise RuntimeError('temporary unavailable')
            return []
        hub=NS(getEntityCollections=collection,getSingleEntity=lambda name:None)
        with tempfile.TemporaryDirectory() as directory:
            scope=self.load(directory,data_hub=hub)
            self.assertEqual(len(calls),1)
            fail[0]=False;scope['snapshot']()
            self.assertEqual(len(calls),2)
            self.assertEqual(scope['entity_collection']('avatar'),[])

    def test_diagnostic_configuration_does_not_override_persistent_pause(self):
        with tempfile.TemporaryDirectory() as directory:
            (Path(directory)/'pause.json').write_text('{}')
            (Path(directory)/'fields.json').write_text(json.dumps({'revision':1,'include_diagnostics':True,'trace_limit':240}))
            scope=self.load(directory)
            self.assertEqual(scope['SEQUENCE'][0],0)
            self.assertIsNone(scope['HANDLE'])
            self.assertFalse((Path(directory)/'snapshot.json').exists())
