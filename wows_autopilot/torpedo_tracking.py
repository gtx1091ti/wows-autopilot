"""Short tracks for currently visible hostile torpedoes, in arena kilometres."""
from collections import deque
from math import hypot
from .world_state import number,vector,own_navigation_position

class TorpedoTracker:
    """Hostile torpedoes by default; ``own=True`` tracks the torpedoes our own hull launched
    (ownerId is our vehicle id), for the in-flight salvo rule (user 2026-12-13)."""
    def __init__(self,own=False):self.context=None;self.history={};self.own=own

    def update(self,world,frame,width,height):
        key=(world.source_session,world.battle_serial,world.map_name,frame.get('game_version'))
        if key!=self.context:self.context=key;self.history.clear()
        own=next(s for s in world.ships if s.own);unit=world.native_unit_km
        if not unit or own.native_xz is None or own.map_xy is None:self.history.clear();return []
        own_x,own_n,_=own_navigation_position(world,own,width,height)
        visible=set();result=[]
        for raw in frame.get('visible_torpedoes',[]):
            team=raw.get('ownerTeamId');identity=(raw.get('uiId'),raw.get('shotId'))
            position=vector(raw.get('position'),('x','z'))
            if self.own:
                vehicle=((frame.get('own_ship') or {}).get('status') or {}).get('vehicle_id')
                if type(vehicle) is not int or raw.get('ownerId')!=vehicle or position is None or any(type(v) is not int for v in identity):continue
            elif type(team) is not int or team==own.team_id or position is None or any(type(v) is not int for v in identity):continue
            if identity in visible:raise ValueError('duplicate visible torpedo identity')
            visible.add(identity)
            x=own_x+(position[0]-own.native_xz[0])*unit
            north=own_n+(position[1]-own.native_xz[1])*unit
            track=self.history.setdefault(identity,deque());clock=world.game_clock
            if track:
                dt=clock-track[-1][0]
                if not 0<dt<=2 or hypot(x-track[-1][1],north-track[-1][2])>.4*dt+.05:track.clear()
            track.append((clock,x,north))
            while len(track)>2 and clock-track[1][0]>=1.5:track.popleft()
            vx=vn=None;error=.05
            if len(track)>=2:
                mean_t=sum(r[0] for r in track)/len(track);mean_x=sum(r[1] for r in track)/len(track);mean_n=sum(r[2] for r in track)/len(track)
                denominator=sum((r[0]-mean_t)**2 for r in track)
                vx=sum((r[0]-mean_t)*(r[1]-mean_x) for r in track)/denominator
                vn=sum((r[0]-mean_t)*(r[2]-mean_n) for r in track)/denominator
                error+=max(hypot(r[1]-mean_x-vx*(r[0]-mean_t),r[2]-mean_n-vn*(r[0]-mean_t)) for r in track)
            result.append({'id':list(identity),'x':x,'north':north,'vx':vx,'vn':vn,'type':raw.get('type'),
                           'uncertainty_km':error,'observations':len(track),'velocity_known':vx is not None})
        self.history={i:t for i,t in self.history.items() if i in visible}
        return result
