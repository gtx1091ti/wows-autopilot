"""Explicit nominal final-shot estimates; alternatives are not claimed identical."""
from dataclasses import replace
from math import isfinite
from .main_fire_control import motion_prediction,propulsion_predictions
from .coarse_aim_points import PARTS,world_anchors
from .path_intercept import TargetPath


def select_nominal_physics(inference,transition_penalty=.25):
    hypotheses={h.name:h for h in inference['compatible_hypotheses']}
    if not hypotheses:return None
    if not isfinite(transition_penalty) or transition_penalty<0:raise ValueError('nonnegative selection penalty required')
    ranked=[d for d in inference['diagnostics'] if d['name'] in hypotheses]
    if not ranked:raise ValueError('candidate diagnostics missing')
    def score(row):return row['normalized_score']+transition_penalty*int(':change' in row['name'] or ':separate' in row['name'])
    selected=min(ranked,key=score)
    return {'hypothesis':hypotheses[selected['name']],
        'policy':'historical_residual_with_explicit_transition_penalty','transition_penalty':transition_penalty,
        'selection_score':score(selected),'compatible_alternatives':len(hypotheses),
        'is_known_actual_state':False,'is_statistical_confidence':False}


def attach_body_reference(world,prediction,dimensions,part):
    if part not in PARTS or dimensions.parameter_id is None or prediction.heading_path is None:
        raise ValueError('ship-bound body part and heading prediction required')
    target=next((s for s in world.ships if s.entity_id==prediction.target_id and s.alive),None)
    if target is None or target.parameter_id!=dimensions.parameter_id or not world.native_unit_km or world.native_unit_km<=0:
        raise ValueError('current target dimensions and coordinate scale required')
    points=[];height=None
    for t,x,z in prediction.path.points:
        anchor=world_anchors(dimensions,(x/world.native_unit_km,0.,z/world.native_unit_km),prediction.heading_path.at(t)[0],1/15)[part]
        points.append((t,anchor[0]*world.native_unit_km,anchor[2]*world.native_unit_km));height=anchor[1]
    return replace(prediction,impact_path=TargetPath(points),impact_height_native=height,
                   impact_reference_id=f'coarse:{target.parameter_id}:{part}')


def choose_final_estimate(world,motion,dimensions,part,evidence,*,physical_predictions=(),physical_selection=None):
    context=world.source_session+'/'+str(world.battle_serial)
    base={'state':'waiting_for_motion_evidence','prediction':None,'selection':None,
          'input_sent':False,'weapon_release_authorized':False}
    if evidence.get('source_frame')!=world.sequence or evidence.get('observed_at')!=world.game_clock:return base
    if evidence['acceleration_supported']:
        if len(physical_predictions)!=1 or not physical_selection:return dict(base,state='waiting_for_revalidated_physics')
        prediction=physical_predictions[0]
        if (prediction.context,prediction.source_frame,prediction.observed_at,prediction.target_id)!=(context,world.sequence,world.game_clock,motion.target_id):
            raise ValueError('physics estimate is not current')
        if prediction.impact_reference_id!=f'coarse:{dimensions.parameter_id}:{part}':
            raise ValueError('physics estimate refers to a different body part')
        if prediction.speed_path is None:return dict(base,state='waiting_for_physics_speed')
        dt=min(1.,prediction.speed_path.times[-1])
        acceleration=(prediction.speed_path.at(dt)[0]-prediction.speed_path.at(0)[0])/dt
        if acceleration*evidence['longitudinal_acceleration_knots_s']<=0:
            return dict(base,state='physics_disagrees_with_speed_change')
        family='bounded_propulsion'
    else:
        model='constant_turn' if motion.turn_rate_rad_s is not None else 'constant_velocity'
        prediction=attach_body_reference(world,motion_prediction(world,motion.target_id,
            replace(motion,selected_model=model),horizon_s=20,step_s=.1),dimensions,part)
        family=model
    selection={'state':'nominal_estimate_selected','context':context,'source_frame':world.sequence,'target_id':motion.target_id,
        'family':family,'evidence_state':evidence['state'],'longitudinal_acceleration_supported':evidence['acceleration_supported'],
        'physical_selection':physical_selection if family=='bounded_propulsion' else None,
        'all_candidate_agreement_claimed':False,'is_known_actual_state':False,'uncertainty_calibrated':False}
    return dict(base,state='nominal_estimate_selected',prediction=prediction,selection=selection)
