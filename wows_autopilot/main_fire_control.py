"""Global main-gun order -> world-space aim feedback, with no input backend.

This adapter never selects a target from the camera. The supplied order is the
decision layer's target; the lock observation only confirms execution state.
Geometry remains preparation, not a complete firing solution or permission.
"""
from dataclasses import dataclass
from math import isclose,radians,hypot,pi
from .aim_feedback import AimFeedback,extract_query
from .path_intercept import TargetPath
from .world_state import number
from .point_region import diameter as region_diameter,minimax_member_index

WORLD_FRAME='native_world_km_xz'
MAX_FINAL_CANDIDATES=128


@dataclass(frozen=True)
class MainLockObservation:
    context: str
    source_frame: int
    target_id: int
    evidence_source: str
    # This must be set by an independently validated lock-field decoder.
    # Raw target.flags/atbaPriorityTarget are not such a decoder.
    semantics_verified: bool=False


@dataclass(frozen=True)
class TargetPrediction:
    context: str
    source_frame: int
    target_id: int
    observed_at: float
    coordinate_frame: str
    source: str
    model_id: str
    path: TargetPath
    impact_path: TargetPath | None=None
    impact_height_native: float | None=None
    impact_reference_id: str | None=None
    heading_path: TargetPath | None=None
    speed_path: TargetPath | None=None


def linear_prediction(world,target_id,horizon_s=40):
    """A labeled constant-velocity hypothesis, not a guaranteed trajectory."""
    if not number(horizon_s) or horizon_s<=0:raise ValueError('positive prediction horizon required')
    ship=next((s for s in world.ships if s.entity_id==target_id),None)
    if ship is None or ship.metric_xz_km is None or ship.metric_velocity_xz_km_s is None:return None
    p=ship.metric_xz_km;v=ship.metric_velocity_xz_km_s
    path=TargetPath([(0,*p),(horizon_s,p[0]+v[0]*horizon_s,p[1]+v[1]*horizon_s)])
    return TargetPrediction(world.source_session+'/'+str(world.battle_serial),world.sequence,target_id,
                            world.game_clock,WORLD_FRAME,'WorldBuilder observed position/velocity',
                            'constant_velocity_hypothesis',path)


def motion_prediction(world,target_id,estimate,horizon_s=40,step_s=.5):
    """Bind a causal estimate to the existing world-space fire-control interface."""
    if estimate is None:return None
    if (estimate.target_id!=target_id or estimate.context[:2]!=(world.source_session,world.battle_serial) or
        estimate.source_frame!=world.sequence):raise ValueError('motion estimate does not match current target/frame')
    if not number(horizon_s) or horizon_s<=0 or not number(step_s) or step_s<=0:raise ValueError('invalid prediction sampling')
    times=[0.];t=step_s
    while t<horizon_s:times.append(t);t+=step_s
    times.append(horizon_s)
    path=TargetPath([(t,*estimate.at(t)) for t in times])
    heading=TargetPath([(t,estimate.heading_at(t),0.) for t in times]) if estimate.heading_radians is not None else None
    return TargetPrediction(world.source_session+'/'+str(world.battle_serial),world.sequence,target_id,
        estimate.observed_at,WORLD_FRAME,'causal normalized-map motion fit; model selected using past prediction errors',
        'window_fit:'+estimate.selected_model,path,heading_path=heading)


def propulsion_predictions(world,target_id,hypotheses,horizon_s=15,*,dimensions=None,aim_part=None,dimension_to_native=1/15):
    """Final-shot candidates with explicit latent gear/power; never pick one silently."""
    from .enemy_propulsion import rollout
    from .coarse_aim_points import PARTS,world_anchors
    from .propulsion import advance
    from functools import lru_cache
    context=world.source_session+'/'+str(world.battle_serial)
    own=next((s for s in world.ships if s.own and s.alive),None)
    target=next((s for s in world.ships if s.entity_id==target_id and s.alive),None)
    if own is None or target is None or own.team_id==target.team_id or target.metric_xz_km is None:
        raise ValueError('visible enemy position required')
    if not 1<=len(hypotheses)<=MAX_FINAL_CANDIDATES or len({h.name for h in hypotheses})!=len(hypotheses):
        raise ValueError('bounded, uniquely identified propulsion hypotheses required')
    if aim_part is not None and (aim_part not in PARTS or dimensions is None or
        dimensions.parameter_id!=getattr(target,'parameter_id',None) or
        not number(world.native_unit_km) or world.native_unit_km<=0):
        raise ValueError('selected part needs ship-bound dimensions and world scale')
    result=[];solver=lru_cache(maxsize=65536)(advance)
    for h in hypotheses:
        if h.context!=context or h.source_frame!=world.sequence or h.target_id!=target_id:
            raise ValueError('propulsion hypothesis does not match current target/frame')
        if getattr(target,'parameter_id',None)!=h.parameters_ship_id:
            raise ValueError('propulsion parameters do not belong to this target ship')
        outcome=rollout(target.metric_xz_km,h,horizon_s,propulsion_solver=solver)
        headings=[]
        for index,(t,x,z) in enumerate(outcome['path'].points):
            angle=h.heading_radians+h.turn_rate_rad_s*t
            if h.steering and index:angle=radians(outcome['steering_states'][index-1][3])
            if headings:angle=headings[-1][1]+(angle-headings[-1][1]+pi)%(2*pi)-pi
            headings.append((t,angle,0.))
        impact_path=None;height=None;reference=None
        if aim_part is not None:
            points=[]
            for index,(t,x,z) in enumerate(outcome['path'].points):
                heading=headings[index][1]
                anchor=world_anchors(dimensions,(x/world.native_unit_km,0.,z/world.native_unit_km),heading,dimension_to_native)[aim_part]
                points.append((t,anchor[0]*world.native_unit_km,anchor[2]*world.native_unit_km));height=anchor[1]
            impact_path=TargetPath(points);reference=f'coarse:{target.parameter_id}:{aim_part}'
        result.append(TargetPrediction(context,world.sequence,target_id,world.game_clock,WORLD_FRAME,
            h.parameters_source+'; state hypothesis: '+h.state_source,'bounded_propulsion:'+h.name,outcome['path'],
            impact_path,height,reference,TargetPath(headings),TargetPath(outcome['states'])))
    return tuple(result)


class MainFireControl:
    def __init__(self,config,ranging_semantics=None):
        self.feedback=AimFeedback(config)
        self.intent_key=None
        self.ranging_semantics=ranging_semantics

    def prepare_estimate(self,world,frame,order,prediction,selection,*,lock=None,now_game=None,planned_fire_at=None):
        if (selection.get('state')!='nominal_estimate_selected' or
            (selection.get('context'),selection.get('source_frame'),selection.get('target_id'))!=
            (world.source_session+'/'+str(world.battle_serial),world.sequence,order.target_id)):
            raise ValueError('explicit current nominal selection required')
        report=self.prepare(world,frame,order,lock=lock,prediction=prediction,now_game=now_game,planned_fire_at=planned_fire_at)
        return dict(report,estimated_final_motion=selection,candidate_agreement=None)

    def prepare(self,world,frame,order,*,lock=None,prediction=None,now_game=None,planned_fire_at=None):
        """Consume a current global order and return only a world-space request.

        All timestamps are game-clock seconds. world must be produced by the
        caller's fresh WorldBuilder observation, never relabeled replay data.
        An optional prediction supports curved/accelerated paths; a missing
        one uses measured velocity, never substitutes zero for unknown speed.
        """
        now=world.game_clock if now_game is None else now_game
        context=world.source_session+'/'+str(world.battle_serial)
        base={'input_sent':False,'weapon_release_authorized':False,
              'context':context,'source_frame':world.sequence,'target_id':order.target_id,
              'coordinate_frame':WORLD_FRAME,'changes_global_target':False}
        missing=[]
        if (frame.get('session')!=world.source_session or frame.get('battle_serial')!=world.battle_serial or
            frame.get('sequence')!=world.sequence or frame.get('game_clock')!=world.game_clock):missing.append('world_frame_mismatch')
        if not number(now) or not 0<=now-world.game_clock<=self.feedback.config.max_age_s:missing.append('fresh_game_clock')
        if order.weapon!='main' or order.action not in ('prepare','release_when_confirmed') or order.target_id is None:missing.append('active_main_order')
        if order.context!=context or order.source_frame!=world.sequence:missing.append('current_order_identity')
        if not number(now) or not order.issued_at<=now<=order.expires_at:missing.append('current_order_time')
        if type(order.ammo_id) is not int or order.ammo_id<=0:missing.append('ordered_ammo_id')
        if order.aim_height_native is not None and (not number(order.aim_height_native) or not order.aim_height_source or not order.aim_reference_id):missing.append('aim_height_reference')
        own=next((s for s in world.ships if s.own),None)
        target=next((s for s in world.ships if s.entity_id==order.target_id),None)
        if own is None or not own.alive:missing.append('own_ship_alive')
        if target is None or not target.alive or own is None or target.team_id==own.team_id:missing.append('visible_enemy_target')
        unit=(frame.get('world_units') or {}).get('native_unit_meters')
        # API Vector3-derived units and UI distance ratios differ at float32
        # precision in actual records (up to 8.4e-8 relative). One ppm permits
        # rounding, not a different world/physical/map coordinate scale.
        if (not number(unit) or unit<=0 or not number(world.native_unit_km) or world.native_unit_km<=0 or
            not isclose(unit/1000,world.native_unit_km,rel_tol=1e-6,abs_tol=0)):missing.append('consistent_world_units')
        verified_lock=None
        if (lock is not None and lock.semantics_verified is True and lock.evidence_source and
            lock.context==context and lock.source_frame==world.sequence and lock.target_id==order.target_id):
            verified_lock=lock.target_id
        extracted=extract_query(frame,order.target_id,verified_lock,ranging_semantics=self.ranging_semantics)
        missing.extend(extracted['missing'])
        if prediction is None:prediction=linear_prediction(world,order.target_id)
        if prediction is None:missing.append('target_position_and_velocity')
        else:
            if prediction.context!=context or prediction.target_id!=order.target_id:missing.append('prediction_identity')
            if prediction.coordinate_frame!=WORLD_FRAME:missing.append('prediction_coordinate_frame')
            if not prediction.source or not prediction.model_id:missing.append('prediction_provenance')
            if (type(prediction.source_frame) is not int or prediction.source_frame>world.sequence or
                not number(now) or not number(prediction.observed_at) or
                not 0<=now-prediction.observed_at<=self.feedback.config.max_age_s):missing.append('fresh_prediction')
            if prediction.impact_path is not None and (prediction.impact_reference_id!=order.aim_reference_id or
                not number(order.aim_height_native) or not number(prediction.impact_height_native) or
                not isclose(order.aim_height_native,prediction.impact_height_native,abs_tol=1e-8)):
                missing.append('prediction_part_reference_mismatch')
        if missing:
            self.feedback.reset();self.intent_key=None
            return dict(base,state='waiting_for_data',missing=list(dict.fromkeys(missing)),stable_samples=0)
        key=(context,order.target_id,order.ammo_id,order.maneuver_id,prediction.model_id)
        if key!=self.intent_key:self.feedback.reset();self.intent_key=key
        result=self.feedback.update(extracted['query'],order.target_id,order.ammo_id,prediction.path.at,now,
                                    prediction_observed_at=prediction.observed_at,
                                    target_height_native=order.aim_height_native,height_reference_id=order.aim_reference_id,
                                    impact_position_at=prediction.impact_path.at if prediction.impact_path is not None else None,
                                    heading_at=(lambda t:prediction.heading_path.at(t)[0]) if prediction.heading_path is not None else None,
                                    planned_fire_at=planned_fire_at)
        return dict(base,**result,missing=[],prediction_source=prediction.source,prediction_model=prediction.model_id,
                    prediction_source_frame=prediction.source_frame,
                    request_kind='world_aim_point' if 'next_aim_position_km' in result else None,
                    firing_solution_valid=None,
                    aim_height_source=order.aim_height_source,
                    limitations=['Height is a chosen reference, not proof of target-part/armor intersection; native Y is not assumed physical metres',
                                 'lock-field decoder and gun readiness need live validation',
                                 'world-to-camera actuation, dispersion and obstruction not validated'])

    def prepare_candidates(self,world,frame,order,predictions,*,max_spread_m,lock=None,now_game=None,planned_fire_at=None):
        """Require agreement of every supplied candidate; this is not hit confidence."""
        if not number(max_spread_m) or max_spread_m<=0 or not 1<=len(predictions)<=MAX_FINAL_CANDIDATES:
            raise ValueError('bounded candidate count and positive spread tolerance required')
        reports=[MainFireControl(self.feedback.config,self.ranging_semantics).prepare(world,frame,order,
            lock=lock,prediction=p,now_game=now_game,planned_fire_at=planned_fire_at) for p in predictions]
        missing=[{'model':p.model_id,'missing':r.get('missing',[]),'state':r['state']} for p,r in zip(predictions,reports) if 'next_aim_position_km' not in r]
        base={'input_sent':False,'weapon_release_authorized':False,'firing_solution_valid':None,
            'target_id':order.target_id,'candidate_count':len(predictions)}
        if missing:
            self.feedback.reset();self.intent_key=None
            return dict(base,state='waiting_for_candidate_data',candidate_failures=missing)
        frames={r['residual_coordinate_frame'] for r in reports}
        if len(frames)!=1:
            self.feedback.reset();self.intent_key=None
            return dict(base,state='waiting_for_candidate_data',candidate_failures=[{'missing':['consistent_lock_reference_frame']}])
        points=[r['next_aim_position_km'] for r in reports];impacts=[r['desired_impact_position_km'] for r in reports]
        relatives=[r['desired_reticle_offset_ship_km'] if r['desired_reticle_offset_ship_km'] is not None else r['desired_reticle_offset_km'] for r in reports]
        def diameter(values):return region_diameter(values)*1000
        relative_spread=diameter(relatives);spread=max(diameter(points),diameter(impacts),relative_spread)
        agreement={'candidate_count':len(predictions),'maximum_spread_m':spread,'allowed_spread_m':max_spread_m,
            'relative_spread_m':relative_spread,'comparison_reference_frame':next(iter(frames)),
            'is_statistical_confidence':False,'model_correctness_verified':False}
        if spread>max_spread_m:
            self.feedback.reset();self.intent_key=None
            return dict(base,state='candidate_predictions_disagree',candidate_agreement=agreement)
        index=minimax_member_index(points)
        result=self.prepare(world,frame,order,lock=lock,prediction=predictions[index],now_game=now_game,planned_fire_at=planned_fire_at)
        return dict(result,candidate_agreement=agreement,representative_model=predictions[index].model_id,
            representative_is_known_actual_state=False)
