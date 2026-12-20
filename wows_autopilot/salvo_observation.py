"""Read-only, current-battle evidence for the tactical planner.

Only the live plain packet stream is read. A loaded enemy turret is the
default. Neither a team's shell ribbon nor a missed observation starts a
reload timer. The stream can be absent or delayed; that is not a task error.
"""
from collections import deque
from functools import lru_cache
import json
import math
from pathlib import Path
import struct

from .live_replay_stream import LiveReplayTail

BUILD = '13699633'
SHELL = struct.Struct('<8fHH3f')
# Measured against the game clock of the 13699633 Estuary observation.
FLIGHT_SCALE = 2.7754324584386656
MAX_LAG_S = 1.5
MAX_ROUNDS = 256


@lru_cache(maxsize=1)
def shell_catalog():
    catalog = json.loads((Path(__file__).resolve().parents[1]/'assets/fleet/incoming-arcs.json').read_bytes())
    if catalog.get('build') != BUILD or catalog.get('schema') != 1:
        raise ValueError('incompatible incoming ammunition')
    return catalog['ships']


def decode_groups(payload):
    """One receiveArtilleryShots call. Reject a truncated call as a unit."""
    if len(payload)<13 or struct.unpack_from('<I',payload,8)[0]!=len(payload)-12:
        raise ValueError('shell payload length')
    pos=13
    groups=[]
    for _ in range(payload[12]):
        ammo,source,group,count=struct.unpack_from('<IIiB',payload,pos)
        pos+=13
        if count==255:
            count=int.from_bytes(payload[pos:pos+3],'little')
            pos+=3
        if not 0<count<=64 or pos+SHELL.size*count>len(payload):
            raise ValueError('shell group size')
        rounds=[]
        for _ in range(count):
            x,y,z,pitch,speed,tx,ty,tz,sid,barrel,ttl,_,_=SHELL.unpack_from(payload,pos)
            pos+=SHELL.size
            if (not all(math.isfinite(v) and abs(v)<1e4 for v in (x,y,z,pitch,speed,tx,ty,tz,ttl))
                    or not 0<ttl<=120 or not 100<speed<2000):
                raise ValueError('invalid shell coordinates')
            rounds.append((sid,barrel,x,z,tx,ty,tz,ttl/FLIGHT_SCALE))
        groups.append((source,ammo,group,rounds))
    if pos!=len(payload):
        raise ValueError('shell group trailing data')
    return groups


def decode_ends(payload):
    if len(payload)<13 or struct.unpack_from('<I',payload,8)[0]!=len(payload)-12:
        raise ValueError('terminal payload length')
    ids=[]
    pos=13
    for _ in range(payload[12]):
        source,_,count=struct.unpack_from('<IBB',payload,pos)
        pos+=6
        for _ in range(count):
            sid,extra=struct.unpack_from('<HB',payload,pos+12)
            pos+=15+29*extra
            ids.append((source,sid))
    if pos!=len(payload):
        raise ValueError('terminal trailing data')
    return ids


def battery(fact):
    """Do not claim a full salvo where the installed layout is ambiguous."""
    mounts=[row['mounts'] for row in fact['batteries']['artillery'] if row.get('mounts')]
    counts={len(row) for row in mounts}
    if len(counts)!=1 or not 1<=len(mounts[0])<=16:
        return None
    reloads=[m.get('reload_s') for row in mounts for m in row]
    if not all(type(v) in (int,float) and 3<=v<=120 for v in reloads):
        return None
    return len(mounts[0]),min(reloads)


class SalvoObserver:
    def __init__(self,path,catalog):
        self.path=Path(path)
        self.catalog=catalog
        self.context=None
        self.reset()

    def reset(self):
        self.tail=None
        self.errors=0
        self.last_sequence=None
        self.invalidate()

    def invalidate(self):
        # Lose the fire evidence with its alignment, without seeking back
        # through the file or skipping a new battle's first valid pose.
        self.alignment=deque(maxlen=30)
        self.last_pose=None
        self.last_clock=None
        self.turrets={}
        self.airborne={}
        self.masks={}

    def observe(self,world,frame):
        try:
            own=next((s for s in world.ships if s.own and s.alive),None)
            vehicle=own.replicated_entity_id if own else None
            unit=world.native_unit_km
            if (not vehicle or not own.native_xz or len(own.native_xz)!=2
                    or not all(math.isfinite(v) for v in own.native_xz)
                    or not unit or not math.isfinite(unit) or abs(unit-.03)>1e-6 or not math.isfinite(world.game_clock)
                    or not 0<=world.age_seconds<=.75 or str(frame.get('build',BUILD))!=BUILD):
                self.invalidate()
                return {'state':'unbound'}
            context=(world.source_session,world.battle_serial,vehicle)
            if context!=self.context:
                self.reset()
                self.context=context
            if self.last_sequence is not None and world.sequence<=self.last_sequence:
                return {'state':'out_of_order'}
            self.last_sequence=world.sequence
            if self.tail is None:
                self.tail=LiveReplayTail(self.path,max_read_bytes=256*1024)
            result=self.tail.poll()
            if not result['caught_up_to_observed_file']:
                self.invalidate()
                return {'state':'catching_up'}
            enemies={}
            for ship in world.ships:
                if (ship.team_id==own.team_id or not ship.alive or ship.kind!='Battleship'
                        or not ship.replicated_entity_id or not ship.map_xy or not ship.parameter_id):
                    continue
                fact=self.catalog.get(str(ship.parameter_id))
                armament=battery(fact) if fact and fact.get('kind')=='Battleship' else None
                if armament:
                    if ship.replicated_entity_id in enemies:
                        raise ValueError('ambiguous vehicle binding')
                    enemies[ship.replicated_entity_id]=(str(ship.entity_id),ship.parameter_id,*armament)
            return self.review(result['packets'],world.game_clock,world.age_seconds,vehicle,
                               own.native_xz,enemies,unit)
        except (OSError,ValueError,TypeError,KeyError,IndexError,struct.error,OverflowError) as exc:
            self.reset()
            return {'state':'unavailable','reason':type(exc).__name__}

    def review(self,packets,now,age,vehicle,position,enemies,unit=.03):
        # Match the actual local vehicle ID AND recent positions. Never infer
        # an epoch from file creation time or from an unrelated session.
        current=now+age
        if packets:
            latest=packets[-1].clock
            if self.alignment and (current-min(self.alignment)-self.last_clock>MAX_LAG_S or
                                   current-min(self.alignment)<self.last_clock-.25):
                self.invalidate()
            if self.last_clock is not None and latest<self.last_clock-.25:
                self.reset()
                return {'state':'clock_reset'}
            for item in packets:
                if item.kind==44 and len(item.payload)==32:
                    e,parent,x,_,n=struct.unpack_from('<IIfff',item.payload)
                    if e==vehicle and not parent and math.isfinite(x) and math.isfinite(n):
                        self.last_pose=item.clock,x,n
            if not self.last_pose or not 0<=latest-self.last_pose[0]<=MAX_LAG_S:
                self.invalidate()
                return {'state':'waiting_vehicle'}
            if math.dist(position,self.last_pose[1:])*unit>.25:
                self.invalidate()
                return {'state':'position_mismatch'}
            if self.last_clock!=latest:
                self.alignment.append(current-latest)
            self.last_clock=latest
        if len(self.alignment)<2:
            return {'state':'synchronizing'}
        # The minimum arrival delay excludes time the game spent buffering.
        # This remains a local estimate, never an exact server timestamp.
        clock=current-min(self.alignment)
        lag=clock-self.last_clock
        if not 0<=lag<=MAX_LAG_S:
            self.invalidate()
            return {'state':'stale','lag':round(lag,3)}
        for item in packets:
            if item.kind!=8 or len(item.payload)<12 or not -.01<=clock-item.clock<=MAX_LAG_S:
                continue
            src,method,size=struct.unpack_from('<III',item.payload)
            if method==30 and size==5 and len(item.payload)==17 and item.payload[12]==0 and src in enemies:
                mask=struct.unpack_from('<I',item.payload,13)[0]
                for mount in range(enemies[src][2]):
                    if mask&(1<<mount):
                        self.masks[src,mount]=item.clock
            if method not in (127,131):
                continue
            try:
                if method==131:
                    for key in decode_ends(item.payload):
                        self.airborne.pop(key,None)
                    continue
                for source,ammo,group,rounds in decode_groups(item.payload):
                    enemy=enemies.get(source)
                    if not enemy or str(ammo) not in shell_catalog().get(str(enemy[1]),{}):
                        continue
                    uid,parameter,count,base=enemy
                    for sid,gun,x,n,tx,ty,tn,ttl in rounds:
                        # Low five bits are the mount, upper bits the barrel.
                        # Late replicated projectiles can have the marker
                        # 0x7fff. They give direction but no mount evidence.
                        mount=gun&31
                        if gun!=32767 and gun>>5<8 and mount<count:
                            fire=self.masks.get((source,mount))
                            if fire is None or not 0<=item.clock-fire<=.75:
                                fire=item.clock-.75
                            key=(source,parameter,mount)
                            prior=self.turrets.get(key)
                            if prior is None or fire-prior[0]>2:
                                interval=min(base,prior[1],fire-prior[0]) if prior else base
                                self.turrets[key]=(fire,interval)
                        key=(source,sid)
                        length=math.hypot(tx-x,tn-n)
                        if (key not in self.airborne and length>1 and len(self.airborne)<MAX_ROUNDS
                                and math.hypot(tx-position[0],tn-position[1])*unit<=.9+.16*ttl):
                            self.airborne[key]=(item.clock+ttl,uid,group,tx*unit,tn*unit,
                                               (tx-x)/length,(tn-n)/length,ty*unit*1000,ammo,length*unit)
            except (ValueError,struct.error):
                self.errors+=1
        shots=[]
        for key,(arrival,uid,group,x,n,ux,un,y,ammo,travel) in list(self.airborne.items()):
            left=arrival-clock
            if left<=0:
                del self.airborne[key]
            elif left<=18:
                shots.append(dict(source=uid,group=group,eta=round(left,3),x=x,n=n,ux=ux,un=un,
                                  heightM=y,ammo=ammo,travelKm=travel))
        sources=[]
        for source,(uid,parameter,count,base) in enemies.items():
            bank=[]
            for mount in range(count):
                shot=self.turrets.get((source,parameter,mount))
                if shot and 0<=clock-shot[0]<base:
                    bank.append(dict(index=mount,age=round(clock-shot[0],3),interval=shot[1]))
            if bank:
                sources.append(dict(id=uid,parameterId=parameter,mounts=count,baseReload=base,fired=bank))
        # Anchor shell endpoints to this same telemetry frame. The map's
        # tactical origin may differ from the client's native space origin.
        return dict(state='observed',lag=round(lag,3),clock=now,sources=sources,
                    nativeOwnKm=[position[0]*unit,position[1]*unit],
                    shells=shots,malformed=self.errors)
