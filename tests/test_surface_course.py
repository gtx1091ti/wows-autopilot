"""Causal enemy navigation and damaged-but-operable steering. Offline only."""
from datetime import datetime, timezone
from math import hypot, radians
from unittest import TestCase

from wows_autopilot.consumable_observation import consumable_trigger
from wows_autopilot.control_feedback import available_controls
from wows_autopilot.control_rollout import Controls
from wows_autopilot.fleet_motion import _motion_channels, resolve, RUDDER_JAM
from wows_autopilot.foundation_replay_bridge import MapContactMotion
from wows_autopilot.surface_course import SurfaceCourse
from wows_autopilot.world_state import WorldBuilder


# Atlantic co-op. Nine consecutive Congress marker fixes plus the three
# frames that previously produced alternating 52, 0 and 51 knots.
FIXES = (
    (280.980540, 1.955182, -6.284706), (281.529659, 1.906926, -6.238914),
    (282.035034, 1.852535, -6.186958), (282.622793, 1.852535, -6.186958),
    (283.128367, 1.798957, -6.135967), (283.640774, 1.798957, -6.135967),
    (284.144972, 1.737987, -6.078056), (284.645300, 1.688405, -6.031265),
    (285.149727, 1.688405, -6.031265), (285.663171, 1.636447, -5.981465),
    (286.178203, 1.636447, -5.981465), (286.689585, 1.585353, -5.932956),
)
KNOT = .0026854


class SurfaceTests(TestCase):
    def setUp(self):
        self.builder = WorldBuilder(map_dimensions=dict(build='13699633', map='Atlantic',
            scenario='coop', width_km=42., height_km=42., source='offline test'))
        self.now = datetime(2026, 12, 28, tzinfo=timezone.utc)
        me = dict(uiId=1, teamId=0, alive=True, health=dict(health=25000, maxHealth=26700))
        self.other = dict(me, uiId=2, teamId=1, subtype='Cruiser',
                          parameter_binding=dict(parameter_id=3741235184))
        self.component = dict(vehicle=dict(id=11), mapPosition=dict(yaw=radians(313.593748)))
        self.cruise = [dict(data=dict(type=i, state=4 if i==0 else 0, value=47.51 if i==0 else 0.,
                                     jammed=True, softCriticalEnabled=True)) for i in (0,1)]
        self.frame = dict(schema=2, sequence=215, game_version='13699633', session='test',
            utc=self.now.isoformat(), battle_serial=1, battle_started=True, own_ship=me,
            components={'global':dict(battleInfo=[dict(data=dict(mapName='Atlantic', scenario='coop'))],
                                      cruise=self.cruise), 'visible_entities':{'2':self.component}},
            visible_ships=[self.other])

    def build(self, t, x=0., n=0.):
        self.frame['game_clock'] = t
        self.frame['sequence'] += 1
        self.component['mapPosition']['position'] = dict(x=.5+x/42., y=.5-n/42.)
        self.world = self.builder.build(self.frame, self.now)
        return next((q for q in self.world.ships if not q.own), None)

    def test_repeated_positions_in_both_real_paths(self):
        board = MapContactMotion()
        previous = None
        for i, (t,x,n) in enumerate(FIXES):
            contact = self.build(t,x,n)
            _, _, estimate = board.observe(t, x, n, 313.593748, 70., 40., previous)
            previous = t
            if i<3:
                self.assertIsNone(contact.map_velocity_xy)
            if i>=9:
                self.assertTrue(estimate['speedIsMeasured'])
                dx, dn = contact.metric_velocity_xz_km_s
                self.assertAlmostEqual(dx, estimate['eastKmPerSecond'])
                self.assertAlmostEqual(dn, estimate['northKmPerSecond'])
                self.assertLess(abs(hypot(dx,dn)/KNOT - 32.1), 3.5)
                self.assertIsNone(getattr(contact,'allied_course_km_s',None))

    def test_no_transfer_after_id_change_or_disappearance(self):
        for row in FIXES[:8]:
            item = self.build(*row)
        self.assertIsNotNone(item.map_velocity_xy)
        self.component['vehicle']['id'] = 22
        self.assertIsNone(self.build(*FIXES[8]).map_velocity_xy)
        for row in FIXES[9:]:
            item = self.build(*row)
        self.assertIsNotNone(item.map_velocity_xy)
        self.frame['visible_ships'] = []
        self.build(287.)
        self.assertFalse(self.builder.contact_courses)
        self.frame['visible_ships'] = [self.other]
        self.assertIsNone(self.build(287.5).map_velocity_xy)

    def test_short_occlusion_requires_new_progress_and_never_grants_a_gun_track(self):
        # A fresh jump and a held marker must not imply full speed then zero.
        self.component['mapPosition']['yaw']=0.
        for j in range(8):
            s=self.build(100.+j*.5,0,j*.05)
        self.assertAlmostEqual(-s.map_velocity_xy[1]*42.,.1)
        self.frame['visible_ships']=[]
        self.assertIsNone(self.build(104.))
        self.frame['visible_ships']=[self.other]
        self.assertIsNone(self.build(104.5,0,.35).reacquired_course_km_s)
        s=self.build(105.,0,.5)
        self.assertIsNone(s.map_velocity_xy)
        self.assertAlmostEqual(s.reacquired_course_km_s[1],.1)
        self.assertGreater(s.reacquired_uncertainty_km,0.)
        self.assertIsNone(self.build(105.5,.15,.54).reacquired_course_km_s)

    def test_no_collision_reference_after_reset_turn_identity_change_or_old_fix(self):
        for reason in ('time','entity','parameter','turn','session','reverse','jump','second_loss'):
            with self.subTest(reason=reason):
                self.setUp()
                self.component['mapPosition']['yaw']=0.
                for j in range(8):
                    self.build(100.+j*.5,0,j*.05)
                self.frame['visible_ships']=[]
                self.build(104.)
                self.frame['visible_ships']=[self.other]
                if reason=='entity':self.component['vehicle']['id']=22
                if reason=='parameter':self.other['parameter_binding']['parameter_id']=4179507024
                if reason=='turn':self.component['mapPosition']['yaw']=radians(100)
                if reason=='session':self.frame['battle_serial']=2
                if reason=='second_loss':
                    self.build(104.1,0,.41)
                    self.frame['visible_ships']=[]
                    self.build(104.2)
                    self.frame['visible_ships']=[self.other]
                s=self.build(105.5 if reason=='time' else 104.5,
                             .4 if reason=='jump' else 0,.26 if reason=='reverse' else .45)
                self.assertIsNone(s.reacquired_course_km_s)

    def test_rudder_and_engine_still_accept_input_with_last_stand(self):
        self.build(1.)
        self.assertEqual(self.world.damaged_axes, {'telegraph','rudder'})
        self.assertFalse(self.world.jammed_axes)
        current, desired = Controls(4,0), Controls(3,-2)
        self.assertEqual(available_controls(self.world,current,desired),desired)
        self.assertEqual(self.world.mobility[-1],6)
        self.assertTrue(consumable_trigger(self.world,self.frame,'damage_control')['triggered'])
        self.cruise[1]['data']['softCriticalEnabled'] = False
        self.build(2.)
        self.assertEqual(available_controls(self.world,current,desired),Controls(3,0))
        del self.cruise[0]['data']['softCriticalEnabled']
        self.build(3.)
        self.assertEqual(available_controls(self.world,current,desired),current)

    def test_bad_or_ambiguous_axis_stays_blocked(self):
        self.cruise.append(self.cruise[1])
        self.cruise[0]['data']['state'] = True
        self.build(10.)
        self.assertEqual(self.world.jammed_axes, {'telegraph','rudder'})

    def test_only_exact_rounded_damaged_upper_limit(self):
        config = resolve(4179507024)
        upper = round(2.*config.hull['rudderTime']/1.305, 3)
        self.assertEqual(upper,9.594)
        for flags, value, valid in ((RUDDER_JAM,upper,True), (0,upper,False),
                                    (RUDDER_JAM,upper+.001,False)):
            motion, issues = _motion_channels(config,(None,value,False,flags))
            self.assertEqual(not issues,valid)
            self.assertEqual(motion[1],value if valid else None)

    def test_stop_reverse_and_visibility_gaps(self):
        course = SurfaceCourse()
        for n in range(10):
            velocity = course.observe(n*.5, 3., 1-n*.03, 0.)
        self.assertAlmostEqual(velocity[1],-.06)
        for n in range(10,14):
            velocity = course.observe(n*.5, 3., .73, 0.)
        self.assertEqual(velocity,(0.,0.))
        self.assertIsNone(course.observe(8.1,3.,.71,0.))
        self.assertEqual(len(course.samples),1)
        self.assertIsNone(course.observe(8.4,3.,float('nan'),0.))
        self.assertFalse(course.samples)

    def test_turn_does_not_keep_previous_straight_course(self):
        course = SurfaceCourse()
        for i in range(10):
            course.observe(i*.5, 0., i*.035, 359.)
        for i in range(1,7):
            vx,vn = course.observe(4.5+i*.5,i*.035,.315,89.)
        self.assertAlmostEqual(vx,.07,places=4)
        self.assertLess(abs(vn),.001)
