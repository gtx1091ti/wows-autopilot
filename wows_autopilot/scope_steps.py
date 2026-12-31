"""Observed binocular detents and lead-aware framing for the shared main camera.

A wheel packet is a request, never proof of the current lens. The response
belongs to the measured UI viewport, not a per-ship pixel constant.
"""
from bisect import bisect_left
from collections import deque
from math import atan, atan2, cos, hypot, isclose, isfinite, pi, radians, sin, tan
from statistics import median

from .world_state import component_rows
from .camera_response import frustum_for_stage


def number(v):
    return type(v) in (float,int) and isfinite(v)


def same(a,b):
    return number(a) and number(b) and isclose(a,b,rel_tol=5.e-5,abs_tol=1.e-8)


def maximum_fov(mapping,reference,wide=None):
    """Expected maximum only. The actual angle must still match a full HUD."""
    base=reference['reference_fov']
    if number(wide) and wide>0:
        return base*wide/(radians(40)*16/9)
    if wide is False:
        # Already saw a wide frame with unverified aspect encoding.
        return base
    rect=mapping.get('hud_rect_px')
    if rect:
        left,top,right,bottom=rect
        size=(right-left,bottom-top)
    else:
        size=(mapping['client_width_px'],mapping['client_height_px'])
    return frustum_for_stage(size,base)


def flight(visibility,km):
    values=getattr(visibility,'flight_seconds',())
    x=getattr(visibility,'ranges',())
    if len(x)!=len(values) or len(x)<2 or not number(km) or not x[0]<=km<=x[-1]:return None
    i=min(len(x)-1,max(1,bisect_left(x,km)))
    a=(km-x[i-1])/(x[i]-x[i-1])
    return values[i-1]+a*(values[i]-values[i-1])


def framing(world,target,core):
    """Envelope of the visible waterline about the predicted impact ray.

    Camera choice only. Muzzle clearance and shot authority remain in
    StructuredMainAim. A stationary broadside still has finite extent.
    """
    own=next((e for e in world.ships if e.own),None)
    xy=getattr(target,'map_xy',None)
    if not own or not own.map_xy or not xy:return None
    width,height=world.map_width_km,world.map_height_km
    if not all(number(v) for v in (width,height,*xy,*own.map_xy)):return None
    x=(xy[0]-own.map_xy[0])*width
    n=(own.map_xy[1]-xy[1])*height
    d=hypot(x,n)
    if d<=.05:return None
    at=flight(core.visibility,d)
    if not at:return None
    velocity=getattr(target,'map_velocity_xy',None)
    vx=vn=0.
    usable_velocity=isinstance(velocity,(tuple,list)) and len(velocity)==2 and all(number(v) for v in velocity)
    if usable_velocity:
        vx,vn=velocity[0]*width,-velocity[1]*height
        if hypot(vx,vn)>.22:
            vx=vn=0.
            usable_velocity=False
    direction=getattr(target,'heading_degrees',None)
    heading=radians(direction) if number(direction) else None
    tracks=getattr(core,'contacts',None)
    state=None
    if tracks and tracks.frame==world.sequence:
        record=tracks.current_contact(target)
        if record and not record.pending_return:
            latest=record.latest()
            if latest and 0<=world.game_clock-latest.time<=.85:
                state=latest
    if state:
        age=world.game_clock-state.time
        px,pn,heading=state.forecast(age)
    # Compare the whole observed hull against where *this* projectile
    # and body point will put the crosshair, including a predicted turn.
    anchor=(0.,0.,0.)
    context=getattr(core,'context',None)
    if context and context[-1]==target.entity_id:
        selected=(getattr(core,'selection',None) or {}).get('anchor_m')
        if isinstance(selected,(tuple,list)) and len(selected)==3 and all(number(v) for v in selected):
            anchor=selected
    for i in range(3):
        if state:
            hx,hn,yaw=state.forecast(age+at)
            east,north=hx-px,hn-pn
        else:
            east,north,yaw=vx*at,vn*at,heading or 0.
        s,c=sin(yaw),cos(yaw)
        ex=east+.002*(c*anchor[0]+s*anchor[2])
        en=north+.002*(-s*anchor[0]+c*anchor[2])
        if i!=2:at=flight(core.visibility,hypot(x+ex,n+en)) or at
    ax,an=x+ex,n+en
    if ax*x+an*n<=0:return None
    model=core.models.get(target.parameter_id)
    dim=getattr(model,'dimensions',None)
    length=getattr(dim,'length',0.)
    beam=getattr(dim,'beam',None)
    if not number(beam):
        from .enemy_battery import profiles
        physical=profiles()['ships'].get(str(target.parameter_id),{}).get('hull_m')
        beam=physical[1] if physical else 0.
    if not number(length) or not number(beam):return None
    # Distances are in map kilometres. The visible hull is at double
    # physical scale, so each projected half extent is metres / 1000.
    centre=atan2(ax*n-an*x,ax*x+an*n)
    lo=hi=centre
    if heading is not None:
        c,s=cos(heading),sin(heading)
        for u in (-.001*length,.001*length):
            for v in (-.001*beam,.001*beam):
                cx=x+u*s+v*c
                cn=n+u*c-v*s
                edge=atan2(ax*cn-an*cx,ax*cx+an*cn)
                lo=min(lo,edge)
                hi=max(hi,edge)
    else:
        half=atan(.001*hypot(length,beam)/d)
        lo,hi=centre-half,centre+half
    return dict(angle=max(abs(lo),abs(hi)),edges=(lo,hi),flight=at,leadKm=abs(ex*n-en*x)/d,distance=d,
                predictor='continuous' if state else 'marker',
                can_narrow=state is not None or (tracks is None and usable_velocity))


def visible_fraction(geometry,fov):
    """Fraction of the horizontal hull silhouette inside this lens."""
    edges=geometry.get('edges')
    if not isinstance(edges,(tuple,list)) or len(edges)!=2 or not all(number(x) for x in edges):
        return None
    left,right=edges
    if not (-pi/2<left<=right<pi/2) or not number(fov) or fov<=0:
        return None
    lo,hi=tan(left),tan(right)
    edge=tan(.5*fov)
    if hi-lo<=1.e-9:return float(abs(lo)<=edge)
    return max(0.,min(edge,hi)-max(-edge,lo))/(hi-lo)


class ScopeSteps:
    """One pending wheel step per verified owner. Retain the observed lens
    across Shift toggles. Projection and firing rights never survive a step.
    """
    def __init__(self,trial=False):
        self.trial=trial
        self.clear()

    def clear(self):
        self.basis=None
        self.discovery=None
        self.fov={}
        self.responses={}
        self.level=None
        self.pending=None
        self.disabled=False
        self.opened=False
        self.episode=0
        self.subject=None
        self.request=None
        self.last_check=None
        self.changed=-1.e9
        self.armed_at=-1.e9
        self.prepared=self.preview=self.geometry=None
        self.pattern_index=-1
        self.pattern_since=None
        self.shot_cursor=self.confirmed=0
        self.pattern_stage=None
        self.entering=False
        self.proof=None
        self.marker=None
        self.stroke=None
        self.observed={}

    def observe_wide(self,sequence=None,events=None):
        # A step is scoped to a single binocular session. In particular an
        # interrupted PgUp is not a negative receipt from the next Shift.
        if self.pending is not None and events is not None:
            events.append(dict(kind='scope_step_interrupted',episode=self.episode,
                               request_frame=self.pending[-1],source_frame=sequence))
        self.pending=None
        self.discovery=None
        self.disabled=False
        self.opened=False
        self.last_check=None
        self.proof=None
        self.pattern_stage=None
        self.marker=self.stroke=None

    def cold_entry(self,stage,normal,scale,angle):
        """No model calibration is assigned to an unknown retained detent."""
        if (self.basis is not None or not number(angle) or not number(normal) or
                not 1.015*normal<angle<min(1.,4*normal)):
            return False
        self.basis=(stage,normal,tuple(scale))
        self.fov={0:normal}
        self.responses={0:tuple(scale)}
        self.discovery=[angle]
        self.level=None
        return True

    def can_home(self,angle):
        return bool(self.discovery and len(self.discovery)<=2 and not self.disabled
                    and self.pending is None and same(self.discovery[-1],angle))

    def classify(self,angle):
        return next((k for k,v in self.fov.items() if same(v,angle)),None)

    def observe(self,frame,mapping,reference,scale,events):
        camera=component_rows(frame,'camera')[0]
        angle=camera.get('frustumAngle')
        stage=mapping['stage_width_ui'],mapping['stage_height_ui']
        full='session' in frame
        if not number(angle) or not 0<angle<1.:return None
        if self.basis is None:
            if not scale:return None
            self.basis=(stage,angle,tuple(scale))
            self.fov[0]=angle
            self.responses[0]=tuple(scale)
        if self.basis[0]!=stage:raise ValueError('scope steps require a single viewport')
        level=self.classify(angle)
        if not full:
            # A short reply can lag behind a confirmed zoom. It can
            # corroborate the bound lens, never promote another detent.
            if (self.pending or self.discovery or not self.opened or
                    level is None or level!=self.level):return None
            return self.responses.get(level)
        now=frame.get('game_clock')
        sequence=frame.get('sequence')
        if (not self.opened and self.discovery is None and self.pending is None
                and level is None and self.basis[1]*1.015<angle<min(1.,4*self.basis[1])):
            # A previous close may have interrupted discovery of a new
            # lens. Never attach that pulse to the newly observed FOV.
            self.discovery=[angle]
            self.level=None
        if self.discovery is not None:
            if not number(now):return None
            if self.pending and (sequence<=self.pending[-1] or now-self.pending[2]<.18):return None
            if level==0:
                if self.pending:
                    for i,fov in enumerate(reversed(self.discovery),1):self.fov[i]=fov
                    events.append(dict(kind='scope_memory_verified',angles=dict(self.fov),source_frame=sequence))
                self.discovery=self.pending=None
                self.proof=None
                self.prepared=None
            elif self.pending:
                when=self.pending[2]
                if self.basis[1]*1.015<angle<self.discovery[-1]/1.015 and len(self.discovery)<2:
                    self.discovery.append(angle)
                    self.pending=None
                elif now-when>=1.5:
                    self.disabled=True
                    self.pending=None
                    events.append(dict(kind='scope_unverified_hold',angle=angle,source_frame=sequence))
                return None
            else:return None
        if self.pending:
            old,requested,when,seq=self.pending
            if not full or not number(now) or sequence<=seq or now-when<.18:return None
            if level==old:
                if now-when<1.5:return None
                # No retry on a missing acknowledgement. An extra pulse
                # could change the level after a delayed first receipt.
                self.disabled=True
                events.append(dict(kind='scope_step_unchanged',source_frame=sequence,level=old))
            elif abs(requested-old)==2 and level==1:
                # Some clients coalesce a two-detent packet to one step.
                # Observe the actual level and compute only the remainder.
                pass
            elif level!=requested:
                if requested not in self.fov and requested==old+1 and 1.015<angle/self.fov[old]<2.4:
                    self.fov[requested]=angle
                    level=requested
                elif now-when>=1.5:
                    self.disabled=True
                    self.pending=self.proof=None
                    self.level=None
                    events.append(dict(kind='scope_unverified_hold',angle=angle,source_frame=sequence,
                        previous=old,requested=requested,elapsed=now-when))
                    return None
                else:return None
            self.pending=None
            self.changed=now
            self.prepared=None
            self.proof=None
            self.marker=self.stroke=None
            events.append(dict(kind='scope_step_observed',source_frame=sequence,level=level,
                               from_level=old,angle=angle,elapsed=now-when))
        if level is None:
            self.proof=None
            return None
        if not self.opened and full:
            self.episode+=1
            self.opened=True
            self.last_check=self.prepared=None
            self.proof=None
            self.marker=self.stroke=None
            events.append(dict(kind='scope_entry_checked',source_frame=sequence,episode=self.episode,
                previous=self.level,level=level,angle=angle))
        if level!=self.level:
            self.marker=self.stroke=None
            self.proof=None
        self.level=level
        if level not in self.responses:
            # Relative-angle prior for this zoom step, converted to logical
            # stage pixels using its own focal length. Only the servo uses
            # this prior. Shot tolerances are bounded by the original angle.
            ratio=tan(self.basis[1]/2)/tan(angle/2)
            self.responses[level]=tuple(v*ratio*angle/self.basis[1] for v in self.basis[2])
        return self.responses[level]

    def angular_scale(self):
        return min(1.,tan(self.basis[1]/2)/tan(self.fov[self.level]/2))

    def changed_after(self,reply):
        ref=(reply.get('projection') or {}).get('target_reference') or {}
        view=ref.get('camera') or {}
        at=reply.get('game_clock')
        return (not self.pending and self.level is not None and number(at) and at>self.armed_at
                and view.get('isBinocular') is True and view.get('isAnimating') is False
                and same(view.get('frustumAngle'),self.fov[self.level]))

    def confirms(self,reply,active):
        """The marker and weapon must agree on this scope, frame and subject."""
        ref=(reply.get('projection') or {}).get('target_reference') or {}
        weapon=reply.get('own_weapon') or {}
        if (active is None or active!=self.subject or ref.get('state')!='observed' or
                ref.get('target_ui_id')!=active or weapon.get('state')!='observed' or
                weapon.get('target_snapshot_complete') is not True or not self.changed_after(reply)):
            return False
        camera=component_rows(weapon,'camera')
        return bool(len(camera)==1 and same(camera[0].get('frustumAngle'),self.fov[self.level])
                    and all(camera[0].get(k) is value and ref['camera'].get(k) is value
                            for k,value in (('isBinocular',True),('isAnimating',False),
                                            ('isTactical',False),('observing',False))))

    def desired(self,geometry,subject,normal=None,*,entering=False):
        """Keep a useful view through partial clipping and brief loss of speed evidence."""
        base=self.fov.get(0,normal)
        if geometry is None or not number(base):
            return self.level if self.level is not None else 0
        # A short deadband is only for an already engaged subject. It
        # cannot force a wide remembered setting onto a new normal shot.
        following=not entering and self.subject==subject and self.opened
        for level in (0,1):
            angle=self.fov.get(level)
            if angle is None:
                if level==0:angle=base
                else:return level  # Learn this detent before relying on it.
            retain=following and self.level is not None and self.level>level
            fraction=visible_fraction(geometry,angle)
            # Widen only if most of the target is gone. In the opposite
            # direction require convincing room in the narrower view.
            fits=(fraction>=(.75 if retain else .25) if fraction is not None
                  else geometry['angle']<=angle*(.42 if retain else .5))
            if fits:
                # A marker-only frame is a lower bound on the required
                # field. It cannot prove a vanished lateral lead.
                if retain and not geometry.get('can_narrow',geometry.get('predictor')!='marker'):
                    return self.level
                return level
        return 2

    def contrast(self,runtime,subject,minimum):
        """Opt-in field test. Never reduce the framing needed to fire."""
        shots=runtime.actor.shots
        now=runtime.world.game_clock
        changed=subject!=self.subject or self.pattern_index<0
        stage=(self.episode,subject,self.level)
        usable=self.opened and self.proof is not None and self.pending is None and not changed
        if changed:
            self.pattern_index=(self.pattern_index+1)%6
        if not usable or stage!=self.pattern_stage or self.shot_cursor>len(shots):
            self.pattern_stage=stage if usable else None
            self.pattern_since=now if usable else None
            self.shot_cursor=len(shots)
            self.confirmed=0
        else:
            # A click can be ignored by the client. Incorporate delayed
            # ACKs only from this target on this measured, open lens.
            self.confirmed=sum(1 for shot in shots[self.shot_cursor:] if
                shot.get('target_id')==subject and shot.get('input_sequence_complete') and
                shot.get('reload_transition_verified'))
            if now-self.pattern_since>=9 and self.confirmed>=3:
                self.pattern_index=(self.pattern_index+1)%6
                self.pattern_since=now
                self.shot_cursor=len(shots)
                self.confirmed=0
        return max(minimum,(1,0,2,1,2,0)[self.pattern_index])

    def prepare(self,runtime,target,camera):
        """Compute once per new world frame, including the wide approach."""
        seq=runtime.world.sequence
        core=runtime.actor.core
        key=(seq,target.entity_id,getattr(core,'ammo_id',None))
        if self.prepared==key:return self.request
        self.prepared=key
        observation=framing(runtime.world,target,core)
        prior=self.request
        new=target.entity_id!=self.subject
        if new:
            self.proof=None
            self.marker=self.stroke=None
        basis=self.basis
        mapping=getattr(runtime,'viewport_mapping',None) or {}
        normal=None
        if basis:normal=basis[1]
        elif mapping:
            normal=maximum_fov(mapping,runtime.actor.scope_camera_reference,
                               getattr(runtime,'_verified_wide_fov',None))
        minimum=self.desired(observation,target.entity_id,normal,entering=new or not self.opened)
        self.request=self.contrast(runtime,target.entity_id,minimum) if self.trial else minimum
        self.subject=target.entity_id
        self.geometry=observation
        # Keep the full-zoom acquisition optics intact until a wider
        # angle is actually known. The client may remember a different
        # detent. Recheck it before the first alignment stroke.
        self.entering=camera.get('isBinocular') is False
        if self.entering:
            self.preview=(key,self.request)
            # This also feeds the wide-view hull acquisition test.
            # Do not treat an unknown detent as a larger FOV than proven.
            if self.basis:
                base=runtime.actor.scope_camera_reference['reference_fov']
                runtime.acquisition.scope_angle=base*self.fov.get(self.request,self.basis[1])/self.basis[1]
            if new or prior!=self.request:
                runtime.events.append(dict(kind='scope_framing_plan',source_frame=seq,
                    target=self.subject,remembered=self.level,desired=self.request,estimate=observation))
        return self.request

    def note_input(self,dx,dy,now):
        """Measure natural sight corrections, without a calibration wiggle."""
        if not self.level or self.pending or not self.marker:return
        if self.stroke is None:
            if not 0<=now-self.marker[0]<.16:return
            self.stroke=[self.marker,0,0,now]
        self.stroke[1]+=dx
        self.stroke[2]+=dy
        self.stroke[3]=now

    def feedback(self,reply,events):
        ref=reply['projection']['target_reference']
        mark=ref.get('screen') or {}
        if mark.get('extended') is not False or mark.get('behindCamera') is not False:
            self.marker=self.stroke=None
            return
        pt=mark.get('position') or {}
        x,y=pt.get('x'),pt.get('y')
        if not number(x) or not number(y):return
        now=reply['game_clock']
        self.marker=(now,x,y,ref.get('target_ui_id'))
        if not self.level or not self.stroke:return
        start,dx,dy,end=self.stroke
        if now-end<.10:return
        self.stroke=None
        if now-start[0]>.65 or self.marker[-1]!=start[-1]:return
        # Vertical response is already updated independently with range
        # in CadencedAim. Estimate horizontal sensitivity only from
        # substantial same-lock moves and a consensus of separate strokes.
        flags=(ref.get('target') or {}).get('flags')
        if abs(dx)<28 or abs(dy)>abs(dx) or type(flags) is not int or not flags&1:return
        gain=(start[1]-x)/dx
        prior=self.responses[self.level][0]
        if not .55*prior<gain<1.6*prior:return
        samples=self.observed.setdefault(self.level,deque(maxlen=7))
        samples.append(gain)
        mid=median(samples)
        mad=median(abs(v-mid)for v in samples)
        accepted=len(samples)>=3 and mad<.12*mid
        events.append(dict(kind='scope_step_gain',source_frame=reply.get('source_frame'),
            level=self.level,measured=gain,median=mid,mad=mad,count=len(samples),accepted=accepted))
        if accepted and abs(mid/prior-1)>.028:
            self.responses[self.level]=(mid,self.responses[self.level][1])

    def adjust(self,runtime,io,target,now,camera):
        actor=runtime.actor
        frame=runtime.frame
        seq=runtime.world.sequence
        angle=camera.get('frustumAngle')
        # An asynchronous change of subject can run in the very frame
        # which already sent Shift. The pre-toggle camera is then stale.
        acquisition=runtime.acquisition
        if (isinstance(getattr(acquisition,'zoom',None),dict)
                and not acquisition.reconcile_view(camera,runtime.clock(),seq)):
            return True
        if self.can_home(angle):
            if self.last_check==seq or runtime._operator_helm_only or runtime.input_handoff:return True
            actor.set_release_blocker('lens','unknown remembered magnification')
            runtime.exchange.pending=None
            runtime.acquisition.reset()
            runtime.mode=None
            io.scope_notch(1,seq,target.entity_id,angle)
            self.last_check=seq
            self.pending=(None,0,now,seq)
            self.armed_at=now
            runtime.events.append(dict(kind='scope_memory_check',angle=angle,source_frame=seq))
            return True
        if self.pending or self.level is None or not same(self.fov[self.level],camera.get('frustumAngle')):
            return True
        if not self.opened or self.disabled or self.last_check==seq:return False
        self.last_check=seq
        desired=self.prepare(runtime,target,camera)
        geometry=self.geometry
        if (desired==self.level or actor.pending or actor.candidate or
            runtime.input_handoff or runtime._operator_helm_only or runtime._waiting_for_new_lease):
            return False
        # Protect a firing opportunity which already fits. Do not add
        # a second hold when the client acknowledges the first detent.
        if self.proof and desired<self.level and (actor.moving or getattr(actor,'_staged',None)):
            return False
        direction=self.level-desired
        keyboard=getattr(getattr(runtime,'training_gate',None),'battle_keys',None)
        if abs(direction)>1 and (desired not in self.fov or keyboard):
            direction=1 if direction>0 else -1
        next_level=self.level-direction
        if not 0<=next_level<=2:return False
        # No outstanding aim, shot, projected target or delayed click
        # from the previous focal length may survive this request.
        actor.set_release_blocker('lens','awaiting post-step projection')
        runtime.exchange.pending=None
        runtime.acquisition.reset()
        runtime._scope_gap=None
        runtime.mode=None
        self.proof=None
        self.stroke=self.marker=None
        io.scope_notch(direction,seq,target.entity_id,self.fov[self.level])
        self.pending=(self.level,next_level,now,seq)
        self.armed_at=now
        runtime.events.append(dict(kind='scope_step_requested',source_frame=seq,episode=self.episode,
            target=target.entity_id,previous=self.level,next=next_level,desired=desired,
            angle=self.fov[self.level],estimate=geometry,
            wide_plan=self.preview[1] if self.preview and self.preview[0][1]==target.entity_id else None,
            contrast=self.trial))
        return True
