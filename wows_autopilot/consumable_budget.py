"""Freeze a per-battle support budget from observed charges, without input."""
from .consumable_observation import decode_consumable_observation, VALID_STATE, bounded_charges
from .training_profile import consumable_profile_limits


def observed_consumable_budget(world,frame,profile,*,enabled,battle_binding=None):
    parameter=((frame.get('own_ship') or {}).get('parameter_binding') or {}).get('parameter_id')
    caps=consumable_profile_limits(profile,parameter)
    if not enabled:return dict.fromkeys(caps,0),{}
    observations={}
    for name in caps:
        row=decode_consumable_observation(world,frame,world.game_clock+world.age_seconds,name,
            battle_binding=battle_binding)
        if row.get('state')!=VALID_STATE and row.get('reason')!='consumable_not_equipped':
            raise ValueError('initial dual-source consumable unavailable: '+name+'/'+str(row.get('reason')))
        observations[name]=row
    # Counts are observed once, and cooldown/readiness still gate every press.
    # A subsequent sample never increases or renews this original allowance.
    return {name:bounded_charges(caps[name],row['binding']) if row['state']==VALID_STATE else 0 for name,row in observations.items()},observations
