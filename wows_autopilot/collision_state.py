"""Read-only source-enum observation; entity ownership remains explicit."""
from .client_data import profile as client_profile
LABELS={1:'far',2:'close',3:'very_close',4:'collision'}


def collision_danger_snapshot(frame):
    if str(frame.get('game_version','')).split(',')[-1].strip()!=client_profile.build():
        return {'state':'unsupported_build','control_authority':False}
    components=(frame.get('components') or {}).get('global',{})
    rows=components.get('collisionDanger')
    own=(frame.get('own_ship') or {}).get('uiId');observations=[]
    for row in rows if isinstance(rows,list) else []:
        value=(row.get('data') or {}).get('state')
        observations.append({'entity_id':row.get('entity_id'),'raw_state':value,
                             'label':LABELS.get(value,'unknown') if type(value) is int else 'unknown',
                             'own_entity_match':own is not None and row.get('entity_id')==own})
    if 'collisionDanger' not in components:state='component_not_collected'
    elif not isinstance(rows,list):state='collection_error'
    elif not rows:state='collected_empty'
    else:state='observed'
    return {'state':state,'observations':observations,
            'own_binding_live_verified':any(r['own_entity_match'] for r in observations),
            'absence_is_not_clearance_proof':True,'control_authority':False,
            'enum_source':'assets/ui/13699633/gui/unbound2/pc/shared_constants/shared_constants.unbound:COLLISION_DANGER_STATE'}


def warning_level(observation):
    """Maximum published level across entities; missing or unknown values stay unknown."""
    if observation['state']=='collected_empty':
        return 0
    rows=observation.get('observations',())
    if observation['state']=='observed' and rows and all(type(r['raw_state']) is int and r['raw_state'] in LABELS for r in rows):
        return max(r['raw_state'] for r in rows)
    return None
