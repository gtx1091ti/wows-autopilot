"""Offline prototype: global per-weapon orders and a separate release check.

There is no input backend in this module. Opportunity estimates must come from
versioned structured models; None remains unknown, never a ready/safe default.
"""
from dataclasses import dataclass,asdict
from math import isfinite

WEAPONS=('main','secondary','torpedoes')
NO_MAIN_OVERRIDE=object()

@dataclass(frozen=True)
class Target:
    id: int
    kind: str
    distance_km: float
    hp_fraction: float
    visible: bool=True  # Currently spotted in global data, not inside the camera view.
    enemy: bool=True
    alive: bool=True
    urgent_torpedo_threat: bool=False
    threat_deadline_seconds: float | None=None

@dataclass(frozen=True)
class Opportunity:
    weapon: str
    target_id: int
    source_frame: int
    context: str
    expires_at: float
    observed_at: float
    estimate_source: str
    in_range: bool | None=None
    line_of_fire_clear: bool | None=None
    mounts_ready: bool | None=None
    firing_solution_valid: bool | None=None
    maneuver_required: bool=False
    maneuver_approved: bool | None=None
    damage_lower_bound: float | None=None
    disable_time_upper_seconds: float | None=None
    friendly_path_clear: bool | None=None
    solution_id: str | None=None
    ammo_id: int | None=None
    mount_ids: tuple[int,...]=()
    window_start_at: float | None=None
    maneuver_id: str | None=None
    aim_height_native: float | None=None
    aim_height_source: str | None=None
    aim_reference_id: str | None=None

    def __post_init__(self):
        if self.weapon not in WEAPONS or not self.estimate_source:raise ValueError('weapon and estimate provenance required')
        for value in (self.expires_at,self.observed_at,self.damage_lower_bound,self.disable_time_upper_seconds):
            if value is not None and (not isfinite(value) or value<0):raise ValueError('invalid opportunity value')
        if self.expires_at<self.observed_at:raise ValueError('opportunity expires before observation')
        if self.window_start_at is not None and (not isfinite(self.window_start_at) or not self.observed_at<=self.window_start_at<=self.expires_at):raise ValueError('invalid fire window')
        if self.aim_height_native is not None and (not isfinite(self.aim_height_native) or not self.aim_height_source or not self.aim_reference_id):raise ValueError('aim height needs finite value and source identity')

@dataclass(frozen=True)
class WeaponOrder:
    weapon: str
    target_id: int | None
    action: str
    reason: str
    context: str
    source_frame: int
    expires_at: float
    unresolved: tuple[str,...]=()
    request_global_maneuver: bool=False
    weapon_release_authorized: bool=False
    issued_at: float=0
    solution_id: str | None=None
    ammo_id: int | None=None
    mount_ids: tuple[int,...]=()
    window_start_at: float=0
    maneuver_id: str | None=None
    aim_height_native: float | None=None
    aim_height_source: str | None=None
    aim_reference_id: str | None=None

def unresolved_conditions(opportunity):
    checks=['in_range','line_of_fire_clear','mounts_ready','firing_solution_valid']
    if opportunity.weapon=='torpedoes':checks.append('friendly_path_clear')
    if opportunity.maneuver_required:checks.append('maneuver_approved')
    missing=[name for name in checks if getattr(opportunity,name) is not True]
    if opportunity.weapon!='secondary' and (not opportunity.solution_id or opportunity.ammo_id is None or not opportunity.mount_ids):missing.append('solution_identity_missing')
    if opportunity.maneuver_required and not opportunity.maneuver_id:missing.append('maneuver_identity_missing')
    return tuple(missing)

def plan_weapon_orders(targets,opportunities,context,frame,now,locked_secondary=None,
                       secondary_range=12.5,reaction_margin_seconds=2,main_target_override=NO_MAIN_OVERRIDE,
                        strategic_mark_target=None,mark_limit_km=None,unified_priority=False,secondary_contacts=None):
    """Target allocation consumes global state, never screen position or yaw."""
    valid={t.id:t for t in targets if t.visible and t.enemy and t.alive}
    if main_target_override is not NO_MAIN_OVERRIDE and main_target_override is not None and main_target_override not in valid:
        raise ValueError('global main target override is not currently eligible')
    opportunities=[o for o in opportunities if o.context==context and o.source_frame==frame and
                   o.observed_at<=now<=o.expires_at and o.target_id in valid]
    urgent=sorted((t for t in valid.values() if t.urgent_torpedo_threat),key=lambda t:t.distance_km)
    secondary_targets=list(valid.values())
    rank=lambda t:(not t.urgent_torpedo_threat,{'Destroyer':0,'Submarine':1,'Cruiser':2,'Battleship':3}.get(t.kind,4),
                   t.hp_fraction,t.distance_km,t.id)
    secondary=min(secondary_targets,key=rank) if secondary_targets else None
    retained_destroyer=False
    if main_target_override is not NO_MAIN_OVERRIDE:
        marked=valid.get(locked_secondary)
        selected=valid.get(main_target_override) or valid.get(strategic_mark_target)
        secondary=selected if unified_priority else selected or marked or secondary
        if unified_priority and secondary_contacts is not None:
            # A main-battery prediction is neither a veto nor a grant for
            # the different secondary shell families. Never feed these
            # supplemental contacts back into the main or torpedo orders.
            clear={t.id:t for t in secondary_contacts if t.visible and t.alive and t.enemy
                   and 0<t.distance_km<=secondary_range
                   and (mark_limit_km is None or t.distance_km<=mark_limit_km)}
            secondary=(clear.get(main_target_override) or clear.get(strategic_mark_target)
                       or clear.get(locked_secondary) or min(clear.values(),key=rank,default=None))
        # A change in the main battery's safe firing sector need not interrupt
        # an existing secondary engagement with a visible destroyer in range.
        if (not unified_priority and marked and marked.kind=='Destroyer' and 0<marked.distance_km<=secondary_range
                and secondary and secondary.kind!='Destroyer' and not secondary.urgent_torpedo_threat):
            secondary=marked
            retained_destroyer=True
    if secondary and mark_limit_km is not None and not 0<secondary.distance_km<=mark_limit_km:
        secondary=None
    result=[]
    if secondary:
        result.append(WeaponOrder('secondary',secondary.id,'keep_priority' if secondary.id==locked_secondary else 'priority_lock',
            'retain marked destroyer in secondary range' if retained_destroyer else
            'urgent torpedo threat' if secondary.urgent_torpedo_threat else 'secondary target priority',context,frame,now+1.5,issued_at=now))
    else:result.append(WeaponOrder('secondary',None,'hold','no current secondary target',context,frame,now+1.5,issued_at=now))

    urgent_needs_help=[]
    for target in urgent:
        support=next((o for o in opportunities if o.weapon=='secondary' and o.target_id==target.id),None)
        covered=(secondary is not None and secondary.id==target.id and support is not None and
                 target.distance_km<=secondary_range and support.in_range is True and support.line_of_fire_clear is True and support.mounts_ready is True and
                 support.disable_time_upper_seconds is not None and target.threat_deadline_seconds is not None and
                 support.disable_time_upper_seconds+reaction_margin_seconds<=target.threat_deadline_seconds)
        if not covered:urgent_needs_help.append(target.id)
    for weapon in ('main','torpedoes'):
        candidates=[o for o in opportunities if o.weapon==weapon and o.in_range is not False]
        if weapon=='main' and main_target_override is not NO_MAIN_OVERRIDE:
            if main_target_override is None:
                result.append(WeaponOrder(weapon,None,'hold','global strategy withholds main target',context,frame,now+1.5,issued_at=now));continue
            candidates=[o for o in candidates if o.target_id==main_target_override]
            if not candidates:
                result.append(WeaponOrder(weapon,main_target_override,'prepare','global strategy target awaiting fresh opportunity',context,frame,now+1.5,('firing_opportunity_missing',),issued_at=now));continue
        elif weapon=='main' and urgent_needs_help:
            assistance=[o for o in candidates if o.target_id in urgent_needs_help]
            if not assistance:
                result.append(WeaponOrder(weapon,urgent_needs_help[0],'prepare','urgent threat lacks bounded secondary coverage',
                    context,frame,now+1.5,('firing_opportunity_missing',),issued_at=now))
                continue
            candidates=assistance
        if not candidates:
            result.append(WeaponOrder(weapon,None,'hold','no fresh modeled opportunity',context,frame,now+1.5,issued_at=now));continue
        # Unknown damage estimates remain marked unknown in the opportunity;
        # only a known lower bound can improve this ranking.
        chosen=min(candidates,key=lambda o:(bool(unresolved_conditions(o)),
                        -(o.damage_lower_bound if o.damage_lower_bound is not None else 0),o.expires_at,o.target_id))
        missing=unresolved_conditions(chosen)
        window_start=chosen.window_start_at if chosen.window_start_at is not None else chosen.observed_at
        if now<window_start:missing+=('window_not_open',)
        result.append(WeaponOrder(weapon,chosen.target_id,'prepare' if missing else 'release_when_confirmed',
            'global strategy main target' if weapon=='main' and main_target_override is not NO_MAIN_OVERRIDE else
            'assist urgent threat' if weapon=='main' and urgent_needs_help else 'best modeled opportunity for this weapon',
            context,frame,min(now+1.5,chosen.expires_at),missing,
            chosen.maneuver_required and chosen.maneuver_approved is not True,
            issued_at=now,solution_id=chosen.solution_id,ammo_id=chosen.ammo_id,mount_ids=chosen.mount_ids,
            window_start_at=window_start,maneuver_id=chosen.maneuver_id,
            aim_height_native=chosen.aim_height_native,aim_height_source=chosen.aim_height_source,
            aim_reference_id=chosen.aim_reference_id))
    return result

def choose_view_task(orders,targets,now):
    """Schedule attention for execution; does not change any global target order."""
    urgency={t.id:t.urgent_torpedo_threat for t in targets}
    pending=[o for o in orders if o.target_id is not None and o.action not in ('hold','keep_priority') and o.expires_at>=now]
    if not pending:return None
    selected=min(pending,key=lambda o:(not (o.weapon=='secondary' and urgency.get(o.target_id,False)),
                                       o.expires_at,o.action!='release_when_confirmed',o.weapon))
    return {'weapon':selected.weapon,'target_id':selected.target_id,'expires_at':selected.expires_at,
            'purpose':selected.action,'changes_global_orders':False}

def check_release(order,opportunity,target,context,frame,now,alignment_verified=False,current_ammo_id=None,ready_mount_ids=(),current_maneuver_id=None):
    """Eligibility result only. A successful result does not send any input."""
    reasons=[]
    if order.weapon not in ('main','torpedoes') or order.action!='release_when_confirmed':reasons.append('order_does_not_request_release')
    if context!=order.context or context!=opportunity.context:reasons.append('context_changed')
    if frame!=order.source_frame or frame!=opportunity.source_frame:reasons.append('frame_changed')
    if now>min(order.expires_at,opportunity.expires_at):reasons.append('expired')
    if now<max(order.issued_at,opportunity.observed_at):reasons.append('future_timestamp')
    if now<max(order.window_start_at,opportunity.window_start_at or opportunity.observed_at):reasons.append('window_not_open')
    if target.id!=order.target_id or opportunity.target_id!=order.target_id or opportunity.weapon!=order.weapon:reasons.append('target_or_weapon_changed')
    if not target.visible or not target.alive or not target.enemy:reasons.append('target_not_eligible')
    reasons.extend(unresolved_conditions(opportunity))
    if order.solution_id!=opportunity.solution_id or order.ammo_id!=opportunity.ammo_id or order.mount_ids!=opportunity.mount_ids:reasons.append('solution_changed')
    if (order.aim_height_native,order.aim_reference_id)!=(opportunity.aim_height_native,opportunity.aim_reference_id):reasons.append('aim_reference_changed')
    if current_ammo_id is None or current_ammo_id!=order.ammo_id:reasons.append('ammo_changed_or_unknown')
    if not order.mount_ids or not set(order.mount_ids).issubset(ready_mount_ids):reasons.append('mounts_not_confirmed_ready')
    if opportunity.maneuver_required and (current_maneuver_id is None or current_maneuver_id!=order.maneuver_id or current_maneuver_id!=opportunity.maneuver_id):reasons.append('maneuver_plan_changed_or_unknown')
    if alignment_verified is not True:reasons.append('fresh_alignment_not_confirmed')
    return {'eligible_for_execution':not reasons,'reasons':reasons,'input_sent':False}
