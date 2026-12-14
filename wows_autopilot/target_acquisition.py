"""Target-bound wide-view stroke -> scope -> verified lock, without re-centering."""
from math import atan2,pi,radians,isfinite
from .world_state import component_rows
from .camera_trajectory import CameraTrajectory
from .camera_response import wide_mouse_counts,scope_pixels_per_count,frustum_for_stage
from .screen_point_servo import acquisition_view_action
from .coarse_aim_points import world_anchors
from .impact_aim_policy import CLOSE_BATTLESHIP_KM


def observed_empty_lock(frame,target_id):
    own_team=(frame.get('own_ship') or {}).get('teamId')
    entities=(frame.get('components') or {}).get('visible_entities') or {}
    ids=[ship.get('uiId') for ship in frame.get('visible_ships',())
         if ship.get('alive') and ship.get('teamId')!=own_team]
    flags=[(entities.get(str(i),{}).get('target') or {}).get('flags') for i in ids]
    return own_team is not None and target_id in ids and all(type(v) is int and v==0 for v in flags)


def target_in_view(world,frame,target_id):
    target=next((s for s in world.ships if s.entity_id==target_id),None)
    stages=component_rows(frame,'stage')
    if target is None or target.screen_xy is None or len(stages)!=1:return False
    x,y=target.screen_xy;stage=stages[0]
    return 0<=x<=stage['width'] and 0<=y<=stage['height']


def locked_target_in_view(world,frame,target_id):
    """View test for an ALREADY confirmed lock on this target.

    Live battle 6 (20793-20795 s): at 1.8 km the HUD marker of a locked Bismarck sat above the top edge of the
    scope while the hull filled it. The strict marker test said 'not in view', acquisition pressed X and the
    toggle removed the lock. With a lock held, a marker above the frame but horizontally inside it still
    means the hull is in view."""
    if target_in_view(world,frame,target_id):return True
    target=next((s for s in world.ships if s.entity_id==target_id),None)
    stages=component_rows(frame,'stage')
    if target is None or len(stages)!=1:return False
    stage=stages[0]
    if target.screen_xy is not None:
        x,y=target.screen_xy
        if 0<=x<=stage['width'] and -stage['height']<=y<0:return True
    # A close hull can fill the view after the nameplate has left it. Only
    # retain a verified lock, never infer one from the camera azimuth.
    distance=getattr(target,'distance_km',None)
    cameras=component_rows(frame,'camera')
    if not (isinstance(distance,(float,int)) and 0<distance<=CLOSE_BATTLESHIP_KM
            and len(cameras)==1 and cameras[0].get('isBinocular') is True
            and cameras[0].get('isAnimating') is False):return False
    yaw=cameras[0].get('yaw')
    own=next((s for s in world.ships if getattr(s,'own',False)),None)
    a,b=getattr(own,'metric_xz_km',None),getattr(target,'metric_xz_km',None)
    if not (a and b and a!=b and isinstance(yaw,(int,float)) and isfinite(yaw)):return False
    delta=(atan2(b[0]-a[0],b[1]-a[1])-yaw+pi)%(2*pi)-pi
    return abs(delta)<=radians(8)


class TargetLockTimeout(ValueError):
    """A visible contact could not be acquired by this camera attempt."""


class TargetAcquisition:
    def __init__(self,models,wide_calibration,scope_angle,*,reload_cycle=None,scope_camera_reference=None):
        self.models=models;self.wide=wide_calibration;self.scope_angle=scope_angle
        self.scope_camera_reference=scope_camera_reference
        self.reload_cycle=reload_cycle
        self.trajectory=CameraTrajectory(pixels_per_count=(1.,1.))
        self.zoom=None
        self.last_camera_frame=None
        self._failure_context=None
        self._scope_failures=[]
        self._last_recovery_x=None
        self.reset()

    def reset(self):
        self.trajectory.halt();self.context=None;self.route=None
        self.started=None;self.x_sent=False;self.generation=0
        self.lock_wait_started=None
        self.released_foreign_lock_at=None
        self.wide_idle_since=None
        self.scope_body_captured=False
        self.ready=False;self.events=[]
        self.wide_next_review=0.;self.last_watch_frame=None
        self.wide_body_observed_at=None
        self.scope_zoom_outs=0;self.wide_x_sent=False
        self.wide_x_at=None;self.wide_x_frame=None;self.outside_since=None

    def wide_mark_ready(self,world,frame,target_id,now_game):
        cameras=component_rows(frame,'camera')
        return (self.context==(world.source_session,world.battle_serial,target_id)
            and self.wide_body_observed_at is not None and 0<=now_game-self.wide_body_observed_at<=.85
            and self.trajectory.key is None and self.zoom is None and len(cameras)==1
            and cameras[0].get('isBinocular') is False and cameras[0].get('isAnimating') is False)

    def bind(self,context,now):
        if tuple(context)!=self.context:
            self.reset();self.context=tuple(context);self.started=now
            # The runtime resets the stroke on the first verified aim frame.
            # A single good frame must not erase repeated failures on this
            # same contact. A different session, battle or ship starts clean.
            if self.context!=self._failure_context:
                self._failure_context=self.context
                self._scope_failures=[]
                self._last_recovery_x=None
            self._scope_failures=[t for t in self._scope_failures if 0<=now-t<8.]
            self.scope_zoom_outs=len(self._scope_failures)

    def decision(self,world,frame,target_id,now):
        target=next((s for s in world.ships if s.entity_id==target_id),None)
        if target is None or target.parameter_id not in self.models or target.metric_xz_km is None or world.native_unit_km is None:return None
        if target.heading_degrees is None:return None
        point=world_anchors(self.models[target.parameter_id].dimensions,
            (target.metric_xz_km[0]/world.native_unit_km,0.,target.metric_xz_km[1]/world.native_unit_km),
            target.heading_degrees*pi/180,1/15)['upper_belt']
        return {'target_id':target_id,'source_frame':world.sequence,'points':{'body':point},'issued_at_game_clock':now}

    def tick(self,io,now):
        previous=self.trajectory.key
        delta=self.trajectory.step(now)
        if previous is not None and self.trajectory.key is None:
            self.route=None
            self.events.append({'route':'refresh_expired_acquisition_stroke','monotonic':now})
            return None
        if delta:
            io.aim_step(*delta);self.trajectory.committed(delta,now)
        if (self.trajectory.key is not None and self.trajectory.finished(now) and
            all(self.trajectory.sent[i]==round(self.trajectory.goal[i]) for i in (0,1))):
            self.trajectory.halt()
            if self.route=='track_wide' and not self.scope_zoom_outs:
                io.key_pulse('shift');self.zoom={'desired':True,'at':now,'frame':self.last_camera_frame}
                self.events.append({'route':'zoom_in_after_wide_trajectory','monotonic':now})
            elif self.route=='scope_body_capture':
                self.scope_body_captured=True
                self.lock_wait_started=now
            self.route=None
        return delta

    def reconcile_view(self,camera,now,frame_id):
        """Settle a sent zoom toggle from the current camera row, independent of whether acquisition steps run."""
        if self.zoom is None:return True
        return self._view_observed(camera,now,frame_id)

    def _view_observed(self,camera,now,frame_id):
        self.last_camera_frame=frame_id
        if camera.get('isAnimating') or type(camera.get('isBinocular')) is not bool:return False
        if self.zoom is None:return True
        if camera['isBinocular']==self.zoom['desired']:
            self.zoom=None
            return True
        if now-self.zoom['at']<=2 or self.zoom.get('frame')==frame_id:return False
        self.events.append({'route':'reconcile_zoom_from_current_camera','frame':frame_id,'monotonic':now})
        self.zoom=None
        return True

    def return_to_wide(self,camera,io,now_monotonic,route,frame_id=None):
        if camera.get('isAnimating'):return False
        if camera.get('isTactical') or camera.get('observing'):raise ValueError('unsupported wide camera')
        if not self._view_observed(camera,now_monotonic,frame_id):return False
        if camera.get('isBinocular') is True:
            self.trajectory.halt();io.key_pulse('shift');self.zoom={'desired':False,'at':now_monotonic,'frame':frame_id}
            self.events.append({'route':route,'monotonic':now_monotonic})
            return False
        return camera.get('isBinocular') is False

    def watch_bearing(self,camera,heading,io,now,frame_id):
        """Wide yaw only. No projection, lock, target identity or scope entry."""
        if not self.return_to_wide(camera,io,now,'close_scope_for_transit',frame_id):return
        yaw=camera.get('yaw')
        if not all(type(v) in (int,float) and isfinite(v) for v in (heading,yaw)):
            self.trajectory.halt();self.route=None
            return
        if self.trajectory.key is not None:
            self.trajectory.observe(self.trajectory.key,frame_id,(0.,0.),now,now,calibrate=False)
        elif now>=self.wide_next_review and frame_id!=self.last_watch_frame:
            self.last_watch_frame=frame_id
            delta=(radians(heading)-yaw+pi)%(2*pi)-pi
            if abs(delta)<radians(3):return
            self.wide_next_review=now+.8
            self.generation+=1;self.route='watch_sector'
            counts=(delta/self.wide['axes']['x']['radians_per_count'],0.)
            self.trajectory.observe(('watch',self.generation),frame_id,counts,now,now,calibrate=False)
        self.tick(io,now)

    def observe_wide(self,world,frame,target_id,reply,io,now_game,now_monotonic):
        """Reload view follows the CURRENT body; never opens scope or leads it."""
        self.bind((world.source_session,world.battle_serial,target_id),now_monotonic)
        camera=component_rows(frame,'camera')[0];stage=component_rows(frame,'stage')[0]
        if not self.return_to_wide(camera,io,now_monotonic,'close_scope_for_reload',world.sequence):return False
        if reply is None:return False
        if tuple(reply['context'])!=self.context:raise ValueError('reload tracking target changed')
        if now_game-reply['projected_at_game_clock']>.25:return False
        if now_game<reply['projected_at_game_clock']:raise ValueError('future reload projection')
        captured=now_monotonic-(now_game-reply['projected_at_game_clock'])
        if self.trajectory.key is not None:
            self.trajectory.observe(self.trajectory.key,reply['projection_tick'],(0.,0.),captured,now_monotonic,calibrate=False)
            return False
        if now_monotonic<self.wide_next_review:return False
        self.wide_next_review=now_monotonic+.8
        point=next(p for p in reply['projection']['points'] if p['name']=='body')
        screen=point['screen'];xy=screen.get('position');xy=(xy['x'],xy['y']) if xy else None
        if screen.get('behindCamera') is True or xy is None or not(0<=xy[0]<=stage['width'] and 0<=xy[1]<=stage['height']):
            own=next(s for s in world.ships if s.own);target=next(s for s in world.ships if s.entity_id==target_id)
            yaw=(atan2(target.metric_xz_km[0]-own.metric_xz_km[0],target.metric_xz_km[1]-own.metric_xz_km[1])-camera['yaw']+pi)%(2*pi)-pi
            counts=(yaw/self.wide['axes']['x']['radians_per_count'],0.)
        else:
            error=(xy[0]-stage['width']/2,xy[1]-stage['height']/2)
            # While loading, settle the body inside the next scope's capture
            # window; otherwise a wide-view hold can leave all the centering
            # work until after the preaim window opens.
            if acquisition_view_action(False,False,xy,(stage['width'],stage['height']),
                    wide_frustum_angle=camera['frustumAngle'],binocular_frustum_angle=frustum_for_stage((stage['width'],stage['height']),self.scope_angle))=='zoom_in':
                self.wide_body_observed_at=reply['projected_at_game_clock']
                return False
            counts=wide_mouse_counts(error,(stage['width'],stage['height']),camera['frustumAngle'],self.wide)
        self.wide_body_observed_at=None
        self.route='reload_wide_track';self.generation+=1
        self.trajectory.observe((self.context,'reload',self.generation),reply['projection_tick'],counts,captured,now_monotonic,calibrate=False)
        self.events.append({'route':'reload_current_body_stroke','monotonic':now_monotonic,'counts':counts,
            'ballistic_preaim':False})
        return False

    def observe(self,world,frame,target_id,reply,lock,io,now_game,now_monotonic):
        self.bind((world.source_session,world.battle_serial,target_id),now_monotonic)
        if now_monotonic-self.started>20:raise TargetLockTimeout('target acquisition deadline exceeded')
        camera=component_rows(frame,'camera')[0];stage=component_rows(frame,'stage')[0]
        if camera.get('isAnimating'):
            self.wide_idle_since=None
            return False
        if camera.get('isTactical') or camera.get('observing'):raise ValueError('unsupported acquisition camera')
        if not self._view_observed(camera,now_monotonic,world.sequence):return False
        held=lock is not None and lock.target_id==target_id and lock.semantics_verified
        if self.wide_x_at is not None:
            elapsed=now_monotonic-self.wide_x_at
            if elapsed>1.25 and not held:
                raise TargetLockTimeout('wide lock acknowledgment missing')
            if world.sequence<=self.wide_x_frame or not held:return False
            self.wide_x_at=None
        # A confirmed target in a stationary wide view should produce either
        # a stroke or a zoom. A stream of projections alone is not progress.
        if held and camera.get('isBinocular') is False and self.trajectory.key is None and self.zoom is None:
            if self.wide_idle_since is None:
                self.wide_idle_since=now_monotonic
            elif now_monotonic-self.wide_idle_since>=2.:
                raise TargetLockTimeout('locked wide view without camera progress')
        else:
            self.wide_idle_since=None
        if camera.get('isBinocular') and held and locked_target_in_view(world,frame,target_id):
            self.trajectory.halt();self.ready=True;return True
        if reply is None:return False
        if tuple(reply['context'])!=self.context:raise ValueError('acquisition reply target changed')
        if now_game-reply['projected_at_game_clock']>.25:return False
        if now_game<reply['projected_at_game_clock']:raise ValueError('future acquisition projection')
        captured=now_monotonic-(now_game-reply['projected_at_game_clock'])
        reference=reply['projection'].get('target_reference') or {}
        flags=(reference.get('target') or {}).get('flags')
        # A fresh projection can observe auto-lock before the next full HUD
        # snapshot. Suppress toggles until the normal decoder confirms it.
        projected_lock=(reference.get('state')=='observed' and reference.get('target_ui_id')==target_id
                and type(flags) is int and flags&1
                and reply['projected_at_game_clock']>=frame.get('game_clock',0))
        point=next(p for p in reply['projection']['points'] if p['name']=='body')
        screen=point['screen'];xy=screen.get('position');xy=(xy['x'],xy['y']) if xy else None
        if self.trajectory.key is not None:
            self.trajectory.observe(self.trajectory.key,reply['projection_tick'],(0.,0.),captured,
                                    now_monotonic,calibrate=False)
            return False
        route=acquisition_view_action(camera.get('isBinocular') is True,screen.get('behindCamera') is True,
            xy,(stage['width'],stage['height']),wide_frustum_angle=camera.get('frustumAngle'),binocular_frustum_angle=frustum_for_stage((stage['width'],stage['height']),self.scope_angle))
        if route=='zoom_in' and self.scope_zoom_outs and (
                abs(xy[0]-stage['width']/2)>stage['width']*.006 or
                abs(xy[1]-stage['height']/2)>stage['height']*.01):
            # The ordinary wide-view capture envelope already failed here.
            # Centre once more, then require fresh geometry before re-entry.
            route='track_wide'
        if route=='zoom_out':
            # A transient off-stage projection during a zoom is not evidence
            # of a new target. Confirm persistent misses on independent frames.
            if self.outside_since is None:
                self.outside_since=(world.sequence,now_monotonic)
                self.events.append({'route':'scope_outside','frame':world.sequence,
                    'target_id':target_id,'held':held,'projected_lock':bool(projected_lock),
                    'xy':xy,'behind':screen.get('behindCamera')})
            seq,stamp=self.outside_since
            if world.sequence<=seq or now_monotonic-stamp<.25:return False
            if self.scope_zoom_outs>=2:
                raise TargetLockTimeout('repeated off-stage scope projection')
        else:self.outside_since=None
        if route=='track_zoom':
            # Being somewhere inside the scope does not mean this NEW target
            # is near the reticle. One body capture lets automatic targeting
            # choose it; after confirmed lock, the next owner moves to preaim.
            # Never repeatedly center the body while waiting for lock ACK.
            error=(xy[0]-stage['width']/2,xy[1]-stage['height']/2)
            # Keep the native 16:9 branch exact. On other aspects a change
            # of height alone need not change the apparent scale of a point.
            threshold=8*stage['height']/1080
            gain=None
            if not self.scope_body_captured and stage['width']*9!=stage['height']*16:
                gain=scope_pixels_per_count((stage['width'],stage['height']),camera['frustumAngle'],
                                            self.scope_camera_reference,stage_metadata=stage)
                threshold=8*gain[0]/self.scope_camera_reference['pixels_per_count'][0]
            if not self.scope_body_captured and max(abs(v) for v in error)>threshold:
                if gain is None:
                    gain=scope_pixels_per_count((stage['width'],stage['height']),camera['frustumAngle'],
                                                self.scope_camera_reference,stage_metadata=stage)
                counts=tuple(error[i]/gain[i] for i in (0,1))
                self.route='scope_body_capture';self.generation+=1
                self.trajectory.observe((self.context,'scope_body',self.generation),reply['projection_tick'],
                    counts,captured,now_monotonic,calibrate=False)
                self.events.append({'route':'scope_body_capture','monotonic':now_monotonic,
                    'counts':counts,'error_ui_pixels':error,'target_id':target_id,'one_stroke_per_target_capture':True})
                return False
            self.scope_body_captured=True
            # X toggles the main lock: pressing it on the target already locked REMOVES the lock (battle 6).
            if held:
                self.trajectory.halt();self.ready=True
                self.events.append({'route':'lock_already_held_no_toggle','monotonic':now_monotonic,'target_id':target_id})
                return True
            if projected_lock:
                return False
            if self.lock_wait_started is None:self.lock_wait_started=now_monotonic
            elapsed=now_monotonic-self.lock_wait_started
            if (self.released_foreign_lock_at is not None and lock is None
                    and world.sequence>self.released_foreign_lock_at and elapsed>=.3
                    and observed_empty_lock(frame,target_id)):
                self.released_foreign_lock_at=None
                if abs(error[0])<=stage['width']*.08 and abs(error[1])<=stage['height']*.25:
                    io.key_pulse('x')
                    self.lock_wait_started=now_monotonic
                    self.events.append({'route':'reacquire_after_foreign_lock_cleared','monotonic':now_monotonic})
                else:
                    self.scope_body_captured=False
                    self.x_sent=False
                return False
            if elapsed>=.3 and not self.x_sent:
                io.key_pulse('x');self.x_sent=True
                if lock is not None and lock.semantics_verified and lock.target_id!=target_id:
                    self.released_foreign_lock_at=world.sequence
                    self.lock_wait_started=now_monotonic
                self.events.append({'route':'confirm_scope_lock','monotonic':now_monotonic})
            elif elapsed>2.3:raise TargetLockTimeout('target lock not confirmed after scope capture')
            return False
        # Battle 6 (20797-20802 s): at 1.7 km the scope saw the body off screen and zoomed out, the wide view saw
        # it centred and zoomed in again, repeatedly, without ever pressing X. After two scope zoom-outs for the
        # same target, lock once from the wide view (X picks the contact nearest the crosshair in any view).
        if (route=='zoom_in' and self.scope_zoom_outs>=2 and not self.wide_x_sent and not held and not projected_lock
                and camera.get('isBinocular') is False):
            if self._last_recovery_x is not None and 0<=now_monotonic-self._last_recovery_x<8.:
                raise TargetLockTimeout('unstable scope after wide lock retry')
            io.key_pulse('x');self.wide_x_sent=True
            self._last_recovery_x=now_monotonic
            self.wide_x_at=now_monotonic;self.wide_x_frame=world.sequence
            self.events.append({'route':'wide_lock_after_scope_oscillation','monotonic':now_monotonic,
                'scope_zoom_outs':self.scope_zoom_outs,'target_id':target_id})
            return False
        if route in ('zoom_in','zoom_out'):
            self.wide_idle_since=None
            if route=='zoom_out':
                self.scope_zoom_outs+=1
                self._scope_failures.append(now_monotonic)
                self.scope_body_captured=False
                self.outside_since=None
            self.lock_wait_started=None;self.x_sent=False
            self.released_foreign_lock_at=None
            io.key_pulse('shift');self.zoom={'desired':route=='zoom_in','at':now_monotonic,'frame':world.sequence}
            self.events.append({'route':route,'monotonic':now_monotonic});return False
        if route=='wait_projection':return False
        self.wide_idle_since=None
        if route=='turn_wide':
            own=next((s for s in world.ships if getattr(s,'own',False)),None)
            target=next((s for s in world.ships if s.entity_id==target_id),None)
            if not (getattr(own,'metric_xz_km',None) and getattr(target,'metric_xz_km',None)):return False
            bearing=atan2(target.metric_xz_km[0]-own.metric_xz_km[0],target.metric_xz_km[1]-own.metric_xz_km[1])
            yaw=(bearing-camera['yaw']+pi)%(2*pi)-pi
            counts=(yaw/self.wide['axes']['x']['radians_per_count'],0.)
        elif route=='track_wide':
            error=(xy[0]-stage['width']/2,xy[1]-stage['height']/2)
            counts=wide_mouse_counts(error,(stage['width'],stage['height']),camera['frustumAngle'],self.wide)
        else:raise ValueError('unsupported acquisition route')
        self.route=route;self.generation+=1
        # Wide acquisition turns finish their planned stroke even if projections pause (live battle 14).
        self.trajectory.observe((self.context,self.generation),reply['projection_tick'],counts,captured,now_monotonic,calibrate=False,
            finish_planned=route in ('track_wide','turn_wide'))
        self.events.append({'route':route,'monotonic':now_monotonic,'counts':counts})
        return False
