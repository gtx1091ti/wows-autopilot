"""One-battle tactical owner for the knife destroyer role. No input calls."""
from dataclasses import replace
import json
from math import isclose
from pathlib import Path

from .director_training_bridge import checked_public_map
from .fleet_motion import hull_capsule
from .knife_geometry import XY, centre
from .knife_navigation import Water, moving_contacts, steer, desired_bow
from .knife_observation import ContactHistory, full_racks, knife_kit, visible_contacts
from .knife_policy import PassPolicy, Salvos
from .observation_expiry import ObservationExpired
from .terrain_field import TerrainBinding
from .torpedo_tracking import TorpedoTracker
from .ship_roles import combat_profile


class KnifeDirector:
    """Keep an objective across frames, while the local view samples its selected tube."""
    def __init__(self, root, public_map, interval=1., *, use_live_weapon_ranges=False,
                 motion_bundle=None, offline_terrain_report=None):
        if not motion_bundle or not offline_terrain_report:
            raise ValueError('knife duty requires a bound hull and a verified map')
        self.root=Path(root)
        self.public_map=checked_public_map(public_map)
        self.field_report=offline_terrain_report
        self.use_live_weapon_ranges=use_live_weapon_ranges
        self.field_manifest=json.loads((self.root/'output/wp-reports/C1-field-cache-bindings.json').read_bytes())
        self.field_binding=TerrainBinding()
        self.water=None
        self.parameter=motion_bundle['identity']['ship_parameter_id']
        self.profile=combat_profile(self.parameter)
        self.kit=None
        self.salvos=None
        self.policy=PassPolicy()
        self.history=ContactHistory()
        self.torpedoes=TorpedoTracker()
        self.axis=None
        self.pair=None
        self.cached=self.commitment=None
        self.context=None

    def configure(self, family):
        self.fleet_models=family
        self.kit=knife_kit(self.parameter,family.base.equipment,family.proof['learned_skills'])
        self.salvos=Salvos((r.key,r.side) for r in self.kit.weapons)

    def reset_route(self):
        self.axis=self.pair=None
        self.policy.reset()
        self.history=ContactHistory()

    def close(self):
        self.reset_route()

    def observe(self, world, frame, motion, current, assessment, objective, legacy_focus):
        if not 0<=world.age_seconds<=.75:
            raise ObservationExpired('knife observation expired')
        arena=self.public_map
        if (world.map_name!=arena['mapName'] or
                not isclose(world.map_width_km,arena['widthKm'],abs_tol=1.e-6) or
                not isclose(world.map_height_km,arena['heightKm'],abs_tol=1.e-6)):
            raise ValueError('knife map differs from verified observation')
        context=world.source_session,world.battle_serial,world.own_id
        if self.context is not None and context!=self.context:
            raise ValueError('changed knife battle')
        self.context=context
        own=next(s for s in world.ships if s.own)
        if own.parameter_id!=self.parameter or own.entity_id!=world.own_id:
            raise ValueError('changed knife identity')
        binding=self.field_binding
        if binding.observe(self.root,world,frame,self.field_report,arena,self.field_manifest)!='field':
            raise ValueError('knife navigation requires the verified water field: '+str(binding.reason))
        if self.water is None or self.water.field is not binding.field:
            self.water=Water(binding.field)
        pose=(motion.x-world.map_width_km/2,motion.north-world.map_height_km/2,motion.heading_deg)
        binding.contact(pose,world.game_clock,obstructed=motion.obstructed,confirmed=False)
        try:
            heading,racks=full_racks(frame,self.kit,own)
            motion=replace(motion,heading_deg=heading)
            self.salvos.observe(world.game_clock,racks)
            reason=None
        except (KeyError,TypeError,ValueError) as exc:
            # Losing a single weapon read must not stop the helm or count as an empty rack.
            racks=()
            reason=str(exc)
        state=self.salvos.snapshot()
        if not racks:
            state=replace(state,ready=frozenset(),ram=False)
        contacts=self.history.update(world.game_clock,visible_contacts(world,own))
        model=self.fleet_models.for_world(world)[0]
        speed=model.parameters.propulsion.max_forward*model.parameters.km_per_second_per_knot
        order=self.policy.choose(motion,speed,contacts,state,racks,XY(*objective),
                                 world.game_clock,width=world.map_width_km,height=world.map_height_km)
        target=order.target.id if order.target else None
        new_pair=(target,order.side,order.phase=='ram')
        if self.pair!=new_pair:
            self.axis=motion.heading_deg
            self.pair=new_pair
        start=centre(motion)
        radius=sum(hull_capsule(self.parameter))
        waypoint=self.water.waypoint(start,order.aim,radius)
        if waypoint is None:
            # The navigation guard still checks the actual turn and all contacts.
            heading=motion.heading_deg
        else:
            if (waypoint-order.aim).norm()>.03:
                self.axis=motion.heading_deg
            heading=desired_bow(motion,order,waypoint,speed,self.axis)
        danger=self.torpedoes.update(world,frame,world.map_width_km,world.map_height_km)
        controls,path,guard=steer(model,motion,current,heading,order,self.water,
                                   moving_contacts(world,own),danger,radius)
        now=world.game_clock
        side=order.side
        # Never persist permission to ram in a generic focus ID. The execution
        # guard additionally verifies this live ledger and the current enemy.
        ram=target if order.phase=='ram' else None
        detail=dict(phase=order.phase,reason=order.reason,side=side,ramTarget=ram,
                    generation=state.generation,spent=sorted(state.spent),
                    ready=sorted(state.ready),pending=list(state.pending),
                    disabled=sorted(state.disabled),measurementError=reason,
                    goal=list(order.aim),waypoint=list(waypoint) if waypoint else None,
                    heading=heading,guard=guard)
        strategy=dict(kind='knife_destroyer',phase=order.phase,knife=detail,
                      mode='knife_'+order.phase,reason=order.reason,
                      engagementBasis=dict(posture='knife_'+order.phase),
                      navigationGuard=dict(reason=guard),torpedoAttackCandidates=(
                          [str(target)] if target is not None and order.phase=='pass' else []))
        task=dict(gear=controls.telegraph,rudder=controls.rudder)
        tactical=dict(side=side,heading=heading,gear=controls.telegraph,kind=order.phase)
        proposal=dict(status='planning_proposal',battleId=world.source_session+'/'+str(world.battle_serial),
                      sourceSequence=world.sequence,issuedAt=now,expiresAt=now+1.25,
                      strategy=strategy,tactical=tactical,
                      diagnostics=dict(forecastPressure=None,combatProfile=self.profile),integrationVetoes=[],
                      execution=dict(fireTarget=str(target) if target is not None else None,
                                     steeringProposal=task))
        return dict(proposal=proposal,focus_id=target,director_used=True,
                    public_map=arena,suggested_controls=dict(telegraph=controls.telegraph,rudder=controls.rudder),
                    knife_path=path.tolist())

    def ram_target(self,decision,world):
        detail=decision['foundation']['proposal']['strategy'].get('knife') or {}
        target=detail.get('ramTarget')
        if target is None or self.salvos is None:
            return None
        state=self.salvos.snapshot()
        own=next(s for s in world.ships if s.own)
        if (not state.ram or state.pending or state.generation!=detail.get('generation')
                or self.salvos.last<world.game_clock or detail.get('measurementError') is not None
                or detail.get('phase')!='ram' or decision.get('focus_id')!=target
                or self.context!=(world.source_session,world.battle_serial,world.own_id)
                or not any(s.entity_id==target and s.team_id!=own.team_id and s.alive and
                           s.kind in ('Battleship','AirCarrier','Cruiser') for s in world.ships)):
            return None
        return target
