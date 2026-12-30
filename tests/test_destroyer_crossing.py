"""Coverage of the measured-aperture family is not a server hit guarantee."""
from collections import deque
from unittest import TestCase

from experiments.destroyers.coverage import Footprint, Lane, contact_time
from experiments.destroyers.crossing import MEASURED, crossing_wave
from experiments.destroyers.motion import Contact, Course, unit, XY, KNOT
from experiments.destroyers.scenarios import MARCEAU, KLEBER, platform, open_sea
from experiments.destroyers.strike import Budget, starboard
from experiments.destroyers.training_input import track_contact
from wows_autopilot.control_rollout import Controls


class FastCrossing(TestCase):
    def test_independent_rays_at_both_continuous_limits(self):
        ship, model, own = platform(MARCEAU)
        course = Course(model, own, Controls(4, 0), 2.)
        timing = MEASURED[ship.tubes.ammo_id]
        count = 0
        for speed in (35., 41., 46., 49.):
            v = XY(0., -speed * KNOT)
            for d in (.48, .58, .69, .78):
                contact = Contact(8, XY(d, d * speed / 60 + .10), v)
                target = Footprint.centreline(KLEBER, contact, 180.)
                candidate = crossing_wave(ship, starboard(ship), course, target, open_sea(), 0., Budget())
                if not candidate:
                    continue
                count += 1
                for mount in starboard(ship):
                    for i, delay in enumerate(timing.effective_delays):
                        for trigger_error in (-.02, .02):
                            pose = course.at(timing.pivot_s + trigger_error)
                            p = XY(pose.x, pose.north) + mount.offset.rotated(pose.heading_deg)
                            for bearing in (candidate.band.low - 2.1, candidate.band.high + 2.1):
                                for variation in (-.055, .055):
                                    start = p + unit(bearing + 90) * timing.transverse_offsets_km[i]
                                    lane = Lane(mount.key, i, start, delay + variation, bearing,
                                                60 * KNOT, ship.tubes.arming_s, ship.tubes.range_km)
                                    self.assertIsNotNone(contact_time(target, lane))
        self.assertGreaterEqual(count, 10)

    def test_repeated_hud_positions_do_not_change_velocity(self):
        q = deque()
        for i in range(120):
            t = i / 60
            last = int(i / 12) * .2
            pos, hd, v, w, valid = track_contact(q, t, XY(1., 10. - .12 * last), 180.)
        self.assertTrue(valid)
        self.assertAlmostEqual(v.north, -.12, places=6)
        self.assertAlmostEqual(pos.north, 10. - .12 * t, places=6)
        self.assertFalse(track_contact(q, t + .6, pos, hd)[-1])

    def test_unmeasured_timing_cannot_issue_a_narrow_target_solution(self):
        ship, m, own = platform(KLEBER)
        target = Footprint.centreline(MARCEAU, Contact(1, XY(.65, .4), XY(0., -.1)), 180.)
        self.assertIsNone(crossing_wave(ship, starboard(ship), Course(m, own, Controls(4,0), 2.),
                                        target, open_sea(), 0., Budget()))
