"""Own ship-launched depth charges on co-op passes. No lock, torpedo or gun input."""
from dataclasses import dataclass
from functools import lru_cache
from math import ceil
import json

from .consumable_keys import command_peers, observed_control, DEPTH_COMMAND
from .fleet_motion import catalogue, hull_capsule
from .fleet_weapons import BUILD, ROOT, own_id
from .knife_geometry import XY, centre, difference, intercept, unit
from .knife_policy import Order
from .ship_identity import KNIFE_SHIPS
from .world_state import number


@dataclass(frozen=True)
class Battery:
    parameter: int
    ammo: int
    packs: int
    reload: float
    pulses: int
    spacing: float
    mounts: int
    throw_native: float
    fuse: float
    fuse_error: float
    splash_native: float

    def budget(self, seconds):
        return self.packs + ceil(seconds/self.reload)


@lru_cache(maxsize=8)
def depth_battery(parameter):
    if parameter not in KNIFE_SHIPS:
        return None
    data=json.loads((ROOT/'assets/fleet/knife-depth.json').read_bytes())
    if (data['schema']!=1 or data['build']!=BUILD
            or data['source_sha256']!=catalogue()['source_sha256']):
        raise ValueError('depth charge source changed')
    row=data['ships'].get(str(parameter))
    if not row:
        return None
    battery=Battery(**row)
    if (battery.parameter!=parameter or not all(number(v) and v>0 for v in row.values())
            or not 1<=battery.pulses<=12 or not 1<=battery.packs<=4
            or not battery.fuse_error<battery.fuse or battery.throw_native>=battery.splash_native):
        raise ValueError('invalid depth charge battery')
    return battery


def equipped_for_coop(parameter,binding):
    if (not isinstance(binding,dict) or binding.get('battleType')!='CooperativeBattle'
            or binding.get('battleTypeGameParamsId')!=0 or binding.get('isReplayPlaying') is not False):
        return None
    return depth_battery(parameter)


def _weapon(frame):
    """The two type-5 UI rows use the common weapon/gun states, not a consumable enum."""
    g=(frame.get('components') or {}).get('global') or {}
    def one(kind):
        rows=g.get(kind)
        if not isinstance(rows,list):
            return None
        candidates=[r for r in rows if isinstance(r,dict) and isinstance(r.get('data'),dict)
                    and r['data'].get('type')==5]
        if len(candidates)==1 and type(candidates[0].get('entity_id')) is int:
            return candidates[0]
    slot,tube=one('weapon'),one('gun')
    if not slot or not tube:
        return None
    a,b=slot['data'],tube['data']
    if (b.get('id')!=5 or b.get('index')!=0 or type(b.get('status')) is not int or b['status']!=0
            or type(a.get('state')) is not int or type(b.get('state')) is not int or a['state']!=b['state']):
        return None
    return a,(slot['entity_id'],tube['entity_id'])


def ready_key(frame,battery):
    pair=_weapon(frame)
    if not pair or own_id(frame)!=battery.parameter:
        return None
    row,ids=pair
    if row['state']!=1 or row.get('cmd_name')!=DEPTH_COMMAND:
        return None
    peers=command_peers(frame)
    if not any(p is row for p in peers):
        return None
    command,_=observed_control(row,peers,depth=True,frame=frame)
    return dict(command,weapon=ids[0],mount=ids[1],ammo=battery.ammo) if command else None


@dataclass(frozen=True)
class Contact:
    uid: int
    parameter: int
    position: XY
    velocity: XY | None


def submarines(world,frame):
    """Require the public visible-ship identity and a matching current map fix."""
    home=next((s for s in world.ships if s.own),None)
    if (not home or not home.alive or home.entity_id!=world.own_id or
            (frame.get('own_ship') or {}).get('uiId')!=world.own_id or
            not number(world.native_unit_km) or abs(world.native_unit_km-.03)>.0001):
        return
    rows={v.get('uiId'):v for v in frame.get('visible_ships') or () if isinstance(v,dict)}
    w,h=world.map_width_km,world.map_height_km
    for ship in world.ships:
        row=rows.get(ship.entity_id)
        if (not row or ship.own or ship.kind!='Submarine' or ship.team_id==home.team_id or
                not ship.alive or not ship.map_xy or not ship.hp or ship.hp<=0 or
                row.get('teamId')!=ship.team_id or row.get('alive') not in (1,True)
                or row.get('subtype')!='Submarine' or type(ship.parameter_id) is not int or
                (row.get('parameter_binding') or {}).get('parameter_id')!=ship.parameter_id):
            continue
        p=XY(ship.map_xy[0]*w,(1.-ship.map_xy[1])*h)
        if not 0<p.x<w or not 0<p.north<h:
            continue
        velocity=None
        if ship.map_velocity_xy:
            v=XY(ship.map_velocity_xy[0]*w,-ship.map_velocity_xy[1]*h)
            if v.norm()<=.22:
                velocity=v
        yield Contact(ship.entity_id,ship.parameter_id,p,velocity)


def drop_gap(battery,sub,world,motion,control,model,water,now):
    """Compare the moving drop train with the forecast at each explosion.

    The blast radius is an outer bound, not a promise of damage. Keep
    allowance for the throw, fuse variation and motion during key delivery.
    The game does not require a selected weapon or a surface target lock.
    """
    age=now-world.game_clock
    if not 0<=age<=.75 or sub.velocity is None or water is None:
        return None
    delta=sub.position-centre(motion)
    radius=battery.splash_native*world.native_unit_km
    if delta.norm()>radius or not water.clear(centre(motion),sub.position,.018):
        return None
    uncertainty=battery.throw_native*world.native_unit_km+sub.velocity.norm()*battery.fuse_error
    gaps=[]
    state,elapsed=motion,0.
    for i in range(battery.pulses):
        t=age+.08+i*battery.spacing
        while t-elapsed>1.e-9:
            step=min(.5,t-elapsed)
            state=model.advance(state,control,step)
            elapsed+=step
        point=centre(state)
        impact=sub.position+sub.velocity*(t+battery.fuse)
        if not water.clear(point,impact,.018):
            continue
        gaps.append((impact-point).norm())
    if gaps and min(gaps)+uncertainty<=radius:
        return min(gaps)
    return None


class DepthPass:
    def __init__(self,battery):
        self.battery=battery
        self.last=None
        self.pending=None

    def receipt(self,world,frame):
        """A held ready flag is not an acknowledgment or a second charge."""
        pending=self.pending
        if not pending:
            return None
        ids,uid,pressed,acked=pending
        pair=_weapon(frame)
        if not pair or pair[1]!=ids or own_id(frame)!=self.battery.parameter:
            return None
        state=pair[0]['state']
        if not acked and state in (2,3):
            self.pending=(ids,uid,pressed,True)
            return dict(kind='depth_charge_ack',submarine=uid,state=state,
                        delay=round(world.game_clock-pressed,3),observed_damage=False)
        if (acked and state==1 and world.game_clock-pressed>=self.battery.pulses*self.battery.spacing):
            self.pending=None
        return None

    def _route(self,sub,here,heading,water,speed,turn_radius,turn_time,native_unit_km):
        # Pass alongside even a surfaced boat. Keep the standard traffic
        # clearance and favour either reachable bank over a turn through it.
        v=sub.velocity or XY(0.,0.)
        radius=sum(hull_capsule(self.battery.parameter))
        reach=radius+sum(hull_capsule(sub.parameter))+.17
        dt=intercept(sub.position-here,v,speed,reach)
        if dt is None:
            return None
        # Pass to one side of the boat *at release*. Adding the whole
        # safety offset to its detonation position as well can put the
        # intended track between us and a crossing submarine.
        look=min(16.,dt)
        lead=sub.position+v*look
        if not water.clear(sub.position,lead,.018):
            # Near a headland a linear extrapolation can run through
            # land. Keep the last reachable fix for routing only. The
            # actual release check never clips a predicted explosion.
            low,high=0.,look
            for _ in range(6):
                mid=(low+high)*.5
                if water.clear(sub.position,sub.position+v*mid,.018):
                    low=mid
                else:
                    high=mid
            lead=sub.position+v*low
        rel=lead-here
        if rel.norm()<.01 or not water.clear(sub.position,lead,.018):
            return None
        candidates=[]
        axis=rel.bearing()
        if self.last and self.last[0]==(sub.uid,sub.parameter):
            axis=self.last[1]
        for side in (-1,1):
            point=lead+unit(axis+90.)*(reach*side)
            delta=point-here
            if delta.norm()<.05:
                continue
            turn=difference(delta.bearing(),heading)
            path=water.route_length(here,point,radius,turn_radius,water.width+water.height)
            if path is None:
                continue
            seconds,progress=turn_time(1 if turn>0. else -1,abs(turn))
            eta=seconds+max(0.,path-progress)/speed
            # A lateral crossing towards our dropped train scores above
            # the near bank when that bank is moving out of blast reach.
            # Compare lateral error only. Along-track error can be paid
            # by releasing sooner/later during the same pass.
            normal=unit(axis+90.)
            cross=abs(reach*side-v.dot(normal)*self.battery.fuse)
            blast=(self.battery.splash_native-self.battery.throw_native)*native_unit_km
            loss=cross/speed+max(0.,cross-blast)/max(.01,v.norm())
            if self.last and self.last[0]==(sub.uid,sub.parameter) and self.last[2]==side:
                loss-=.5
            candidates.append((eta+loss,eta,side,point,axis))
        return min(candidates)[1:] if candidates else None

    def plan(self,world,frame,motion,control,model,water,surface_eta,turn_time):
        """A passing attack can coexist with a more urgent surface intercept."""
        now=world.game_clock
        if self.pending:
            self.last=None
            return None,dict(state='await_ready_transition',submarine=self.pending[1])
        visible=list(submarines(world,frame))
        if not visible and not self.last:
            return None,None
        key=ready_key(frame,self.battery)
        if not key:
            self.last=None
            return None,dict(state='no_verified_ready_key')
        here=centre(motion)
        ship_speed=model.parameters.propulsion.max_forward*model.parameters.km_per_second_per_knot
        turn_radius=model.parameters.turning_radius_km
        candidates=[]
        for sub in visible:
            gap=drop_gap(self.battery,sub,world,motion,control,model,water,now)
            if gap is not None:
                self.last=None
                return None,dict(state='drop',submarine=sub.uid,parameter=sub.parameter,
                                 binding=key,miss_km=round(gap,4),source=world.sequence)
            dist=(sub.position-here).norm()
            if dist/ship_speed>surface_eta and dist>2.*turn_radius:
                continue
            route=self._route(sub,here,motion.heading_deg,water,ship_speed,turn_radius,turn_time,
                              world.native_unit_km)
            if route:
                eta,side,aim,axis=route
                candidates.append((eta,sub.uid,side,aim,axis,sub.parameter))
        best=min(candidates,default=None)
        if best and best[0]+self.battery.fuse<surface_eta:
            eta,uid,side,aim,axis,pid=best
            self.last=((uid,pid),axis,side,aim,now+turn_radius/ship_speed)
            return (Order('search',None,None,aim,'depth_charge_pass'),
                    dict(state='approach',submarine=uid,eta=round(eta,2),bank=side))
        if self.last:
            (uid,pid),axis,side,aim,until=self.last
            # The public roster of visible ships omits a diving sub entirely.
            # Absence is not a confirmed sinking, nor permission to drop.
            team=next((s.team_id for s in world.ships if s.own and s.alive),None)
            retired=team is None or any(
                s.entity_id==uid and (not s.alive or s.hp==0 or s.parameter_id!=pid
                                      or s.kind!='Submarine' or s.team_id==team) for s in world.ships)
            if (not retired and all(s.uid!=uid for s in visible) and now<until
                    and (aim-here).dot(unit(motion.heading_deg))>0.
                    and until-now+self.battery.fuse<surface_eta):
                return (Order('search',None,None,aim,'depth_contact_gap'),
                        dict(state='coast_to_last_fix',submarine=uid))
        self.last=None
        return None,None
