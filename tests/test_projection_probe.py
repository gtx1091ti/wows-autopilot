import json,tempfile,unittest,sys
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch
import test_telemetry_probe as probe_tests

class ProjectionProbeTests(unittest.TestCase):
    def test_target_reference_reads_visible_target_in_one_callback_without_claiming_source_sync(self):
        class Entity(dict):pass
        target=Entity(screenPosition=NS(position=NS(x=5,y=6),behindCamera=False,heightOffset=3.,useRealPosition=False,extended=False),
            distance=NS(distanceToShip=10.,distanceToShipBW=333.,distanceToCamera=334.),mapPosition=NS(position=NS(x=.4,y=.5),yaw=.2))
        target.id=7
        camera=Entity(camera=NS(yaw=.1,frustumAngle=.14,isBinocular=True,isAnimating=False,isTactical=False,observing=False))
        stage=Entity(stage=NS(width=1920.,height=1080.,scale=2.))
        hub=NS(getEntityCollections=lambda name:[camera] if name=='camera' else [stage] if name=='stage' else [])
        ships=[NS(uiId=7,isAlive=lambda:True)]
        battle=NS(getAllShips=lambda:ships,getSelfPlayerShip=lambda:NS(getPosition=lambda:NS(x=1,y=0,z=2)))
        names=('screenPosition','distance','mapPosition','camera','stage')
        with tempfile.TemporaryDirectory() as directory:
            scope=probe_tests.TelemetryProbeTests().load(directory,battle,hub,NS(**{name:name for name in names}))
            result=scope['projection_target_reference'](7,{7:target})
            self.assertEqual(result['state'],'observed')
            self.assertEqual(result['screen']['position'],{'x':5.,'y':6.})
            self.assertEqual(result['read_started_game_clock'],result['read_finished_game_clock'])
            self.assertFalse(result['source_update_times_available'])
            ships[0].isAlive=lambda:1
            self.assertEqual(scope['projection_target_reference'](7,{7:target})['state'],'observed')
            ships[0].isAlive=lambda:0
            self.assertEqual(scope['projection_target_reference'](7,{7:target})['state'],'unavailable')
            ships.clear()
            self.assertEqual(scope['projection_target_reference'](7,{7:target})['state'],'unavailable')

    def test_owned_projection_waits_for_next_frame_and_cleans_up_expired_queries(self):
        class Entity(dict):pass
        entities={}
        def create():
            identity=100+len(entities);e=Entity();e.id=identity;entities[identity]=e;return identity
        def add_world(i,p,yaw):entities[i]['worldPosition']=p
        def add_screen(i):entities[i]['screenPosition']=NS(position=NS(x=10.,y=20.),behindCamera=False,heightOffset=0.,useRealPosition=True)
        api=NS(createUiElement=create,addWorldPositionComponent=add_world,addScreenPositionComponent=add_screen,
            hasComponent=lambda i,c:c in entities[i],deleteComponent=lambda i,c:entities[i].pop(c,None))
        with tempfile.TemporaryDirectory() as directory,patch.dict(sys.modules,{'Math':NS(Vector3=lambda x,y,z:NS(x=x,y=y,z=z))}):
            scope=probe_tests.TelemetryProbeTests().load(directory,data_hub=NS(getEntityCollections=lambda name:list(entities.values())),
                components=NS(screenPosition='screenPosition',worldPosition='worldPosition'))
            scope['ui']=api;scope['CAPTURE_LIMITS'][0]={'id':'projection-test'};scope['SEQUENCE'][0]=2
            request={'capture_id':'projection-test','session':scope['SESSION'],'battle_serial':0,'source_sequence':2,
                'request_id':'one','points':[{'name':'bow','position':{'x':1.,'y':2.,'z':3.}}]}
            path=Path(directory)/'projection-request.json';path.write_text(json.dumps(request))
            self.assertEqual(scope['projection_snapshot']()['state'],'waiting_for_ui_projection')
            scope['utils'].getTimeFromGameStart=lambda:100.01
            self.assertEqual(scope['projection_snapshot'](fast=True)['state'],'waiting_for_ui_projection')
            scope['utils'].getTimeFromGameStart=lambda:100.05
            fast=scope['projection_snapshot'](fast=True)
            self.assertEqual(fast['state'],'projected_observations')
            self.assertEqual(scope['SEQUENCE'][0],2)
            scope['SEQUENCE'][0]=3;r=scope['projection_snapshot']()
            self.assertEqual(r['points'][0]['screen']['position'],{'x':10.,'y':20.})
            self.assertEqual(len(entities),1)
            request['points'][0]['position']['y']=4.;path.write_text(json.dumps(request))
            self.assertEqual(scope['projection_snapshot']()['state'],'unavailable')
            self.assertFalse(entities[100])

            request['request_id']='two';path.write_text(json.dumps(request));scope['projection_snapshot']()
            self.assertEqual(len(entities),1)
            scope['SEQUENCE'][0]=20
            self.assertEqual(scope['projection_snapshot']()['state'],'unavailable')
            self.assertFalse(entities[100])

    def test_fast_projection_does_not_resample_full_battle_and_honors_pause(self):
        clock=[0.]
        with tempfile.TemporaryDirectory() as directory,patch('time.monotonic',lambda:clock[0]):
            p=Path(directory)/'fields.json';p.write_text(json.dumps({'revision':1,
                'enable_projection_queries':True,'enable_fast_projection':True,
                'capture_limits':{'id':'fast-test','wall_seconds':2,'samples':10}}))
            scope=probe_tests.TelemetryProbeTests().load(directory,NS(isBattleStarted=lambda:True))
            scope['utils'].getTimeFromGameStart=lambda:100+clock[0]
            full=(Path(directory)/'snapshot.json').read_bytes()
            clock[0]=.05;scope['tick']()
            projection=(Path(directory)/'projection-snapshot.json')
            self.assertEqual(json.loads(projection.read_text())['projection_tick'],1)
            clock[0]=.075;scope['tick']()
            self.assertEqual(json.loads(projection.read_text())['projection_tick'],1)
            clock[0]=.11;scope['tick']()
            self.assertEqual(json.loads(projection.read_text())['projection_tick'],2)
            self.assertEqual((Path(directory)/'snapshot.json').read_bytes(),full)
            self.assertEqual(scope['CAPTURE_SAMPLES'][0],1)
            previous=projection.read_bytes();(Path(directory)/'pause.json').write_text('{}')
            clock[0]=.2;scope['tick']()
            self.assertFalse(scope['ALIVE'][0]);self.assertEqual(projection.read_bytes(),previous)

    def test_static_lab_capture_has_explicit_300_second_bound_and_cannot_escalate_active_trial(self):
        clock=[0.]
        with tempfile.TemporaryDirectory() as directory,patch('time.monotonic',lambda:clock[0]):
            p=Path(directory)/'fields.json';p.write_text(json.dumps({'revision':1,'capture_limits':
                {'id':'lab','purpose':'static_aim_lab','wall_seconds':300,'samples':600}}))
            scope=probe_tests.TelemetryProbeTests().load(directory,NS(isBattleStarted=lambda:True))
            clock[0]=300.;scope['tick']();self.assertFalse(scope['ALIVE'][0])
        with tempfile.TemporaryDirectory() as directory:
            probe_tests.TelemetryProbeTests().configure_limit(directory)
            scope=probe_tests.TelemetryProbeTests().load(directory,NS(isBattleStarted=lambda:True))
            scope['configure_capture']({'id':'offline-trial','purpose':'static_aim_lab','wall_seconds':300,'samples':600})
            self.assertFalse(scope['ALIVE'][0])

    def test_moving_lab_fast_channel_stops_at_same_wall_deadline(self):
        clock=[0.]
        with tempfile.TemporaryDirectory() as directory,patch('time.monotonic',lambda:clock[0]):
            (Path(directory)/'fields.json').write_text(json.dumps({'revision':1,'enable_projection_queries':True,'enable_fast_projection':True,
                'capture_limits':{'id':'moving-lab','purpose':'moving_aim_lab','wall_seconds':300,'samples':600}}))
            scope=probe_tests.TelemetryProbeTests().load(directory,NS(isBattleStarted=lambda:True))
            scope['utils'].getTimeFromGameStart=lambda:100+clock[0]
            clock[0]=.1;scope['tick']();path=Path(directory)/'projection-snapshot.json';before=path.read_bytes()
            clock[0]=300.;scope['tick']()
            self.assertFalse(scope['ALIVE'][0]);self.assertEqual(path.read_bytes(),before)
