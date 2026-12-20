"""One training-room HUD interaction, driven by observed game frames."""
from math import atan, atan2, degrees, hypot, isfinite, radians, sin
from .torpedo_hud import torpedo_ui_snapshot, view_range_observation
from .weapon_ui import observed_weapon_mode
from .world_state import component_rows
from .camera_trajectory import CameraTrajectory
from functools import lru_cache
from pathlib import Path


# Live battle 4 (2026-12-13, frames 1272-1286): successive plans moved the required bearing by up to
# +-5 deg every half second (short-window target velocity), four times the 1.2 deg hit tolerance, and the
# camera chased the noise for 5 s. Each launcher's bearing is the least-squares line through its solutions
# of the last BEARING_FIT_WINDOW_S, evaluated now: frame noise averages out, the real drift is kept.
BEARING_FIT_WINDOW_S = 2.5


def fitted_bearing(history, clock):
    """Least-squares bearing at ``clock`` from [(clock, bearing)] samples (unwrapped around the latest)."""
    if not history:
        return None
    ref = history[-1][1]
    pts = [(t, ref+_signed(b-ref)) for t, b in history]
    if len(pts) < 3:
        return (sum(b for _, b in pts)/len(pts)) % 360
    mt = sum(t for t, _ in pts)/len(pts)
    mb = sum(b for _, b in pts)/len(pts)
    var = sum((t-mt)**2 for t, _ in pts)
    slope = sum((t-mt)*(b-mb) for t, b in pts)/var if var > 1e-9 else 0.
    return (mb+slope*(clock-mt)) % 360


def review_for(proposal, target):
    strategy = (proposal or {}).get('strategy') or {}
    return next((r for r in strategy.get('torpedoTerrainReview', []) if r.get('id') == target), None)


def usable_paths(review):
    return [p for p in review.get('launcherPaths', []) if (p.get('track') or {}).get('waterPath') == 'water'
            and (p.get('spread') or {}).get('clearCount', 0) > 0]


def posture_allows(frame, review):
    own = frame.get('own_ship') or {}
    entities = frame['components']['visible_entities']
    marker = entities.get(str(own.get('uiId')), {}).get('mapPosition') or {}
    yaw = marker.get('yaw')
    if type(yaw) not in (float,int) or not isfinite(yaw):
        return False
    for path in usable_paths(review):
        relative = (path['track']['mapBearingDeg']-degrees(yaw)+180)%360-180
        index = path['index']
        if (relative>0) != (index in (1,3)):
            continue
        from .ship_identity import SCHLIEFFEN,VON_ZUCKERHOFF,supported_ship
        from .fleet_weapons import battery,own_id
        ship=own_id(frame)
        if ship in (None,SCHLIEFFEN,VON_ZUCKERHOFF):
            near, far = (21,151) if index in (0,1) else (27,148)
        else:
            if not supported_ship(ship) or not 0<=index<len(battery(ship)['torpedo']):continue
            near, far=battery(ship)['torpedo'][index]['arc']
        if near < abs(relative) < far:
            return True
    return False


def forecast_blocked(review, holding=False):
    """The planner's future stance under the current (possibly evasive) order cannot fire.

    Entry needs a firing stance now that also holds for the planner's hold time (4 s). Once in the
    mode only "cannot fire now" withdraws: the same legality, without the entry margin, so a
    borderline forecast cannot flap the mode in and out (Training T: exit, re-entry 3 frames later)."""
    forecast = (review.get('posture') or {}).get('forecast')
    if not isinstance(forecast, dict):
        return False
    if holding:
        samples = forecast.get('samples') or []
        return bool(samples) and samples[0].get('ok') is False
    # Switching consumes part of the forecast. A grazing pose may already
    # have left the arc when the HUD acknowledges the slot change.
    margins=[s['arcMargin'] for s in (forecast.get('samples') or ())
             if s.get('t',99)<=4 and type(s.get('arcMargin')) in (int,float)]
    return forecast.get('feasible') is False or bool(margins and min(margins)<1.)


MIN_TARGET_HP = 10000.
HP_EXEMPT_KM = 2.5


def target_low_hp(frame, target):
    """Apply the same live HUD threshold on entry and while the slot is active."""
    entity = frame['components']['visible_entities'].get(str(target)) or {}
    value = (entity.get('health') or {}).get('value')
    if type(value) not in (int, float) or value >= MIN_TARGET_HP:
        return False
    measured = (entity.get('distance') or {}).get('distanceToShip')
    return not (value > 0 and type(measured) in (int, float) and 0 < measured <= HP_EXEMPT_KM)


def evasive_order(proposal, target):
    """The accepted order is torpedo or terrain avoidance; it keeps authority over the helm."""
    strategy = (proposal or {}).get('strategy') or {}
    review = review_for(proposal, target) or {}
    guard = (strategy.get('navigationGuard') or {}).get('reason')
    # User ruling 2026-12-13: a committed torpedo evasion program keeps the helm until the wave is past.
    committed = (strategy.get('torpedoEvasion') or {}).get('strategicOrderSuspended') is True
    return ((review.get('posture') or {}).get('evasiveNavigation') is True or committed
            or guard in ('observed_torpedo_path', 'restore_maneuvering_clearance'))


def tracking_stance(proposal,target):
    """Only the current slot owner's checked, same-side trajectory can steer it."""
    hull=((proposal or {}).get('strategy') or {}).get('torpedoPostureHull') or {}
    review=review_for(proposal,target) or {}
    turn=hull.get('turnDeg')
    return (target is not None and hull.get('target')==target and hull.get('tracking') is True
            and not hull.get('crossSide') and type(turn) in (float,int) and abs(turn)<=5.
            and not review.get('turnUncertain') and review.get('currentCentreLine')=='water'
            and (review.get('posture') or {}).get('applied') is True)


def helm_allowed(proposal,target,cycle):
    if evasive_order(proposal,target):return True
    return (cycle is not None and cycle.target==target and cycle.pending is None
            and not cycle.reason and tracking_stance(proposal,target))


def can_enter(frame, proposal, target, *, now=None, world=None, clicks_left=None):
    """Entry legality. Staying in torpedo mode uses the same checks frame by frame, so an attempt is
    admitted only when it can actually be completed now (user rule 2026-12-13: no retry timer)."""
    if clicks_left is not None and clicks_left <= 0:
        return False
    if target_low_hp(frame, target):
        return False
    detail = review_for(proposal,target)
    if not detail or not posture_allows(frame,detail) or observed_weapon_mode(frame)!=0:
        return False
    # User rule 2026-12-13: no new entry while one of our running torpedoes can still hit this target.
    # A salvo already in progress is not affected (Training U: its second launcher must still fire).
    if detail.get('runningTorpedoes') or detail.get('turnUncertain'):
        return False
    # Entry needs the shared bearing to stay inside the arc for the next 4 s under the current order;
    # staying only needs it now. The difference is the hysteresis that prevents in-out flapping.
    if forecast_blocked(detail):
        return False
    entities = frame['components']['visible_entities']
    screen = entities.get(target,{}).get('screenPosition') or {}
    point = screen.get('position') or {}
    cameras = component_rows(frame,'camera')
    if len(cameras)!=1 or cameras[0].get('observing') is not False or cameras[0].get('isAnimating'):
        return False
    if screen.get('behindCamera') is not False or screen.get('extended') is not False:
        return False
    stages=component_rows(frame,'stage')
    if len(stages)!=1:
        return False
    width,height=stages[0].get('width'),stages[0].get('height')
    x,y=point.get('x'),point.get('y')
    if not all(type(v) in (float,int) and isfinite(v) for v in (width,height,x,y)):
        return False
    if not (0<x<width and height>0):
        return False
    if not 0<y<height:
        # In binocular view a close ship's elevated marker can be above the
        # screen while its hull fills the view. Require a current, unique lock.
        if not (cameras[0].get('isBinocular') is True and -height<=y<0):
            return False
        locks=[key for key,entity in entities.items()
               if (entity.get('target') or {}).get('flags')==1]
        if locks!=[target]:
            return False
    if now is not None:
        solution = firing_solution(frame, proposal, target, now, world)
        if not solution or not solution['launchers']:
            return False
    return True


def requested_groups(review):
    paths = usable_paths(review)
    if not paths:
        return 0
    damage = review.get('baseDamage') or {}
    estimate = damage.get('allBeltHits') or {}
    hits = estimate.get('hitsNeeded', damage.get('baseHitsNeeded'))
    if not isinstance(hits, int) or hits < 1:
        return 1
    # Treat water clearance as capacity, not a hit receipt.
    return 1 if hits <= min(p['spread']['clearCount'] for p in paths) else min(2,len(paths))


def mode_target(frame,target):
    data = frame['components']['visible_entities'].get(target) or {}
    flags = (data.get('target') or {}).get('flags')
    return type(flags) is int and bool(flags & 4)


TORPEDO_KM_PER_GAME_S = .13427   # Schlieffen G7 T1 Ausf.C, median of 20 training tracks
PLAN_MAX_AGE_S = 1.5               # an intercept plan stays usable this long; re-solved every frame
INNER_LANE_DEG = .55               # inner fan lanes at about +-0.55 deg (measured fan median)
# Training T (2026-12-13): a stern-aspect target gave 0.25 deg and the tubes never settled while the
# 35-70 s lead on a manoeuvring target was 2.5 deg off (median, hindsight). Finer than the inner
# lane pair buys nothing; the fan (+-1.7 deg) covers the rest.
MIN_TOLERANCE_DEG, MAX_TOLERANCE_DEG = INNER_LANE_DEG, 1.5
DEFAULT_TARGET_LENGTH_M = 230.
RECEIPT_TIMEOUT_S = 1.5            # a click must show one READY->RELOAD launcher within this time
CAMERA_LEAD_S = .3                  # feed-forward of the solution's bearing rate (frame + input latency)


def _signed(angle):
    return (angle+180) % 360-180


@lru_cache(maxsize=1)
def _catalog():
    try:
        from .surface_ship_facts import load_surface_catalog
        return load_surface_catalog(Path(__file__).resolve().parents[1])['ships']
    except (OSError, ValueError, KeyError):
        return {}


def target_length_m(frame, target):
    ship = next((s for s in frame.get('visible_ships', []) if str(s.get('uiId')) == str(target)), None)
    pid = ((ship or {}).get('parameter_binding') or {}).get('parameter_id')
    fact = _catalog().get(str(pid)) if pid is not None else None
    lengths = [v.get('length_m') for v in (fact or {}).get('hull_variants') or ()
               if type(v.get('length_m')) in (int, float) and v['length_m'] > 0]
    return max(lengths) if lengths else DEFAULT_TARGET_LENGTH_M


def _path_point(samples, t):
    """Linear interpolation over [t,x,n] samples, linear extrapolation past either end."""
    if t <= samples[0][0]:
        a, b = samples[0], samples[1]
    elif t >= samples[-1][0]:
        a, b = samples[-2], samples[-1]
    else:
        index = next(i for i in range(1, len(samples)) if samples[i][0] >= t)
        a, b = samples[index-1], samples[index]
    u = (t-a[0])/(b[0]-a[0])
    return a[1]+u*(b[1]-a[1]), a[2]+u*(b[2]-a[2])


def solve_intercept(track, origin, delay):
    """Launch now from ``origin``: (bearing_deg, seconds, range_km) against the planned target path.

    ``delay`` is the time since the target observation the plan was made from. Without a path
    (older plans) the plan's own intercept point is used.
    """
    velocity=track.get('projectileSpeedKmS',TORPEDO_KM_PER_GAME_S)
    if type(velocity) not in (int,float) or not .02<=velocity<=.5:return None
    maximum=track.get('projectileRangeKm')
    if maximum is not None and (type(maximum) not in (int,float) or not 0<maximum<=30):return None
    samples = track.get('path')
    if isinstance(samples, list) and len(samples) >= 2:
        previous = None
        for step in range(1, 241):
            t = step*.5
            x, n = _path_point(samples, delay+t)
            gap = hypot(x-origin[0], n-origin[1])-t*velocity
            if gap <= 0:
                t0 = t-.5
                seconds = t if previous is None else t0+.5*previous/(previous-gap)
                if maximum is not None and seconds*velocity>maximum:return None
                x, n = _path_point(samples, delay+seconds)
                return degrees(atan2(x-origin[0], n-origin[1])) % 360, seconds, seconds*velocity
            previous = gap
        return None
    point = track.get('point') or {}
    if not all(type(point.get(k)) in (int, float) for k in ('x', 'n')):
        return None
    distance = hypot(point['x']-origin[0], point['n']-origin[1])
    if maximum is not None and distance>maximum:return None
    return degrees(atan2(point['x']-origin[0], point['n']-origin[1])) % 360, distance/velocity, distance


def hit_tolerance_deg(length_m, range_km, target_heading, bearing):
    """Half the target's angular length seen along the torpedo line, less the inner-lane offset."""
    if type(target_heading) not in (int, float) or not range_km or range_km <= 0:
        return MIN_TOLERANCE_DEG
    aspect = radians(_signed(target_heading-bearing))
    half = degrees(atan(length_m/2*abs(sin(aspect))/(range_km*1000)))
    return max(MIN_TOLERANCE_DEG, min(MAX_TOLERANCE_DEG, half-INNER_LANE_DEG))


def launcher_origin(frame, world, path):
    """Current launcher centre in the planner's map frame (km from map centre)."""
    if world is not None:
        own = next((s for s in world.ships if s.own), None)
        unit, width, height = world.native_unit_km, world.map_width_km, world.map_height_km
        centre_native = (frame.get('own_ship') or {}).get('position') or {}
        hud = torpedo_ui_snapshot(frame, frame['sequence'], None)
        tube = next((t for t in hud['launchers'] if t['index'] == path['index']), None)
        centre = (tube or {}).get('module_centre_native')
        if (own is not None and own.map_xy and unit and width and height and centre
                and all(type(centre_native.get(k)) in (int, float) for k in ('x', 'z'))):
            x = own.map_xy[0]*width-width/2+(centre['x']-centre_native['x'])*unit
            n = (1-own.map_xy[1])*height-height/2+(centre['z']-centre_native['z'])*unit
            return x, n
    origin = path.get('origin') or {}
    if all(type(origin.get(k)) in (int, float) for k in ('x', 'n')):
        return origin['x'], origin['n']
    return None


def firing_solution(frame, proposal, target, now, world=None):
    """Per ready launcher on the engaged side: required bearing now, hit tolerance and HUD state.

    Pure 2-D: the camera yaw sets the launcher yaw; cursor distance and ``unreachable`` are not
    launch conditions (user rule 2026-12-12).
    """
    review = review_for(proposal, target)
    if not review:
        return None
    hud = torpedo_ui_snapshot(frame, frame['sequence'], None)
    tubes = {t['index']: t for t in hud['launchers']}
    length = target_length_m(frame, target)
    rows = []
    for path in usable_paths(review):
        index, track = path['index'], path['track']
        tube = tubes.get(index)
        if index not in hud['ready_launchers'] or tube is None or tube['map_bearing_deg'] is None:
            continue
        origin = launcher_origin(frame, world, path)
        if origin is None:
            continue
        observed = track.get('observedAt')
        delay = now-(observed if type(observed) in (int, float) else proposal['issuedAt'])
        solved = solve_intercept(track, origin, max(0., delay))
        if solved is None:
            continue
        bearing, seconds, range_km = solved
        heading = track.get('targetHeadingDeg')
        if type(heading) not in (int, float):
            data = (frame['components']['visible_entities'].get(str(target)) or {}).get('mapPosition') or {}
            heading = degrees(data['yaw']) % 360 if type(data.get('yaw')) in (int, float) else None
        marker = tube['gun_marker'] or {}
        rows.append(dict(launcher=index, bearing=bearing, seconds=seconds, range_km=range_km,
            plan_turn=track.get('turnRateDegS'),plan_age=max(0.,delay),
            tolerance=hit_tolerance_deg(length, range_km, heading, bearing), tube_yaw=tube['map_bearing_deg'],
            error=_signed(bearing-tube['map_bearing_deg']), clear_lanes=path['spread'].get('clearCount'),
            rotated=marker.get('rotated') is True and marker.get('invalid') is False))
    return {'launchers': rows, 'hud': hud, 'review': review}


def shared_camera_window(rows, camera_yaw, offsets):
    """Camera yaw interval that puts every listed launcher inside its own hit tolerance."""
    low, high = -1e9, 1e9
    for row in rows:
        offset = offsets.get(row['launcher'], 0.)
        centre = camera_yaw+_signed(row['bearing']-offset-camera_yaw)
        low, high = max(low, centre-row['tolerance']), min(high, centre+row['tolerance'])
    return (low, high) if low <= high else None


class TrainingTorpedoCycle:
    """One torpedo engagement: one shared camera alignment, then each ready launcher of the side.

    Every fresh frame re-solves each launcher's own bearing (own position, own intercept) and servoes
    the camera, with bearing-rate feed-forward, toward the yaw window shared by the ready launchers.
    The game decides which launcher a click releases (training S: a click meant for 3 released 1, and
    a second click 0.11 s later was swallowed). So each click waits for its READY->RELOAD receipt,
    then the remaining launcher is checked on that same frame and clicked at once if still inside
    its tolerance. A click is pressed only while every rotated ready launcher is inside its tolerance.
    """
    def __init__(self):
        self.camera=CameraTrajectory(pixels_per_count=(1.,1.),correction_per_observation=30.,total_correction=400.)
        self.group_limit = 0
        self.reloaded = []
        self.clicked = []
        self.pending = None          # (click time, receipt deadline) while a click awaits its receipt
        self.deadline = None
        self.last_frame = None
        self.reason = None
        self.target = None
        self.lock_attempted = False
        self.view_range = None
        self.offsets = {}
        self.solution = None
        self.epoch = 0
        self.entry_launchers = None
        self.baseline_reload = None
        self.previous_centre = None
        self.clicks_left = None      # set by the runtime from the training budget, None = unknown
        self.bearing_history = {}    # launcher -> [(game clock, solved bearing)] for the fitted bearing

    def begin(self,review,now):
        self.target = review['id']
        self.group_limit = requested_groups(review)
        self.deadline = now+8

    def finish(self,reason):
        self.camera.halt()
        self.reason = reason
        return 'return'

    def tick_camera(self,io,frame,now):
        """Every loop iteration: advance the smooth camera stroke."""
        if self.reason or now>=self.deadline or observed_weapon_mode(frame)!=2:
            self.camera.halt()
            return
        if self.camera.key is not None:
            delta=self.camera.step(now)
            if delta:
                packet=(max(-40,min(40,delta[0])),0)
                io.aim_step(*packet)
                self.camera.committed(packet,now)

    def _click(self,io,launchers,now):
        try:
            io.training_torpedo_click(self.target,launchers,check=self.click_check)
        except Exception:
            self.finish('input_interrupted')
            raise
        self.clicked.extend(sorted(launchers))
        if self.clicks_left is not None:
            self.clicks_left -= 1
        self.pending = (now, now+RECEIPT_TIMEOUT_S)

    def _smooth(self,rows,clock,record):
        """Replace each row's bearing/error by the fitted bearing; ``record`` adds this frame's solution."""
        for row in rows:
            history=[(t,b) for t,b in self.bearing_history.get(row['launcher'],[]) if clock-t<=BEARING_FIT_WINDOW_S and t<clock]
            history.append((clock,row['bearing']))
            if record:
                self.bearing_history[row['launcher']]=history
            row['raw_bearing']=row['bearing']
            row['bearing']=fitted_bearing(history,clock)
            row['error']=_signed(row['bearing']-row['tube_yaw'])
            row['fit_samples']=len(history)
        return rows

    def click_check(self,frame,proposal,now,world=None):
        """Pre-press validation on the latest frame: every rotated ready launcher inside tolerance."""
        if observed_weapon_mode(frame)!=2 or not mode_target(frame,self.target):
            return 'torpedo HUD changed'
        if (review_for(proposal,self.target) or {}).get('turnUncertain'):
            return 'uncertain_target_turn'
        solution=firing_solution(frame,proposal,self.target,now,world)
        if not solution:
            return 'torpedo plan unavailable'
        self._smooth(solution['launchers'],frame['game_clock'],record=False)
        ready=[r for r in solution['launchers'] if r['rotated'] and r['launcher'] not in self.reloaded]
        if not ready:
            return 'no rotated ready launcher'
        if any(abs(r['error'])>r['tolerance'] for r in ready):
            return 'launcher outside its hit tolerance'
        return None

    def update(self,frame,proposal,now,io,counts_per_degree,world=None):
        self.view_range = None
        if self.reason:
            return 'return'
        if now>=self.deadline:
            return self.finish('cycle_timeout')
        if self.last_frame is not None and frame['sequence']<=self.last_frame:
            return 'wait'
        self.last_frame = frame['sequence']
        hud = torpedo_ui_snapshot(frame,frame['sequence'],None)
        self.view_range = view_range_observation(frame,self.target,hud['launchers'])
        if observed_weapon_mode(frame)!=2:
            return self.finish('mode_changed')
        reloading = {v['index'] for v in hud['launchers'] if v['state_name']=='RELOAD'}
        if self.baseline_reload is None:
            self.baseline_reload = set(reloading)
        if self.pending:
            fired = reloading - self.baseline_reload - set(self.reloaded)
            if not fired:
                if now>=self.pending[1]:
                    return self.finish('missing_receipt')
                return 'waiting_reload'
            self.reloaded.extend(sorted(fired))
            self.pending = None
            self.deadline = max(self.deadline, now+4)
        if self.reloaded:
            remaining = (self.entry_launchers or set()) - set(self.reloaded)
            if not remaining or (self.clicks_left is not None and self.clicks_left<=0):
                return self.finish('reload_confirmed')
        battle = str(frame.get('session'))+'/'+str(frame.get('battle_serial'))
        if (not proposal or proposal.get('battleId') not in (None,battle)
                or not 0<=now-proposal.get('issuedAt',-1e9)<=PLAN_MAX_AGE_S):
            return 'wait_fresh_plan'
        review = review_for(proposal,self.target)
        if review and review.get('turnUncertain'):
            return self.finish('uncertain_target_turn')
        if not review or review.get('currentCentreLine')!='water' or not usable_paths(review):
            return self.finish('lost_or_blocked')
        if target_low_hp(frame,self.target):
            return self.finish('target_low_hp')
        ready_now = set(hud['ready_launchers'])
        if self.entry_launchers is None:
            self.entry_launchers = {p['index'] for p in usable_paths(review)} & ready_now
        elif (self.entry_launchers - set(self.reloaded)) - ready_now:
            # A launcher that was ready on entry and has not fired is no longer ready: damage or fault.
            return self.finish('launcher_fault')
        outside=not posture_allows(frame,review)
        if outside or forecast_blocked(review,holding=True):
            forecast=(review.get('posture') or {}).get('forecast') or {}
            samples=forecast.get('samples') or []
            # The existing order is bringing the same side back into view.
            # Do not click or toggle slots while waiting for a fresh HUD.
            if (tracking_stance(proposal,self.target) and not evasive_order(proposal,self.target)
                    and samples and samples[0].get('arcOnly') is True
                    and any(s.get('ok') is True and 0<s.get('t',0)<self.deadline-now for s in samples)):
                self.camera.halt()
                return 'align_posture'
            return self.finish('lost_or_blocked' if outside else 'posture_forecast_blocked')
        solution = firing_solution(frame,proposal,self.target,now,world)
        rows = (solution or {}).get('launchers') or []
        if not rows:
            return self.finish('lost_or_blocked')
        self._smooth(rows,frame['game_clock'],record=True)
        if not mode_target(frame,self.target):
            entities=frame['components']['visible_entities']
            screen=entities.get(self.target,{}).get('screenPosition') or {}
            point=screen.get('position') or {}
            stages=component_rows(frame,'stage')
            width=stages[0].get('width') if len(stages)==1 else None
            if (type(width) not in (int,float) or not isfinite(width) or
                    screen.get('behindCamera') is not False or not 0 < point.get('x',-1) < width):
                return self.finish('target_out_of_view')
            if self.lock_attempted:
                return self.finish('lost_lock')
            self.lock_attempted=True
            io.key_pulse('x')
            return 'request_lock'
        cameras = component_rows(frame,'camera')
        if len(cameras)!=1 or cameras[0].get('observing') is not False or type(cameras[0].get('yaw')) not in (int,float):
            return self.finish('unavailable_view_or_rack')
        camera = cameras[0]
        camera_yaw = degrees(camera['yaw']) % 360
        for row in rows:
            if row['rotated']:
                self.offsets[row['launcher']] = _signed(row['tube_yaw']-camera_yaw)
        chosen = rows
        window = shared_camera_window(rows,camera_yaw,self.offsets)
        if window is None:
            best = max(rows,key=lambda r:(r['clear_lanes'] or 0,-abs(r['error'])))
            chosen = [best]
            window = shared_camera_window(chosen,camera_yaw,self.offsets)
        centre = (window[0]+window[1])/2
        rate = 0.
        if self.previous_centre is not None and frame['game_clock']>self.previous_centre[0]:
            rate = _signed(centre-self.previous_centre[1])/(frame['game_clock']-self.previous_centre[0])
            rate = max(-5.,min(5.,rate))
        self.previous_centre = (frame['game_clock'],centre)
        # The solution moves while the hull and the target move (training S: about 0.75 deg/s at 4 km);
        # aiming at the centre one frame late made the camera hunt +-0.4 deg around a 0.25 deg window.
        aim = centre+rate*CAMERA_LEAD_S
        half = (window[1]-window[0])/2
        aim = max(window[0]+.25*half, min(window[1]-.25*half, aim)) if half>0 else centre
        self.solution = dict(launchers=[dict(r) for r in rows],window=window,shared=len(chosen)>1,
                             camera_yaw=camera_yaw,aim=aim,bearing_rate=rate)
        error = _signed(aim-camera_yaw)
        if not isfinite(counts_per_degree) or counts_per_degree<=0:
            return self.finish('missing_calibration')
        # Closed loop every fresh frame: the stroke keeps its key, later frames only correct it.
        # A large residual during a commanded sweep is expected. Restart
        # only on a new stroke or an endpoint outside the correction budget.
        if (self.camera.key is None or (self.camera.finished(now) and abs(error)>6.) or
                abs(error*counts_per_degree-(self.camera.goal[0]-self.camera.sent[0]))>self.camera.total_limit):
            self.epoch += 1
        self.camera.observe((self.target,self.epoch),frame['sequence'],(error*counts_per_degree,0.),
                            min(now,frame['game_clock']),now)
        ready = [r for r in rows if r['rotated']]
        aligned = (window[0]<=camera_yaw<=window[1] and not camera.get('isAnimating')
                   and ready and all(abs(r['error'])<=r['tolerance'] for r in ready))
        if not aligned:
            return 'adjust_view'
        if self.clicks_left is not None and self.clicks_left<=0:
            return self.finish('budget_exhausted')
        self._click(io,{min(ready,key=lambda r:abs(r['error']))['launcher']},now)
        return 'waiting_reload'
