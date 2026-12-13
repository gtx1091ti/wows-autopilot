"""Navigation-only training scope for the production director and input dispatcher."""
import json
import math
import time
from dataclasses import asdict,replace
from pathlib import Path

from .combat_loop import CombatLoop
from .control_rollout import Controls
from .director_training_bridge import DirectorTrainingBridge
from .navigation_map_binding import validate_navigation_map_binding
from .navigation_validation import validate_navigation
from .observation_expiry import ObservationExpired
from .training_execution import TrainingExecutionGate
from .training_profile import FULL
from .training_scope import BoundedTrainingScope


class ShoreCombatPilot:
    def __init__(self,root,plan,world,arena,map_report,model,bundle,binding,raw,*,clock=time.monotonic,shore_map=None):
        root=Path(root)
        self.clock=clock
        scope=BoundedTrainingScope(capture_id=plan['capture_id'],session=world.source_session,
            battle_serial=world.battle_serial,build=plan['build'],own_parameter_id=4074714928,
            own_entity_id=world.own_id,map_name=world.map_name,start_monotonic=clock(),
            duration_seconds=plan['active_seconds'],allowed_actions=('navigation',),
            max_navigation_inputs=plan['formal_navigation_inputs'],profile=FULL,capture_purpose=FULL,
            island_training_scenario=plan['scenario'],shore_map=shore_map)
        self.gate=TrainingExecutionGate(scope,clock=clock)
        self.io=self.gate.wrap(raw)
        self.provider=DirectorTrainingBridge(root,arena,interval=1.,use_live_weapon_ranges=True,motion_bundle=bundle,
            offline_terrain_report=map_report if plan.get('offline_field_candidate') is True else None)
        width,height=arena['widthKm'],arena['heightKm']
        def blocked(x,n):
            return not (.5<x<width-.5 and .5<n<height-.5) or any(
                math.hypot(x-width/2-c['x'],n-height/2-c['n'])<c['radiusKm']+.4 for c in arena['obstacles'])
        def validator(w,f,s,desired,torpedoes,now,*,confirmed_contact=False):
            return validate_navigation(w,f,s,desired,model.parameters,arena,torpedoes,now,
                                       dynamics=model,confirmed_contact=confirmed_contact,
                                       terrain_binding=getattr(self.provider,'field_binding',None))
        self.loop=CombatLoop(json.loads((root/'output/live-motion-profile.json').read_bytes()),
            dict(build=plan['build'],map=world.map_name,scenario=plan['scenario'],width_km=width,height_km=height),
            root/'assets/parameters'/plan['build'],binding,blocked,verify_loadout=True,
            decision_provider=self.provider,training_gate=self.gate,allowed_auxiliary_kinds=set(),
            use_live_weapon_ranges=True,motion_model=model,require_motion_model=True,navigation_validator=validator,
            navigation_map_validator=lambda w,f:validate_navigation_map_binding(map_report,w,f,public_map=arena))
        self.sample=None
        self.started=False

    def observe(self,world):
        self.sample=self.loop.motion.sample(world)
        self.loop.execution_motion_sample=self.sample
        return self.sample.state

    def close(self):
        self.provider.close()

    def step(self,world,frame,utc,*,warmup=False,confirmed_contact=False):
        """After transfer only CombatLoop.execute owns the helm; no raw input is exposed."""
        mono=self.clock();game=world.game_clock+world.age_seconds
        self.gate.observe(world,frame,game,mono)
        self.provider.shore_contact_observation=(world.source_session,world.battle_serial,world.sequence) if confirmed_contact else None
        d=self.loop.prepare(frame,mono,utc,planning_only=True,motion_sample=self.sample)
        if d['state']=='dead':
            raise ValueError('training subject lost')
        nav=d['navigation'];proposal=d['foundation']['proposal']
        guard=(proposal.get('strategy',{}).get('navigationGuard') or {})
        audit=dict(sequence=world.sequence,clock=world.game_clock,source_sequence=proposal['sourceSequence'],
                   strategic_control=proposal['execution']['steeringProposal'],desired=nav['control'],
                   navigation_guard=guard,release=nav.get('shore_release'),action=None)
        if warmup:
            audit['state']='planning_only';return audit
        if (guard.get('relapse_stop') or max((guard.get('relapses') or {}).values(),default=0)>=2
                or (nav.get('shore_release') or {}).get('reason')=='escape_blocked'):
            audit['state']='terminal_alert';return audit
        if guard.get('reason') not in ('reverse_before_steering_out_of_inherited_shore_proxy','reverse_before_steering_out_of_inherited_shore_field'):
            # This trial ends at return to normal navigation. A normal order
            # is recorded but never dispatched, even if the departure metric is late.
            audit['state']='handoff_observed';return audit
        if nav['control']['telegraph'] not in (-1,0,1):
            raise ValueError('production escape requested gear outside frozen experiment')
        age=self.clock()-mono+world.age_seconds
        if age>.75:
            audit['state']='observation_expired';return audit
        if not self.started:
            self.loop.feedback.departure_open=False
            self.started=True
        self.gate.accept(d)
        try:
            action=self.loop.execute(d,self.io,self.clock(),current_world=replace(world,age_seconds=age),current_frame=frame,
                                     allow_navigation=True,allow_auxiliary=False,allow_secondary_lock=False)
        except ObservationExpired:
            audit['state']='observation_expired';return audit
        if action and action.get('kind')!='navigation':raise ValueError('unexpected action in navigation-only scope')
        proof=nav.get('latest_execution_validation') or {}
        audit.update(state='validated' if proof.get('allowed') else 'withheld',action=action,
            actual_controls=asdict(Controls(world.telegraph,world.rudder_command)),
            pulse_proof={k:proof.get(k) for k in ('source_sequence','proposed_key','allowed','hazards','shore_relief')})
        return audit
