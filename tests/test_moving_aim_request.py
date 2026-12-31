import copy,unittest
from dataclasses import replace
from math import sin,cos
from types import SimpleNamespace as NS
from wows_autopilot.target_motion import MotionEstimate
from wows_autopilot.coarse_aim_points import ShipDimensions
from wows_autopilot.moving_aim_request import moving_points,ProjectionExchange

class MovingAimRequestTests(unittest.TestCase):
    def setUp(self):
        self.world=NS(source_session='s',battle_serial=1,sequence=10,native_unit_km=.03)
        self.motion=MotionEstimate(('s',1),2,10,100,(0,10),(.05,0),(0,0),0,0,4,9,'constant_velocity',{})
        self.dims=ShipDimensions(263,8)

    def test_scoped_anchor_stream_only_reuses_points_not_observations(self):
        exchange=ProjectionExchange('capture')
        d=moving_points(self.world,self.motion,self.dims,100.2)
        d['include_target_reference']=True
        req=exchange.request(self.world,d,100.2)
        p=dict(capture_id='capture',session='s',battle_serial=1,source_frame=10,game_clock=100.3,
               projection_tick=4,own_weapon={'read_started_game_clock':100.3},
               projection=dict(request_id=req['request_id'],state='projected_observations',
                  target_reference={'state':'observed','target_ui_id':2},
                  points=[{'name':v['name'],'world_position_native':v['position']} for v in req['points']]))
        self.assertIsNotNone(exchange.accept(p,100.31,tracking_frame=10))
        self.assertIsNone(exchange.accept(p,100.32,tracking_frame=10))
        self.assertIsNone(exchange.accept(dict(p,projection_tick=5),100.33,tracking_frame=10))
        self.assertIsNone(exchange.accept(dict(p,game_clock=100.34),100.35,tracking_frame=10))
        p.update(projection_tick=5,game_clock=100.36,own_weapon={'read_started_game_clock':100.36})
        current=exchange.accept(p,100.37,tracking_frame=10)
        self.assertEqual(current['own_weapon']['read_started_game_clock'],100.36)
        self.assertEqual(current['projection_tick'],5)
        self.assertAlmostEqual(exchange.pending['request']['expires_at_game_clock'],100.6)
        self.assertIsNone(exchange.accept(p,100.7,tracking_frame=10))
        self.assertIsNone(exchange.pending)

    def test_shot_preserves_anchors_across_one_frame_but_never_a_pre_shot_sample(self):
        exchange=ProjectionExchange('capture')
        d=moving_points(self.world,self.motion,self.dims,100.2)
        d['include_target_reference']=True
        req=exchange.request(self.world,d,100.2)
        def callback(t,n,frame):
            return dict(capture_id='capture',session='s',battle_serial=1,source_frame=frame,game_clock=t,
                projection_tick=n,own_weapon={'read_started_game_clock':t},
                projection=dict(request_id=req['request_id'],state='projected_observations',
                    target_reference={'state':'observed','target_ui_id':2},
                    points=[{'name':v['name'],'world_position_native':v['position']} for v in req['points']]))
        self.assertIsNotNone(exchange.accept(callback(100.25,1,10),100.26,tracking_frame=10))
        # #694 was the first observation in the next frame. Throwing out
        # the anchors here used to cost the #695 observation.
        self.assertIsNotNone(exchange.accept(callback(100.31,2,11),100.32,tracking_frame=11))
        self.assertIsNotNone(exchange.pending)
        self.assertFalse(exchange.after_press(('s',1,13),100.33))
        self.assertTrue(exchange.after_press(('s',1,2),100.38))
        self.assertTrue(exchange.after_press(('s',1,2),100.36)) # late receipt
        self.assertIsNone(exchange.accept(callback(100.38,3,11),100.39,tracking_frame=11))
        self.assertIsNone(exchange.accept(callback(100.36,4,11),100.39,tracking_frame=11))
        current=exchange.accept(callback(100.40,5,11),100.41,tracking_frame=11)
        self.assertEqual(current['own_weapon']['read_started_game_clock'],100.40)
        self.assertEqual(current['source_frame'],11)
        self.assertIsNone(exchange.accept(callback(100.42,5,11),100.43,tracking_frame=11))
        self.assertAlmostEqual(exchange.pending['request']['expires_at_game_clock'],100.6)
        self.assertFalse(exchange.after_press(('s',1,2),100.61))
        self.assertIsNone(exchange.accept(callback(100.62,6,11),100.63,tracking_frame=11))

    def test_reference_and_future_points_use_separate_times_without_double_following(self):
        d=moving_points(self.world,self.motion,self.dims,100.2,projection_delay=.1,flight_time=6,locked_target_id=2,flight_time_source_frame=10)
        self.assertAlmostEqual(d['points']['body'][0],.05*.3/.03)
        self.assertAlmostEqual(d['points']['upper_belt'][0],.05*6.3/.03)
        self.assertFalse(d['weapon_release_authorized'])
        with self.assertRaises(ValueError):moving_points(self.world,self.motion,self.dims,100.2,flight_time=6)

    def test_response_cannot_be_reused_or_retarget_an_old_request(self):
        d=moving_points(self.world,self.motion,self.dims,100.2);exchange=ProjectionExchange('capture')
        req=exchange.request(self.world,d,100.2)
        packet={'capture_id':'capture','session':'s','battle_serial':1,'game_clock':100.3,'projection_tick':4,
            'projection':{'request_id':req['request_id'],'state':'projected_observations',
                'points':[{'name':p['name'],'world_position_native':p['position'],'screen':{'position':{'x':960,'y':540}}} for p in req['points']]}}
        self.assertIsNone(exchange.accept(packet,100.29))
        self.assertIsNotNone(exchange.accept(packet,100.31))
        self.assertIsNone(exchange.accept(packet,100.32))
        exchange.request(self.world,d,100.4)
        self.assertIsNone(exchange.accept(packet,100.41))
        self.assertIsNone(exchange.accept(packet,101))

    def test_changed_projected_point_is_not_accepted_as_requested_point(self):
        d=moving_points(self.world,self.motion,self.dims,100.2);exchange=ProjectionExchange('capture');req=exchange.request(self.world,d,100.2)
        packet={'capture_id':'capture','session':'s','battle_serial':1,'game_clock':100.3,'projection_tick':4,
            'projection':{'request_id':req['request_id'],'state':'projected_observations',
                'points':[{'name':p['name'],'world_position_native':dict(p['position'])} for p in req['points']]}}
        packet['projection']['points'][0]['world_position_native']['x']+=1
        self.assertIsNone(exchange.accept(packet,100.31))

    def test_weapon_payload_keeps_independent_clock_and_bound_packet_identity(self):
        d=moving_points(self.world,self.motion,self.dims,100.2)
        exchange=ProjectionExchange('capture');req=exchange.request(self.world,d,100.2)
        packet={'capture_id':'capture','session':'s','battle_serial':1,'source_frame':10,
            'game_clock':100.3,'projection_tick':4,
            'own_weapon':{'read_started_game_clock':100.305,'read_finished_game_clock':100.307},
            'projection':{'request_id':req['request_id'],'state':'projected_observations',
                'points':[{'name':p['name'],'world_position_native':p['position']} for p in req['points']]}}
        foreign=copy.deepcopy(packet);foreign['capture_id']='other'
        self.assertIsNone(exchange.accept(foreign,100.31))
        reply=exchange.accept(packet,100.31)
        self.assertEqual(reply['capture_id'],'capture')
        self.assertEqual(reply['source_frame'],10)
        self.assertEqual(reply['game_clock'],100.3)
        self.assertEqual(reply['own_weapon']['read_started_game_clock'],100.305)
        packet['own_weapon']['read_started_game_clock']=999
        self.assertEqual(reply['own_weapon']['read_started_game_clock'],100.305)
        self.assertIsNone(exchange.accept(packet,100.32))

    def test_lock_follows_waiting_travel_so_only_flight_displacement_is_held(self):
        d=moving_points(self.world,self.motion,self.dims,100.2,projection_delay=.1,flight_time=6,
            planned_fire_at_game_clock=102,locked_target_id=2,flight_time_source_frame=10)
        # Current center is 0.015 km; held lead is 0.3 km, not 0.4 km.
        self.assertAlmostEqual(d['relative_offsets_native_world_axes']['upper_belt'][0],.3/.03)
        self.assertAlmostEqual(d['points']['upper_belt'][0],(.015+.3)/.03)
        self.assertEqual(d['impact_reference_game_clock'],108)
        accelerated=replace(self.motion,selected_model='constant_acceleration',acceleration_km_s2=(.001,0))
        d=moving_points(self.world,accelerated,self.dims,100.2,flight_time=6,
            planned_fire_at_game_clock=102,locked_target_id=2,flight_time_source_frame=10)
        self.assertAlmostEqual(d['relative_offsets_native_world_axes']['upper_belt'][0],((.05+.001*2)*6+.5*.001*36)/.03)

    def test_target_translation_changes_projection_but_not_the_held_relative_offset(self):
        a=moving_points(self.world,self.motion,self.dims,100.2,flight_time=6,locked_target_id=2,flight_time_source_frame=10)
        b=moving_points(self.world,replace(self.motion,position_km=(4,15)),self.dims,100.2,flight_time=6,locked_target_id=2,flight_time_source_frame=10)
        for name,offset in a['relative_offsets_native_world_axes'].items():
            for i in range(3):self.assertAlmostEqual(offset[i],b['relative_offsets_native_world_axes'][name][i])

    def test_waiting_to_fire_during_turn_reprojects_a_hull_relative_offset(self):
        motion=replace(self.motion,velocity_km_s=(0,.05),turn_rate_rad_s=.1,selected_model='constant_turn')
        d=moving_points(self.world,motion,self.dims,100.2,projection_delay=.1,flight_time=6,
            planned_fire_at_game_clock=102,locked_target_id=2,flight_time_source_frame=10)
        local=d['relative_offsets_native_ship_axes']['upper_belt']
        self.assertAlmostEqual(local[0],.05/.1*(1-cos(.6))/.03)
        self.assertAlmostEqual(local[2],.05/.1*sin(.6)/.03)
        point=motion.at(6.3)
        self.assertAlmostEqual(d['points']['upper_belt'][0],point[0]/.03)
        self.assertAlmostEqual(d['points']['upper_belt'][2],point[1]/.03)
