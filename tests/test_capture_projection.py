"""Camera-only replays and synthetic geometry. No desktop or game input."""
import unittest
from math import nan
from wows_autopilot.capture_projection import body_projection, hull_view, scope_alignment, view_sample
from wows_autopilot.screen_point_servo import acquisition_view_action
from wows_autopilot.camera_response import frustum_for_stage


class CaptureProjectionTests(unittest.TestCase):
    def test_first_scope_height_is_independent_of_the_ballistic_point(self):
        from types import SimpleNamespace as NS
        from wows_autopilot.coarse_aim_points import ShipDimensions
        target=NS(dimensions=ShipDimensions(190.,7.))
        m=dict(position_native=[1.,-.5,10.],target_ui_id=9,observed_game_clock=50.,
            camera_center_native=[0.,0.,0.],principal_ui_pixels=[768.,433.5],focal_ui_pixels=100.,
            camera_rotation_world_to_view=[[1.,0.,0.],[0.,1.,0.],[0.,0.,1.]])
        p=dict(measurement=m,error_ui_pixels=[45.,3.],lead={'aim_part':'bow'})
        result=scope_alignment(p,target,9,50.1)
        self.assertAlmostEqual(result['body_error_ui'][1],-2.4)
        self.assertEqual(result['preaim_error_ui'],[45.,3.])
        self.assertEqual(result['stage_ui'],[1536.,867.])
        self.assertIsNone(scope_alignment(p,target,10,50.1))
        self.assertIsNone(scope_alignment(p,target,9,50.5))

    def test_near_contact_below_centre_with_distant_sea_cursor(self):
        # Wide callbacks from 20261212T102601: the first three became
        # off-stage after the camera translated; 667 stayed centred.
        for wh in ((1920,1080),(1536,864),(1600,900),(3840,2160),(1280,960)):
            for x,y,dist,cursor,want in (
                    (941,569,6.18,16.62,'track_wide'),(970,569,6.07,16.53,'track_wide'),
                    (1024,569,5.96,17.17,'track_wide'),(973,541,5.87,5.87,'zoom_in')):
                anchor=(x*wh[0]/1920,y*wh[1]/1080)
                self.assertEqual(acquisition_view_action(False,False,anchor,wh,
                    wide_frustum_angle=frustum_for_stage(wh,1.2411229967823516),
                    binocular_frustum_angle=frustum_for_stage(wh,.13809747314571297),
                    cursor_range=cursor,target_range=dist),want)

    def test_missing_and_invalid_single_points_are_not_zoom_commands(self):
        for xy in (None,(nan,350),(None,4),()):
            self.assertEqual(acquisition_view_action(True,False,xy,(1920,1080)),'wait_projection')
        self.assertEqual(acquisition_view_action(True,True,None,(1920,1080)),'zoom_out')

    def test_long_hull_crossing_scope_and_missing_geometry(self):
        def point(name,x,y):
            return dict(name=name,screen=dict(position=dict(x=x,y=y),behindCamera=False))
        pts=[point('body',2100,600),point('bow',2700,600),point('stern',-100,600)]
        self.assertEqual(hull_view(pts,1920,1080),('partial',(960.,600.)))
        pts[2]['screen']['extended']=True
        self.assertEqual(hull_view(pts,1920,1080),('unknown',None))

    def test_current_target_translation_from_the_same_callback(self):
        measurement=dict(position_native=[1.,.25,10.],target_ui_id=7,observed_game_clock=10.,
            camera_center_native=[0.,0.,0.],principal_ui_pixels=[960.,540.],focal_ui_pixels=100.,
            camera_rotation_world_to_view=[[1.,0.,0.],[0.,1.,0.],[0.,0.,1.]])
        stale=dict(target_id=7,points=dict(body=(50.,.25,16.),bow=(51.,.25,16.)))
        result=body_projection({'projection':{'target_reference':{'target_ui_id':7}}},measurement,stale,10.1)
        self.assertEqual([p['screen']['position'] for p in result['projection']['points']],
                         [dict(x=970.,y=545.),dict(x=980.,y=545.)])
        self.assertEqual(result['projection']['target_reference']['target_ui_id'],7)
        with self.assertRaises(ValueError):
            body_projection({},measurement,dict(stale,target_id=9),10.1)

    def test_callback_mode_and_stage_must_match_and_live_cursor_wins(self):
        camera={'isBinocular':False,'isAnimating':False}
        stage={'width':1920,'height':1080}
        frame={'components':{'global':{'aimAssist':[{'data':{'distance':3.}}]}}}
        fast=dict(camera=[dict(data=dict(camera))],stage=[dict(data=dict(stage))],
                  aimAssist=[dict(data=dict(distance=17.))])
        ref=dict(camera=dict(camera),distance=dict(distanceToShip=6.))
        reply=dict(projection=dict(target_reference=ref),own_weapon={'components':{'global':fast}})
        self.assertEqual(view_sample(frame,reply,camera,stage),dict(cursor_range=17.,target_range=6.))
        for key,value in [('isBinocular',True),('isAnimating',True)]:
            ref['camera'][key]=value
            self.assertIsNone(view_sample(frame,reply,camera,stage))
            ref['camera'][key]=False
        fast['stage'][0]['data']['width']=1280
        self.assertIsNone(view_sample(frame,reply,camera,stage))
