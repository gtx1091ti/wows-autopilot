import copy
import json
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from collections import deque
from wows_autopilot.world_state import WorldBuilder,allied_course


class AlliedNavigationTests(unittest.TestCase):
    def test_repeated_minimap_fix_does_not_alternate_parked_and_sprinting(self):
        points=deque(maxlen=32)
        data=[]
        for i in range(24):
            t=i/2
            # HUD positions step by 60 m about every 0.75 s
            east=1+(i*2//3)*.06
            course=allied_course(points,t,east,3,90.)
            if i>=8:data.append(course)
        self.assertTrue(all(abs(vx-.08)<.009 and abs(vn)<1e-9 for vx,vn in data))
        self.assertLessEqual(points[-1][0]-points[0][0],4)

    def test_no_forward_bias_for_reverse_or_slip_and_no_estimate_across_gap(self):
        samples=deque()
        for i in range(10):speed=allied_course(samples,i*.5,1,4-i*.025,0.)
        self.assertAlmostEqual(speed[1],-.05)
        self.assertIsNone(allied_course(samples,7.,1.,3.5,0.))
        self.assertEqual(len(samples),1)
        for i in range(10):speed=allied_course(samples,7.+i*.5,1-i*.025,3.5,0.)
        self.assertAlmostEqual(speed[0],-.05)
        self.assertAlmostEqual(speed[1],0.)
        self.assertIsNone(allied_course(samples,12.,float('nan'),4.,90.))
        self.assertFalse(samples)

    def test_same_observer_resets_when_the_ally_is_changed_or_missing(self):
        root=Path(__file__).resolve().parents[1]
        frame=json.loads((root/'evidence/telemetry/north-stopped-endpoint.json').read_bytes())
        now=datetime.fromisoformat(frame['utc']).replace(tzinfo=timezone.utc)
        builder=WorldBuilder(map_dimensions=WorldStateTests().declaration(frame))
        ship=copy.deepcopy(frame['own_ship'])
        uid=ship['uiId']
        ally=copy.deepcopy(ship);ally['uiId']=90023;ally['alive']=True
        frame['visible_ships']=[ship,ally]
        entities=frame['components']['visible_entities']
        entities['90023']=copy.deepcopy(entities[str(uid)])
        entities['90023']['vehicle']={'id':12345}
        for i in range(9):
            frame['game_clock']=5+i*.5;frame['sequence']=i+1
            entities['90023']['mapPosition']['position']={'x':.4+i*.001,'y':.4}
            state=builder.build(frame,now)
        a=next(x for x in state.ships if x.entity_id==90023)
        self.assertAlmostEqual(a.allied_course_km_s[0],.072)
        self.assertIsNone(next(x for x in state.ships if x.own).allied_course_km_s)
        self.assertAlmostEqual(a.map_velocity_xy[0],.002)
        entities['90023']['vehicle']['id']=12346
        frame['game_clock']+=.5;frame['sequence']+=1
        fresh=builder.build(frame,now)
        self.assertIsNone(next(s for s in fresh.ships if s.entity_id==90023).allied_course_km_s)
        frame['visible_ships']=[ship];frame['sequence']+=1;frame['game_clock']+=.5
        builder.build(frame,now);self.assertFalse(builder.ally_samples)


class WorldStateTests(unittest.TestCase):
    def declaration(self,frame,width=36.,height=36.):
        info=frame['components']['global']['battleInfo'][0]['data']
        return {'build':str(frame['game_version']).split(',')[-1],'map':info['mapName'],'scenario':info['scenario'],
                'width_km':width,'height_km':height,'source':'explicit arena declaration for this replay fixture, not measured by UI ratio'}

    def test_recorded_single_motion_direction_cannot_recover_two_map_dimensions(self):
        root=Path(__file__).resolve().parents[1]
        final=json.loads((root/'evidence/telemetry/north-stopped-endpoint.json').read_text(encoding='utf-8'))
        initial=json.loads((root/'evidence/telemetry/north-motion-samples.json').read_text(encoding='utf-8'))[0]
        # Replay real endpoint values with synthetic sequence ordering, without UI inputs.
        frame=copy.deepcopy(final);own_id=frame['own_ship']['uiId']
        frame['own_ship']['position']=initial['position']
        for ship in frame['visible_ships']:
            if ship['uiId']==own_id:ship['position']=initial['position']
        frame['components']['visible_entities'][str(own_id)]['mapPosition']['position']=initial['map_position']
        now=datetime.fromisoformat(frame['utc']).replace(tzinfo=timezone.utc)
        builder=WorldBuilder()
        frame['sequence']=1;builder.build(frame,now)
        frame['sequence']=2;builder.build(frame,now)
        final['sequence']=3
        state=builder.build(final,now)
        self.assertIsNone(state.map_width_km)
        self.assertIsNone(state.map_height_km)
        self.assertEqual(state.map_calibration['method'],'insufficient_independent_directions')
        self.assertFalse(state.map_calibration['ui_ratio_used_for_aspect'])

    def setUp(self):
        root=Path(__file__).resolve().parents[1]
        self.frame=json.loads((root/'evidence/telemetry/v2-moving.json').read_text(encoding='utf-8'))
        self.now=datetime.fromisoformat(self.frame['utc']).replace(tzinfo=timezone.utc)

    def test_real_own_snapshot_maps_to_typed_state(self):
        state=WorldBuilder().build(self.frame,self.now)
        self.assertEqual(state.map_name,'IDS_SPACES/00_CO_OCEAN')
        self.assertEqual(state.mode,'TrainingBattle')
        self.assertEqual(state.telegraph,4)
        self.assertEqual(state.rudder_command,0)
        self.assertAlmostEqual(state.ships[0].heading_degrees,135,places=4)
        self.assertEqual(state.ships[0].hp,76100)
        self.assertIsNone(state.native_unit_km)

    def test_stale_and_duplicate_samples_rejected(self):
        builder=WorldBuilder()
        builder.build(self.frame,self.now)
        with self.assertRaises(ValueError):builder.build(self.frame,self.now)
        with self.assertRaises(ValueError):WorldBuilder().build(self.frame,self.now+timedelta(seconds=3))

    def test_native_motion_kept_separate_from_ui_knots(self):
        builder=WorldBuilder();first=builder.build(self.frame,self.now)
        next_frame=copy.deepcopy(self.frame)
        next_frame['sequence']+=1;next_frame['game_clock']+=.5
        next_frame['visible_ships'][0]['position']['x']+=1
        second=builder.build(next_frame,self.now)
        self.assertEqual(second.ships[0].native_velocity_xz,(2.0,0.0))
        self.assertEqual(first.speed_knots,second.speed_knots)

    def test_unit_calibration_requires_visible_distance_pair(self):
        frame=copy.deepcopy(self.frame)
        enemy=copy.deepcopy(frame['visible_ships'][0]);enemy.update(uiId=999,teamId=1,isPlayer=False)
        frame['visible_ships'].append(enemy)
        frame['components']['visible_entities']['999']={'distance':{'distanceToShip':12,'distanceToShipBW':400}}
        state=WorldBuilder().build(frame,self.now)
        self.assertEqual(state.native_unit_km,.03)
        self.assertIsNone(state.ships[1].heading_degrees)

    def test_new_battle_drops_motion_history(self):
        builder=WorldBuilder();builder.build(self.frame,self.now)
        frame=copy.deepcopy(self.frame);frame['battle_serial']+=1;frame['sequence']=1
        self.assertIsNone(builder.build(frame,self.now).ships[0].native_velocity_xz)

    def test_real_enemy_ui_components_reconstruct_health_heading_and_metric_position(self):
        root=Path(__file__).resolve().parents[1]
        frame=json.loads((root/'evidence/telemetry/v2-visible-enemy.json').read_text(encoding='utf-8'))
        now=datetime.fromisoformat(frame['utc']).replace(tzinfo=timezone.utc)
        state=WorldBuilder(map_dimensions=self.declaration(frame)).build(frame,now)
        enemy=next(ship for ship in state.ships if not ship.own)
        self.assertIsNone(enemy.native_xz, 'Ship API did not expose enemy native position in this sample')
        self.assertEqual(enemy.hp,97200)
        self.assertAlmostEqual(enemy.heading_degrees,315,places=4)
        self.assertAlmostEqual(state.native_unit_km,.03,places=8)
        self.assertAlmostEqual(state.map_width_km,36,places=1)
        self.assertEqual(state.map_calibration['method'],'declared_context_bound_dimensions')
        self.assertFalse(state.map_calibration['independently_measured'])
        own=next(ship for ship in state.ships if ship.own)
        from math import hypot
        distance=hypot(enemy.metric_xz_km[0]-own.metric_xz_km[0],enemy.metric_xz_km[1]-own.metric_xz_km[1])
        self.assertAlmostEqual(enemy.metric_xz_km[0]-own.metric_xz_km[0],(enemy.map_xy[0]-own.map_xy[0])*36.)
        self.assertAlmostEqual(enemy.metric_xz_km[1]-own.metric_xz_km[1],-(enemy.map_xy[1]-own.map_xy[1])*36.)
        self.assertAlmostEqual(distance,enemy.distance_km,delta=.02)  # Declared nominal grid is not an exact fitted distance.

    def test_non_square_map_does_not_assume_square_metric_layout(self):
        frame=copy.deepcopy(self.frame)
        frame['components']['global']['mapBorder'][0]['data']['ratio']=1.5
        state=WorldBuilder().build(frame,self.now)
        self.assertIsNone(state.map_width_km)

    def test_map_or_scenario_change_does_not_reuse_a_declared_scale(self):
        root=Path(__file__).resolve().parents[1]
        frame=json.loads((root/'evidence/telemetry/v2-visible-enemy.json').read_text(encoding='utf-8'))
        now=datetime.fromisoformat(frame['utc']).replace(tzinfo=timezone.utc)
        for changed_field in ('mapName','scenario'):
            builder=WorldBuilder(map_dimensions=self.declaration(frame))
            self.assertAlmostEqual(builder.build(frame,now).map_width_km,36,places=1)
            changed=copy.deepcopy(frame)
            changed['sequence']+=1
            changed['components']['global']['battleInfo'][0]['data'][changed_field]='different'
            changed['visible_ships']=[s for s in changed['visible_ships'] if s['isPlayer']]
            result=builder.build(changed,now)
            self.assertIsNone(result.map_width_km)
            self.assertIsNone(result.native_unit_km)

    def test_ratio_one_and_one_enemy_distance_do_not_imply_square_map(self):
        root=Path(__file__).resolve().parents[1]
        frame=json.loads((root/'evidence/telemetry/v2-visible-enemy.json').read_text(encoding='utf8'))
        now=datetime.fromisoformat(frame['utc']).replace(tzinfo=timezone.utc)
        frame['components']['global']['mapBorder'][0]['data']['ratio']=1
        world=WorldBuilder().build(frame,now)
        self.assertIsNone(world.map_width_km);self.assertIsNone(world.map_height_km)
        self.assertIsNone(next(s for s in world.ships if not s.own).metric_xz_km)
        self.assertAlmostEqual(world.native_unit_km,.03,places=8)
        self.assertEqual(world.map_calibration['method'],'insufficient_independent_directions')

    def rectangle(self):
        frame=copy.deepcopy(self.frame);own=frame['own_ship'];identity=own['uiId']
        frame['visible_ships']=[copy.deepcopy(own)]
        frame['components']['visible_entities'][str(identity)]['mapPosition']['position']={'x':.5,'y':.5}
        frame['components']['global']['mapBorder'][0]['data']['ratio']=1
        for other,dx,dy,distance in ((901,.2,0.,9.6),(902,0.,.3,10.8)):
            ship=copy.deepcopy(own);ship.update(uiId=other,teamId=1-own['teamId'],position=None,isPlayer=False)
            frame['visible_ships'].append(ship)
            frame['components']['visible_entities'][str(other)]={
                'mapPosition':{'position':{'x':.5+dx,'y':.5+dy},'yaw':0.},
                'distance':{'distanceToShip':distance,'distanceToShipBW':distance/.03}}
        return frame

    def test_two_independent_directions_recover_rectangle_even_when_ui_ratio_is_one(self):
        frame=self.rectangle();world=WorldBuilder().build(frame,self.now)
        self.assertAlmostEqual(world.map_width_km,48.)
        self.assertAlmostEqual(world.map_height_km,36.)
        self.assertEqual(world.map_calibration['method'],'independent_distance_constraints')
        self.assertTrue(world.map_calibration['independently_measured'])
        self.assertFalse(world.map_calibration['ui_ratio_used_for_aspect'])

    def test_independent_rectangle_solution_takes_precedence_over_declaration(self):
        frame=self.rectangle();declared=self.declaration(frame,36.,36.)
        world=WorldBuilder(map_dimensions=declared).build(frame,self.now)
        self.assertAlmostEqual(world.map_width_km,48.)
        self.assertEqual(world.map_calibration['method'],'independent_distance_constraints')

    def test_declared_rectangle_is_context_bound_and_never_labelled_measured(self):
        root=Path(__file__).resolve().parents[1]
        frame=json.loads((root/'evidence/telemetry/v2-visible-enemy.json').read_text(encoding='utf8'))
        now=datetime.fromisoformat(frame['utc']).replace(tzinfo=timezone.utc)
        declared=self.declaration(frame,48.,36.);builder=WorldBuilder(map_dimensions=declared)
        declared['width_km']=99.  # Caller mutation cannot alter the reviewed declaration.
        world=builder.build(frame,now)
        self.assertEqual((world.map_width_km,world.map_height_km),(48.,36.))
        self.assertEqual(world.map_calibration['method'],'declared_context_bound_dimensions')
        self.assertFalse(world.map_calibration['independently_measured'])
        self.assertEqual(world.map_calibration['independent_solution']['method'],'insufficient_independent_directions')
        changed=copy.deepcopy(frame);changed['game_version']='different-build';changed['sequence']+=1
        self.assertIsNone(builder.build(changed,now).map_width_km)

    def test_declaration_requires_positive_bounded_dimensions_and_named_source(self):
        good=self.declaration(self.frame)
        for change in ({'source':''},{'scenario':None},{'width_km':0},{'height_km':float('nan')},
                       {'width_km':True},{'height_km':201}):
            with self.subTest(change=change),self.assertRaises(ValueError):WorldBuilder(map_dimensions=dict(good,**change))
