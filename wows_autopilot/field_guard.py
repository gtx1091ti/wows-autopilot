"""Replace only terrain verdicts on the already projected production actuator branches."""
import numpy as np
import json
from pathlib import Path
from .terrain_field import capsule_clearance

# WP14: the navigation buffer beyond the exact hull capsule is the measured 15 s tracking
# uncertainty of the runtime model (tools/wp14_measured_margins.py), shared with the JS platform
# guard through the worker. It replaces the hand-set 0.300 km.
_MARGINS=json.loads((Path(__file__).resolve().parents[1]/'output/wp-reports/WP14-measured-margins.json').read_text(encoding='utf8'))
GUARD_KM=float(_MARGINS['envelope_tracking_km'])
if not 0<GUARD_KM<.3:raise ValueError('invalid measured field buffer')

PROXY_REASONS={'public_obstacle','shore_tip_clearance_decreases','obstruction_without_inherited_shore_proxy'}

def assess_field_branches(result,arena,binding,*,passive=None,lowering=False,pinned_braking=False):
    field=binding.field
    branches=result.get('trajectories') or []
    if not branches:return
    w,h=arena['widthKm'],arena['heightKm']
    def poses(points):
        return np.array([(p['x']-w/2,p['north']-h/2,p['heading_degrees']) for p in points])
    passive_gaps=capsule_clearance(field,poses(passive)) if passive is not None else None
    pinned_coast=False
    if pinned_braking and lowering and binding.occupied is not None and passive_gaps is not None:
        coast=binding.occupied.intersections(binding,poses(passive))
        pinned_coast=bool(coast['initial'] and coast['inherited'] and not coast['new'] and passive_gaps[0]<=0)
    hold=result.get('hold_baseline')
    hold_min=float(capsule_clearance(field,poses(hold['path'])).min()) if hold else None
    if hold:result['hold_baseline']=dict(boundary_km=hold['boundary_km'],field_km=hold_min)
    top=[hazard for hazard in result['hazards'] if 'trajectory' not in hazard]
    relief=[]
    for branch in branches:
        path=poses(branch['points']);gaps=capsule_clearance(field,path)
        field_min=float(gaps.min())
        proxy_min=branch['metrics']['map_clearance_km']
        hazards=[e for e in branch['hazards'] if e['kind'] not in PROXY_REASONS]
        proof=dict(field_id=binding.field_id,field_minimum_km=field_min,proxy_minimum_km=proxy_min)
        if binding.occupied is not None and passive_gaps is not None:
            count=len(passive_gaps);local=path[:count];g=capsule_clearance(field,local)
            absolute_delta=float(np.min(g-g[0]));base_delta=float(np.min(passive_gaps-passive_gaps[0]))
            relative=float(np.min(g-passive_gaps))
            parts=binding.occupied.intersections(binding,path)
            proof['segments']=parts
            allowed=bool(parts['initial']) and not parts['new'] and (lowering or (
                relative>=-.001 if base_delta < -1e-9 else absolute_delta>=-.005))
            if not allowed and pinned_coast and len(path)>=5:
                # The hull is pinned, so a long free-water acceleration is
                # inapplicable to unloading ahead thrust. Require the first
                # second of each trajectory AND the five-second drift to
                # remain on the original shore. Never reuse this for reverse.
                early=binding.occupied.intersections(binding,path[:5])
                allowed=bool(early['inherited'] and not early['new'])
                proof['pinned_braking']=dict(allowed=allowed,early_new=early['new'],
                                            checked_seconds=1.,passive_seconds=5.)
            if not allowed:hazards.append(dict(kind='shore_tip_clearance_decreases',new_segments=parts['new']))
            relief.append(dict(mode=branch['mode'],minimum_tip_delta_km=absolute_delta,terminal_tip_gain_km=float(g[-1]-g[0]),
                               passive_delta_km=base_delta,relative_delta_km=relative,lowering_ahead_thrust=lowering))
        elif field_min<GUARD_KM and not (gaps[0]<GUARD_KM and field_min>=gaps[0]-.010 and
                                         gaps[-1]>=gaps[0]+min(.050,GUARD_KM-gaps[0])):
            # Inside the buffer, a non-worsening branch that ends farther out is relief (proxy-guard parity).
            if hold_min is not None and field_min>=hold_min-1e-6:
                # WP14: a change of orders no worse than holding the latched ones is not vetoed in favour of that hold.
                result.setdefault('waived_hazards',[]).append(dict(kind='public_obstacle',id='bound_shore_field',
                    trajectory=branch['mode'],clearance_km=field_min,hold_minimum_km=hold_min,
                    reason='change_of_orders_no_worse_than_holding'))
            else:
                hazards.append(dict(kind='public_obstacle',id='bound_shore_field',clearance_km=field_min,source='alpha_distance'))
        branch['hazards']=hazards;branch['terrain_sources']=proof
        branch['metrics']['map_clearance_km']=field_min
        top.extend(dict(e,trajectory=branch['mode']) for e in hazards)
    if relief:result['shore_relief']=relief
    result.update(hazards=top,terrain_source='field',field_id=binding.field_id)
