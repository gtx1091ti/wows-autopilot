"""Freeze a per-battle support budget from observed charges, without input."""
from .consumable_observation import decode_consumable_observation, VALID_STATE
from .training_profile import consumable_profile_limits


def observed_consumable_budget(world,frame,profile,*,enabled,battle_binding=None):
    caps=consumable_profile_limits(profile)
    if not enabled:return dict.fromkeys(caps,0),{}
    observations={}
    for name in caps:
        row=decode_consumable_observation(world,frame,world.game_clock+world.age_seconds,name,
            battle_binding=battle_binding)
        if row.get('state')!=VALID_STATE:
            raise ValueError('initial dual-source consumable unavailable: '+name+'/'+str(row.get('reason')))
        observations[name]=row
    # Counts are observed once, and cooldown/readiness still gate every press.
    # A subsequent sample never increases or renews this original allowance.
    return {name:min(caps[name],row['charges']) for name,row in observations.items()},observations
