"""Anonymized Ocean receipts, physics, and numerical compatibility."""
from dataclasses import asdict, replace
import json
import math
from pathlib import Path
import random
import subprocess
from unittest import TestCase

from experiments.destroyers.helm_response import HelmResponse, rotation, supported
from experiments.destroyers.motion import Change, Course, EffectChange, difference
from experiments.destroyers.scenarios import ENGINE, FLAG, HARUGUMO, KIT, KLEBER, MARCEAU, STEERING, platform
from wows_autopilot.control_rollout import Controls, MotionState
from wows_autopilot.fleet_motion import effective_config, fleet_model, resolve

ROOT = Path(__file__).resolve().parents[1]
STOP = MotionState(0.,0.,0.,0.,0.,0.,0.)


class Response(TestCase):
    def test_ship_parameters_not_ship_name(self):
        for ship in (KLEBER, MARCEAU):
            _, base, state = platform(ship)
            self.assertTrue(supported(base))
            engine = HelmResponse(base)
            self.assertIs(engine.parameters, base.parameters)
            self.assertFalse(engine.identity['live_verified'])
            self.assertEqual(base.identity['basis'], 'structural_fleet_response')
            self.assertNotEqual(base.identity['candidate_sha256'],engine.identity['candidate_sha256'])
        self.assertFalse(supported(platform(HARUGUMO)[1]))
        with self.assertRaises(ValueError):
            HelmResponse(platform(HARUGUMO)[1])
        with self.assertRaises(ValueError):
            HelmResponse(fleet_model(resolve(4284429648))[0])

    def test_keep_power_and_equipment(self):
        rates = []
        for kit in ((),(ENGINE,FLAG),(STEERING,FLAG)):
            for boosted in (False, True):
                _, base, start = platform(KLEBER,kit,True,False,boosted)
                model = HelmResponse(base)
                rates.append(model.parameters.rudder_rate_per_second)
                expected = start
                for _ in range(120):
                    start = model.advance(start,Controls(4,0),.05)
                    expected = base.advance(expected,Controls(4,0),.05)
                self.assertAlmostEqual(start.north,expected.north,places=11)
                self.assertAlmostEqual(start.speed_knots,expected.speed_knots,places=11)
                self.assertEqual(start.engine_power,expected.engine_power)
        self.assertGreater(rates[-1], rates[0])

    def test_release_of_steering_inertia(self):
        _, base, initial = platform(MARCEAU, KIT, False, True, True)
        route = Course(HelmResponse(base),initial,Controls(4,-2),16.,[Change(12.,rudder=0)])
        early, recovered = route.at(11.),route.at(13.8)
        self.assertLess(early.yaw_rate_deg_s,-8.)
        self.assertLess(recovered.rudder_fraction,0.)
        self.assertGreater(recovered.yaw_rate_deg_s,1.)
        self.assertLess(recovered.course_slip_deg,0.)
        self.assertGreater(recovered.speed_knots,40.)

    def test_visibility_and_expiry_do_not_apply_reverse_power(self):
        for visible, expiry in [(False,None),(True,.03)]:
            _,model,q = platform(KLEBER,KIT,True,visible,True)
            changes = () if visible else [EffectChange(.03,HelmResponse(platform(KLEBER,KIT,True,True,True)[1]))]
            path = Course(HelmResponse(model),replace(q,boost_remaining_s=expiry),Controls(4,0),
                          1., effects=changes)
            self.assertGreater(path.at(1.).engine_power,0.)
            self.assertLess(path.at(1.).speed_knots,q.speed_knots)
            self.assertGreater(path.at(1.).speed_knots,q.speed_knots-3.)
            slowed = path.models[-1].advance(path.at(1.), Controls(2,0), .1)
            self.assertLess(slowed.engine_power,0.)

    def test_symmetry_and_fixed_points(self):
        model = HelmResponse(platform(MARCEAU, KIT)[1])
        left = right = STOP
        for level in (0,4,4,4,3,4,2,4,0,0,0):
            for t in range(36):
                steer = 2 if t<17 else -1 if t<26 else 0
                left = model.advance(left, Controls(level,-steer), .061)
                right = model.advance(right, Controls(level,steer), .061)
                self.assertAlmostEqual(left.x,-right.x,places=10)
                self.assertAlmostEqual(left.north,right.north,places=10)
                self.assertAlmostEqual(difference(left.heading_deg,-right.heading_deg),0.,places=9)
        self.assertEqual(model.advance(STOP,Controls(0,2),1.).heading_deg,0.)
        with self.assertRaises(ValueError):
            model.advance(STOP,Controls(0,2),float('nan'))
        with self.assertRaises(ValueError):
            model.advance(replace(STOP,engine_power=None),Controls(0,2),.5)

    def test_extrapolated_slip_dissipates(self):
        rng = random.Random(172)
        for _ in range(2000):
            v,r = rng.uniform(0,65),rng.uniform(-1,1)
            d,w = rng.uniform(-44,44),rng.uniform(-17,17)
            for _ in range(150):
                w,d = rotation(v,d,w,r,0.,.05)
                self.assertTrue(abs(d)<45 and abs(w)<30)


class MeasuredTurns(TestCase):
    def test_measured_helm_replay_without_intermediate_feedback(self):
        data = json.loads((ROOT/'tests/fixtures/dd-motion-ocean.json').read_bytes())
        self.assertEqual(data['step_hz'],7)
        self.assertEqual(set(data['traces']),set('defghij')|{'boost','ordinary','validation_boost','validation_ordinary'})
        for name, row in data['traces'].items():
            with self.subTest(name=name):
                cfg = resolve(MARCEAU,KIT,boost=row['boost'])
                cfg = effective_config(cfg,(row['cap'],None,row['boost']))
                base = fleet_model(cfg)[0]
                study = HelmResponse(base)
                old = new = replace(STOP,rudder_fraction=row['initial_rudder'])
                command = {t:Controls(g,r) for t,g,r in row['orders']}
                checks = {t:(x,z,a) for t,x,z,a in row['observations']}
                for tick in range(max(checks)):
                    if tick in command:
                        c = command[tick]
                    for _ in range(3):
                        old = base.advance(old,c,1/21)
                        new = study.advance(new,c,1/21)
                    if tick+1 not in checks:
                        continue
                    x,z,a = checks[tick+1]
                    position = math.hypot(new.x-x,new.north-z)*1.e3
                    heading = abs(difference(new.heading_deg,a))
                    if name.startswith('validation_'):
                        self.assertLess(heading,.47)
                        self.assertLess(position,24. if row['boost'] else 13.)
                        continue
                    self.assertLess(heading,1.25 if len(name)>1 else .60)
                    self.assertLess(position,72. if len(name)>1 else 12.)
                    if tick+1 == 63 and len(name)==1:
                        self.assertLess(position,3.5)
                        self.assertLess(heading,.49)
                        self.assertGreater(abs(difference(old.heading_deg,a)),4.)
                # Independent short holdout and the longer profiles have different baselines.
                ratio = .5 if name.startswith('validation_') else .15
                self.assertLess(math.hypot(new.x-x,new.north-z),
                                ratio*math.hypot(old.x-x,old.north-z))


class Parity(TestCase):
    def test_profile_matches_javascript_across_power_and_steering_changes(self):
        rng = random.Random(671)
        rows, answers = [], []
        for ship in (KLEBER,MARCEAU):
            for kit in ((),(ENGINE,FLAG),(STEERING,FLAG),KIT):
                for boost in (True,False):
                    _,model,state = platform(ship,kit,ship==KLEBER,False,boost)
                    study = HelmResponse(model)
                    pose = replace(state,heading_deg=357.3,course_slip_deg=4.3,yaw_rate_deg_s=-3.2,
                                   boost_remaining_s=2.49 if boost else None)
                    steps = []
                    rows.append(dict(bundle=study.bundle(),state=asdict(pose),steps=steps))
                    for i in range(115):
                        gear = -1 if 20 <= i < 65 else 4 if i >=65 else rng.randrange(1,5)
                        c = Controls(gear,rng.randint(-2,2))
                        dt = rng.choice((.001,.0167,.05,.093,.25,.499,1.))
                        steps.append([asdict(c),dt])
                        pose = study.advance(pose,c,dt)
                        answers.append(asdict(pose))
        script = """
        const {createHelmResponse}=require('./experiments/destroyers/helm_response.js');
        const out=[];
        for(const {bundle,state,steps} of JSON.parse(require('fs').readFileSync(0,'utf8'))){
          const model=createHelmResponse(bundle);
          let at=state;
          for(const [cmd,dt] of steps){ at=model.advance(at,cmd,dt); out.push(at); }
        }
        process.stdout.write(JSON.stringify(out));
        """
        raw = subprocess.run(['node','-e',script],cwd=ROOT,input=json.dumps(rows),text=True,
                             encoding='utf8',capture_output=True,check=True)
        actual = json.loads(raw.stdout)
        self.assertEqual(len(actual),len(answers))
        self.assertTrue(any(r['speed_knots']<0 for r in answers))
        for j,(a,b) in enumerate(zip(answers,actual)):
            for key,value in a.items():
                if isinstance(value,float):
                    diff = difference(value,b[key]) if key=='heading_deg' else value-b[key]
                    self.assertLess(abs(diff),1.e-8,(j,key,value,b[key]))
                else:
                    self.assertEqual(value,b[key],(j,key))
