"""Target-bound wide-view stroke -> scope -> verified lock, without re-centering."""
from math import atan,atan2,pi,radians,isfinite,tan
from .world_state import component_rows
from .camera_trajectory import CameraTrajectory
from .camera_response import wide_focal,wide_mouse_counts,scope_pixels_per_count,frustum_for_stage
from .screen_point_servo import acquisition_view_action
from .coarse_aim_points import world_anchors
from .capture_projection import centered_hull,hull_view,screen_xy,view_sample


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
    if not (isinstance(distance,(float,int)) and 0<distance<=4.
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
        self.scope_response=None
        self.reload_cycle=reload_cycle
        self.trajectory=CameraTrajectory.main_view(pixels_per_count=(1.,1.))
        self.zoom=None
        self.last_camera_frame=None
        self._view_context=None
        self._entry=None
        self._miss=None
        self._stroke_end=None
        self.reset()

    def reset(self):
        self.trajectory.halt();self.context=None;self.route=None
        self._planned_entry=None
        self._entry_pitch_sample=None
        self.started=None;self.x_sent=False;self.generation=0
        self.lock_wait_started=None
        self.released_foreign_lock_at=None
        self.wide_idle_since=None
        self.scope_body_captured=False
        self.ready=False;self.events=[]
        self.wide_next_review=0.;self.last_watch_frame=None
        self.wide_body_observed_at=None
        self.wide_x_at=None;self.wide_x_frame=None
        self.visible_scope_sample=None

    def wide_mark_ready(self,world,frame,target_id,now_game):
        cameras=component_rows(frame,'camera')
        return (self.context==(world.source_session,world.battle_serial,target_id)
            and self.wide_body_observed_at is not None and 0<=now_game-self.wide_body_observed_at<=.85
            and self.trajectory.key is None and self.zoom is None and len(cameras)==1
            and cameras[0].get('isBinocular') is False and cameras[0].get('isAnimating') is False)

    def bind(self,context,now):
        if tuple(context)!=self.context:
            self.reset();self.context=tuple(context);self.started=now
            # An executor reset is not evidence of a changed view.
            if self.context!=self._view_context:
                self._view_context=self.context
                self._entry=self._miss=None

    def confirm_scope(self,context):
        """An actual handoff to a verified scoped target closes the capture attempt."""
        self._view_context=tuple(context)
        self._entry=self._miss=None

    def decision(self,world,frame,target_id,now):
        target=next((s for s in world.ships if s.entity_id==target_id),None)
        if target is None or target.parameter_id not in self.models or target.metric_xz_km is None or world.native_unit_km is None:return None
        if target.heading_degrees is None:return None
        anchors=world_anchors(self.models[target.parameter_id].dimensions,
            (target.metric_xz_km[0]/world.native_unit_km,0.,target.metric_xz_km[1]/world.native_unit_km),
            target.heading_degrees*pi/180,1/15)
        points={'body':anchors['upper_belt']}
        cameras=component_rows(frame,'camera')
        recovering=(self._miss is not None and self._miss['axis']=='horizontal' and
                    self._view_context==(world.source_session,world.battle_serial,target_id))
        if len(cameras)==1 and (cameras[0].get('isBinocular') is True or recovering):
            points.update((k,anchors[k]) for k in ('bow','stern','superstructure','waterline_belt'))
        return {'target_id':target_id,'source_frame':world.sequence,'points':points,'issued_at_game_clock':now}

    def tick(self,io,now):
        previous=self.trajectory.key
        delta=self.trajectory.step(now)
        if previous is not None and self.trajectory.key is None:
            self.route=None
            self.events.append({'route':'refresh_expired_acquisition_stroke','monotonic':now})
            return None
        if delta:
            io.aim_step(*delta);self.trajectory.committed(delta,now)
            self._stroke_end=now
        if (self.trajectory.key is not None and self.trajectory.finished(now) and
            all(self.trajectory.sent[i]==round(self.trajectory.goal[i]+self.trajectory.offset_target[i]) for i in (0,1))):
            self.trajectory.halt()
            if self.route=='track_wide' and self._planned_entry is not None:
                self._entry=self._planned_entry
                self._planned_entry=None
                io.key_pulse('shift')
                self.zoom={'desired':True,'at':now,'frame':self.last_camera_frame}
                self.events.append(dict(route='zoom_in_after_wide_trajectory',monotonic=now,
                                        frame=self.last_camera_frame,target_id=self.context[2],**self._entry))
            elif self.route=='scope_body_capture':
                self.scope_body_captured=True
                self.lock_wait_started=now
            self.route=None
        return delta

    def reconcile_view(self,camera,now,frame_id):
        """Settle a sent zoom toggle from the current camera row, independent of whether acquisition steps run."""
        if self.zoom is None:return True
        return self._view_observed(camera,now,frame_id)

    def _sample(self,world,frame,target_id,reply,camera,stage,captured):
        if self._stroke_end is not None and captured<=self._stroke_end:return None
        evidence=view_sample(frame,reply,camera,stage)
        if evidence is None:return None
        if evidence['target_range'] is None:
            target=next((s for s in world.ships if s.entity_id==target_id),None)
            evidence['target_range']=getattr(target,'distance_km',None)
        return evidence

    def _wide_route(self,xy,behind,camera,stage,evidence):
        size=(stage['width'],stage['height'])
        return acquisition_view_action(False,behind,xy,size,wide_frustum_angle=camera['frustumAngle'],
            binocular_frustum_angle=frustum_for_stage(size,self.scope_angle),**evidence)

    def _entry_pitch(self,dy,size,camera):
        """Signed elevation to the projected upper belt, in native mouse counts."""
        return wide_mouse_counts((0.,dy),size,camera['frustumAngle'],self.wide)[1]

    def _review_endpoint(self,world,frame,target_id,reply,camera,stage,captured,locked):
        """Use observations arriving during motion; never pause a normal stroke for a new frame."""
        if self.route!='track_wide' or self._miss is not None:return
        stroke=self.trajectory
        if captured<stroke.started:return
        sample=view_sample(frame,reply,camera,stage)
        if sample is None or camera.get('isBinocular'):
            self._planned_entry=None
            return
        body=next((p.get('screen') or {} for p in reply['projection']['points'] if p.get('name')=='body'),{})
        xy=screen_xy(body)
        if xy is None:
            self._planned_entry=None
            return
        if sample['target_range'] is None:
            sample['target_range']=next((getattr(s,'distance_km',None) for s in world.ships
                                         if s.entity_id==target_id),None)
        size=(stage['width'],stage['height'])
        focal=wide_focal(size,camera['frustumAngle'])
        # Compare against counts at image capture, not at receipt. Counts
        # sent after capture are already part of the remaining displacement.
        sent=next((v for t,v in reversed(stroke.history) if t<=captured),(0,0))
        angles=[atan((xy[i]-size[i]/2)/focal) -
                (round(stroke.goal[i]+stroke.offset_target[i])-sent[i])*self.wide['axes'][axis]['radians_per_count']
                for i,axis in enumerate(('x','y'))]
        self._planned_entry=None
        if any(abs(a)>=pi/2 for a in angles):return
        predicted=[size[i]/2+focal*tan(a) for i,a in enumerate(angles)]
        if self._wide_route(predicted,False,camera,stage,sample)=='zoom_in':
            # Two independent observations of the same endpoint error can
            # trim a long sweep in flight. A delayed single sample must never
            # cause another stroke or wait for a new frame before Shift.
            remaining=self._entry_pitch(predicted[1]-size[1]/2,size,camera)
            prior=self._entry_pitch_sample
            if (stroke.duration>.24 and prior and 0<captured-prior[0]<=.25 and abs(prior[1]-remaining)<=1 and
                    1<abs(remaining)<=stroke.correction_limit and not stroke.corrections):
                correction=round(remaining)
                stroke.offset_target[1]=correction
                stroke.corrections+=1
                predicted[1]=size[1]/2+focal*tan(angles[1]-correction*self.wide['axes']['y']['radians_per_count'])
            self._entry_pitch_sample=(captured,remaining)
            self._planned_entry=dict(x=predicted[0]/size[0]-.5,y=predicted[1]/size[1]-.5,
                                     locked=locked,**sample)

    def _reentry(self,entry,stage,camera,io,world,frame,target_id,now,points=()):
        """A return to wide invalidates the old capture, not just its timestamp."""
        miss=self._miss
        size=stage['width'],stage['height']
        def counts(row):
            return wide_mouse_counts((row['x']*size[0],row['y']*size[1]),size,
                                     camera['frustumAngle'],self.wide)
        correction=counts(entry)
        axis=miss['axis']
        axes={'horizontal':(0,), 'vertical':(1,), 'behind':(0,1)}[axis]
        last=miss['entry']
        old=counts(last) if last is not None else None
        if old is not None and axis!='behind':
            i=axes[0]
            # The observed magnification on the failed axis includes the
            # actual change of camera pose. Reuse the normal 70% aperture.
            if abs(round(old[i])) and abs(correction[i])*miss['excursion']<=abs(old[i])*.35:
                return 'zoom_in'
        # A moving contact may never settle at exactly zero mouse
        # counts. Require a post-stroke body solution in this same view.
        captured=(axis=='horizontal' and miss.get('corrected') and
                  centered_hull(points,*size))
        if not captured and any(round(correction[i]) for i in axes):
            # Correct the actual residual. Re-using the ordinary wide-view
            # acceptance window here would recreate the failed framing.
            return 'track_wide'
        if not entry['locked'] and not miss['lock_attempted'] and observed_empty_lock(frame,target_id):
            io.key_pulse('x')
            miss['lock_attempted']=True
            self.wide_x_at=now;self.wide_x_frame=world.sequence
            self.events.append(dict(route='wide_reacquire_centered',target_id=target_id,
                                    frame=world.sequence,monotonic=now))
            return 'wait_projection'
        if last is None or miss.get('corrected') or (entry['locked'] and not last['locked']):return 'zoom_in'
        # A depth correction can resolve vertical parallax even without
        # visible angular motion. A changed timestamp alone never qualifies.
        if 1 in axes:
            def depth_error(row):
                a,b=row['cursor_range'],row['target_range']
                if all(type(v) in (float,int) and isfinite(v) and v>0 for v in (a,b)):
                    return abs(a/b-1)
                return float('inf')
            if depth_error(entry)<=.05<depth_error(last):return 'zoom_in'
        return 'wait_projection'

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

    def observe_wide(self,world,frame,target_id,reply,io,now_game,now_monotonic,align_pitch=False):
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
        evidence=self._sample(world,frame,target_id,reply,camera,stage,captured)
        if evidence is None:return False
        screen=next((p.get('screen') or {} for p in reply['projection']['points'] if p.get('name')=='body'),{})
        xy=screen_xy(screen)
        if xy is None and screen.get('behindCamera') is not True:return False
        if screen.get('behindCamera') is True or not(0<=xy[0]<=stage['width'] and 0<=xy[1]<=stage['height']):
            own=next(s for s in world.ships if s.own);target=next(s for s in world.ships if s.entity_id==target_id)
            yaw=(atan2(target.metric_xz_km[0]-own.metric_xz_km[0],target.metric_xz_km[1]-own.metric_xz_km[1])-camera['yaw']+pi)%(2*pi)-pi
            counts=(yaw/self.wide['axes']['x']['radians_per_count'],0.)
        else:
            error=(xy[0]-stage['width']/2,xy[1]-stage['height']/2)
            # While loading, settle the body inside the next scope's capture
            # window; otherwise a wide-view hold can leave all the centering
            # work until after the preaim window opens.
            if self._wide_route(xy,False,camera,stage,evidence)=='zoom_in':
                pitch=self._entry_pitch(error[1],(stage['width'],stage['height']),camera) if align_pitch else 0.
                if abs(pitch)<=1:
                    self.wide_body_observed_at=reply['projected_at_game_clock']
                    return False
                counts=(0.,pitch)
            else:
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
            self._planned_entry=None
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
        if self.trajectory.key is not None:
            self._review_endpoint(world,frame,target_id,reply,camera,stage,captured,bool(held or projected_lock))
            self.trajectory.observe(self.trajectory.key,reply['projection_tick'],(0.,0.),captured,
                                    now_monotonic,calibrate=False)
            return False
        sample=self._sample(world,frame,target_id,reply,camera,stage,captured)
        if sample is None:return False
        points=reply['projection']['points']
        width,height=stage['width'],stage['height']
        entry_pitch=None
        if camera['isBinocular']:
            visibility,xy=hull_view(points,width,height)
            if visibility=='unknown':return False
            if visibility in ('visible','partial'):
                self.visible_scope_sample=(self.context,world.sequence)
                if held:
                    self.confirm_scope(self.context)
                    self.ready=True
                    return True
                route='track_zoom'
            else:
                # A single displaced marker or invalid sample cannot close the
                # scope. All hull points must leave through the same edge.
                if projected_lock and not held:return False
                excursion=(abs(xy[0]/width-.5) if visibility=='horizontal' else
                           abs(xy[1]/height-.5) if visibility=='vertical' else None)
                self._miss=dict(axis=visibility,entry=self._entry,excursion=excursion,at=reply['projected_at_game_clock'],
                                lock_attempted=False)
                self.visible_scope_sample=None
                self.scope_body_captured=False
                self.events.append(dict(route='scope_outside',frame=world.sequence,target_id=target_id,
                    held=held,xy=xy,axis=visibility,points=len(points),**sample))
                route='zoom_out'
        else:
            screen=next((p.get('screen') or {} for p in points if p.get('name')=='body'),{})
            xy=screen_xy(screen)
            route=self._wide_route(xy,screen.get('behindCamera'),camera,stage,sample)
            if route=='zoom_in':
                entry=dict(x=xy[0]/width-.5,y=xy[1]/height-.5,locked=bool(held or projected_lock),**sample)
                if self._miss is not None:
                    if reply['projected_at_game_clock']<=self._miss['at']:return False
                    route=self._reentry(entry,stage,camera,io,world,frame,target_id,now_monotonic,points)
                else:
                    # Scope containment allows tens of pixels of error. Preserve
                    # horizontal lock/lead, correct only measurable elevation.
                    pitch=self._entry_pitch(xy[1]-height/2,(width,height),camera)
                    if abs(pitch)>1:
                        entry_pitch=pitch
                        route='track_wide'
                if route=='zoom_in':self._entry=entry
        if route=='track_zoom':
            # Being somewhere inside the scope does not mean this NEW target
            # is near the reticle. One body capture lets automatic targeting
            # choose it; after confirmed lock, the next owner moves to preaim.
            # Never repeatedly center the body while waiting for lock ACK.
            error=(xy[0]-stage['width']/2,xy[1]-stage['height']/2)
            # Keep the native 16:9 branch exact. On other aspects a change
            # of height alone need not change the apparent scale of a point.
            threshold=8*stage['height']/1080
            active=getattr(self,'scope_response',None)
            gain=active[2] if (active and active[0]==(width,height)
                and abs(active[1]-camera['frustumAngle'])<1.e-7) else None
            if gain:
                threshold=8*gain[0]/self.scope_camera_reference['pixels_per_count'][0]
            elif not self.scope_body_captured and stage['width']*9!=stage['height']*16:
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
        if route in ('zoom_in','zoom_out'):
            self.wide_idle_since=None
            self.lock_wait_started=None;self.x_sent=False
            self.released_foreign_lock_at=None
            io.key_pulse('shift');self.zoom={'desired':route=='zoom_in','at':now_monotonic,'frame':world.sequence}
            self.events.append(dict(route=route,monotonic=now_monotonic,frame=world.sequence,
                target_id=target_id,xy=xy,held=held,**sample))
            return False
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
            counts=((0.,entry_pitch) if entry_pitch is not None else
                    wide_mouse_counts(error,(stage['width'],stage['height']),camera['frustumAngle'],self.wide))
            if self._miss is not None:
                # Re-entry still requires a post-stroke observation that the
                # failed axis is actually centred to input resolution.
                axis=self._miss['axis']
                if ((axis!='vertical' and round(counts[0])) or
                        (axis!='horizontal' and round(counts[1]))):
                    self._miss['corrected']=True
        else:raise ValueError('unsupported acquisition route')
        self.route=route;self.generation+=1
        self._entry_pitch_sample=None
        self._planned_entry=(dict(x=0.,y=0.,locked=bool(held or projected_lock),**sample)
                             if route=='track_wide' and self._miss is None else None)
        if entry_pitch is not None:
            self._planned_entry.update(x=xy[0]/width-.5,
                    y=wide_focal((width,height),camera['frustumAngle'])*
                    tan((entry_pitch-round(entry_pitch))*self.wide['axes']['y']['radians_per_count'])/height,
                    entry_pitch_counts=round(entry_pitch),before_pitch_ui=xy[1]-height/2)
        # Wide acquisition turns finish their planned stroke even if projections pause (live battle 14).
        self.trajectory.observe((self.context,self.generation),reply['projection_tick'],counts,captured,now_monotonic,calibrate=False,
            finish_planned=route in ('track_wide','turn_wide'))
        self.events.append({'route':route,'monotonic':now_monotonic,'counts':counts})
        return False
