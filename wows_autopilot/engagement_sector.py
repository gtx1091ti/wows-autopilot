"""Offline sector commitment and concealed repositioning, with no input adapter."""
from dataclasses import dataclass
from math import isfinite
from .tactical_rehearsal import signed,bearing_to,heading_corridor,assess_exposure


@dataclass(frozen=True)
class AttackSector:
    identity: str
    center_world_degrees: float
    half_width_degrees: float
    side: int
    mode: str='advance'

    def __post_init__(self):
        if (not self.identity or self.side not in (-1,1) or self.mode not in ('advance','kite') or
            not all(isfinite(x) for x in (self.center_world_degrees,self.half_width_degrees)) or
            not 0<self.half_width_degrees<=75):raise ValueError('bounded committed attack sector required')

    def includes(self,world_bearing,own_heading):
        relative=signed(world_bearing-own_heading)
        return abs(signed(world_bearing-self.center_world_degrees))<=self.half_width_degrees and relative*self.side>3.


def choose_sector_target(sector,own_heading,opportunities,*,reload_remaining_s=0.,allow_partial_fallback=True):
    """Utility and traverse estimates are supplied planning hypotheses, not DPS."""
    visible=[o for o in opportunities if o.get('visible') is True and o.get('path_clear') is True
             and isinstance(o.get('traverse_s'),(float,int)) and isfinite(o['traverse_s']) and o['traverse_s']>=0]
    emergency=[o for o in visible if o.get('imminent_threat') is True and
               o.get('traverse_s',float('inf'))<=o.get('response_deadline_s',0.)]
    same=[o for o in visible if sector.includes(o['world_bearing'],own_heading)]
    full=[o for o in same if o.get('all_required_mounts_can_bear') is True]
    pool=emergency or full or (same if allow_partial_fallback else [])
    if not pool:return {'target_id':None,'reason':'hold_committed_side_no_opportunity','sector_id':sector.identity,'weapon_release_authorized':False}
    chosen=max(pool,key=lambda o:(o.get('priority',0),-max(0.,o.get('traverse_s',float('inf'))-reload_remaining_s)))
    return {'target_id':chosen['id'],'sector_id':sector.identity,
        'reason':'emergency_override' if emergency else 'same_sector_full_battery' if full else 'same_sector_partial_battery',
        'additional_traverse_wait_s':max(0.,chosen.get('traverse_s',float('inf'))-reload_remaining_s),
        'hull_turn_to_follow_target':False,'weapon_release_authorized':False}


def choose_lane(candidates,contacts,envelope,*,map_bounds):
    """Compare feasible direct-control traces from one initial state.

    Bounds and navigation clearance are distinct from shell line-of-fire checks.
    The caller must supply a demonstrated escape option, not just a forward goal.
    """
    xmin,xmax,nmin,nmax=map_bounds
    if not all(isfinite(x) for x in map_bounds) or not xmin<xmax or not nmin<nmax:raise ValueError('metric map bounds required')
    reports=[];origin=None
    for candidate in candidates:
        trace=candidate['trace'];sector=candidate['sector'];missing=[];useful=0.;last=0.;headroom=90.
        if not trace:raise ValueError('lane needs a time-indexed maneuver')
        initial=trace[0][1]
        if origin is None:origin=initial
        if initial!=origin:raise ValueError('lane alternatives must start at the same own state')
        if candidate.get('navigation_clear') is not True:missing.append('navigation_clearance_unknown_or_blocked')
        if candidate.get('escape_available') is not True:missing.append('escape_not_demonstrated')
        for t,state,_ in trace:
            if not xmin<state.x<xmax or not nmin<state.north<nmax:missing.append('map_boundary')
            assessment=assess_exposure(state,contacts,t)
            if assessment['violations']:missing.append('threat_angle_exposure')
            if not heading_corridor(state,contacts,t):missing.append('future_crossfire')
            headroom=min(headroom,min((r['limit']-r['angle'] for r in assessment['rows']),default=90.))
            if any(c.get('currently_visible',True) and c.get('line_of_fire_known_clear') is True
                   and sector.includes(bearing_to(state,c,t),state.heading_deg)
                   and envelope.at(bearing_to(state,c,t)-state.heading_deg)['main']==1. for c in contacts):
                useful+=t-last
            last=t
        reports.append({'id':candidate['id'],'sector_id':sector.identity,'rejected_by':sorted(set(missing)),
            'full_battery_sector_access_s':useful,'minimum_axis_margin_degrees':headroom})
    admissible=[r for r in reports if not r['rejected_by']]
    best=max(admissible,key=lambda r:(r['minimum_axis_margin_degrees'],r['full_battery_sector_access_s'])) if admissible else None
    return {'selected_lane':best['id'] if best else None,'candidates':reports,'execute':False,
            'reason':'feasible_sector_with_escape' if best else 'no_supported_line_use_emergency_withdrawal'}


class ConcealedReposition:
    """Wait for real concealment evidence; elapsed gun-bloom time is insufficient."""
    def __init__(self,sector_id):
        self.sector_id=sector_id;self.phase='engage';self.hidden_since=None;self.last_time=None

    def request(self):
        self.phase='withdraw';self.hidden_since=None

    def observe(self,now,*,detected,observation_age_s,turn_forecast_clear=False,incoming_clear=False,
                escape_valid=False,turn_complete=False,next_sector=None,turrets_ready=False,main_fired=False):
        if not isfinite(now) or self.last_time is not None and now<=self.last_time:raise ValueError('advancing observation clock required')
        self.last_time=now
        fresh=isinstance(observation_age_s,(float,int)) and 0<=observation_age_s<=.5
        concealed=fresh and detected is False
        if not concealed or main_fired:self.hidden_since=None
        elif self.hidden_since is None:self.hidden_since=now
        reason=self.phase
        if self.phase in ('withdraw','wait_hidden'):
            self.phase='wait_hidden'
            if (self.hidden_since is not None and now-self.hidden_since>=2. and turn_forecast_clear is True
                    and incoming_clear is True and escape_valid is True):self.phase='turn';reason='concealed_turn_admitted'
            else:reason='wait_for_concealment_and_complete_turn_checks'
        elif self.phase=='turn':
            if not concealed or not turn_forecast_clear or not incoming_clear or not escape_valid or main_fired:
                self.phase='abort_turn';reason='replan_least_exposure_exit_from_current_pose'
            elif turn_complete and next_sector:
                self.sector_id=next_sector;self.phase='pretrain';reason='new_sector_committed'
        elif self.phase=='pretrain':
            if not turn_forecast_clear or not escape_valid:
                self.phase='withdraw';reason='new_sector_invalidated'
            elif turrets_ready is True:self.phase='engage';reason='resume_same_sector_engagement'
        elif self.phase=='abort_turn':
            # A new escape trajectory is required; never blindly reverse the helm.
            if escape_valid is True and turn_complete:self.phase='withdraw';reason='escape_completed_reassess_concealment'
        return {'phase':self.phase,'reason':reason,'sector_id':self.sector_id,
            'cease_main_fire':self.phase!='engage','large_turn_admitted':self.phase=='turn',
            'secondary_policy':'keep_priority_if_useful_and_not_competing_with_escape',
            'weapon_release_authorized':False,'inputs_sent':False}
