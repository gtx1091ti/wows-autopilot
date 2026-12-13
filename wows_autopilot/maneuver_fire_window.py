"""Conditional main-gun access during a maneuver and subsequent recovery.

Horizontal access is a planning condition, not an aim solution or fire command.
Readiness and path-clearance assumptions must be supplied explicitly.
"""
from dataclasses import dataclass
from math import atan2,degrees,hypot,isfinite
from .engagement import angle_off_axis


@dataclass(frozen=True)
class MainFireWindow:
    target_id: object
    window_id: str
    ammo_id: int
    earliest_s: float
    latest_s: float
    recovery_by_s: float
    max_range_km: float
    readiness_source: str
    ready_at_window_start: bool | None=None
    minimum_main_fraction: float=1.
    minimum_access_seconds: float=1.
    recovery_axis_limit_degrees: float=30.
    seek_fire: bool=True

    def __post_init__(self):
        values=(self.earliest_s,self.latest_s,self.recovery_by_s,self.max_range_km,
                self.minimum_main_fraction,self.minimum_access_seconds,self.recovery_axis_limit_degrees)
        if not all(isfinite(v) for v in values):raise ValueError('finite fire-window parameters required')
        if not self.window_id or type(self.ammo_id) is not int or self.ammo_id<=0:raise ValueError('window/ammo identity required')
        ordered=0<=self.earliest_s<self.latest_s<=self.recovery_by_s if self.seek_fire else self.earliest_s==self.latest_s==0 and self.recovery_by_s>0
        if not ordered:raise ValueError('ordered firing/recovery times required')
        if self.max_range_km<=0 or not 0<self.minimum_main_fraction<=1 or self.minimum_access_seconds<=0:raise ValueError('invalid firing requirements')
        if not 0<=self.recovery_axis_limit_degrees<=90:raise ValueError('invalid recovery angle')


def evaluate_main_window(trajectory,contacts,envelope,window,path_clear=None):
    base={'window_id':window.window_id,'target_id':window.target_id,'ammo_id':window.ammo_id,
          'conditional_window_supported':False,'weapon_release_authorized':False,
          'damage_prediction_verified':False,'readiness_source':window.readiness_source,'seek_fire':window.seek_fire,
          'relative_deadlines':{'earliest_s':window.earliest_s,'latest_s':window.latest_s,'recovery_by_s':window.recovery_by_s}}
    target=next((c for c in contacts if c['id']==window.target_id),None)
    missing=[]
    if not trajectory or trajectory[-1][0]<window.recovery_by_s:missing.append('recovery_horizon_not_covered')
    if (target is None or target.get('currently_visible') is False) and window.seek_fire:missing.append('target_not_in_current_contacts')
    moving_contacts=[c for c in contacts if c['kind']=='Battleship' or (window.seek_fire and c is target)]
    motion_unknown=any(c.get('velocity_known') is False or not all(isinstance(c.get(k),(int,float)) and isfinite(c[k]) for k in ('vx','vn')) for c in moving_contacts)
    if motion_unknown:
        missing.append('contact_motion_unknown')
    if envelope is None and window.seek_fire:missing.append('firing_envelope_unavailable')
    if window.seek_fire and (window.ready_at_window_start is not True or not window.readiness_source):missing.append('readiness_not_established')
    if path_clear is None and window.seek_fire:missing.append('trajectory_specific_line_of_fire_unknown')
    if any(m!='contact_motion_unknown' or window.seek_fire for m in missing):
        return dict(base,missing=missing,access_interval=None,recovery_confirmed_in_model=False)
    interval=None;start=None;blocked=unknown=0;previous=None
    for elapsed,state in trajectory:
        if not window.seek_fire:break
        if elapsed<window.earliest_s or elapsed>window.latest_s:continue
        if previous is not None and elapsed-previous>.5:start=None
        previous=elapsed
        x=target['x']+target.get('vx',0)*elapsed;n=target['north']+target.get('vn',0)*elapsed
        bearing=degrees(atan2(x-state.x,n-state.north))
        access=envelope.at(bearing-state.heading_deg)['main']
        within=access>=window.minimum_main_fraction and hypot(x-state.x,n-state.north)<=window.max_range_km
        clear=path_clear(state,(x,n),elapsed) if within else None
        if within and clear is None:unknown+=1
        if within and clear is False:blocked+=1
        if within and clear is True:
            if start is None:start=elapsed
            if elapsed-start>=window.minimum_access_seconds:
                interval=(start,elapsed);break
        else:start=None
    recovery=[]
    for elapsed,state in trajectory:
        if elapsed<window.recovery_by_s:continue
        violating=[]
        for c in contacts:
            # Unknown velocity cannot establish a future angle; last position
            # is only a diagnostic hypothesis. Own rudder settling is separate.
            vx=c.get('vx');vn=c.get('vn')
            x=c['x']+(vx*elapsed if isinstance(vx,(int,float)) and isfinite(vx) else 0)
            n=c['north']+(vn*elapsed if isinstance(vn,(int,float)) and isfinite(vn) else 0)
            if c['kind']=='Battleship' and hypot(x-state.x,n-state.north)<12:
                bearing=degrees(atan2(x-state.x,n-state.north))
                if angle_off_axis(bearing,state.heading_deg)>window.recovery_axis_limit_degrees:violating.append(c['id'])
        recovery.append({'seconds':elapsed,'violating_battleship_ids':violating,
                         'steering_settled':abs(state.rudder_fraction)<.05 and abs(state.yaw_rate_deg_s)<.3})
    settled=bool(recovery) and all(r['steering_settled'] for r in recovery)
    recovered=settled and not motion_unknown and all(not r['violating_battleship_ids'] for r in recovery)
    if interval is None and window.seek_fire:missing.append('no_sustained_access_interval')
    if not recovered:missing.append('recovery_not_demonstrated')
    return dict(base,missing=missing,access_interval=interval,recovery_confirmed_in_model=recovered,
                steering_settled_in_model=settled,recovery_motion_uncertain=motion_unknown,
                conditional_window_supported=window.seek_fire and interval is not None and recovered,
                recovery_only=not window.seek_fire,
                recovery_checks=recovery,blocked_path_samples=blocked,unknown_path_samples=unknown,
                limitations=['target motion is the supplied constant-velocity hypothesis',
                             'recovery angle is an exposure preference, not whole-ship ricochet protection',
                             'per-mount rotation, exact aim, damage and actual release still need execution checks'])
