"""Optional owned map components, exercised only with fake UI APIs."""
import copy
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

from tests import test_telemetry_probe as fixtures


class ProjectionMapProbeTests(unittest.TestCase):
    def fixture(self,directory,clock,*,enabled=True,missing_api=False,missing_component=False):
        config={'revision':1,'enable_projection_queries':True,'enable_fast_projection':True,
            'include_projection_map_positions':enabled,'capture_limits':{'id':'map-probe','wall_seconds':2,'samples':10}}
        (Path(directory)/'fields.json').write_text(json.dumps(config))
        reads=[];collections=[];deleted=[];created=[]
        class Entity(dict):
            def __getitem__(self,key):
                reads.append((self.id,key))
                return super().__getitem__(key)
        other=Entity(screenPosition=NS(position=NS(x=11.,y=12.)),mapPosition=NS(position=NS(x=.9,y=.8),yaw=1.))
        other.id=7;entities={7:other}
        def create():
            identity=100+len(created);e=Entity();e.id=identity;entities[identity]=e;created.append(identity);return identity
        def world(identity,p,yaw):entities[identity]['worldPosition']=p
        def screen(identity):
            p=dict.__getitem__(entities[identity],'worldPosition')
            entities[identity]['screenPosition']=NS(position=NS(x=960+p.x,y=540+p.z),behindCamera=False,
                extended=False,heightOffset=0.,useRealPosition=True)
        def map_position(identity):
            if missing_api:raise AttributeError('optional map API unavailable')
            if missing_component:return
            p=dict.__getitem__(entities[identity],'worldPosition')
            # Deliberately different width/height and a non-centred origin.
            entities[identity]['mapPosition']=NS(position=NS(x=(p.x+123.)/800.,y=(987.-p.z)/1200.),yaw=0.)
        def delete(identity,component):deleted.append((identity,component));entities[identity].pop(component,None)
        def collection(name):
            collections.append(name)
            return list(entities.values()) if name=='screenPosition' else []
        scope=fixtures.TelemetryProbeTests().load(directory,NS(isBattleStarted=lambda:True),
            NS(getEntityCollections=collection),NS(screenPosition='screenPosition',worldPosition='worldPosition',mapPosition='mapPosition'))
        scope['ui']=NS(createUiElement=create,addWorldPositionComponent=world,addScreenPositionComponent=screen,
            addMapPositionComponent=map_position,hasComponent=lambda identity,component:component in entities[identity],deleteComponent=delete)
        scope['utils'].getTimeFromGameStart=lambda:100.+clock[0]
        request={'capture_id':'map-probe','session':scope['SESSION'],'battle_serial':scope['BATTLE_SERIAL'][0],
            'source_sequence':scope['SEQUENCE'][0],'request_id':'map-one','expires_at_game_clock':101.,
            'points':[{'name':'p'+str(i),'position':{'x':x,'y':y,'z':z}} for i,(x,y,z) in enumerate(
                ((0.,0.,0.),(80.,0.,0.),(80.,0.,120.),(0.,0.,120.),(20.,5.,30.),(40.,10.,60.)))]}
        (Path(directory)/'projection-request.json').write_text(json.dumps(request))
        collections.clear();reads.clear()
        return NS(scope=scope,request=request,entities=entities,created=created,deleted=deleted,
                  collections=collections,reads=reads,config=config,clock=clock)

    def settle(self,f):
        self.assertEqual(f.scope['projection_snapshot'](fast=True)['state'],'waiting_for_ui_projection')
        f.clock[0]+=.05
        return f.scope['projection_snapshot'](fast=True)

    def test_same_owned_entity_world_screen_map_binding_and_rectangular_coordinates(self):
        clock=[0.]
        with tempfile.TemporaryDirectory() as tmp,patch('time.monotonic',lambda:clock[0]),\
             patch.dict(sys.modules,{'Math':NS(Vector3=lambda x,y,z:NS(x=x,y=y,z=z))}):
            f=self.fixture(tmp,clock);result=self.settle(f)
            self.assertEqual(result['state'],'projected_observations');self.assertEqual(len(result['points']),6)
            for expected,row,identity in zip(f.request['points'],result['points'],f.created):
                self.assertEqual(row['world_position_native'],expected['position'])
                m=row['map_position'];self.assertEqual(m['state'],'observed');self.assertEqual(m['ui_entity_id'],identity)
                self.assertEqual(row['ui_entity_id'],m['ui_entity_id'])
                self.assertTrue(m['same_entity_as_screen']);self.assertFalse(m['source_update_times_available'])
                self.assertAlmostEqual(m['position']['x'],(expected['position']['x']+123)/800)
                self.assertAlmostEqual(m['position']['y'],(987-expected['position']['z'])/1200)
                self.assertEqual(m['read_started_game_clock'],m['read_finished_game_clock'])
            self.assertEqual(f.collections,['screenPosition'])
            self.assertEqual({i for i,c in f.reads if c=='mapPosition'},set(f.created))
            self.assertNotIn((7,'mapPosition'),f.reads)
            self.assertTrue(result['map_projection']['may_display_minimap_elements'])
            self.assertFalse(result['map_projection']['minimap_visual_effect_live_verified'])

    def test_optional_map_failures_do_not_break_existing_screen_projection(self):
        for failure in ('api','component','nonfinite'):
            clock=[0.]
            with self.subTest(failure=failure),tempfile.TemporaryDirectory() as tmp,patch('time.monotonic',lambda:clock[0]),\
                 patch.dict(sys.modules,{'Math':NS(Vector3=lambda x,y,z:NS(x=x,y=y,z=z))}):
                f=self.fixture(tmp,clock,missing_api=failure=='api',missing_component=failure=='component')
                f.scope['projection_snapshot'](fast=True)
                if failure=='nonfinite':
                    for i in f.created:dict.__getitem__(f.entities[i],'mapPosition').position.x=float('nan')
                clock[0]=.05;result=f.scope['projection_snapshot'](fast=True)
                self.assertEqual(result['state'],'projected_observations')
                self.assertTrue(all(p['map_position']['state']=='unavailable' for p in result['points']))
                self.assertTrue(all(p['screen']['behindCamera'] is False for p in result['points']))
                self.assertTrue(f.scope['ALIVE'][0])

    def test_map_read_is_opt_in_and_adding_mid_request_waits_for_new_ui_update(self):
        clock=[0.]
        with tempfile.TemporaryDirectory() as tmp,patch('time.monotonic',lambda:clock[0]),\
             patch.dict(sys.modules,{'Math':NS(Vector3=lambda x,y,z:NS(x=x,y=y,z=z))}):
            f=self.fixture(tmp,clock,enabled=False);result=self.settle(f)
            self.assertTrue(all('map_position' not in p for p in result['points']))
            f.config.update(revision=2,include_projection_map_positions=True)
            (Path(tmp)/'fields.json').write_text(json.dumps(f.config));f.scope['refresh_field_config']()
            result=f.scope['projection_snapshot'](fast=True)
            self.assertEqual(result['state'],'projected_observations')
            self.assertTrue(all(p['map_position']['state']=='waiting_for_ui_map_position' for p in result['points']))
            clock[0]=.1;result=f.scope['projection_snapshot'](fast=True)
            self.assertTrue(all(p['map_position']['state']=='observed' for p in result['points']))

    def test_new_request_rebinds_map_points_and_foreign_request_cleans_only_owned_components(self):
        clock=[0.]
        with tempfile.TemporaryDirectory() as tmp,patch('time.monotonic',lambda:clock[0]),\
             patch.dict(sys.modules,{'Math':NS(Vector3=lambda x,y,z:NS(x=x,y=y,z=z))}):
            f=self.fixture(tmp,clock);first=self.settle(f);old=f.entities[7].copy()
            f.request['request_id']='map-two'
            for p in f.request['points']:p['position']['x']+=40.
            (Path(tmp)/'projection-request.json').write_text(json.dumps(f.request))
            second=self.settle(f)
            self.assertEqual(second['request_id'],'map-two');self.assertEqual(len(f.created),6)
            self.assertAlmostEqual(second['points'][0]['map_position']['position']['x']-first['points'][0]['map_position']['position']['x'],.05)
            f.request['capture_id']='foreign';(Path(tmp)/'projection-request.json').write_text(json.dumps(f.request))
            self.assertEqual(f.scope['projection_snapshot'](fast=True)['state'],'unavailable')
            self.assertEqual(f.entities[7],old)
            self.assertTrue(all(not f.entities[i] for i in f.created))
            self.assertTrue(all(i in f.created for i,c in f.deleted))
            self.assertTrue(all((i,'mapPosition') in f.deleted for i in f.created))

    def test_disabling_option_removes_owned_map_components_and_keeps_unowned_entity(self):
        clock=[0.]
        with tempfile.TemporaryDirectory() as tmp,patch('time.monotonic',lambda:clock[0]),\
             patch.dict(sys.modules,{'Math':NS(Vector3=lambda x,y,z:NS(x=x,y=y,z=z))}):
            f=self.fixture(tmp,clock);self.settle(f)
            f.config.update(revision=2,include_projection_map_positions=False)
            (Path(tmp)/'fields.json').write_text(json.dumps(f.config));f.scope['refresh_field_config']()
            self.assertTrue(all('mapPosition' not in f.entities[i] for i in f.created))
            self.assertIn('mapPosition',f.entities[7])
            result=self.settle(f)
            self.assertTrue(all('map_position' not in p for p in result['points']))

    def test_map_values_are_carried_by_existing_fast_packet_and_stop_with_capture(self):
        clock=[0.]
        with tempfile.TemporaryDirectory() as tmp,patch('time.monotonic',lambda:clock[0]),\
             patch.dict(sys.modules,{'Math':NS(Vector3=lambda x,y,z:NS(x=x,y=y,z=z))}):
            f=self.fixture(tmp,clock);self.settle(f)
            f.scope['fast_projection_tick'](100.05)
            packet=json.loads((Path(tmp)/'projection-snapshot.json').read_text())
            self.assertEqual(len(packet['projection']['points']),6)
            self.assertTrue(all(p['map_position']['state']=='observed' for p in packet['projection']['points']))
            before=(Path(tmp)/'projection-snapshot.json').read_bytes()
            clock[0]=2.;f.scope['tick']()
            self.assertFalse(f.scope['ALIVE'][0]);self.assertEqual((Path(tmp)/'projection-snapshot.json').read_bytes(),before)
            self.assertTrue(all('mapPosition' not in f.entities[i] for i in f.created))
            self.assertIn('mapPosition',f.entities[7])


if __name__=='__main__':unittest.main()
