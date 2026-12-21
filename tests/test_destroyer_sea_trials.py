"""Independent checks for the measured starboard stream and pursuit guide."""
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
import json

from experiments.destroyers.coverage import Footprint, Lane, contact_time
from experiments.destroyers.crossing import MEASURED, crossing_wave
from experiments.destroyers.motion import Contact, Course, XY, KNOT, unit, origin
from experiments.destroyers.scenarios import MARCEAU, KLEBER, KIT, platform, open_sea
from experiments.destroyers.strike import Budget, starboard
from experiments.destroyers.pursuit import chase_helm
from experiments.destroyers.training_input import TrainingSession
from experiments.destroyers.stream import split, moving_window
from wows_autopilot.control_rollout import Controls


class SeaTrials(TestCase):
    def test_keep_aft_stations_without_moving_the_turning_pivot(self):
        for ship, fore, aft in [(KLEBER, .102, .138), (4282267344, .093, .123)]:
            entity = Contact(43, XY(.19, .32), XY(.09, .1), -6.)
            target = Footprint.centreline(ship, entity, 357.)
            self.assertAlmostEqual(target.axial + target.length, fore)
            self.assertAlmostEqual(target.length - target.axial, aft)
            for time in (0., .2, 1., 5.2):
                self.assertLess((target.at(time)-entity.at(time)).norm(), 1.e-8)
                self.assertLess((target.inner_contact().at(time)-target.inner_at(time)).norm(), 1.e-8)
                self.assertLess((target.advance(time).inner_at(1.)-target.inner_at(time+1.)).norm(), 1.e-8)

    def test_gate_covers_correlated_clock_and_lane_limits(self):
        ship, model, own = platform(MARCEAU)
        mounts = starboard(ship)
        timing = MEASURED[ship.tubes.ammo_id]
        c = Course(model, own, Controls(4, 0), 2.)
        total = 0
        for v in (-55., -35., 41.):
            for x in (.575, .66, .74, .88):
                n = .42*x if v < 0 else .025
                body = Contact(16, XY(x, n), XY(0, v*KNOT))
                target = Footprint.centreline(KLEBER, body, 180. if v < 0 else 0.)
                bias = {m.key: (-2. if m.offset.north < -.03 else 0.) for m in mounts}
                band = crossing_wave(ship, mounts, c, target, open_sea(), 0., Budget(), bias)
                if band is None:
                    continue
                total += 1
                for mount in mounts:
                    for i, lag in enumerate(timing.effective_delays):
                        for dt in (-.08, -.025, .0, .045, .08):
                            pivot = c.at(timing.pivot_s + dt)
                            p = origin(pivot, mount.offset)
                            for end in (band.band.low - 2.15, band.band.high + 2.15):
                                angle = end + bias[mount.key]
                                for variation in (-.04, .04):
                                    for shift in (-.0025, .0025):
                                        o = p + unit(angle + 90.) * (timing.transverse_offsets_km[i]+shift)
                                        lane = Lane(mount.key, i, o, lag+dt+variation, angle,
                                                    60*KNOT, ship.tubes.arming_s, ship.tubes.range_km)
                                        self.assertIsNotNone(contact_time(target, lane))
        self.assertGreaterEqual(total, 6)

    def test_stopped_tail_and_interleaved_shot_ids(self):
        v = 60*KNOT
        racks = [(0., XY(0., 0.)), (.25, XY(0., .025))]
        shots = []
        for (epoch, p), ids in zip(racks, ((1, 2, 5), (3, 4, 6))):
            for i, lag, off in zip(ids, (.44, .58, .865), (.0075, 0., -.0075)):
                a = p + XY(.01, -off)
                t = epoch + lag + .01/v
                b = a + XY(v, 0.)
                shots.append(moving_window(i, [(t, a), (t+1, b), (t+2, b)]))
                self.assertAlmostEqual(shots[-1].velocity.norm(), v)
        order, cost = split(sorted(shots, key=lambda r: r.start), racks)
        self.assertGreater(cost, 1.)
        self.assertEqual([r.shot for r in order], [1, 2, 5, 3, 4, 6])
        with self.assertRaises(ValueError):
            split(order[:-1], racks)
        with self.assertRaises(ValueError):
            split(order, [racks[0], racks[0]])

    def test_unreachable_marker_is_not_usable(self):
        data = Path(__file__).with_name('fixtures') / 'dd-marceau-ocean.json'
        row = json.loads(data.read_bytes())
        for tube in row['tubes']:
            tube['marker'] = dict(unreachable=True, rotated=True, invalid=False)
        session = TrainingSession(dict(own=MARCEAU, other=4284429648, run='lab', session='lab'))
        sample = session.read(row)
        self.assertTrue(all(not st.aligned for st in sample.snapshot.status.values()))

    def test_parallel_and_opposite_errors_do_not_force_the_same_turn(self):
        for pid in (MARCEAU, KLEBER):
            for boost in (True, False):
                ship, model, own = platform(pid, KIT, pid == KLEBER, True, boost)
                for axis in (1., 175., 358.):
                    entity = Contact(14, unit(axis)*1.2 + unit(axis+90)*.75, unit(axis)*(30*KNOT))
                    target = Footprint.measured(4284429648, entity, axis)
                    for heading, sign in ((axis, 0), (axis - 20., 1), (axis + 20., -1)):
                        s = SimpleNamespace(model=model, self_state=replace(own, heading_deg=heading%360),
                                            control=Controls(4,0), target=target)
                        actual = chase_helm(s, axis, .75, narrow=False)
                        self.assertEqual(actual, sign * 2)
