"""Owned-point affine calibration, synthetic correspondences only; no input."""
import copy
from math import cos, sin
from types import SimpleNamespace as NS
import unittest

from wows_autopilot.map_projection_calibration import MapProjectionCalibrator, fit_owned_map_projection
from wows_autopilot.projection_geometry import calibration_points


class MapProjectionCalibrationTests(unittest.TestCase):
    def fixture(self, *, width=48., height=36., origin=(120.,-70.)):
        unit=.03
        own_native=(origin[0]+.1*width/unit,origin[1]+.1*height/unit)
        own=NS(own=True,entity_id=10,native_xz=own_native,map_xy=(.6,.4))
        world=NS(source_session='map-test',battle_serial=1,sequence=10,game_clock=100.,age_seconds=.02,
                 own_id=10,native_unit_km=unit,map_name='IDS_SPACES/SYNTHETIC_RECTANGLE',ships=[own])
        frame={'schema':2,'session':'map-test','battle_serial':1,'sequence':10,'game_clock':100.,
            'battle_started':True,'game_version':'15,11,0,13699633',
            'probe_sampling':{'capture_limits':{'id':'map-capture'}},
            'world_units':{'native_unit_meters':30.},'own_ship':{'uiId':10,'parameter_binding':{'parameter_id':4074714928}},
            'components':{'global':{'battleInfo':[{'data':{'mapName':world.map_name,'scenario':'ST_Test'}}],
                'mapBorder':[{'data':{'ratio':1.,'relativeMargin':{'x':.9,'y':-.2}}}]}}}
        center=(origin[0]+.15*width/unit,0.,origin[1]-.2*height/unit)
        points=calibration_points(center)
        request={'capture_id':'map-capture','session':'map-test','battle_serial':1,'source_sequence':10,
                 'request_id':'owned-map-request','expires_at_game_clock':100.9,
                 'points':[{'name':name,'position':dict(zip(('x','y','z'),p))} for name,p in points.items()]}
        return NS(world=world,frame=frame,request=request,width=width,height=height,origin=origin,unit=unit)

    def packet(self, f, tick=1, *, stamp=None, width=None, height=None, shift=(0.,0.)):
        stamp=100.08+(tick-1)*.05 if stamp is None else stamp
        width=f.width if width is None else width
        height=f.height if height is None else height
        rows=[]
        for index,p in enumerate(f.request['points']):
            native=p['position']
            rows.append({'name':p['name'],'world_position_native':copy.deepcopy(native),'ui_entity_id':900+index,
                'screen':{'behindCamera':True,'position':{'x':-100.,'y':-100.}},
                'map_position':{'state':'observed','position':{
                    'x':.5+(native['x']-f.origin[0])*f.unit/width+shift[0],
                    'y':.5-(native['z']-f.origin[1])*f.unit/height+shift[1]},
                    'ui_entity_id':900+index,'read_started_game_clock':stamp+.002,
                    'read_finished_game_clock':stamp+.004,'same_entity_as_screen':True,
                    'source_update_times_available':False}})
        return {'capture_id':'map-capture','session':'map-test','battle_serial':1,'source_frame':10,
            'projection_tick':tick,'game_clock':stamp,'own_weapon':{'game_version':'15,11,0,13699633'},
            'projection':{'state':'projected_observations','owned_ui_only':True,
                'source_sequence':10,'projection_sequence':10,'request_id':f.request['request_id'],
                'projection_game_clock':stamp+.001,'points':rows}}

    def fit(self,f,packet=None,now=None):
        packet=packet or self.packet(f)
        now=packet['game_clock']+.02 if now is None else now
        return fit_owned_map_projection(packet,f.world,f.frame,capture_id='map-capture',now_game=now,expected_request=f.request)

    def observe(self,c,f,tick,**kwargs):
        packet=self.packet(f,tick,**kwargs)
        return c.observe(packet,f.world,f.frame,now_game=packet['game_clock']+.02,expected_request=f.request)

    def test_rectangular_axes_and_nonzero_origin_fit_without_ratio(self):
        f=self.fixture()
        before=copy.deepcopy(f.frame)
        result=self.fit(f)
        self.assertEqual(result['state'],'candidate',result)
        self.assertFalse(result['verified'])
        self.assertAlmostEqual(result['width_km'],48.,places=8)
        self.assertAlmostEqual(result['height_km'],36.,places=8)
        self.assertAlmostEqual(result['origin_native']['x'],120.,places=7)
        self.assertAlmostEqual(result['origin_native']['z'],-70.,places=7)
        self.assertAlmostEqual(result['origin_native_km']['x'],3.6,places=8)
        self.assertFalse(result['uses_map_border_ratio'])
        self.assertFalse(result['assumes_square_map'])
        self.assertEqual(f.frame,before)
        self.assertEqual(f.world.game_clock,100.)

    def test_three_distinct_fresh_packets_are_required_and_same_request_is_allowed(self):
        f=self.fixture();c=MapProjectionCalibrator('map-capture')
        self.assertEqual(self.observe(c,f,1)['state'],'candidate')
        self.assertEqual(self.observe(c,f,2)['state'],'candidate')
        result=self.observe(c,f,3)
        self.assertEqual(result['state'],'verified',result)
        self.assertEqual(result['consistent_packets'],3)
        self.assertEqual([p['projection_tick'] for p in result['source_packets']],[1,2,3])
        self.assertEqual(result['map_key'],['map-test',1,'15,11,0,13699633',f.world.map_name,'ST_Test'])
        self.assertFalse(result['source_update_times_available'])
        self.assertFalse(result['weapon_release_authorized'])
        self.assertEqual(result['gameplay_inputs'],0)

    def test_duplicate_and_out_of_order_ticks_do_not_earn_more_evidence(self):
        f=self.fixture();c=MapProjectionCalibrator('map-capture')
        first=self.observe(c,f,1)
        duplicate=self.observe(c,f,1)
        self.assertTrue(duplicate['duplicate_packet'])
        self.assertEqual(duplicate['consistent_packets'],first['consistent_packets'])
        self.observe(c,f,2)
        late=self.observe(c,f,1)
        self.assertEqual(late['state'],'unavailable')
        self.assertEqual(self.observe(c,f,3)['consistent_packets'],1)

    def test_same_tick_changed_content_and_new_tick_old_read_are_rejected(self):
        f=self.fixture();c=MapProjectionCalibrator('map-capture')
        self.observe(c,f,1)
        changed=self.observe(c,f,1,shift=(1e-6,0.))
        self.assertEqual(changed['state'],'unavailable')
        self.assertIn('same tick',changed['reason'])
        c=MapProjectionCalibrator('map-capture');self.observe(c,f,1)
        stale=self.observe(c,f,2,stamp=100.08)
        self.assertEqual(stale['state'],'unavailable')
        self.assertIn('newer map read',stale['reason'])

    def test_verified_geometry_is_not_retimed_by_duplicate_packets(self):
        f=self.fixture();c=MapProjectionCalibrator('map-capture')
        for tick in (1,2,3):result=self.observe(c,f,tick)
        duplicate=self.observe(c,f,3)
        self.assertEqual(duplicate['calibrated_at'],result['calibrated_at'])
        self.assertEqual(duplicate['source_packets'],result['source_packets'])
        newer=self.observe(c,f,4)
        self.assertEqual(newer['calibrated_at'],result['calibrated_at'])
        self.assertEqual(newer['observed_at'],result['observed_at'])
        self.assertEqual(newer['latest_consistency_check']['projection_tick'],4)

    def test_warmup_inconsistency_resets_before_new_agreement(self):
        f=self.fixture();c=MapProjectionCalibrator('map-capture')
        self.observe(c,f,1);self.observe(c,f,2)
        self.assertEqual(self.observe(c,f,3,width=48.24)['consistent_packets'],1)
        self.assertEqual(self.observe(c,f,4,width=48.24)['state'],'candidate')
        result=self.observe(c,f,5,width=48.24)
        self.assertTrue(result['verified'])
        self.assertAlmostEqual(result['width_km'],48.24,places=7)

    def test_later_geometry_contradiction_invalidates_verified_calibration(self):
        f=self.fixture();c=MapProjectionCalibrator('map-capture')
        for tick in (1,2,3):self.observe(c,f,tick)
        result=self.observe(c,f,4,width=48.24)
        self.assertEqual(result['state'],'unavailable')
        self.assertTrue(result['invalidates_previous_verification'])
        self.assertTrue(self.observe(c,f,5)['invalidates_previous_verification'])

    def test_old_future_and_expired_request_do_not_calibrate(self):
        for variant in ('old','future','request'):
            with self.subTest(variant=variant):
                f=self.fixture();p=self.packet(f)
                if variant=='old':now=100.4
                elif variant=='future':now=100.081
                else:f.request['expires_at_game_clock']=100.09;now=100.1
                self.assertEqual(self.fit(f,p,now)['state'],'unavailable')

    def test_identity_request_native_and_same_entity_binding_are_required(self):
        for variant in ('capture','session','build','request','native','map_entity','duplicate_entity','ownership'):
            with self.subTest(variant=variant):
                f=self.fixture();p=self.packet(f);point=p['projection']['points'][0]
                if variant=='capture':p['capture_id']='other'
                elif variant=='session':p['session']='other'
                elif variant=='build':p['own_weapon']['game_version']='15,11,0,1'
                elif variant=='request':p['projection']['request_id']='another'
                elif variant=='native':point['world_position_native']['x']+=1
                elif variant=='map_entity':point['map_position']['ui_entity_id']=500
                elif variant=='duplicate_entity':point['ui_entity_id']=901;point['map_position']['ui_entity_id']=901
                else:point['map_position']['same_entity_as_screen']=False
                self.assertEqual(self.fit(f,p)['state'],'unavailable')

    def test_missing_unit_or_own_crosscheck_fails_without_guessed_dimensions(self):
        for variant in ('unit','unit_mismatch','own_native','own_map','all_points_offset'):
            with self.subTest(variant=variant):
                f=self.fixture();p=self.packet(f)
                if variant=='unit':f.world.native_unit_km=None
                elif variant=='unit_mismatch':f.world.native_unit_km=.04
                elif variant=='own_native':f.world.ships[0].native_xz=None
                elif variant=='own_map':f.world.ships[0].map_xy=None
                else:
                    for point in p['projection']['points']:point['map_position']['position']['x']+=.01
                self.assertEqual(self.fit(f,p)['state'],'unavailable')

    def test_collinear_known_points_cannot_fit_a_rectangle(self):
        f=self.fixture()
        for index,point in enumerate(f.request['points']):
            point['position'].update(x=100.+index*5,z=200.+index*5)
        result=self.fit(f)
        self.assertEqual(result['state'],'unavailable')
        self.assertIn('collinear',result['reason'])

    def test_rotated_reflected_and_bad_point_mapping_are_rejected(self):
        for variant in ('rotated','reflected','bad_point'):
            with self.subTest(variant=variant):
                f=self.fixture();p=self.packet(f)
                if variant=='bad_point':p['projection']['points'][3]['map_position']['position']['y']+=.001
                else:
                    for point in p['projection']['points']:
                        v=point['map_position']['position'];x,y=v['x']-.5,v['y']-.5
                        if variant=='rotated':v.update(x=.5+cos(.05)*x-sin(.05)*y,y=.5+sin(.05)*x+cos(.05)*y)
                        else:v['x']=1-v['x']
                self.assertEqual(self.fit(f,p)['state'],'unavailable')

    def test_four_corners_alone_cannot_hide_map_edge_clamping(self):
        f=self.fixture();p=self.packet(f)
        f.request['points']=f.request['points'][:4];p['projection']['points']=p['projection']['points'][:4]
        self.assertEqual(self.fit(f,p)['state'],'unavailable')


if __name__=='__main__':unittest.main()
