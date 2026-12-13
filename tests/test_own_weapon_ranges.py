import copy
from dataclasses import replace
from datetime import datetime,timezone
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace as NS
import unittest

from tests import test_telemetry_probe as probe_fixtures
from tests import test_consumable_training_execution as frame_fixtures
from wows_autopilot.own_weapon_ranges import decode_own_weapon_ranges
from wows_autopilot.world_state import WorldBuilder


class Entity(dict):
    def __init__(self, identity, **components):
        super().__init__(components);self.id=identity


class UnreadableValue:
    def __init__(self,owner):self.ownerID=owner
    @property
    def currentValue(self):raise AssertionError('non-own/non-whitelist value accessed')


class OwnRangeProbeTests(unittest.TestCase):
    def fixture(self,folder):
        scope=probe_fixtures.TelemetryProbeTests().load(folder)
        scope['utils'].getGameVersion=lambda:'15,11,0,13699633'
        scope['constants'].UiComponents=NS(parameter='parameter',minimapRange='minimapRange',circle='circle')
        scope['CAPTURE_LIMITS'][0]={'id':'range-test'}
        scope['SEQUENCE'][0]=7
        rows=[Entity(21,parameter=NS(ownerID=10,id='artilleryMaxDist',currentValue=19.806),
            minimapRange=NS(parameterKey='artilleryMaxDist'),circle=NS(radius=19.806/.03*.002)),
            Entity(22,parameter=NS(ownerID=10,id='atbaMaxDist',currentValue=12.5),
            minimapRange=NS(parameterKey='atbaMaxDist'),circle=NS(radius=12.5/.03*.002))]
        calls=[]
        def collection(name):calls.append(name);return rows
        scope['dataHub']=NS(getEntityCollections=collection)
        return scope,rows,calls

    def test_same_entity_values_published_only_for_own_and_whitelisted_keys(self):
        with tempfile.TemporaryDirectory() as tmp:
            scope,rows,calls=self.fixture(tmp)
            # Foreign row has neither readable range key nor circle. Own unrelated
            # row has a readable key but no readable value or circle.
            rows.extend([Entity(30,parameter=UnreadableValue(99)),
                Entity(31,parameter=UnreadableValue(10),minimapRange=NS(parameterKey='visibilityDist'))])
            result=scope['own_weapon_ranges_snapshot'](10,4074714928)
            self.assertEqual(result['state'],'observed');self.assertTrue(result['collection_complete'])
            self.assertEqual(len(result['rows']),2);self.assertEqual(calls,['minimapRange'])
            self.assertEqual(result['source_frame'],7);self.assertEqual(result['own_ui_id'],10)
            self.assertEqual(result['rows'][0]['current_value'],19.806)
            self.assertFalse(result['source_update_times_available'])

    def test_collection_bound_is_checked_before_reading_any_entity(self):
        with tempfile.TemporaryDirectory() as tmp:
            scope,rows,_=self.fixture(tmp);rows[:]=[object()]*513
            result=scope['own_weapon_ranges_snapshot'](10,4074714928)
            self.assertEqual(result['state'],'unavailable');self.assertFalse(result['collection_complete'])
            self.assertEqual(result['rows'],[]);self.assertIn('exceeds',result['reason'])

    def test_missing_component_does_not_publish_a_complete_partial_collection(self):
        with tempfile.TemporaryDirectory() as tmp:
            scope,rows,_=self.fixture(tmp);rows[1].pop('circle')
            result=scope['own_weapon_ranges_snapshot'](10,4074714928)
            self.assertEqual(result['state'],'unavailable');self.assertFalse(result['collection_complete'])

    def test_describe_ship_requests_ranges_only_in_the_own_branch(self):
        with tempfile.TemporaryDirectory() as tmp:
            scope,_,calls=self.fixture(tmp)
            scope['FRAME_SHIP_DATA'][10]={'uiId':10,'parameter_binding':{'parameter_id':4074714928}}
            ship=NS(uiId=10)
            self.assertNotIn('weapon_ranges',scope['describe_ship'](ship));self.assertEqual(calls,[])
            own=scope['describe_ship'](ship,True)
            self.assertEqual(own['weapon_ranges']['state'],'observed');self.assertEqual(calls,['minimapRange'])
            self.assertNotIn('weapon_ranges',scope['describe_ship'](ship))


class OwnRangeDecoderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):frame_fixtures.ConsumableTrainingExecutionTests.setUpClass()

    def fixture(self):
        helper=frame_fixtures.ConsumableTrainingExecutionTests()
        frame=copy.deepcopy(helper.saved[534]);frame.update(sequence=7,game_clock=100.)
        frame['probe_sampling']={'capture_limits':{'id':'range-test'}}
        world=helper.world(frame)
        world=replace(world,native_unit_km=.03)
        own=frame['own_ship'];scale=.002
        own['weapon_ranges']={'schema':1,'state':'observed','capture_id':'range-test',
            'session':world.source_session,'battle_serial':world.battle_serial,'source_frame':world.sequence,
            'game_version':frame['game_version'],'own_ui_id':world.own_id,'own_parameter_id':4074714928,
            'read_started_game_clock':100.,'read_finished_game_clock':100.,'collection_complete':True,
            'rows':[{'ui_entity_id':500+index,'owner_id':world.own_id,'parameter_key':key,'parameter_id':key,
                'current_value':km,'circle_radius':km/.03*scale} for index,(key,km) in enumerate(
                    (('artilleryMaxDist',19.806),('atbaMaxDist',12.5),('torpedoMaxDist',13.5)))]}
        frame['minimap_length_conversion']={'source':'ui.getLengthOnMiniMap','samples':[
            {'world_length_native':length,'minimap_length':length*scale} for length in (50.,100.,200.)]}
        return world,frame

    def test_actual_effective_values_recovered_without_assuming_circle_units(self):
        world,frame=self.fixture();result=decode_own_weapon_ranges(world,frame,100.)
        self.assertEqual(result['state'],'decoded_own_weapon_ranges')
        self.assertEqual((result['main_range_km'],result['secondary_range_km'],result['torpedo_range_km']),(19.806,12.5,13.5))
        self.assertFalse(result['weapon_release_authorized'])
        for row in result['ranges'].values():self.assertTrue(row['units_verified_by_same_frame_crosscheck'])
        # Changing the underlying screen/normalized scale together changes no km.
        for row in frame['own_ship']['weapon_ranges']['rows']:row['circle_radius']*=100
        for sample in frame['minimap_length_conversion']['samples']:sample['minimap_length']*=100
        self.assertAlmostEqual(decode_own_weapon_ranges(world,frame,100.)['main_range_km'],19.806)

    def test_missing_or_duplicate_main_never_uses_other_weapon_as_main(self):
        for mutation in ('missing','duplicate','owner','key','units'):
            world,frame=self.fixture();rows=frame['own_ship']['weapon_ranges']['rows']
            if mutation=='missing':rows.pop(0)
            elif mutation=='duplicate':rows.append(dict(rows[0],ui_entity_id=999))
            elif mutation=='owner':rows[0]['owner_id']+=1
            elif mutation=='key':rows[0]['parameter_id']='atbaMaxDist'
            else:rows[0]['current_value']*=1000
            with self.subTest(mutation=mutation):
                result=decode_own_weapon_ranges(world,frame,100.)
                self.assertIsNone(result['main_range_km']);self.assertEqual(result['secondary_range_km'],12.5)

    def test_binding_build_owner_camera_and_self_vehicle_must_be_current(self):
        for mutation in ('capture','source','build','own','camera','self','incomplete','same_entity'):
            world,frame=self.fixture();payload=frame['own_ship']['weapon_ranges']
            if mutation=='capture':payload['capture_id']='other'
            elif mutation=='source':payload['source_frame']=6
            elif mutation=='build':frame['game_version']='15,11,0,999'
            elif mutation=='own':payload['own_ui_id']+=1
            elif mutation=='camera':frame['components']['global']['camera'][0]['data']['observing']=True
            elif mutation=='self':frame['components']['global']['selfVehicle'][0]['entity_id']+=1
            elif mutation=='incomplete':payload['collection_complete']=False
            else:payload['rows'][1]['ui_entity_id']=payload['rows'][0]['ui_entity_id']
            with self.subTest(mutation=mutation):
                result=decode_own_weapon_ranges(world,frame,100.)
                self.assertIsNone(result['main_range_km']);self.assertEqual(result['state'],'own_weapon_ranges_unavailable')

    def test_missing_or_nonlinear_length_scale_and_native_unit_are_rejected(self):
        for mutation in ('missing','nonlinear','duplicate','unit'):
            world,frame=self.fixture()
            if mutation=='missing':frame.pop('minimap_length_conversion')
            elif mutation=='nonlinear':frame['minimap_length_conversion']['samples'][0]['minimap_length']*=2
            elif mutation=='duplicate':frame['minimap_length_conversion']['samples'][0]=frame['minimap_length_conversion']['samples'][1]
            else:world=replace(world,native_unit_km=None)
            with self.subTest(mutation=mutation):self.assertIsNone(decode_own_weapon_ranges(world,frame,100.)['main_range_km'])

    def test_old_future_or_slow_read_cannot_widen_range(self):
        for now,start,finish in ((100.751,100.,100.),(99.9,100.,100.),(100.2,100.,100.2),(100.,99.,100.),(100.,100.,100.1)):
            world,frame=self.fixture();frame['own_ship']['weapon_ranges'].update(
                read_started_game_clock=start,read_finished_game_clock=finish)
            with self.subTest(now=now,start=start,finish=finish):
                self.assertIsNone(decode_own_weapon_ranges(world,frame,now)['main_range_km'])

    def test_archived_175037_secondary_display_quantization_passes_conservatively(self):
        root=Path(__file__).resolve().parents[1]
        path=root/'evidence/telemetry/trials/director-training-20261205T175037Z/director-frames.jsonl'
        with path.open(encoding='utf8') as stream:
            frame=next(json.loads(line) for line in stream if 'weapon_ranges' in line)
        now=datetime.fromisoformat(frame['utc']).replace(tzinfo=timezone.utc)
        world=WorldBuilder().build(frame,now)
        result=decode_own_weapon_ranges(world,frame,world.game_clock)
        self.assertEqual(result['main_range_km'],19.8)
        self.assertEqual(result['secondary_range_km'],12.5)
        row=result['ranges']['secondary']
        self.assertAlmostEqual(row['circle_derived_km'],12.549600654512644,places=5)
        self.assertEqual(row['current_value'],12.5)
        self.assertEqual(row['consistency'],'one_decimal_ui_quantization')
        self.assertTrue(row['ui_quantization_consistent'])
        self.assertEqual(row['range_selection'],'minimum_of_parameter_and_circle_derived_km')
        self.assertEqual(row['quantization_rule']['step_km'],.1)
        self.assertFalse(result['weapon_release_authorized'])

    def test_quantization_does_not_broaden_general_numeric_or_unit_tolerance(self):
        for current,circle in ((12.5,12.5501),(12.54,12.589),(12.5,12500.),(12.5,.0125),(12.5,12.55)):
            world,frame=self.fixture();row=frame['own_ship']['weapon_ranges']['rows'][1]
            row.update(current_value=current,circle_radius=circle/.03*.002)
            with self.subTest(current=current,circle=circle):
                self.assertIsNone(decode_own_weapon_ranges(world,frame,100.)['secondary_range_km'])

    def test_circle_below_display_selects_smaller_actual_envelope(self):
        world,frame=self.fixture();row=frame['own_ship']['weapon_ranges']['rows'][1]
        row.update(current_value=12.5,circle_radius=12.451/.03*.002)
        result=decode_own_weapon_ranges(world,frame,100.)
        self.assertAlmostEqual(result['secondary_range_km'],12.451)
        self.assertLess(result['secondary_range_km'],12.5)
        self.assertEqual(result['ranges']['secondary']['current_value'],12.5)

    def test_ui_quantization_rule_is_present_in_versioned_local_source(self):
        root=Path(__file__).resolve().parents[1]
        source=(root/'assets/ui/13699633/gui/unbound2/pc/battle/minimap/markers/base_marker.unbound').read_text(encoding='utf8')
        self.assertIn('rangeEntity.parameter.currentValue',source)
        self.assertIn('formatFloatingPoint(round(rangeCurrentValue * 10) / 10, 1)',source)


if __name__=='__main__':unittest.main()
