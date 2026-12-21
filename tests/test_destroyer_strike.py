"""Ocean training is not available to the regular duty selector."""
from dataclasses import replace
import json
from pathlib import Path
from unittest import TestCase

from experiments.destroyers.scenarios import (MARCEAU, KLEBER, HARUGUMO, KIT, FLAG, platform,
                                              broadside, synthetic_mounts, open_sea)
from experiments.destroyers.coverage import Footprint, contact_time, fan_interval, Lane
from experiments.destroyers.motion import Contact, XY, KNOT, Course
from experiments.destroyers.strike import Budget, starboard, plan_pass, lanes, wave
from experiments.destroyers.pass_controller import StarboardPass
from experiments.destroyers.training_input import TrainingSession, Sample
from experiments.destroyers.clearance import Scene, Disk, Ally
from wows_autopilot.control_rollout import Controls


def exercise(k=MARCEAU, x=.86, n=3., v=28., other=4284429648):
    ship, m, own = platform(k, KIT if k == KLEBER else (FLAG,), k == KLEBER, True, True)
    ship = synthetic_mounts(ship, own)
    route = Course(m, own, Controls(4, 0), 20.)
    target = Footprint.measured(other, Contact(23, XY(x, n), XY(0., -v * KNOT)), 180.)
    f = replace(broadside(ship, own, selected=True), target=target.body)
    return ship, route, target, open_sea(), f


class Six(TestCase):
    def test_all_six_in_both_orders_across_aperture_and_origin_assumptions(self):
        for k in (MARCEAU, KLEBER):
            args = exercise(k)
            ship, route, target, _, _ = args
            pair = plan_pass(*args, Budget())
            self.assertIsNotNone(pair)
            self.assertLess(pair.slot_at, pair.first.epoch)
            self.assertGreater(pair.second.lookahead, 0.)
            for order in (starboard(ship), starboard(ship)[::-1]):
                for group, m in zip((pair.first, pair.second), order):
                    self.assertLessEqual(group.distance, 2.)
                    self.assertGreater(m.offset.x, 0)
                    for moving in (False, True):
                        for ray in lanes(ship, route, group, m, moving=moving):
                            for angle in (-1.8, -.8, 0., 1., 1.8):
                                self.assertIsNotNone(contact_time(target, replace(ray, yaw=group.yaw + angle)))
        with self.assertRaises(ValueError):
            starboard(platform(HARUGUMO)[0])

    def test_moving_footprint_interval_is_interior(self):
        _, _, target, _, _ = exercise()
        for rate in (-3., 0., 1., 4.):
            body = replace(target.body, point=XY(.8, .38), turn_dps=rate)
            cur = replace(target, body=body)
            arc = fan_interval(cur, XY(0, 0), 0., .165, 1., 8., erosion=.004)
            for i in range(101):
                lane = Lane('test', 0, XY(0, 0), 0., arc.low + (arc.high - arc.low) * i / 100, .165, 1., 8.)
                self.assertIsNotNone(contact_time(cur, lane))

    def test_clearance_is_mandatory(self):
        ship, c, t, scene, f = exercise()
        for world in (Scene(None, ()), Scene((), None), Scene((Disk(XY(0., .8), .05),), ()),
                      Scene((Disk(XY(.43, 2.), .75),), ()),
                      Scene((), (Ally(Contact(90, XY(0, 2.5), XY(0., -.01)), .1),))):
            self.assertIsNone(plan_pass(ship, c, t, world, f, Budget()))
        self.assertIsNone(plan_pass(ship, c, t, scene, replace(f, in_control=False), Budget()))
        self.assertIsNone(plan_pass(*exercise(x=-.86), Budget()))
        self.assertIsNone(plan_pass(*exercise(x=.12), Budget()))

    def test_only_observed_right_tubes(self):
        ship, c, t, s, f = exercise()
        self.assertIsNone(wave(ship, [next(m for m in ship.tubes.mounts if m.offset.x < 0)], c, t, s, 10., Budget()))
        self.assertIsNone(plan_pass(ship, c, t, s, f, Budget(position_error=.1)))
        self.assertIsNone(plan_pass(ship, c, t, s, f, Budget(acknowledgement=1.25)))

    def test_fresh_reload_and_lock(self):
        ship, c, target, sea, f = exercise()
        def sample(t, current, ready):
            return Sample({'time': t, 'opponent': 23, 'camera': {'isAnimating': False}},
                          c.at(t), Controls(4, 0), target.advance(t), current, ship,
                          c.models[0], ready, True)
        run = StarboardPass(0., scene=sea)
        ready = {m.key: 1 for m in ship.tubes.mounts}
        x = sample(1., replace(f, lock=None), ready)
        self.assertFalse(run.step(x, narrow_verified=True).click)
        self.assertEqual(run.step(x, narrow_verified=True).reason, 'old_sample')
        run.sent(x)
        self.assertEqual(run.step(sample(1.11, f, ready), narrow_verified=True).phase, 'pending')
        second = starboard(ship)[-1].key
        self.assertFalse(run.step(sample(1.28, f, {**ready, second: 3}), narrow_verified=True).click)
        self.assertEqual(run.used, {second})
        self.assertFalse(run.step(sample(1.34, f, ready), narrow_verified=True, permit=False).click)
        self.assertEqual(run.stopped, 'route_or_authority_lost')

    def test_one_preemptive_slot_change_no_toggle_during_cooldown_or_relock(self):
        ship, course, target, sea, f = exercise(x=.88, n=2.18, v=0.)
        driver = StarboardPass(0., scene=sea, automatic_slot=True)
        def frame(t, slot, lock=True):
            snap = replace(f, selection=replace(f.selection, slot=slot), lock=f.lock if lock else None)
            return Sample(dict(time=t, opponent=23, camera=dict(isAnimating=False)),
                          course.at(t), Controls(4, 0), target, snap, ship, course.models[0],
                          {m.key: 1 for m in ship.tubes.mounts}, True)
        first = driver.step(frame(0., 0), narrow_verified=True)
        self.assertEqual(first.slot, 2)
        self.assertFalse(first.click)
        driver.switched(0.)
        pending = driver.step(frame(.06, 0), narrow_verified=True)
        self.assertIsNone(pending.slot)
        self.assertFalse(pending.click)
        self.assertIsNone(driver.step(frame(.15, 2), narrow_verified=True).slot)
        lost = driver.step(frame(.22, 2, False), narrow_verified=True)
        self.assertFalse(lost.click)
        self.assertIsNone(lost.slot)
        self.assertEqual(driver.step(frame(.30, 0), narrow_verified=True).reason, 'not_torpedo')
        with self.assertRaises(ValueError):
            driver.switched(.31)

    def test_measured_marceau_hud_and_rack_positions(self):
        # Ocean A. Normalized identities, empty equipment slot and real offsets.
        row = json.loads(Path(__file__).with_name('fixtures').joinpath('dd-marceau-ocean.json').read_bytes())
        s = TrainingSession(dict(own=MARCEAU, other=4284429648, run='lab', session='lab'))
        obs = s.read(row)
        self.assertAlmostEqual(obs.model.parameters.propulsion.max_forward, 46.2)
        self.assertAlmostEqual(obs.ship.tubes.speed_kn, 60.)
        mounts = sorted(starboard(obs.ship), key=lambda m: m.key)
        self.assertEqual([m.key for m in mounts], ['HP_FGT_2', 'HP_FGT_4'])
        self.assertAlmostEqual(mounts[0].offset.north, -.00271, places=4)
        self.assertAlmostEqual(mounts[1].offset.north, -.05764, places=4)
        self.assertFalse(obs.snapshot.lock)
        self.assertFalse(obs.settled)

    def test_nontraining_sessions_never_accepted(self):
        plan = dict(own=MARCEAU, other=4284429648, run='test', session='now')
        info = dict(battleType='TrainingBattle', mapName='IDS_SPACES/00_CO_OCEAN',
                    scenario='ST_Test', isReplayPlaying=False)
        row = dict(run='test', session='now', info=info, active=True, self=1, opponent=2, seq=10,
                   ammo=4276503376, camera=dict(observing=False, isTactical=False, isBinocular=False),
                   poses={'1': dict(parameter=MARCEAU, hp=20000), '2': dict(parameter=4284429648, hp=80000)})
        s = TrainingSession(plan)
        self.assertIsNotNone(s.validate(row))
        with self.assertRaises(ValueError):
            s.validate(row)
        for bad in [dict(seq=11, active=False), dict(seq=11, session='other'),
                    dict(seq=11, info={**info, 'isReplayPlaying':True}),
                    dict(seq=11, info={**info, 'battleType':'EventBattle'}),
                    dict(seq=11, poses={**row['poses'], '3':{}})]:
            with self.assertRaises(ValueError):
                s.validate({**row, **bad})
