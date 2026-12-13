import json
import math
from dataclasses import replace
from datetime import datetime,timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from wows_autopilot.control_rollout import Controls,MotionState
from wows_autopilot.motion_runtime import load_shared_motion
from wows_autopilot.shore_trial import ShoreTrial
from wows_autopilot.world_state import WorldBuilder
from wows_autopilot.static_map_dimensions import load_default_static_maps

ROOT=Path(__file__).resolve().parents[1]
ARCHIVE=ROOT/'evidence/telemetry/trials/island-host-smoke-20261207T003815Z'


def rehearse(*,warn_only=False,dx=0,dn=0,yaw=0):
    model,_=load_shared_motion(ROOT)
    with (ARCHIVE/'probe-journal-full.jsonl').open(encoding='utf8') as fp:f=json.loads(next(fp))
    base=WorldBuilder(static_maps=load_default_static_maps()).build(f,datetime.fromisoformat(f['utc']).replace(tzinfo=timezone.utc))
    identity=json.loads((ARCHIVE/'actual-map.json').read_bytes())['receipt']['frozen_map_identity']
    plan=dict(site_file='output/wp-reports/WP6-reversible-shore.json',active_seconds=530,map_identity=identity)
    initial=next(v for v in base.ships if v.own)
    state=MotionState(dx,15+dn,180+yaw,0,0,0,0);current=Controls(0,0);last_key=-10;keys=[];contact=None
    with TemporaryDirectory() as scratch:
        trial=ShoreTrial(model.parameters,dict(model.kinematics),ROOT,plan,scratch)
        for tick in range(1061):
            elapsed=tick*.5;clock=base.game_clock+elapsed
            # Ground truth for this rehearsal: forward travel is obstructed
            # at 0.1 km before the previously selected land pixel; reverse is free.
            coast=trial.site['nominal_xy']
            if not warn_only and contact is None:
                angle=math.radians(state.heading_deg)
                ahead=(coast[0]-state.x)*math.sin(angle)+(coast[1]-state.north)*math.cos(angle)
                if tick>500 and ahead<.1:contact=tick
            warning=contact is not None or warn_only and 315<=elapsed<316
            f['components']['global']['collisionDanger']=[dict(entity_id=initial.entity_id,data=dict(state=4))] if warning else []
            f.update(sequence=base.sequence+tick,game_clock=clock)
            own=replace(initial,map_xy=(.5+state.x/48,.5-state.north/48),heading_degrees=state.heading_deg,
                        native_xz=(state.x/.03,state.north/.03))
            w=replace(base,sequence=f['sequence'],game_clock=clock,age_seconds=0.,telegraph=current.telegraph,
                      rudder_command=current.rudder,rudder_radians=math.radians(30)*state.rudder_fraction,
                      speed_knots=state.speed_knots,ships=tuple(own if s.own else s for s in base.ships))
            phase,desired,review=trial.update(w,own,f)
            if phase=='stop':return dict(elapsed=elapsed,results=trial.results,events=trial.events,keys=keys)
            if current!=desired:
                key=('w' if desired.telegraph>current.telegraph else 's') if desired.telegraph!=current.telegraph else ('e' if desired.rudder>current.rudder else 'q')
                if elapsed-last_key>=(.25 if key in 'ws' else 1):
                    trial.validate_pulse(w,f,desired,key,0)
                    if key in 'ws':current=Controls(current.telegraph+(1 if key=='w' else -1),current.rudder)
                    else:current=Controls(current.telegraph,current.rudder+(1 if key=='e' else -1))
                    keys.append((elapsed,key))
                    trial.note_control(clock,current);last_key=elapsed
            if contact is not None and current.telegraph>=0:
                state=replace(state,speed_knots=0.,yaw_rate_deg_s=0.,engine_power=0.)
            else:state=model.advance(state,current,.5)
    raise AssertionError('no terminal disposition')


class ShoreTrialTests(unittest.TestCase):
    def test_normal_release_with_archived_map_binding(self):
        r=rehearse()
        self.assertEqual(r['results'][-1]['result'],'reverse_clearance_observed')
        self.assertLess(r['elapsed'],530)
        self.assertIn('return_to_normal_navigation',[e['kind'] for e in r['events']])

    def test_unconfirmed_warning_ends_without_reverse(self):
        r=rehearse(warn_only=True)
        self.assertEqual(r['results'][-1]['result'],'state4_without_contact')
        self.assertNotIn('s',[key for _,key in r['keys']])
