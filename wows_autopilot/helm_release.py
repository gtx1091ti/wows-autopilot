"""One-detent rudder release with an explicit, re-plannable traffic exit.

This is a proof for one current pulse. It grants no permission to send the
second pulse or to act on an old observation.
"""
from math import isfinite

import numpy as np

from .control_feedback import FORECAST_ACK_INTERVAL
from .control_rollout import Controls
from .terrain_field import capsule_clearance

# Same delayed acknowledgement already examined by the parallel-input guard.
DELAYED_ACK = 2.
DT = .25


def recover_release(proof, *, current, desired, group, model, start, binding,
                    contacts, tracks, scan, horizon, ship_gap, torpedo_gap,
                    hold_minimum, hold_torpedo_worst):
    hazards=proof['hazards']
    # Pending axes and a combined helm/throttle action must be examined by
    # their normal group check. Never issue a different key as a fallback.
    if (not hazards or not group or model is None or not current.rudder or
            group['steps']!=group['issue'] or len(group['issue'])!=1 or
            current.telegraph<=0 or start.speed_knots<=0 or proof.get('observation_gaps')):
        return
    sign=1 if current.rudder>0 else -1
    if group['issue'][0]!=('q' if sign>0 else 'e') or group['issue'][0]!=proof['proposed_key']:
        return
    if any(h.get('kind')!='visible_ship_path' or h.get('team_relation')!='enemy'
           or h.get('velocity_known') is not True for h in hazards):
        return
    first=min(h['first_seconds'] for h in hazards)
    after=Controls(current.telegraph,current.rudder-sign)
    # Do not use a future correction as an excuse to sail into an immediate
    # collision. Reserve both ACK delays, a full rudder stroke and a replan.
    rate=model.parameters.rudder_rate_per_second
    if not isfinite(rate) or rate<=0:
        return
    reserve=2*DELAYED_ACK+2./rate+FORECAST_ACK_INTERVAL
    trials=[]
    if desired!=after and all(h['trajectory'].startswith(('ack_paced_convergence',
                          'parallel_convergence','parallel_early_ack')) for h in hazards):
        # Verify latching one real detent, not a speculative reverse helm
        # or throttle change that first needs another observation and permit.
        trials.append((after.rudder, (None,)))
    if first>reserve:
        # The *same* following detent must work for early and late receipts.
        # Prefer continuing toward neutral over immediately reapplying helm.
        for following in (after.rudder-sign,current.rudder):
            trials.append((following,(FORECAST_ACK_INTERVAL,DELAYED_ACK)))
    if not trials:
        return
    attempts=0
    def project(delay,wait,following):
        nonlocal attempts
        attempts+=1
        future=Controls(after.telegraph,following)
        state=start
        path=[(0.,state)]
        for tick in range(round(horizon/DT)):
            t=tick*DT
            order=current if t<delay else (after if wait is None or t<delay+wait else future)
            state=model.advance(state,order,DT)
            path.append((t+DT,state))
        # If a separate speed platform is possible, the normal, full
        # multi-platform guard retains control of the verdict.
        if (model.alternative_platform(after,state.speed_knots) is not None or
                model.alternative_platform(future,state.speed_knots) is not None):
            return
        f=binding.field
        poses=np.asarray([(p.x-.5*f.width,p.north-.5*f.height,p.heading_deg) for _,p in path])
        water=float(capsule_clearance(f,poses).min())
        if not isfinite(water) or water<ship_gap:
            return
        ships,torps,ship_gaps,_=scan(path,contacts,tracks)
        ship_min=min((d for row in ships for _,d in row),default=None)
        torp_min=min((d for row in torps for _,d in row),default=None)
        if any(d is not None and not isfinite(d) for d in (ship_min,torp_min)):
            return
        mode='release_%g_%s'%(delay,'hold' if wait is None else wait)
        waived=[]
        # A lone real detent has the same no-worse-than-hold contract as
        # normal validation. A plan requiring a later steering correction
        # must instead clear every contact and torpedo absolutely.
        if ship_min is not None and ship_min<ship_gap:
            if wait is not None:
                return
            for contact in contacts:
                uid=contact['id']
                gap=ship_gaps.get(uid,ship_gap)
                if gap>=ship_gap:
                    continue
                if contact['team_relation']!='enemy' or uid not in hold_minimum or gap<hold_minimum[uid]-1e-6:
                    return
                waived.append(dict(kind='visible_ship_path',id=uid,trajectory=mode,
                    clearance_km=gap,hold_minimum_km=hold_minimum[uid],
                    reason='change_of_orders_no_worse_than_holding'))
        if torp_min is not None and torp_min<torpedo_gap:
            if wait is not None or hold_torpedo_worst is None or torp_min<hold_torpedo_worst-1e-6:
                return
            waived.append(dict(kind='observed_torpedo_path',id='worst_track',trajectory=mode,
                clearance_km=torp_min,hold_minimum_km=hold_torpedo_worst,
                reason='change_of_orders_no_worse_than_holding'))
        return dict(mode=mode,waived=waived,
                    step_delay=delay,following_after=wait,hazards=[],
                    terrain_sources=dict(field_id=binding.field_id,field_minimum_km=water),
                    metrics=dict(map_clearance_km=water,ship_clearance_km=ship_min,torpedo_clearance_km=torp_min),
                    points=[dict(seconds=t,x=s.x,north=s.north,heading_degrees=s.heading_deg,
                                 speed_knots=s.speed_knots,rudder_fraction=s.rudder_fraction) for t,s in path])

    for following,waits in trials:
        checks=[]
        for lag,wait in ((d,t) for d in (0.,DELAYED_ACK,FORECAST_ACK_INTERVAL) for t in waits):
            branch=project(lag,wait,following)
            if not branch:
                break
            checks.append(branch)
        else:
            proof['ship_continuation']=dict(
                mode='detent_only' if waits==(None,) else 'recoverable_turn',
                command=group['issue'][0],next_rudder=after.rudder,
                possible_following_rudder=following if waits!=(None,) else None,
                first_warning_s=first,required_response_s=reserve,
                recheck_before_next_input=True,paths_tested=attempts,
                rejected_hazards=hazards)
            proof.pop('waived_hazards',None)
            waived=[h for branch in checks for h in branch.pop('waived')]
            if waived:
                proof['waived_hazards']=waived
            proof['trajectories']=checks
            proof['hazards']=[]
            return
