"""Offline only. The same numerical inputs must agree on both fleet code paths."""
from dataclasses import asdict, replace
import json
import math
from pathlib import Path
import subprocess
import unittest

import numpy as np

from experiments.destroyers.effects import armed_profile, speed_branches
from experiments.destroyers.motion import Change, Contact, Course, EffectChange, XY, difference
from experiments.destroyers.observations import observe
from experiments.destroyers.profiles import audited, profile
from experiments.destroyers.scenarios import (KLEBER, MARCEAU, HARUGUMO, KIT, ENGINE, FLAG,
                                              STEERING, platform)
from wows_autopilot.control_rollout import Controls
from wows_autopilot.ship_identity import KLEBER_FAMILY
from wows_autopilot.fleet_motion import fleet_model, resolve

ROOT = Path(__file__).resolve().parents[1]


class Profiles(unittest.TestCase):
    def test_only_kleber_family_is_eligible_for_knife_duty(self):
        self.assertIs(audited()['offline_only'], True)
        roles = json.loads((ROOT / 'assets/fleet/roles.json').read_bytes())['roles']
        self.assertEqual({e['solver'] for e in roles.values()}, {'secondary_surface','knife_destroyer','open_water_gunnery'})
        self.assertEqual(set(roles['knife_destroyer']['ships']),set(KLEBER_FAMILY))
        self.assertIn(MARCEAU,roles['open_water_destroyer']['ships'])
        self.assertFalse({n for item in roles.values() for n in item['ships']} & {HARUGUMO})

    def test_roles_not_named_tactical_branches(self):
        self.assertEqual(profile(KLEBER).role, profile(MARCEAU).role)
        self.assertNotEqual(profile(KLEBER).role, profile(HARUGUMO).role)
        self.assertIsNone(profile(HARUGUMO).tubes)
        for kit, speed in [('A1_Torpedoes', 67), ('A2_Torpedoes', 76)]:
            tube = profile(HARUGUMO, kit).tubes
            self.assertEqual(tube.speed_kn, speed)
            self.assertEqual([m.barrels for m in tube.mounts], [6])
            mount, = tube.mounts
            self.assertTrue(all(mount.can_fire(a) for a in (90, -90)))
            self.assertFalse(any(mount.can_fire(a) for a in (0, 49, -49, 145, -145, 180)))
        with self.assertRaises(ValueError):
            profile(KLEBER, 'A2_Torpedoes')

    def test_effect_components_not_confounded(self):
        cfg = resolve(KLEBER, KIT)
        no = armed_profile(cfg, learned=False)
        yes = armed_profile(cfg, learned=True)
        self.assertAlmostEqual(no.main.mounts[0].reload_s, 7 * .88)
        self.assertAlmostEqual(yes.main.mounts[0].reload_s, 6.468)
        self.assertAlmostEqual(yes.main.mounts[0].dps, 8.7)
        self.assertAlmostEqual(yes.tubes.mounts[0].dps, 30)
        self.assertEqual(yes.tubes, no.tubes)
        self.assertEqual(profile(KLEBER).tubes.mounts[0].dps, 25)
        self.assertNotEqual(yes.tubes.speed_kn, profile(MARCEAU).tubes.speed_kn)
        self.assertAlmostEqual(armed_profile(resolve(HARUGUMO), learned=True).main.mounts[0].reload_s,
                               3.15)

    def test_same_visibility_rule_across_hulls_and_boost(self):
        for parameter in (KLEBER, MARCEAU, HARUGUMO):
            for on in (False, True):
                cfg = resolve(parameter, [FLAG], boost=on)
                base = cfg.hull['maxSpeed'] * (1 + cfg.engine['speedCoef'])
                boost = cfg.boost.get('boostCoeff', 0.)
                cases = speed_branches(cfg, learned=True, detected=None)
                self.assertEqual(set(cases), {'visible', 'concealed'})
                for detected in (False, True):
                    branch, = speed_branches(cfg, learned=True, detected=detected).values()
                    self.assertEqual(branch, cases['visible' if detected else 'concealed'])
                    speed = branch.inputs().propulsion.max_forward
                    self.assertAlmostEqual(speed, base * (1.05 * (1. if detected else 1.08) + boost))
                self.assertEqual(speed_branches(cfg, learned=False, detected=False), {'base': cfg})

    def test_torpedo_skill_is_independent(self):
        base = armed_profile(resolve(MARCEAU, KIT), learned=False)
        kit = armed_profile(resolve(MARCEAU, KIT), learned=False, torpedo_speed=True, torpedo_reload=True)
        self.assertAlmostEqual(kit.tubes.mounts[0].reload_s, 142 * .9)
        self.assertAlmostEqual(kit.tubes.speed_kn, 60 * 1.05)
        self.assertEqual(base.main, kit.main)

    def test_effective_panel_is_not_multiplied_again(self):
        cfg = resolve(KLEBER, KIT, boost=True)
        for detected in (True, False, None):
            panel, = speed_branches(cfg, learned=True, detected=detected, panel_kn=58.7).values()
            self.assertAlmostEqual(panel.inputs().propulsion.max_forward, 58.7)
        with self.assertRaises(ValueError):
            speed_branches(cfg, learned=True, detected=True, panel_kn=0.)
        with self.assertRaises(ValueError):
            speed_branches(resolve(4284429648), learned=True, detected=False)


class Trajectories(unittest.TestCase):
    def test_setting_changes_use_effective_times(self):
        _, m, s = platform(KLEBER)
        c = Course(m, s, Controls(4, 0), .5,
                   [Change(.13, rudder=2), Change(.17, telegraph=2), Change(.21, rudder=0)])
        manual = s
        for t, gear, helm, length in ((.05, 4, 0, .05), (.1, 4, 0, .05), (.13, 4, 0, .03),
                                      (.15, 4, 2, .02), (.17, 4, 2, .02), (.2, 2, 2, .03),
                                      (.21, 2, 2, .01), (.25, 2, 0, .04)):
            manual = m.advance(manual, Controls(gear, helm), length)
            self.assertAlmostEqual(c.at(t).north, manual.north, places=10)
            self.assertAlmostEqual(c.at(t).rudder_fraction, manual.rudder_fraction, places=10)
        twice = c.at(.275)
        c.at(.268)
        self.assertEqual(c.at(.275), twice)
        self.assertGreater(c.at(.25).yaw_rate_deg_s, 0)
        with self.assertRaises(ValueError):
            c.at(.51)

    def test_simultaneous_axes_and_conflict(self):
        _, m, s = platform(MARCEAU)
        one = Course(m, s, Controls(4, 0), 1., [Change(.12, 2, -2)])
        split = Course(m, s, Controls(4, 0), 1., [Change(.12, 2), Change(.12, rudder=-2)])
        self.assertEqual(one.states, split.states)
        with self.assertRaises(ValueError):
            Course(m, s, Controls(4, 0), 1., [Change(.12, 3), Change(.12, 2)])

    def test_spotting_transition_is_not_a_speed_jump(self):
        _, hidden, s = platform(KLEBER, KIT, True, False, True)
        _, visible, _ = platform(KLEBER, KIT, True, True, True)
        s = replace(s, boost_remaining_s=.37, rudder_fraction=.6, yaw_rate_deg_s=5.)
        for edge in (.17, .37, .49):
            a = Course(hidden, s, Controls(4, 2), 1.)
            b = Course(hidden, s, Controls(4, 2), 1., effects=[EffectChange(edge, visible)])
            for field in ('speed_knots', 'north', 'x', 'yaw_rate_deg_s', 'rudder_fraction'):
                self.assertAlmostEqual(getattr(a.at(edge), field), getattr(b.at(edge), field))
            self.assertEqual(b.at(1.).boost_remaining_s, 0)
            self.assertLess(b.at(1.).speed_knots, a.at(1.).speed_knots)
        with self.assertRaises(ValueError):
            Course(hidden, s, Controls(4, 0), 1., effects=[EffectChange(.1, platform(MARCEAU)[1])])

    def test_heading_wrap_and_continuous_turn(self):
        self.assertAlmostEqual(difference(.1, 359.9), .2)
        self.assertAlmostEqual(difference(359.9, .1), -.2)
        t = Contact(1, XY(0., 0.), XY(0., .1), 90.)
        self.assertAlmostEqual(t.at(1.).north, .2 / math.pi)
        self.assertAlmostEqual(t.at(1.).x, .2 / math.pi)
        self.assertLess(t.at(4.).norm(), 1e-8)
        self.assertLess((replace(t, turn_dps=1e-9).at(3.) - XY(0, .3)).norm(), 1e-8)

    def test_estimator_cannot_see_future(self):
        cfg = resolve(KLEBER, KIT, boost=True)
        hidden = speed_branches(cfg, learned=True, detected=False)['concealed']
        m, _ = fleet_model(cfg)
        turbo, _ = fleet_model(hidden)
        models = {True: (m, math.radians(30), cfg, {}, turbo, armed_profile(cfg, learned=True))}
        t = np.arange(0., 2., .125)
        initial = dict(pose=np.array([[i, .01, i * .1578, 0.] for i in t]),
                       rudder=np.array([[1.125, .5235988]]), speed=np.array([[0., 307.]]),
                       boost=np.array([[0., 1.]]), direction=np.array([[0., 1.]]),
                       thrust=np.array([[0., 10.]]))
        now = observe(initial, 1.5, models)
        self.assertIs(now.model, turbo)
        changed = {key: np.vstack((arr[arr[:, 0] <= 1.5], [1.501] + [0.] * (arr.shape[1] - 1)))
                   for key, arr in initial.items()}
        self.assertEqual(observe(changed, 1.5, models), now)
        slower = dict(initial, speed=np.array([[0., 307.], [1.25, 301.]]))
        self.assertIs(observe(slower, 1.5, models).model, m)

    def test_past_only_endpoint_velocity_and_gaps(self):
        from experiments.destroyers.training_input import instantaneous
        points = [(t, XY(8 + .12*t - .007*t*t, -5. + .03*t), 40.)
                  for t in np.arange(-40, 1) / 60]
        estimate = instantaneous(points)
        self.assertAlmostEqual(estimate.x, .12, places=9)
        self.assertAlmostEqual(estimate.north, .03, places=9)
        self.assertIsNone(instantaneous(points[:4]))
        self.assertIsNone(instantaneous(points[:12] + points[-12:]))
        corrupted = list(points)
        corrupted[-1] = (0., XY(8.03, -5.), 40.)
        self.assertIsNone(instantaneous(corrupted))

    def test_python_js_and_tactical_board(self):
        ticks = [[g, h, .05] for g, h, count in
                 ((4, 1, 8), (2, -2, 19), (4, 2, 40), (0, 0, 5), (-1, -1, 8))
                 for _ in range(count)]
        for parameter, kit in ((KLEBER, KIT), (MARCEAU, (FLAG, STEERING)), (HARUGUMO, (ENGINE,))):
            cfg = resolve(parameter, kit, boost=True)
            for hidden in (True, False):
                chosen, = speed_branches(cfg, learned=True, detected=not hidden).values()
                model, bundle = fleet_model(chosen)
                initial = replace(platform(parameter, kit, True, not hidden, True)[2],
                                  heading_deg=359.5, boost_remaining_s=.63)
                data = dict(bundle=bundle, cases=[dict(id=parameter, ticks=ticks, initial=asdict(initial))])
                expected = json.loads(subprocess.check_output(['node', 'tools/check_shared_motion.cjs'],
                    cwd=ROOT, input=json.dumps(data).encode(), timeout=12))[0]
                state = initial
                for i, (gear, rudder, dt) in enumerate(ticks):
                    state = model.advance(state, Controls(gear, rudder), dt)
                    for branch in ('trace', 'board_trace'):
                        for key in ('x', 'north', 'heading_deg', 'speed_knots', 'yaw_rate_deg_s',
                                    'course_slip_deg', 'rudder_fraction', 'engine_power'):
                            self.assertAlmostEqual(getattr(state, key), expected[branch][i][key],
                                                   delta=1e-8, msg=(parameter, hidden, branch, i, key))
