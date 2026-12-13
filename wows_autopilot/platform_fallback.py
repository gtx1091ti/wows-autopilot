"""Select a local safe control after a platform-only veto of a strategic order."""
from math import isfinite
from .control_rollout import Controls


def authorize_ranked_terrain_choice(proof,certificate,*,shore_release=False,verifier=None):
    """Apply a same-frame maximin ranking only after the final independent hazard check.

    With a field certificate, Python recomputes the degraded robust bound for the selected
    control (verifier) and the decision uses min(JS, Python)."""
    if proof['allowed'] or shore_release or not certificate:
        return proof
    if proof.get('terrain_source')=='field':
        for branch in proof.get('trajectories',[]):
            measured=branch.get('terrain_sources') or {}
            if (measured.get('field_minimum_km',-1)<.300 and
                    measured.get('proxy_minimum_km',float('inf'))>=.5):
                return proof
    grade=certificate.get('state')
    if grade not in ('buffer_degraded','collision_predicted'):return proof
    # A stall escape may pick a degraded mover although stops pass the full guard
    # (eligible>0); the Python robust recheck below still decides.
    escape=certificate.get('selectionReason')=='degraded_stall_escape'
    if ((certificate.get('eligible')!=0 and not escape) or not certificate.get('evaluated') or
            certificate.get('sourceSequence')!=proof.get('source_sequence') or
            certificate.get('selected')!=proof.get('desired_controls') or
            proof.get('reachable_controls')!=proof.get('desired_controls') or
            proof.get('observed_motion',{}).get('obstructed') or
            {h['kind'] for h in proof['hazards']}!={'public_obstacle'}):
        return proof
    robust=certificate.get('robust')
    if robust is not None and proof.get('terrain_source')=='field':
        if verifier is None:return proof
        from .degraded_robust import combine
        audit=combine(robust,verifier(proof,certificate['selected']))
        worst=audit['used_km']
        if not isfinite(worst):return proof
        # A JS pass that Python cannot confirm is executed only as collision_predicted.
        passed=audit['passed']
        return dict(proof,allowed=True,normal_envelope_allowed=False,
                    status='buffer_degraded' if passed else 'collision_predicted',
                    collision_alert=not passed,geometry_disagreement=audit['geometry_disagreement'],
                    ranked_terrain_clearance_km=worst,degraded_certificate=audit,replan_required=True)
    worst=min((b['metrics']['map_clearance_km'] for b in proof['trajectories']),default=None)
    if worst is None or not isfinite(worst) or (grade=='buffer_degraded' and worst<=0):
        return proof
    return dict(proof,allowed=True,normal_envelope_allowed=False,status='buffer_degraded' if worst>0 else 'collision_predicted',
                collision_alert=worst<=0,ranked_terrain_clearance_km=worst,replan_required=True)


def select_platform_fallback(current,requested,original,check):
    """Keep the strategic goal; minimize time-matched nominal position error."""
    def nominal(review):
        return next(b for b in review['trajectories'] if b['mode']=='ack_paced_convergence')['points']
    reference=nominal(original)
    best=None;best_rank=None;best_proof=None;eligible=0;rejected=[]
    degraded=None;degraded_rank=None;degraded_proof=None
    for gear in (-1,0,1,2,3,4):
        if current.telegraph>0 and original['observed_motion']['speed_knots']>17 and gear<0:
            continue
        for rudder in (-2,-1,0,1,2):
            control=Controls(gear,rudder)
            proof=check(control)
            reachable=proof.get('reachable_controls')=={'telegraph':gear,'rudder':rudder}
            if not reachable or not proof.get('trajectories'):continue
            points=nominal(proof)
            loss=sum((a['x']-b['x'])**2+(a['north']-b['north'])**2
                     for a,b in zip(points,reference,strict=True))/len(reference)
            rank=(loss,abs(gear-current.telegraph)+abs(rudder-current.rudder),abs(rudder),-gear)
            if not proof['allowed']:
                kinds={h['kind'] for h in proof['hazards']}
                rejected.append(dict(control=[gear,rudder],key=proof.get('proposed_key'),
                                     hazards=sorted(kinds)))
                if kinds=={'public_obstacle'} and not original['observed_motion'].get('obstructed'):
                    clearance=min(b['metrics']['map_clearance_km'] for b in proof['trajectories'])
                    terrain_rank=(-clearance,*rank)
                    if degraded_rank is None or terrain_rank<degraded_rank:
                        degraded,degraded_rank,degraded_proof=control,terrain_rank,proof
                continue
            eligible+=1
            if best_rank is None or rank<best_rank:
                best,best_rank,best_proof=control,rank,proof
    if best is not None:
        return best,best_proof,dict(state='alternative_checked',eligible=eligible,nominal_path_rms_m=1000*best_rank[0]**.5)
    if degraded is not None:
        worst=-degraded_rank[0]
        return degraded,degraded_proof,dict(state='buffer_degraded' if worst>0 else 'collision_predicted',
            eligible=0,worst_clearance_km=worst,no_feasible_alternatives=rejected)
    return None,None,dict(state='no_validated_substitute',eligible=0,no_feasible_alternatives=rejected)
