"""Keep the active combat target near the view center using UI projections.

Tracking is not a ballistic firing solution and never authorizes weapon release.
"""
from math import atan2,degrees,hypot
from .world_state import component_rows

class FireControlView:
    def __init__(self):
        self.last_sent=None;self.next_update=0;self.failed_steps=0;self.status='no_target'

    def propose(self,world,frame,target_id,now,*,reservation=None):
        own=next(s for s in world.ships if s.own)
        target=next((s for s in world.ships if s.entity_id==target_id and s.alive and s.team_id!=own.team_id),None)
        if target is None:self.status='no_visible_target';self.last_sent=None;return None
        if (reservation is not None and reservation.get('purpose')=='main_aim' and
            reservation.get('context')==world.source_session+'/'+str(world.battle_serial) and
            reservation.get('source_frame')==world.sequence and reservation.get('target_id')==target_id and
            reservation.get('issued_at',float('inf'))<=world.game_clock<=reservation.get('expires_at',float('-inf'))):
            # A locked weapon's lead/height offset belongs to its aim controller.
            # Recentring the ship marker here would erase that offset.
            self.status='reserved_for_main_aim';self.last_sent=None;self.failed_steps=0
            return None
        cameras=component_rows(frame,'camera');stages=component_rows(frame,'stage')
        if len(cameras)!=1 or len(stages)!=1:return None
        camera=cameras[0];stage=stages[0]
        if camera.get('isTactical') or camera.get('isAnimating') or camera.get('observing'):
            self.status='camera_mode_unavailable';return None
        width,height=stage.get('width'),stage.get('height')
        if not width or not height:return None
        if target.screen_xy is not None:
            # Wide-view attention region. A future fire solution can take over
            # the mouse explicitly; this tolerance is not an aiming tolerance.
            ex=target.screen_xy[0]-width*.5;ey=target.screen_xy[1]-height*.48
            error=hypot(ex,ey);mode='projection'
            dx=0 if abs(ex)<width*.04 else max(-60,min(60,round(ex/2)))
            dy=0 if abs(ey)<height*.035 else max(-60,min(60,round(ey/2)))
        else:
            screen=frame.get('components',{}).get('visible_entities',{}).get(str(target_id),{}).get('screenPosition',{})
            yaw=camera.get('yaw')
            if screen.get('behindCamera') is not True or not isinstance(yaw,(int,float)) or not target.map_xy or not own.map_xy or not world.map_width_km:return None
            bearing=degrees(atan2((target.map_xy[0]-own.map_xy[0])*world.map_width_km,
                                  (own.map_xy[1]-target.map_xy[1])*world.map_height_km))
            ex=(bearing-degrees(yaw)+180)%360-180;error=abs(ex);mode='bearing'
            dx=60 if ex>0 else -60;dy=0
        if self.last_sent and world.sequence>self.last_sent['sequence']:
            old=self.last_sent
            if old['target_id']==target_id and old['mode']==mode:
                self.failed_steps=self.failed_steps+1 if error>old['error']+5 else 0
            else:self.failed_steps=0
            self.last_sent=None
        if self.failed_steps>=3:
            self.status='tracking_not_converging';self.next_update=now+2;self.failed_steps=0;return None
        if dx==dy==0:self.status='target_in_attention_region';return None
        self.status='tracking_target'
        if now<self.next_update:return None
        return {'kind':'camera_track','target_id':target_id,'delta':[dx,dy],
                'error':error,'mode':mode,'reason':'keep combat target and surroundings in view',
                'weapon_release_authorized':False}

    def submitted(self,action,world,now):
        self.last_sent={'target_id':action['target_id'],'sequence':world.sequence,'mode':action['mode'],'error':action['error']}
        self.next_update=now+.5
