"""Exact future-state equivalence, independent of hidden-control history labels."""
from dataclasses import asdict


def freeze(value):
    if isinstance(value,dict):return tuple((k,freeze(v)) for k,v in sorted(value.items()))
    if isinstance(value,(tuple,list)):return tuple(freeze(v) for v in value)
    return value


def future_state_key(hypothesis):
    state=asdict(hypothesis)
    for key in ('name','parameters_source','state_source'):state.pop(key)
    # None and a single already-active command have identical rollout semantics.
    state['gear_commands']=state['gear_commands'] or ((0,state['commanded_gear']),)
    if state['steering'] is not None:
        state['steering'].pop('source')
        # rollout() replaces this field with the hypothesis propulsion profile
        # on every step, including when a boost expires.
        state['steering']['parameters'].pop('propulsion')
    return freeze(state)


def group_equivalent_hypotheses(hypotheses):
    if not 1<=len(hypotheses)<=8192 or len({h.name for h in hypotheses})!=len(hypotheses):
        raise ValueError('bounded, uniquely named hypothesis collection required')
    groups={}
    for h in hypotheses:
        key=future_state_key(h)
        if key not in groups:groups[key]={'representative':h,'members':[]}
        groups[key]['members'].append(h.name)
    return {'representatives':tuple(g['representative'] for g in groups.values()),
        'members':{g['representative'].name:tuple(g['members']) for g in groups.values()},
        'original_count':len(hypotheses),'distinct_count':len(groups),
        'approximation_used':False,'membership_is_probability':False}
