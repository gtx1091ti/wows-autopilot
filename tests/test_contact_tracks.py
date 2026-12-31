"""Continuous motion is not a reusable lock, projection or firing receipt."""
import json
import math
from dataclasses import replace
from types import SimpleNamespace as NS
from unittest import TestCase

import numpy as np

from tests import test_projection_geometry
from tests.test_main_fire_control import synthetic_frame
from wows_autopilot.coarse_aim_points import ShipDimensions
from wows_autopilot.contact_replay import SightDeltas, SightReview
from wows_autopilot.contact_estimator import ResponseEstimator
from wows_autopilot.contact_tracks import Contact, ContactTracks
from wows_autopilot.impact_aim_policy import impact_pose
from wows_autopilot.main_fire_control import MainLockObservation
from wows_autopilot.motion_moments import Moments
from wows_autopilot.projection_geometry import reconstruct_target, project_native_point
from wows_autopilot.structured_lead import relative_lead, place_relative_lead
from wows_autopilot.structured_main_aim import StructuredMainAim, StructuredAimModel
from wows_autopilot.structured_target_motion import final_history_ready, forecast_offset
from wows_autopilot.vessel_motion import HullPrior, KNOT, Movement, station_velocity
from wows_autopilot.world_state import WorldBuilder


HULL = HullPrior(141., 44., 740., 6.26)
MODELS = {7001: StructuredAimModel(ShipDimensions(141., 6., parameter_id=7001), 53.,
                                   hull_motion=HULL)}


class EstimationTests(TestCase):
    def test_irregular_position_fits_keep_a_time_based_derivative(self):
        m = Moments(.8)
        for t in (0., .02, .25, .34, .63, .8, 1., 1.41, 1.53, 2., 2.31):
            m.add(10000.+t, complex(1+.06*t-.002*t*t, -.03*t))
        q = m.fit()
        self.assertAlmostEqual(q.position.real, 1+.06*t-.002*t*t)
        self.assertAlmostEqual((q.velocity+q.age*q.acceleration).real, .06-.004*t)
        self.assertAlmostEqual(q.acceleration.real, -.004)
        self.assertAlmostEqual(q.acceleration.imag, 0.)
        self.assertFalse(m.add(m.time, 90.))
        self.assertEqual(m.fit(), q)

    def test_station_velocity_combines_translation_and_rotation(self):
        # A starboard lateral component during a port turn.
        bow = station_velocity(.04,.1,0.,-.14,.141)
        stern = station_velocity(.04,.1,0.,-.14,-.141)
        self.assertLess(bow[0], .04)
        self.assertGreater(stern[0], .04)
        self.assertAlmostEqual(bow[0]+stern[0], .08)
        self.assertAlmostEqual(station_velocity(.04,.1,0.,.14,.141)[0], stern[0])

    def test_opposite_course_and_yaw_follow_one_rigid_hull(self):
        model = Movement(0.,0.,0.,.62,.78,.12,0.,2.,.025,.0,.8,.17,1.,.001,.001,.01)
        self.assertLess(model.course_at(.2), model.course)
        self.assertGreater(model.turn_at(.2), 0.)
        for t in (0.,.2,1.,3.7,7.,15.):
            a,b,c = (model.forecast(t,l) for l in (.141,0.,-.141))
            self.assertAlmostEqual(math.dist(a[:2], c[:2]), .282)
            self.assertAlmostEqual((a[0]+c[0])/2, b[0])
            self.assertEqual(a[2], b[2])
            if t:
                u=(np.arange(10000)+.5)*t/10000
                angle=.78+.025*.8*(1.-np.exp(-u/.8))-.17*(1-np.exp(-u))
                truth=.12*t*np.mean(np.stack([np.sin(angle),np.cos(angle)]),axis=1)
                np.testing.assert_allclose(b[:2],truth,atol=.000002)

    def test_coast_keeps_only_the_remaining_acceleration_and_turn(self):
        p=Movement(0.,0.,0.,.62,.78,.09,.0021,4.,.06,.033,.85,.05,1.,.001,.001,.01)
        for delay in (.2,.65,1.,2.):
            at=p.at_age(delay)
            self.assertGreater(at.error_km,p.error_km)
            for h in (.5,2.,5.):
                np.testing.assert_allclose(at.forecast(h),p.forecast(delay+h),atol=1.e-7)

    def test_sustained_braking_is_transport_not_a_position_correction(self):
        for sign in (-1.,1.):
            contact=Contact((7,1,7001,1,0),1,HULL,53*KNOT,0.)
            for i in range(61):
                t=i*.1
                s=contact.observe_projection(t,0.,sign*KNOT*(39*t-.8*t*t),0.,
                                             (i,), (i//2,0.),1.)
            self.assertAlmostEqual(s.speed/KNOT,29.4,delta=.4)
            self.assertLess(s.acceleration,-.0025)
            future=s.forecast(5.)
            self.assertGreater(abs(future[1]-s.north-sign*s.speed*5),.02)
            self.assertLess(abs(future[1]-sign*KNOT*(39*11-.8*11**2)), .026)
            self.assertLessEqual(s.speed_at(20.),53*KNOT)
            self.assertGreaterEqual(s.speed_at(20.),0.)

    def test_exit_from_the_same_turn_can_recover_brake_or_coast(self):
        # The 7 s turn reduces 36 kn to 27.6 kn. At 10 s independently
        # change the power trend. Do not infer full throttle from the turn.
        for ship in (HULL, HullPrior(254., 38., 890., 22.)):
            for slope in (-.7, 0., .8):
                outcomes=[]
                for side in (-1., 1.):
                    observer=ResponseEstimator(ship, 53.*KNOT)
                    east=north=heading=0.
                    for i in range(123):
                        t=.1*i
                        rudder=side*min(1., max(0., (10.-t)/3.))
                        speed=36.-min(7.,t)*1.2+slope*max(0., t-10.)
                        heading+=.0087*rudder
                        course=heading-.09*rudder
                        east+=.1*speed*KNOT*math.sin(course)
                        north+=.1*speed*KNOT*math.cos(course)
                        observer.heading(t,heading)
                        observer.position(t,east,north)
                        state=observer.solve()
                    self.assertGreater(observer.recent_effort,.15)
                    self.assertAlmostEqual(state.speed/KNOT,speed,delta=.06)
                    self.assertAlmostEqual(state.acceleration/KNOT,slope,delta=.12)
                    if not slope:
                        self.assertAlmostEqual(state.speed_at(6.)/KNOT,speed,delta=.08)
                    else:
                        self.assertGreater((state.speed_at(5.)/KNOT-speed)*slope,1.)
                    outcomes.append(state.forecast(6.))
                self.assertAlmostEqual(outcomes[0][0],-outcomes[1][0])
                self.assertAlmostEqual(outcomes[0][1],outcomes[1][1])

    def test_duplicate_map_and_projection_are_not_new_independent_evidence(self):
        c=Contact((7,1,7001,1,0),1,HULL,53*KNOT,0.)
        for i in range(9):
            t=.25*i
            c.observe_marker(t,1.,4.,0.)
            c.observe_projection(t,1.,4.,0.,('same',),(1.,4.,0.),1.)
        self.assertEqual(c.map.fast.count,1)
        self.assertEqual(c.map.bow.count,1)
        self.assertIsNone(c.first_fix)
        self.assertEqual(len(c.receipts),1)
        self.assertIsNone(c.latest())
        self.assertEqual(c.last_rejection,'repeated_projection')

    def test_slow_yaw_clock_uses_independent_centres_without_inventing_turn_samples(self):
        c=Contact((7,1,7001,1,0),1,HULL,53*KNOT,0.)
        for i in range(32):
            t=.1*i
            s=c.observe_projection(t,.04*t,0.,math.pi/2,(i,),(i//8,math.pi/2),1.)
        self.assertEqual(c.sight.bow.count,4)
        self.assertGreater(s.time-c.sight.bow.time,.5)
        self.assertTrue(c.sight.posture_confirmed(s))
        self.assertFalse(c.sight.posture_confirmed(replace(s,turn_error=.2)))
        for i in range(32,41):
            t=.1*i
            s=c.observe_projection(t,.04*t,0.,math.pi/2,(i,),(3,math.pi/2),1.)
        self.assertFalse(c.sight.posture_confirmed(s))

    def test_rising_uncertainty_and_two_distinct_recontact_fixes(self):
        c=Contact((7,1,7001,1,0),1,HULL,53*KNOT,0.)
        for i in range(10):
            c.observe_marker(i/2.,0.,.03*i,0.)
        c.hide()
        self.assertFalse(c.prediction(5.)['observed'])
        self.assertFalse(c.prediction(5.)['weapon_release_authorized'])
        self.assertGreater(c.prediction(6.)['uncertainty_km'],c.prediction(5.)['uncertainty_km'])
        self.assertTrue(c.observe_marker(5.5,0.,.33,0.))
        self.assertTrue(c.pending_return)
        self.assertIsNone(c.observe_projection(5.6,0.,.336,0.,(1,),(7,),1.))
        self.assertTrue(c.observe_marker(5.7,0.,.33,0.))
        self.assertTrue(c.pending_return)
        self.assertTrue(c.observe_marker(6.,0.,.36,0.))
        self.assertFalse(c.pending_return)
        # The first new calibration is evidence but did not authorize fire.
        self.assertEqual(list(c.receipts),[(5.6,0.,.336)])
        c.hide()
        self.assertFalse(c.observe_marker(6.5,2.,4.,1.))

    def test_measurement_mode_requires_corroborated_surface(self):
        data,target,_ = test_projection_geometry.ProjectionGeometryTests().fixture()
        ref=data['target_reference']
        ref['screen']['useRealPosition']=False
        ref['distance']['distanceToShipBW']+=.17
        old=reconstruct_target(data)
        new=reconstruct_target(data,surface_unit_km=.03)
        self.assertGreater(np.linalg.norm(target-old['position_native']),.1)
        np.testing.assert_allclose(new['position_native'],target,atol=1.e-6)
        self.assertGreater(new['surface_marker_weight'],.99)
        ref['screen']['useRealPosition']=True
        self.assertEqual(reconstruct_target(data,surface_unit_km=.03)['position_native'],old['position_native'])
        ref['screen']['useRealPosition']=False
        ref['distance']['distanceToShipBW']+=4.
        self.assertEqual(reconstruct_target(data,surface_unit_km=.03)['surface_marker_weight'],0.)


class ManagedContactTests(TestCase):
    def setUp(self):
        self.core=StructuredMainAim(MODELS,build='synthetic',ammo_id=42,max_engagement_range_km=15.)
        self.core.select_observation(('test',1,7))
        self.decoder=WorldBuilder()
        self.projection,self.target,_=test_projection_geometry.ProjectionGeometryTests().fixture()
        self.camera=reconstruct_target(self.projection)

    def world_at(self, i, *, alive=True, replica=123, omitted=False, battle=1):
        t=100.+i*.1
        frame,utc=synthetic_frame(i,t)
        frame['battle_serial']=battle
        world=self.decoder.build(frame,utc)
        o,s=world.ships
        q=self.target.copy()
        q[2]+=i*.2
        current=tuple(map(float,q[[0,2]]*.03))
        enemy=replace(s,entity_id=7,replicated_entity_id=replica,alive=alive,
                  metric_xz_km=current,map_xy=(current[0]/36.+.5,.5-current[1]/36.),
                  heading_degrees=0.,distance_km=12.5)
        other=replace(enemy,entity_id=8,replicated_entity_id=134,distance_km=21.,
                     map_xy=(.8+i*1.e-4,.8),heading_degrees=90.)
        frame['visible_ships']=frame['visible_ships'][:1]+([] if omitted else [dict(uiId=7,alive=alive)])+[dict(uiId=8,alive=1)]
        world=replace(world,ships=(o,other) if omitted else (o,enemy,other),
                      map_width_km=36.,map_height_km=36.,native_unit_km=.03)
        self.core.observe_world(world,frame,t)
        return world,frame,t,q

    def sight(self,i,*,lock=True,replica=123,frozen=None):
        world,frame,t,q=self.world_at(i,replica=replica)
        ref=self.projection['target_reference']
        self.projection['projection_game_clock']=t
        ref.update(read_finished_game_clock=t,
                   map_position=dict(position=dict(x=.46,y=.7-.0001*i),yaw=0.))
        pixel=project_native_point(self.camera,q+[0.,3.3,0.],100.)
        ref['screen']['position']=dict(zip(('x','y'),pixel))
        ref['distance']['distanceToShipBW']=float(np.linalg.norm(q-[25.,0.,213.]))
        reply=dict(context=('test',1,7),projection_tick=i,decision=dict(target_id=7),
                   projection=self.projection)
        locked=MainLockObservation('test/1',i,7,'test',True) if lock else None
        return self.core.prepare(world,frame,7,reply,locked,3.,t,aim_part='upper_belt',
                                 frozen_lead=frozen)

    def test_map_benchmark_never_scores_a_future_fix_on_another_ship(self):
        from tools.benchmark_contact_tracking import forecast_errors
        def run(hidden=False,replace_ship=False):
            rows=[]
            for i in range(8):
                t=.5*i
                own=NS(entity_id=2,own=True,team_id=1,alive=True)
                enemy=NS(entity_id=7,own=False,team_id=2,alive=True,hp=8,
                    kind='Destroyer',parameter_id=7001,
                    replicated_entity_id=42+int(replace_ship and i>=4),
                    map_xy=(.5+.003*t,.62),heading_degrees=90.,map_velocity_xy=(.003,0.))
                visible=[] if hidden and i==4 else [{'uiId':7,'alive':True}]
                world=NS(sequence=i,ships=(own,enemy),game_clock=t,
                         map_width_km=32.,map_height_km=32.,native_unit_km=.03)
                rows.append((world,{'visible_ships':visible}))
            return forecast_errors([rows],MODELS)
        uninterrupted=run()
        self.assertEqual(uninterrupted['all_2s']['n'],2)
        self.assertEqual(uninterrupted['all_2s']['constant']['mean_m'],0.)
        self.assertLess(uninterrupted['all_2s']['tracked']['mean_m'],.01)
        self.assertNotIn('all_2s',run(hidden=True))
        self.assertNotIn('all_2s',run(replace_ship=True))

    def test_global_initialization_and_out_of_range_contacts_require_no_camera(self):
        self.core.select_observation(None)
        for i in range(0,31,5):
            world,frame,t,_=self.world_at(i)
            before=self.core.contacts.contacts[8].map.fast.count
            result=self.core.observe_world(world,frame,t)
            self.assertEqual(before,self.core.contacts.contacts[8].map.fast.count)
        self.assertEqual(result['observed_target_ids'],[7,8])
        self.assertFalse(result['weapon_release_authorized'])
        self.assertFalse(result['input_sent'])
        for k,c in self.core.contacts.contacts.items():
            self.assertLessEqual(c.first_fix-c.first_seen,2.)
            self.assertIsNone(c.sight)
        self.assertAlmostEqual(self.core.contacts.contacts[7].latest().speed,.06,places=5)

    def test_engagement_change_preserves_tracking_but_never_the_old_permission(self):
        for i in range(35):
            p=self.sight(i)
        old=self.core.contacts.contacts[7]
        self.assertEqual(p['motion']['model_kind'],'contact_trajectory')
        self.assertTrue(final_history_ready(p['motion'],3.))
        self.core.select_observation(None)
        self.world_at(35)
        self.core.select_observation(('test',1,8))
        self.world_at(36)
        self.core.select_observation(('test',1,7))
        self.assertIs(old,self.core.contacts.contacts[7])
        self.assertEqual(self.sight(37,lock=False)['state'],'waiting_for_matching_lock')
        p=self.sight(38)
        self.assertTrue(final_history_ready(p['motion'],3.))
        self.assertFalse(p['weapon_release_authorized'])
        self.assertGreater(p['motion']['history_qualification']['continuous_s'],3.)
        self.assertGreater(old.sight.fast.count,30)

    def test_collect_independent_calibration_during_recontact_without_firing(self):
        for i in range(35):
            self.sight(i)
        old=self.core.contacts.contacts[7]
        self.world_at(35,omitted=True)
        p=self.sight(36)
        self.assertTrue(old.pending_return)
        self.assertEqual(len(old.receipts),1)
        self.assertIsNone(p.get('motion'))
        self.assertFalse(p['weapon_release_authorized'])
        self.assertEqual(p.get('reason'),'reconfirming_visible_motion')
        self.sight(37)
        self.assertFalse(old.pending_return)
        self.assertEqual(len(old.receipts),2)
        self.assertIs(old,self.core.contacts.contacts[7])

    def test_same_battle_scale_estimates_never_erase_precise_sight(self):
        for i in range(21):
            self.sight(i)
        first=self.core.contacts.contacts[7]
        old=self.core.contacts.geometry
        for i in range(21,25):
            t=i*.1+100.
            frame,utc=synthetic_frame(i,t)
            world=self.decoder.build(frame,utc)
            ships=tuple(replace(s,map_xy=(.40,.50),heading_degrees=0.) for s in world.ships)
            world=replace(world,ships=ships,native_unit_km=.03,map_width_km=36.01*i/21,
                          map_height_km=35.99,map_calibration={'independently_measured':True})
            if i==21:
                # Keep the measured coordinates continuous across the scale change.
                old_xy=first.marker[:2]
            xy=(old_xy[0]/36.+.5, .5-(old_xy[1]+(i-20)*.006)/36.)
            world=replace(world,ships=tuple(replace(s,map_xy=xy,replicated_entity_id=123) if not s.own else s for s in world.ships))
            self.core.observe_world(world,frame,t)
            self.assertEqual(self.core.contacts.geometry,old)
            self.assertIs(first,self.core.contacts.contacts[7])
            self.assertIsNotNone(first.sight.state)

    def test_mature_map_survives_a_long_switch_but_previous_sight_is_only_a_prior(self):
        for i in range(35):
            self.sight(i)
        c=self.core.contacts.contacts[7]
        old=c.sight.state
        self.core.select_observation(('test',1,8))
        for i in range(35,53):
            self.world_at(i)
        self.core.select_observation(('test',1,7))
        q=self.sight(53)
        self.assertIs(self.core.contacts.contacts[7],c)
        self.assertIs(c.previous_sight,old)
        self.assertGreater(c.map.fast.count,50)
        self.assertEqual(len(c.receipts),1)
        self.assertFalse(q['motion']['final_fire_eligible'])
        self.assertIsNone(self.core.make_lead(q,3.,final=True))
        for i in range(54,61):
            q=self.sight(i)
        self.assertTrue(final_history_ready(q['motion'],3.))
        self.assertLess(q['motion']['history_span_s'],1.)
        self.assertFalse(q['weapon_release_authorized'])

    def test_sparse_prior_needs_new_precise_and_consistent_measurements(self):
        for i in range(0,51,5):
            self.world_at(i)
        p=self.sight(51)
        self.assertTrue(p['motion'])
        self.assertIsNone(self.core.make_lead(p,3.,final=True))
        for i in range(52,59):
            p=self.sight(i)
        self.assertEqual(p['motion']['history_qualification']['evidence'],'registered')
        self.assertTrue(final_history_ready(p['motion'],3.))
        self.assertFalse(final_history_ready(p['motion'],6.))
        self.assertFalse(p['weapon_release_authorized'])

    def test_disappearance_and_entity_change_do_not_reuse_a_lock(self):
        for i in range(24):
            p=self.sight(i)
        old=self.core.contacts.contacts[7]
        self.world_at(24,omitted=True)
        self.assertFalse(old.visible)
        self.assertFalse(old.receipts)
        self.assertFalse(old.prediction(102.6)['weapon_release_authorized'])
        p=self.sight(25,replica=398)
        self.assertNotEqual(self.core.contacts.contacts[7].generation,old.generation)
        self.assertFalse((p['motion'] or {}).get('final_fire_eligible'))
        self.world_at(26,alive=False,replica=398)
        self.assertNotIn(7,self.core.contacts.contacts)
        self.world_at(27,battle=2)
        self.assertEqual(self.core.contacts.contacts[8].map.fast.count,1)

    def test_registration_checks_the_body_and_revokes_an_old_placement(self):
        from wows_autopilot.tracked_lead import _agrees
        pose=Movement(0.,0.,0.,0.,0.,.04,0.,2.,0.,0.,1.,0.,1.,.001,.001,.01)
        self.assertTrue(_agrees(pose,0.,pose,5.,180.))
        self.assertFalse(_agrees(pose,0.,replace(pose,heading=.1),5.,180.))
        for i in range(24):
            p=self.sight(i)
        self.assertIsNotNone(self.core.make_lead(p,3.,final=True))
        self.world_at(24,omitted=True)
        self.assertIsNone(self.core.make_lead(p,3.,final=True))

    def test_preview_and_trigger_have_one_motion_law_and_rigid_anchor(self):
        for i in range(45):
            p=self.sight(i)
        m=p['motion']
        self.assertEqual(forecast_offset(m,3.),forecast_offset(m,3.,final=True))
        pose=impact_pose(m,(0,0),3.,final=True)
        aim=relative_lead(m,MODELS[7001].dimensions,3.,native_unit_km=.03,final=True,aim_part='bow_low')
        xyz=place_relative_lead(p['measurement'],aim,p['measurement']['observed_game_clock'])
        self.assertAlmostEqual(xyz[2]*.03,pose['target_center_km'][1]+.38*141*.03/15.,places=4)

    def test_archive_keeps_fixes_only_and_rebuilds_identical_sight(self):
        deltas=self.core.sight_deltas=SightDeltas()
        for i in range(50):
            self.sight(i)
        recorder=[]
        deltas.write(NS(write_frame=recorder.append),dict(source_frame=49))
        deltas.write(NS(write_frame=recorder.append),dict(source_frame=50))
        self.assertNotIn('sight_v1',recorder[1])
        rows=recorder[0]['sight_v1']
        self.assertEqual(len(rows),50)
        self.assertTrue(all(len(q)==7 for q in rows[1:]))
        reader=SightReview(MODELS)
        self.assertFalse(list(reader.update({'source_frame':42})))
        state=list(reader.update(json.loads(json.dumps(recorder[0]))))[-1]
        self.assertEqual(state,(7,self.core.contacts.contacts[7].sight.state))
        self.assertFalse(list(SightReview(MODELS).update(dict(sight_v1=rows[2:]))))
