import copy,unittest
import numpy as np
from wows_autopilot.projection_geometry import calibration_points,reconstruct_target,project_native_point


class ProjectionGeometryTests(unittest.TestCase):
    def fixture(self,fov=.1381):
        center=np.array([23.,13.,218.]);target=np.array([-44.,0.,-200.]);own=np.array([25.,0.,213.])
        yaw=-3.;pitch=-.025
        right=np.array([np.cos(yaw),0.,-np.sin(yaw)]);ahead=np.array([np.sin(yaw),0.,np.cos(yaw)])
        rotation=np.array([right,np.sin(pitch)*ahead-np.cos(pitch)*np.array([0,1,0]),np.cos(pitch)*ahead+np.sin(pitch)*np.array([0,1,0])])
        focal=1920/(2*np.tan(fov/2))
        def screen(point):
            p=rotation@(point-center);pixel=np.array([960,540])+focal*p[:2]/p[2]
            return {'position':dict(zip(('x','y'),pixel)),'behindCamera':False,'extended':False,'heightOffset':0.}
        points=[{'name':name,'world_position_native':dict(zip(('x','y','z'),point)),'screen':screen(np.array(point))}
                for name,point in calibration_points(target).items()]
        marker=screen(target+np.array([0,3.3,0]));marker['heightOffset']=3.3
        result={'projection_game_clock':100.,'points':points,'target_reference':{'state':'observed','target_ui_id':7,
            'read_finished_game_clock':100.,'camera':{'isBinocular':True,'isAnimating':False,'frustumAngle':fov},
            'stage':{'width':1920,'height':1080},'screen':marker,'own_position_native':dict(zip(('x','y','z'),own)),
            'distance':{'distanceToShipBW':float(np.linalg.norm(target-own))}}}
        return result,target,center

    def test_closed_form_pose_and_target_recover_known_geometry(self):
        data,target,center=self.fixture();result=reconstruct_target(data)
        np.testing.assert_allclose(result['position_native'],target,atol=1e-6)
        np.testing.assert_allclose(result['camera_center_native'],center,atol=1e-5)
        self.assertFalse(result['source_update_times_verified'])
        self.assertFalse(result['weapon_release_authorized'])

    def test_wide_observation_recovers_geometry_but_needs_explicit_opt_in(self):
        data,target,center=self.fixture(fov=1.24)
        data['target_reference']['camera']['isBinocular']=False
        with self.assertRaisesRegex(ValueError,'camera or marker mode'):reconstruct_target(data)
        result=reconstruct_target(data,allow_wide=True)
        np.testing.assert_allclose(result['position_native'],target,atol=1e-6)
        np.testing.assert_allclose(result['camera_center_native'],center,atol=1e-5)
        self.assertFalse(result['weapon_release_authorized'])

    def test_guest_aspect_scaled_angle_requires_wide_camera_and_both_height_checks(self):
        vertical=np.deg2rad(40.)
        data,target,_=self.fixture(fov=2*np.arctan(np.tan(vertical/2)*16/9))
        camera=data['target_reference']['camera']
        camera.update(isBinocular=False,frustumAngle=vertical*16/9)
        result=reconstruct_target(data,allow_wide=True)
        self.assertEqual(result['fov_basis'],'vertical_times_aspect')
        np.testing.assert_allclose(result['position_native'],target,atol=1.e-6)
        self.assertAlmostEqual(result['mode_focal_ratio'],1.)
        camera['isBinocular']=True
        with self.assertRaisesRegex(ValueError,'camera mode'):reconstruct_target(data,allow_wide=True)
        camera['isBinocular']=False
        data['points'][-1]['screen']['position']['y']+=2.
        with self.assertRaisesRegex(ValueError,'height points'):reconstruct_target(data,allow_wide=True)

    def test_independent_height_points_detect_wrong_projection(self):
        data,_,_=self.fixture();data['points'][-1]['screen']['position']['y']+=3
        with self.assertRaisesRegex(ValueError,'height points'):reconstruct_target(data)

    def test_small_reported_fov_bias_does_not_bias_position(self):
        data,target,center=self.fixture()
        data['target_reference']['camera']['frustumAngle']*=1.0011
        result=reconstruct_target(data)
        np.testing.assert_allclose(result['position_native'],target,atol=1e-6)
        np.testing.assert_allclose(result['camera_center_native'],center,atol=1e-5)
        self.assertGreater(result['focal_ratio_to_reported_angle'],1.001)

    def test_wrong_camera_mode_cannot_be_fitted_away(self):
        data,_,_=self.fixture();data['target_reference']['camera']['frustumAngle']*=1.1
        with self.assertRaisesRegex(ValueError,'camera mode'):reconstruct_target(data)

    def test_calibrated_camera_projects_independent_height_points_and_expires(self):
        data,_,_=self.fixture();measurement=reconstruct_target(data)
        for p in data['points'][-2:]:
            point=[p['world_position_native'][a] for a in ('x','y','z')]
            expected=[p['screen']['position'][a] for a in ('x','y')]
            np.testing.assert_allclose(project_native_point(measurement,point,100.05),expected,atol=1e-5)
        with self.assertRaisesRegex(ValueError,'expired'):project_native_point(measurement,[0,0,0],100.3)
        with self.assertRaisesRegex(ValueError,'behind'):project_native_point(measurement,[23,13,300],100.05)

    def test_stale_or_extended_marker_is_not_a_position_measurement(self):
        data,_,_=self.fixture();data['target_reference']['read_finished_game_clock']=100.2
        with self.assertRaisesRegex(ValueError,'interval'):reconstruct_target(data)
        data,_,_=self.fixture();data['target_reference']['screen']['extended']=True
        with self.assertRaisesRegex(ValueError,'marker mode'):reconstruct_target(data)


if __name__=='__main__':unittest.main()
