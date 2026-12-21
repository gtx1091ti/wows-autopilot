"""Threat vetoes and actual observations take precedence over a predicted window."""
from dataclasses import replace
import math
import unittest

from experiments.destroyers.clearance import Ally, Disk, Scene, corridor_distance
from experiments.destroyers.intercept import he_time, solve, straight_time
from experiments.destroyers.motion import Contact, Course, KNOT, XY, difference, origin
from experiments.destroyers.profiles import bind_positions, profile
from experiments.destroyers.receipt import ReplayLedger
from experiments.destroyers.scenarios import (HARUGUMO, KLEBER, MARCEAU, TIMING,
                                              broadside, open_sea, platform, synthetic_mounts)
from experiments.destroyers.window import review, search
from wows_autopilot.control_rollout import Controls


class Geometry(unittest.TestCase):
    def test_position_binding_not_based_on_quadrants(self):
        for param in (KLEBER, MARCEAU):
            ship, _, own = platform(param)
            self.assertTrue(all(m.offset.north < 0 for m in ship.tubes.mounts))
            for heading in (0., 90., 180., 270., 359.9):
                pose = replace(own, x=3.2, north=7.1, heading_deg=heading)
                bound = synthetic_mounts(ship, pose)
                for m, b in zip(ship.tubes.mounts, bound.tubes.mounts):
                    self.assertEqual(m.key, b.key)
                    self.assertLess((m.offset - b.offset).norm(), 1e-12)
                    self.assertTrue(b.measured)
                points = [origin(pose, m.offset) for m in ship.tubes.mounts]
                self.assertIsNone(bind_positions(ship.tubes, pose, points, uncertainty_km=.04))
                for broken in (points[:-1], [points[1]] + points[1:]):
                    self.assertIsNone(bind_positions(ship.tubes, pose, broken, uncertainty_km=.001))

    def test_sector_wrap_and_bearing(self):
        mount = profile(KLEBER).main.mounts[0]
        self.assertAlmostEqual(mount.traverse(-150, 150), 300)  # cannot slew through aft stop
        self.assertAlmostEqual(mount.traverse(359, 1), 2)
        self.assertFalse(mount.can_fire(180))
        self.assertEqual(mount.traverse(0, 170), math.inf)
        port, starboard = profile(KLEBER).tubes.mounts[:2]
        self.assertTrue(port.can_fire(-90))
        self.assertFalse(port.can_fire(90))
        self.assertTrue(starboard.can_fire(90))
        self.assertFalse(starboard.can_fire(18))
        self.assertTrue(starboard.can_fire(19))

    def test_specific_he_and_torpedo_times(self):
        self.assertAlmostEqual(he_time(profile(HARUGUMO).main, 10.), 6.3)
        self.assertAlmostEqual(he_time(profile(KLEBER).main, 10.), 5.7)
        self.assertAlmostEqual(he_time(profile(MARCEAU).main, 10.), 7.9)
        with self.assertRaises(ValueError):
            he_time(profile(MARCEAU).main, 12.)
        for param, speed in ((KLEBER, 75), (MARCEAU, 60)):
            ship, _, own = platform(param)
            m = ship.tubes.mounts[1]
            t = Contact(3, origin(own, m.offset) + XY(1., 0.), XY(0., 0.))
            self.assertAlmostEqual(solve(ship.tubes, m, own, t, 0.).flight, 1 / (speed * KNOT))
            self.assertIsNone(solve(ship.tubes, m, own, replace(t, point=XY(11., 0.)), 0.))

    def test_intercept_time_includes_preparation_once(self):
        for param in (KLEBER, MARCEAU):
            ship, model, own = platform(param)
            state = Course(model, own, Controls(4, 2), 1.).at(.61)
            for yaw in (-4., 0., 4.):
                target = Contact(7, XY(1., .3), XY(0., -.075), yaw)
                for battery in (ship.main, ship.tubes):
                    m = battery.mounts[1]
                    hit = solve(battery, m, state, target, .61)
                    self.assertLess((hit.end - target.at(.61 + hit.flight)).norm(), 1e-9)
                    self.assertEqual(hit.start, origin(state, m.offset))
                    if battery.flight_s:
                        self.assertAlmostEqual(hit.flight, he_time(battery, hit.distance), places=7)
                    else:
                        self.assertAlmostEqual(hit.distance, battery.speed_kn * KNOT * hit.flight, places=7)

    def test_no_spurious_ballistic_roots(self):
        self.assertIsNone(straight_time(XY(1., 0.), XY(.1, 0.), .1))
        self.assertIsNone(straight_time(XY(1., 0.), XY(0., .2), .1))
        self.assertAlmostEqual(straight_time(XY(1., 0.), XY(-.1, 0.), .1), 5.)
        self.assertAlmostEqual(straight_time(XY(1., 0.), XY(-.2, 0.), .1), 1 / .3)

    def test_corridor_catches_between_tick_crossing(self):
        # Crosses during a 1/30 second interval, missed at both ends.
        p, v = XY(.001, -.003), XY(0., .19)
        self.assertGreater(p.norm(), .0015)
        self.assertGreater((p + v * (1 / 30)).norm(), .0015)
        self.assertLess(corridor_distance(p, v, 1 / 30, .0015, .001), 0)
        for speed in (0., .001, .1):
            velocity = XY(0., speed)
            gap = corridor_distance(XY(.12, -.4), velocity, 8., .01, .02)
            brute = min((XY(.12, -.4) + velocity * (t * .001)).norm() - .01 - .00002 * t
                        for t in range(8001))
            self.assertAlmostEqual(gap, brute, places=6)


class Windows(unittest.TestCase):
    def setUp(self):
        ship, model, self.own = platform(KLEBER)
        self.ship = synthetic_mounts(ship, self.own)
        self.c = Course(model, self.own, Controls(4, 0), 1.2)
        self.f = broadside(self.ship, self.own, selected=True)
        self.plan = search(self.ship, self.c, self.f, open_sea(), TIMING, 1.).plan

    def check(self, frame=None, scene=None, ship=None, plan=None):
        return review(ship or self.ship, self.c, frame or self.f, scene or open_sea(),
                      TIMING, plan or self.plan)

    def update(self, key, **changes):
        status = self.f.status.copy()
        status[key] = replace(status[key], **changes)
        return replace(self.f, status=status)

    def test_port_starboard_and_heading_wrap(self):
        for param in (KLEBER, MARCEAU):
            ship, model, own = platform(param)
            for side, index in ((1, (2, 4)), (-1, (1, 3))):
                for heading in (0., 90.2, 269.8, 359.9):
                    o = replace(own, heading_deg=heading)
                    c = Course(model, o, Controls(4, 0), 1.)
                    f = broadside(ship, o, side=side, selected=True)
                    p = search(ship, c, f, open_sea(), TIMING, 1.).plan
                    if side < 0:
                        self.assertIsNone(p)
                        continue
                    self.assertEqual(p.issue_in, 0.)
                    self.assertEqual(p.keys, tuple('HP_FGT_' + str(i) for i in index))
                    self.assertAlmostEqual(difference(p.camera_yaw, f.camera), 0.)

    def test_parallel_camera_and_switch(self):
        f = broadside(self.ship, self.own, camera_delta=45)
        plan = search(self.ship, self.c, f, open_sea(), TIMING, 1.).plan
        self.assertEqual(plan.weapon, 'torpedo')
        self.assertGreaterEqual(plan.issue_in, TIMING.switch_s)
        self.assertLess(plan.issue_in, TIMING.switch_s + TIMING.camera_start_s + 45 / TIMING.camera_dps)
        self.assertAlmostEqual(plan.release_in - plan.issue_in, TIMING.trigger_s)
        self.assertEqual(self.check(frame=f, plan=plan).reason, 'wrong_ammo')

    def test_intersection_is_not_averaging_mismatched_tubes(self):
        f = replace(self.f, aim_radius=.005)
        result = search(self.ship, self.c, f, open_sea(), TIMING, .7)
        self.assertIn('torpedo:no_common_angle', result.rejected)
        self.assertIsNone(result.plan)

    def test_no_mode_loop_on_blocked_unready_or_out_of_domain(self):
        terrain = Scene((Disk(XY(.5, 0.), .2),), (), lambda *a: True)
        broken = {k: replace(s, intact=False) if 'FGT' in k else s for k, s in self.f.status.items()}
        for frame, scene, reason in [(self.f, terrain, 'island'),
                                     (replace(self.f, status=broken), open_sea(), 'unready'),
                                     (broadside(self.ship, self.own, distance=2.5), open_sea(), 'outside_experiment'),
                                     (broadside(self.ship, self.own, distance=.29), open_sea(), 'arming')]:
            result = search(self.ship, self.c, frame, scene, TIMING, 1.)
            self.assertIn('torpedo:' + reason, result.rejected)
            self.assertIsNone(result.plan)

    def test_interlock_unknown_and_other_boats(self):
        self.assertIsNotNone(self.check().plan)
        self.assertEqual(self.check(ship=profile(KLEBER)).reason, 'unverified_pivots')
        self.assertEqual(self.check(scene=Scene(None, ())).reason, 'unknown_water')
        self.assertEqual(self.check(scene=Scene((), None)).reason, 'unknown_water')
        self.assertEqual(self.check(scene=Scene((Disk(XY(.50, 0.), .01),), ())).reason, 'island')
        # Centre line misses a small rock at y=0.020. An outer ray still crosses it.
        self.assertEqual(self.check(scene=Scene((Disk(XY(.63, .020), .002),), ())).reason, 'island')
        boat = Ally(Contact(80, XY(1.4, -.7), XY(0., .1)), .02)
        self.assertEqual(self.check(scene=Scene((), (boat,))).reason, 'ally')
        away = Ally(Contact(81, XY(1.4, -.7), XY(0., -.1)), .02)
        self.assertEqual(self.check(scene=Scene((), (away,))).reason, 'ok')

    def test_user_lock_and_priority(self):
        cases = [({'lock': (23, 10)}, 'changed_lock'), ({'lock': None}, 'no_current_lock'),
                 ({'lock': (24, 9)}, 'no_current_lock'), ({'pending': True}, 'pending_receipt'),
                 ({'in_control': False}, 'manual'), ({'course_clear': False}, 'navigation_veto'),
                 ({'camera': 180}, 'camera_error')]
        for kwargs, why in cases:
            self.assertEqual(self.check(frame=replace(self.f, **kwargs)).reason, why)

    def test_real_slot_semantics_and_identity(self):
        # Training Q f681->682 changed 0->2, though main ammo stayed AP.
        main = 4171219760
        torpedo = self.ship.tubes.ammo_id
        for code, kit, reason in [(0, torpedo, 'wrong_ammo'), (2, torpedo, 'ok'),
                                  (None, torpedo, 'unknown_weapon'), (2, None, 'wrong_ammo')]:
            selection = replace(self.f.selection, slot=code, main=main, torpedoes=kit)
            self.assertEqual(self.check(frame=replace(self.f, selection=selection)).reason, reason)
        self.assertEqual(self.check(ship=profile(MARCEAU)).reason, 'wrong_hull')

    def test_rotation_and_damage_at_last_observation(self):
        key = self.plan.keys[0]
        self.assertEqual(self.check(frame=self.update(key, world_yaw=75)).reason, 'muzzle_error')
        self.assertEqual(self.check(frame=self.update(key, aligned=False)).reason, 'unconfirmed_rotation')
        self.assertEqual(self.check(frame=self.update(key, ready_in=5)).reason, 'changed_mount_set')
        self.assertEqual(self.check(frame=self.update(key, intact=False)).reason, 'changed_mount_set')
        empty = replace(self.f, status={})
        self.assertEqual(self.check(frame=empty).reason, 'unknown_mount')

    def test_separate_he_trajectory_gate(self):
        for dist in (1., 3., 8., 11.):
            ship, model, own = platform(HARUGUMO)
            course = Course(model, own, Controls(4, 0), 1.)
            snap = broadside(ship, own, distance=dist)
            scene = Scene(None, None, lambda *a: True)
            p = search(ship, course, snap, scene, TIMING, 1.)
            self.assertEqual((p.plan.weapon, p.plan.barrels), ('he', 10))
            self.assertIsNone(search(ship, course, snap, Scene((), ()), TIMING, 1.).plan)
            self.assertIsNone(search(ship, course, snap, Scene((), (), lambda *a: False), TIMING, 1.).plan)

    def test_receipt_authorizes_only_remaining_mount_after_replan(self):
        log = ReplayLedger()
        attempt = lambda n, f, p: log.try_simulated_release(n, self.ship, self.c, f, open_sea(), TIMING, p)
        self.assertIsNotNone(attempt(1, self.f, self.plan).plan)
        self.assertEqual(attempt(1, self.f, self.plan).reason, 'stale_frame')
        self.assertEqual(attempt(2, self.f, self.plan).reason, 'pending_receipt')
        # The client can choose the second launcher first.
        after = self.update(self.plan.keys[-1], ready_in=77)
        self.assertEqual(log.observe(3, after), 'confirmed')
        self.assertEqual(attempt(4, after, self.plan).reason, 'changed_mount_set')
        plan = search(self.ship, self.c, after, open_sea(), TIMING, 1.).plan
        self.assertEqual(plan.keys, (self.plan.keys[0],))
        self.assertIsNotNone(attempt(5, after, plan).plan)
        self.assertEqual(log.confirmed, [(1, 3, (self.plan.keys[-1],))])

    def test_unattributed_receipt_is_not_evidence(self):
        log = ReplayLedger()
        log.try_simulated_release(1, self.ship, self.c, self.f, open_sea(), TIMING, self.plan)
        self.assertEqual(log.observe(2, replace(self.f, in_control=False)), 'unattributed')
        self.assertEqual(log.observe(3, self.update(self.plan.keys[0], ready_in=77)), 'unattributed')
        self.assertEqual(log.confirmed, [])
