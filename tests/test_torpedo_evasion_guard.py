"""User ruling 2026-12-13 (live battle 3): the Python execution guard judges torpedoes with the same hull-capsule
gap as torpedo_evasion.js / platform_safety.js, compares the worst gap with holding, and judges a committed
evasion program as a whole."""
import json
from dataclasses import replace
from math import pi
from pathlib import Path
import subprocess
import unittest

from wows_autopilot.control_rollout import Controls, MotionState
from wows_autopilot.motion_runtime import load_shared_motion
from wows_autopilot.navigation_validation import steering_context, validate_navigation, torpedo_program_schedule
from wows_autopilot.world_state import Battlefield, ShipState

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = json.loads((ROOT/'tests/fixtures/battle3_torpedo_fan.json').read_text(encoding='utf8'))


def arena():
    return {'mapName': 'test-map', 'calibrationId': 'test-map-layout', 'source': 'synthetic test geometry',
            'frame': 'centered_east_north_km', 'widthKm': 36, 'heightKm': 36,
            'obstacles': [], 'searchWaypoints': [{'x': 0, 'n': 0}]}


def battle3(seq):
    """Battle 3 pose and first torpedo wave, moved to the centre of an empty 36 km test map."""
    return fan_world(FIXTURE['starts'][str(seq)])


def fan_world(start):
    s = start['initial']
    dx, dn = 18-s['x'], 18-s['north']
    own = ShipState(1, 1, True, 'Battleship', True, 76100, 76100, (0., 0.), (.5, .5), s['heading_deg'], None, None,
                    False, None, map_velocity_xy=(0., 0.))
    world = Battlefield('session', 1, 10, 100., 0., 'test-map', 'ST_Test', 1, s['speed_knots'],
                        start['current']['telegraph'], start['current']['rudder'], s['rudder_fraction']*pi/6, .03,
                        (own,), (), (), 36, 36)
    raw, tracks = [], []
    for t in start['tracks']:
        x, n = t['x']+dx, t['n']+dn
        raw.append({'uiId': t['id'][0], 'shotId': t['id'][1], 'ownerTeamId': 2,
                    'position': {'x': (x-18)/.03, 'z': (n-18)/.03}})
        tracks.append({'id': list(t['id']), 'x': x, 'north': n, 'vx': t['vx'], 'vn': t['vn'],
                       'velocity_known': True, 'uncertainty_km': t['uncertainty']})
    frame = {'schema': 2, 'battle_started': True, 'session': 'session', 'battle_serial': 1, 'sequence': 10,
             'game_clock': 100., 'visible_torpedoes': raw}
    fields = {k: s[k] for k in ('x', 'north', 'heading_deg', 'speed_knots', 'rudder_fraction', 'yaw_rate_deg_s',
                                'engine_power', 'engine_previous_gear', 'engine_downshift', 'course_slip_deg',
                                'turn_drag_fraction', 'engine_cruising')}
    motion = MotionState(**fields)
    return world, frame, motion, tracks


class TorpedoEvasionGuardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.model, cls.bundle = load_shared_motion(ROOT, None, 'output/controlled-motion-candidate-v9.json')

    def validate(self, seq, desired, **kwargs):
        world, frame, motion, tracks = battle3(seq)
        return validate_navigation(world, frame, motion, desired, self.model.parameters, arena(), tracks, 100.,
                                   dynamics=self.model, **kwargs)

    def test_battle3_comb_is_allowed_against_the_latched_order(self):
        # Battle 3 (24458 s): the hard-left comb was vetoed for 16 s by the 200 m centre-distance rule.
        comb = self.validate(330, Controls(4, -2))
        self.assertTrue(comb['allowed'], comb['hazards'])
        held = min(comb['torpedo_hold_baseline_km'].values())
        self.assertLess(held, 0)
        self.assertGreater(min(t['metrics']['torpedo_clearance_km'] for t in comb['trajectories']), held)

    def test_change_that_worsens_the_worst_torpedo_gap_is_vetoed(self):
        # Battle 3 (24457 s): stopping while the right rudder stays latched brings the fan closer than holding.
        stop = self.validate(327, Controls(0, 2))
        worst = min(t['metrics']['torpedo_clearance_km'] for t in stop['trajectories'])
        self.assertLess(worst, min(stop['torpedo_hold_baseline_km'].values()))
        self.assertFalse(stop['allowed'])
        self.assertTrue(any(h['kind'] == 'observed_torpedo_path' for h in stop['hazards']))

    def test_program_gap_matches_the_js_planner_and_the_program_is_judged_whole(self):
        world, frame, motion, tracks = battle3(327)
        ctx = steering_context(world, frame, motion, self.model.parameters, arena(), tracks, 100.)
        js = """const a=JSON.parse(require('fs').readFileSync(0,'utf8'));
        const m=require('./wows_autopilot/shared_motion').createDynamics(a.bundle);
        const E=require('./wows_autopilot/torpedo_evasion');
        const ev=new E.TorpedoEvasion(),r=ev.update(m,a.ctx,{telegraph:4,rudder:2},100);
        const phases=r.report.phases.map(p=>({at:p.at,telegraph:p.telegraph,rudder:p.rudder}));
        const s=E.advanceAge(m,a.ctx),pts=E.project(m,s,a.ctx.current,phases,r.report.horizonSeconds);
        console.log(JSON.stringify({report:r.report,order:r.order,robust:E.pathGaps(pts,a.ctx.tracks,a.ctx.age).robust}));"""
        out = json.loads(subprocess.run(['node', '-e', js], cwd=ROOT, input=json.dumps({'bundle': self.bundle, 'ctx': ctx}),
                                        text=True, capture_output=True, check=True).stdout)
        report, order = out['report'], Controls(**out['order'])
        self.assertEqual(report['state'], 'planned')
        self.assertGreater(report['planned']['rawGapKm'], .04)
        proof = self.validate(327, order, torpedo_program=report)
        program = proof['torpedo_program']
        self.assertAlmostEqual(program['robust_gap_km'], out['robust'], places=4)
        self.assertGreater(program['robust_gap_km'], program['hold_robust_gap_km'])
        self.assertTrue(proof['allowed'], proof['hazards'])
        self.assertFalse(any(h['kind'] == 'observed_torpedo_path' for h in proof['hazards']))
        # A different order is not covered by the program.
        other = self.validate(327, Controls(0, 0), torpedo_program=report)
        self.assertIn('ignored', other['torpedo_program'])

    def test_moving_hull_passage_is_not_cut_at_the_discovery_horizon(self):
        crossing = json.loads((ROOT/'tests/fixtures/sea_hope_crossing.json').read_bytes())
        original = crossing['ctx']
        world, frame, motion, tracks = fan_world(original)
        now = 100. + original['age']
        ctx = steering_context(world, frame, motion, self.model.parameters, arena(), tracks, now)
        js = """const a=JSON.parse(require('fs').readFileSync(0,'utf8'));
        const m=require('./wows_autopilot/shared_motion').createDynamics(a.bundle);
        const E=require('./wows_autopilot/torpedo_evasion');
        const r=new E.TorpedoEvasion().update(m,a.ctx,a.wish,100);
        console.log(JSON.stringify({r,limit:E.MAX_PASSAGE_S}));"""
        data = {'ctx':ctx, 'bundle':self.bundle, 'wish':crossing['wish']}
        out = json.loads(subprocess.run(['node', '-e', js], cwd=ROOT, input=json.dumps(data),
                                        text=True, capture_output=True, check=True).stdout)
        report = out['r']['report']
        order = Controls(**out['r']['order'])
        self.assertEqual(report['planned']['scanSeconds'], 24.)
        self.assertGreater(report['horizonSeconds'], 27.)
        proof = validate_navigation(world, frame, motion, order, self.model.parameters, arena(),
                                    tracks, now, dynamics=self.model, torpedo_program=report)
        self.assertTrue(proof['allowed'], proof['hazards'])
        program = proof['torpedo_program']
        self.assertAlmostEqual(program['seconds'], report['horizonSeconds'])
        self.assertAlmostEqual(program['robust_gap_km'], report['planned']['robustGapKm'], places=4)
        self.assertGreater(program['robust_gap_km'], program['hold_robust_gap_km'])
        long = torpedo_program_schedule(dict(report, horizonSeconds=1000.), now, order)
        self.assertAlmostEqual(sum(d for _, d in long), out['limit'])

    def test_program_schedule_tolerates_one_refresh_of_lag_only(self):
        program = {'startedAtGameClock': 100., 'horizonSeconds': 16., 'phases': [
            {'gameClock': 100., 'telegraph': 4, 'rudder': -2}, {'gameClock': 102., 'telegraph': 1, 'rudder': -2},
            {'gameClock': 108., 'telegraph': 1, 'rudder': 0}]}
        lag = torpedo_program_schedule(program, 102.4, Controls(4, -2))
        self.assertEqual(lag[0], (Controls(4, -2), 1.))
        self.assertIsNone(torpedo_program_schedule(program, 104., Controls(4, -2)))
        self.assertIsNone(torpedo_program_schedule(program, 117., Controls(1, 0)))
        self.assertEqual(sum(d for _, d in torpedo_program_schedule(program, 109., Controls(1, 0))), 7.)


if __name__ == '__main__':
    unittest.main()
