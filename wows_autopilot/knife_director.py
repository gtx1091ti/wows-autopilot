"""One-battle tactical owner for the knife destroyer role. No input calls."""
from .client_data import profile as client_profile
from dataclasses import replace
import json
from math import isclose
from pathlib import Path

from .director_training_bridge import checked_public_map
from .fleet_motion import hull_capsule
from .knife_geometry import centre
from .knife_contact import ContactMotion, last_bank_turn
from .knife_fire import MAX_DISTANCE, PIVOT
from .knife_pass import opportunities, next_crossing, opening_bank, remaining_bank
from .knife_maneuver import CrossingPlanner, transfer_heading
from .knife_navigation import (AdvanceLine, Water, moving_contacts, steer, desired_bow,
                               continuing_contact, final_pass_offset, turn_timing, traffic_geometry,
                               remaining_bank_course)
from .knife_observation import ContactHistory, full_racks, knife_kit, visible_contacts
from .knife_policy import Order, PassPolicy, Salvos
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
        self.field_manifest=json.loads((client_profile.data_root(self.root)/'output/wp-reports/C1-field-cache-bindings.json').read_bytes())
        self.field_binding=TerrainBinding()
        self.water=None
        self.parameter=motion_bundle['identity']['ship_parameter_id']
        self.profile=combat_profile(self.parameter)
        self.support_fire=False
        self.kit=None
        self.salvos=None
        self.policy=PassPolicy()
        self.contact_motion=ContactMotion()
        self.crossing=CrossingPlanner()
        self.depth=None
        self.history=ContactHistory(navigation=True)
        self.torpedoes=TorpedoTracker()
        self.advance=None
        self.cached=self.commitment=None
        self.context=None

    def configure(self, family, *, support_fire=False):
        self.fleet_models=family
        self.support_fire=support_fire
        self.kit=knife_kit(self.parameter,family.base.equipment,family.proof['learned_skills'])
        self.salvos=Salvos((r.key,r.side) for r in self.kit.weapons)

    def enable_depth_charges(self,binding,ammo):
        from .knife_depth import DepthPass, equipped_for_coop
        battery=equipped_for_coop(self.parameter,binding)
        if not battery or ammo!=battery.ammo:
            raise ValueError('depth charge loadout mismatch')
        self.depth=DepthPass(battery)

    def reset_route(self):
        self.advance=None
        if self.depth:
            self.depth.last=None
        self.policy.reset()
        self.contact_motion=ContactMotion()
        self.crossing.clear()
        self.history=ContactHistory(navigation=True)
        if self.water:
            self.water.backing=self.water.cache=None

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
        for ship in world.ships:
            if ship.team_id!=own.team_id and (ship.alive is False or ship.hp==0):
                self.policy.retire(ship.entity_id)
        contacts=self.history.update(world.game_clock,visible_contacts(world,own))
        self.salvos.reconcile(world.game_clock,contacts)
        state=self.salvos.snapshot()
        self.contact_motion.update(world.game_clock,contacts if state.ram else ())
        if not racks:
            state=replace(state,ready=frozenset(),ram=False)
        model=self.fleet_models.for_world(world)[0]
        speed=model.parameters.propulsion.max_forward*model.parameters.km_per_second_per_knot
        if self.advance is None:
            self.advance=AdvanceLine(centre(motion),motion.heading_deg,world.map_width_km,
                                     world.map_height_km,model.parameters.turning_radius_km)
        destination=self.advance.ahead(centre(motion),
            max(0.,motion.speed_knots)*model.parameters.km_per_second_per_knot)
        radius=sum(hull_capsule(self.parameter))
        self.policy.configure_water(self.water,radius,model.parameters.turning_radius_km,self.kit)
        needs_attack=[t for t in contacts if not state.covered(t,world.game_clock)]
        timing=turn_timing(model,motion,current)
        order=self.policy.choose(motion,speed,needs_attack,state,racks,destination,
                                 world.game_clock,width=world.map_width_km,height=world.map_height_km,
                                 lane=self.advance,turn_timing=timing,
                                 continuing_contact=lambda q:continuing_contact(model,motion,current,self.parameter,q),
                                 final_offset=lambda *args:final_pass_offset(model,self.parameter,*args))
        depth_order=depth_report=None
        if self.depth:
            surface_eta=self.policy.audit.get('eta',float('inf'))
            if state.pending or self.crossing.active:
                surface_eta=0.
            depth_order,depth_report=self.depth.plan(world,frame,motion,current,model,
                                                    self.water,surface_eta,timing)
            if depth_order:
                order=depth_order
        # Between two banks there may be no new turn tangent. That is
        # expected while crossing the dead sector. Keep an existing
        # verified pass eligible for re-evaluation on the latest sight.
        if self.crossing.active and not order.target and state.ready and not state.ram:
            began,prior,scheduled=self.crossing.active
            active=state.sides(racks)
            contact=next((t for t in needs_attack if (t.id,t.parameter)==(prior.id,prior.parameter)
                          and t.tracked),None)
            side=next((w[1] for w in scheduled.windows if w[1] in active
                       and w[0]+.5>=world.game_clock-began),None)
            if (contact and side and (contact.pos-prior.at(world.game_clock-began)).norm()
                    <min(.35,contact.length+.14)):
                order=Order('pass',contact,side,contact.pos,'reassess_opposite_bank')
        target=order.target.id if order.target else None
        start=centre(motion)
        transit=self.water.transit(start,self.advance.sweep or self.advance.forward,
                                   destination,radius,model.parameters.turning_radius_km)
        waypoint=transit or self.water.approach_waypoint(start,order,radius,model.parameters.turning_radius_km)
        if transit:
            # A close shot remains available on either bank, but moving
            # the camera is not a reason to circle back across a shore.
            order=replace(order,aim=destination,course=(transit-start).bearing(),contact_helm=None)
        if waypoint is None:
            # Inside the routing margin even the first sample can be blocked.
            # Retain a recovery bearing, never a licence to drive straight ahead.
            delta=order.aim-start
            heading=delta.bearing() if delta.norm()>.05 else motion.heading_deg
        else:
            heading=desired_bow(motion,order,waypoint,speed,order.encounter_axis)
            if not transit and (waypoint-order.aim).norm()<=.03:
                heading=remaining_bank_course(motion,order,heading,self.kit,racks,state,self.water)
        danger=self.torpedoes.update(world,frame,world.map_width_km,world.map_height_km)
        traffic=moving_contacts(world,own)
        now=world.game_clock
        # A short manoeuvre never overrides a detour, active evasion or
        # an unobserved/failed propulsion system. Revalidate the whole
        # scheduled path, then use the same guard as any other helm order.
        maneuver=None
        transfer=None
        bank_turn=None
        pair=self.policy.transfer_pair
        self.policy.transfer_pair=None
        if (not transit and order.phase=='pass' and waypoint is not None and (waypoint-order.aim).norm()<=.03
                and not getattr(world,'jammed_axes',()) and not motion.obstructed):
            maneuver=self.crossing.choose(self.kit,model,motion,current,order.target,
                 needs_attack,racks,state,self.water,traffic,radius,now)
            if not maneuver and order.following:
                link=(target,order.side,order.following.target.id)
                transfer=transfer_heading(self.kit,model,motion,current,order,heading,
                                           racks,state,self.water,traffic,radius,now,pair==link)
                if transfer:
                    heading=transfer['course']
            if not maneuver and not transfer and state.ready and state.spent and not reason:
                def bank_turn(preferred):
                    return last_bank_turn(model,motion,current,preferred,order,self.kit,
                                          racks,state,self.water,traffic)
        else:
            self.crossing.clear()
        contact_model=None
        if (state.ram and not state.pending and order.phase=='ram' and order.contact_helm is None and not transit and
                waypoint is not None and (waypoint-order.aim).norm()<=.03 and
                not getattr(world,'jammed_axes',()) and not motion.obstructed):
            contact_model=(self.contact_motion,self.parameter)
        controls,path,guard=steer(model,motion,current,heading,order,self.water,
                                   traffic,danger,radius,waypoint=waypoint,maneuver=maneuver,
                                   geometry=traffic_geometry(self.parameter,contacts),contact_model=contact_model,
                                   bank_turn=bank_turn)
        if maneuver is not None and (guard!='advance' or controls!=maneuver.first):
            self.crossing.clear()
            maneuver=None
        if transfer and guard=='advance':
            self.policy.transfer_pair=link
        side=order.side
        course_target=depth_report['submarine'] if depth_order else target or self.policy.audit.get('approachTarget')
        phase=order.phase
        upcoming=None
        if maneuver is not None:
            # Rack order is unknown. Advance to the opposite fan only
            # when the observed ledger no longer offers this side.
            active=state.sides(racks)
            side=next((w[1] for w in maneuver.windows if w[1] in active),side)
            heading=maneuver.positions[3].heading_deg
        options=[]
        local_limit=5. if remaining_bank(state,racks) else MAX_DISTANCE+.10
        bank_hint=None
        if state.ready and not state.ram and any(
                (t.pos-start).norm()<=local_limit for t in needs_attack):
            friends=[(pos,v,size) for _,pos,v,size,ally in traffic if ally]
            options=opportunities(self.kit,model.advance(motion,current,PIVOT),
                                  needs_attack,state,racks,self.water,friends,now,target)
            if (not options and not maneuver and not state.pending and not depth_order and
                    (not order.target or (order.target.pos-start).norm()>5.)):
                bank_hint=opening_bank(self.kit,motion,path,needs_attack,state,racks,self.water,friends,now)
        full_pattern=bool(bank_hint or options and options[0].full_pattern)
        if options:
            shot=options[0]
            target,side,phase=shot.target.id,shot.side,'pass'
        elif (state.ready and not state.ram and not maneuver and not state.pending and
                (not order.target or (order.target.pos-start).norm()>5.)):
            upcoming=bank_hint or next_crossing(self.kit,motion,needs_attack,state,racks,self.water)
            if upcoming:
                _,target,side=upcoming
                phase='pass'
        # Never persist permission to ram in a generic focus ID. The execution
        # guard additionally verifies this live ledger and the current enemy.
        ram=target if order.phase=='ram' else None
        detail=dict(phase=phase,reason=order.reason,side=side,ramTarget=ram,
                    courseTarget=course_target,courseSide=order.side,channelTransit=bool(transit),
                    depthCharge=depth_report,ramInventory=state.ram,
                    transfer=transfer,contactPlan=self.water.audit.get('contactPlan'),
                    lastBank=self.water.audit.get('lastBank'),
                    angularOpportunity=bool(options or maneuver or upcoming),
                    preparation=upcoming,offers=[p.report() for p in options[:4]],fullPattern=full_pattern,
                    crossing=self.crossing.audit,executingCrossing=maneuver is not None,
                    inFlight=[p.target for p in state.flights if p.until>now],
                    closingPass=order.reason in ('rearmed_during_pursuit','closing_intercept'),
                    encounterHeading=order.encounter_axis,intercept=self.policy.audit,
                    generation=state.generation,spent=sorted(state.spent),
                    ready=sorted(state.ready),pending=list(state.pending),
                    disabled=sorted(state.disabled),measurementError=reason,
                    advanceGoal=list(destination),goal=list(order.aim),waypoint=list(waypoint) if waypoint else None,
                    heading=heading,guard=guard,maneuver=self.water.audit)
        strategy=dict(kind='knife_destroyer',phase=phase,knife=detail,
                      mode='knife_'+phase,reason=order.reason,
                      engagementBasis=dict(posture='knife_'+phase),
                      navigationGuard=dict(reason=guard),torpedoAttackCandidates=(
                          [str(target)] if target is not None and phase=='pass' else []))
        task=dict(gear=controls.telegraph,rudder=controls.rudder)
        battery_side=side
        if self.support_fire:
            from .knife_gunnery import attach_gunnery
            target,battery_side=attach_gunnery(strategy,detail,target,contacts,motion,racks,state,
                                               self.kit,self.water,frame,now)
        tactical=dict(side=battery_side,heading=heading,gear=controls.telegraph,kind=phase)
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
                           s.map_xy is not None and s.hp!=0 and
                           s.kind in ('Battleship','AirCarrier','Cruiser') for s in world.ships)):
            return None
        return target
