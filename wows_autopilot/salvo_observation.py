"""Read-only, current-battle evidence for the tactical planner.

Only the live plain packet stream is read. A loaded enemy turret is the
default. Neither a team's shell ribbon nor a missed observation starts a
reload timer. The stream can be absent or delayed; that is not a task error.
"""
from .client_data import profile as client_profile
from collections import deque
from functools import lru_cache
import json
import math
from pathlib import Path
import struct

from .live_replay_stream import LiveReplayTail
from .artillery_packets import Round, UNKNOWN_BARREL, gun_event, aim_estimate
from .enemy_battery import profiles
from .ship_identity import GUNBOATS
from .shell_path import ShellPath, TIME_SCALE
from .world_state import component_rows

BUILD = client_profile.build()
SHELL = struct.Struct('<8fHH3f')
# Measured against the game clock of the 13699633 Estuary observation.
FLIGHT_SCALE = 2.7754324584386656
MAX_LAG_S = 1.5
MAX_ROUNDS = 256


@lru_cache(maxsize=512)
def main_ammo(parameter):
    """Light ships have no BB pressure envelope. Verify their own main mounts instead."""
    entry=profiles()['ships'].get(str(parameter),{})
    if entry.get('kind') not in ('Cruiser','Destroyer'):
        return frozenset()
    guns=set()
    other=set()
    for group in entry.get('groups',()):
        pool=guns if group['role']=='main' else other
        for mount in group['mounts']:
            pool.update(mount['ammo'])
    return frozenset(guns-other)


@lru_cache(maxsize=1)
def shell_catalog():
    catalog = json.loads(client_profile.fleet_asset('incoming-arcs.json').read_bytes())
    if catalog.get('build') != BUILD or catalog.get('schema') != 1:
        raise ValueError('incompatible incoming ammunition')
    return catalog['ships']


def decode_groups(payload, *, include_launch=False):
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
            x,y,z,pitch,speed,tx,ty,tz,sid,barrel,ttl,base,distance=SHELL.unpack_from(payload,pos)
            pos+=SHELL.size
            if (not all(math.isfinite(v) and abs(v)<1e4 for v in (x,y,z,pitch,speed,tx,ty,tz,ttl))
                    or not 0<ttl<=120 or not 100<speed<2000):
                raise ValueError('invalid shell coordinates')
            row=(sid,barrel,x,z,tx,ty,tz,ttl/FLIGHT_SCALE)
            rounds.append(row+((y,pitch,speed,ttl,base,distance),) if include_launch else row)
        groups.append((source,ammo,group,rounds))
    if pos!=len(payload):
        raise ValueError('shell group trailing data')
    return groups


def terminal_arc(shot):
    """A short, timed descending segment for the controller, calculated once at receipt.

    All offsets refer to the unmodified packet's reference point and TTL.
    Never extrapolate a late replica from an invented firing position.
    """
    try:
        ammo = profiles()['shells'].get(str(shot.ammo))
        if not ammo:
            return None
        path = ShellPath(shot, ammo)
        sea = path.sea
        slope = -math.tan(math.radians(sea.tangent_deg))
        if not (0 < sea.time_s <= 45 and 0 < slope < 4 and sea.horizontal_mps > 100):
            return None
        # Retain curvature and time-of-passage across the hull-height band.
        # Some close shots never climb above the bridge.
        hi = sea.distance_m
        lo = max(0.,hi-3000.)
        if path.at(max(lo,path.apex.distance_m)).height_m > 72:
            low, high = max(lo,path.apex.distance_m), hi
            for _ in range(12):
                mid = (low+high)*.5
                if path.at(mid).height_m>72:
                    low = mid
                else:
                    high = mid
            lo = low
        knots = []
        for i in range(9):
            p = path.at(lo+(hi-lo)*i/8 if i<8 else hi)
            knots.append([round(p.time_s-sea.time_s,6),round((p.distance_m-hi)/1000,7),round(p.height_m,3)])
        return dict(dt=round(sea.time_s-shot.server_left/FLIGHT_SCALE,6),
                    dk=round((hi-path.reference_distance)/1000,7),
                    ux=path.ux,un=path.uz,slope=slope,
                    horizontalKmS=sea.horizontal_mps*TIME_SCALE/1000,knots=knots)
    except (KeyError, TypeError, ArithmeticError, ValueError, OSError, IndexError):
        return None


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


@lru_cache(maxsize=512)
def light_layout(parameter):
    """An unambiguous visible gun index is required before reducing threat."""
    row=profiles()['ships'].get(str(parameter),{})
    if row.get('kind') not in ('Cruiser','Destroyer'):return ()
    groups=[g for g in row['groups'] if g['role']=='main']
    if len(groups)!=1 or not groups[0].get('indexed'):return ()
    mounts=groups[0]['mounts']
    if not 1<=len(mounts)<=16 or any(not 0<m['reload']<=120 for m in mounts):return ()
    return tuple(mounts)


@lru_cache(maxsize=512)
def indexed_main(parameter, count):
    """Only an unambiguous installed main battery can identify an unseen mount."""
    ship=profiles()['ships'].get(str(parameter)) or {}
    banks=[g for g in ship.get('groups',()) if g.get('role')=='main']
    if (len(banks)!=1 or not banks[0].get('indexed') or ship.get('kind')!='Battleship' or
            len(banks[0]['mounts'])!=count):
        return ()
    return tuple(banks[0]['mounts'])


@lru_cache(maxsize=128)
def anonymous_capabilities(parameters):
    """Set of possible AP main projectiles, never a shell-to-ship mapping."""
    paths={}
    for parameter in parameters:
        groups=profiles()['ships'].get(str(parameter),{}).get('groups',())
        groups=[g for g in groups if g.get('role')=='main']
        if len(groups)!=1:continue
        for i,mount in enumerate(indexed_main(parameter,len(groups[0]['mounts']))):
            for ammo in mount['ammo']:
                shell=profiles()['shells'].get(str(ammo)) or {}
                if shell.get('type')!='AP' or not shell.get('speed'):continue
                paths[ammo,i]=(shell['speed'],max(paths.get((ammo,i),(0,0))[1],mount['barrels']))
    return paths


def complete_allied_screen(frame,world,own):
    """Exclude every friendly owner before admitting any unattributed ray.

    Only the verified asymmetric roster size is currently supported for
    this extra evidence. A partial roster or reused id cannot establish
    ownership. Normal observations remain independent of this check.
    """
    roster=frame.get('roster_parameters')
    if not isinstance(roster,list) or len(roster)!=17:return None
    info=component_rows(frame,'battleInfo')
    if (len(info)!=1 or info[0].get('isReplayPlaying') is not False or
            info[0].get('battleTypeGameParamsId')!=4266503088):return None
    friendly={}
    teams=set()
    known=set()
    candidates=set()
    for row in roster:
        if not isinstance(row,dict):return None
        uid,team,binding=row.get('ui_id'),row.get('team_id'),row.get('binding')
        if (type(uid) is not int or uid<=0 or uid in known or type(team) is not int or
                not isinstance(binding,dict) or binding.get('ui_id')!=uid or
                binding.get('source')!='avatar.ship.ref.ship.id' or
                type(binding.get('parameter_id')) is not int):return None
        known.add(uid)
        teams.add(team)
        if team==own.team_id:friendly[uid]=binding['parameter_id']
        else:candidates.add(binding['parameter_id'])
    if len(teams)!=2 or len(friendly)!=5 or getattr(own,'entity_id',None) not in friendly:return None
    vehicles={}
    for ship in world.ships:
        uid=ship.entity_id
        if uid not in friendly:
            if ship.team_id==own.team_id:return None
            continue
        vid=ship.replicated_entity_id
        if (ship.team_id!=own.team_id or ship.parameter_id!=friendly[uid] or uid in vehicles or
                type(vid) is not int or vid<=0 or vid in vehicles.values()):return None
        vehicles[uid]=vid
    if set(vehicles)!=set(friendly):return None
    return anonymous_capabilities(tuple(sorted(candidates)))


def unassigned_ray(stamp,source,ammo,group,row,unit,capabilities):
    """A measured projectile only. No firing ship, pose, turret or timer."""
    sid,gun,x,n,tx,ty,tn,ttl,launch=row
    if source<=0 or group<0 or gun==UNKNOWN_BARREL or not capabilities:return None
    spec=capabilities.get((ammo,gun&31))
    y,pitch,speed,left,base_height,dist=launch
    if (not spec or gun>>5>=spec[1] or abs(speed-spec[0])>.1 or
            not math.isfinite(dist) or not math.isfinite(base_height) or dist<=0):return None
    length=math.hypot(tx-x,tn-n)
    if length<=1:return None
    arc=terminal_arc(Round(stamp,source,ammo,group,sid,gun,(x*30,y*30,n*30),
                           (tx*30,ty*30,tn*30),pitch,speed,left,base_height*30,dist*30))
    if not arc:return None
    return dict(source='incoming/'+str(source),sourceVisible=False,sourceVehicle=source,
                confirmedLate=False,defenseOnly=True,light=False,shotId=sid,group=group,
                x=tx*unit,n=tn*unit,ux=(tx-x)/length,un=(tn-n)/length,heightM=ty*unit*1000,
                ammo=ammo,travelKm=length*unit,terminal=arc)


class SalvoObserver:
    def __init__(self,path,catalog):
        self.path=Path(path)
        self.catalog=catalog
        self.context=None
        self.reset()

    def reset(self):
        self.tail=None
        self.delivery=None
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
        self.open_water=False
        self.airborne={}
        self.identified={}
        self.masks={}
        self.aim={}
        self.orientations={}
        self.unbound={}
        self.defense_rays={}
        self.unseen_mounts={}
        self.distant_groups={}
        self.friendly=set()
        self.reassigned=set()
        self._review_pending=()

    def observe(self,world,frame):
        # A separate diagnostic subscriber can borrow this immutable tuple
        # for one frame. Never put raw packets into the planner's request.
        self.delivery=None
        try:
            own=next((s for s in world.ships if s.own and s.alive),None)
            vehicle=own.replicated_entity_id if own else None
            unit=world.native_unit_km
            if (not vehicle or own.team_id is None or not own.native_xz or len(own.native_xz)!=2
                    or not all(math.isfinite(v) for v in own.native_xz)
                    or not unit or not math.isfinite(unit) or abs(unit-.03)>1e-6 or not math.isfinite(world.game_clock)
                    or not 0<=world.age_seconds<=.75 or str(frame.get('build',BUILD))!=BUILD
                    or str(frame.get('game_version',BUILD)).split(',')[-1].strip()!=BUILD):
                self.invalidate()
                return {'state':'unbound'}
            context=(world.source_session,world.battle_serial,vehicle)
            if context!=self.context:
                self.reset()
                self.context=context
            if self.last_sequence is not None and world.sequence<=self.last_sequence:
                return {'state':'out_of_order'}
            self.last_sequence=world.sequence
            self.open_water=getattr(own,'parameter_id',None) in GUNBOATS
            if self.tail is None:
                self.tail=LiveReplayTail(self.path,max_read_bytes=256*1024)
            result=self.tail.poll()
            if not result['caught_up_to_observed_file']:
                self.invalidate()
                return {'state':'catching_up'}
            enemies={}
            # An enemy can disappear between firing and local packet delivery.
            # Keep the previously observed vehicle binding only, never a pose
            # or permission to aim at an object outside the visible set.
            occupied=set()
            for ship in world.ships:
                vid=ship.replicated_entity_id
                if vid:
                    if vid in occupied:
                        self.invalidate()
                        return {'state':'ambiguous_vehicle'}
                    occupied.add(vid)
                    known=self.identified.get(vid)
                    if ship.team_id==own.team_id:
                        self.friendly.add(vid)
                    if known and (str(ship.entity_id)!=known[0] or ship.team_id==own.team_id or
                                  ship.parameter_id and ship.parameter_id!=known[1]):
                        self.reassigned.add(vid)
                        self.airborne={k:v for k,v in self.airborne.items() if k[0]!=vid}
                    if known and (not ship.alive or ship.team_id is None or ship.team_id==own.team_id or
                                  str(ship.entity_id)!=known[0] or ship.parameter_id!=known[1]):
                        self.identified.pop(vid,None)
                        self.aim.pop(vid,None)
                        self.turrets={k:v for k,v in self.turrets.items() if k[0]!=vid}
                        self.masks={k:v for k,v in self.masks.items() if k[0]!=vid}
                if (ship.team_id is None or ship.team_id==own.team_id or not ship.alive or
                        ship.kind not in ('Battleship','Cruiser','Destroyer') or vid in self.friendly or
                        vid in self.reassigned or not vid or not ship.map_xy or not ship.parameter_id):
                    continue
                fact=self.catalog.get(str(ship.parameter_id))
                armament=battery(fact) if fact and fact.get('kind')=='Battleship' else None
                if armament:
                    enemies[ship.replicated_entity_id]=(str(ship.entity_id),ship.parameter_id,*armament)
                elif fact and fact.get('kind')==ship.kind and main_ammo(ship.parameter_id):
                    enemies[vid]=(str(ship.entity_id),ship.parameter_id,0,0)
            review=self.review(result['packets'],world.game_clock,world.age_seconds,vehicle,
                               own.native_xz,enemies,unit)
            if review['state']=='observed':
                if self.unbound and not self.reassigned:
                    capabilities=complete_allied_screen(frame,world,own)
                    if capabilities:
                        self._append_rays(review['shells'],capabilities,
                            world.game_clock+world.age_seconds-min(self.alignment),unit)
                burning=((frame.get('own_ship') or {}).get('status') or {}).get('burning')
                if type(burning) in (int,bool) and burning>=0:
                    review['ownBurning']=bool(burning)
            matching_build=str(frame.get('game_version',BUILD)).split(',')[-1].strip()==BUILD
            if not matching_build:
                self._review_pending=()
            elif review['state']=='observed':
                clock=world.game_clock+world.age_seconds-min(self.alignment)
                packets=self._review_pending+result['packets']
                self._review_pending=()
                self.delivery=(clock,packets,clock-self.last_clock)
            elif review['state']=='synchronizing' and self.last_pose and result['packets']:
                # Keep one bounded, position-matched batch for the audit and
                # for defensive rays once a distinct clock corroborates it.
                self._review_pending=result['packets']
            return review
        except (OSError,ValueError,TypeError,KeyError,IndexError,struct.error,OverflowError) as exc:
            self.reset()
            return {'state':'unavailable','reason':type(exc).__name__}

    def _append_rays(self,shots,capabilities,clock,unit):
        # A later binding moves the entry into airborne. Never emit it
        # twice. Recompute time remaining from the original packet, not
        # from the tick when the friend set became complete.
        for key,(stamp,ammo,group,row,recovered) in self.unbound.items():
            if len(shots)>=MAX_ROUNDS:break
            src=key[0]
            if (src in self.friendly or src in self.identified or src in self.reassigned or
                    key in self.airborne or (ammo,row[1]&31) not in capabilities):continue
            if key not in self.defense_rays:
                self.defense_rays[key]=unassigned_ray(stamp,src,ammo,group,row,unit,capabilities)
            ray=self.defense_rays[key]
            left=stamp+row[7]-clock
            if ray and 0<left<=18 and left+ray['terminal']['dt']>0:shots.append(dict(ray,eta=round(left,3)))

    def _distant_group(self, stamp, source, uid, parameter, count, ammo, group, row, unit):
        # The full precision stream near the controlled ship has its own
        # limits. Keep distant *observations* outside that queue. They
        # contribute neither timers nor extra projectiles to defence.
        sid,gun,_,_,tx,_,tn,ttl,launch=row
        if group<0 or gun==UNKNOWN_BARREL or not (0<ttl<=18 and launch[-1]>0):return
        layout=indexed_main(parameter,count) if count else light_layout(parameter)
        mount=gun&31
        if mount>=len(layout) or gun>>5>=layout[mount]['barrels'] or ammo not in layout[mount]['ammo']:return
        speed=(profiles()['shells'].get(str(ammo)) or {}).get('speed')
        if not speed or not math.isfinite(launch[2]) or abs(launch[2]-speed)>.1:return
        key=source,uid,parameter,ammo,group,mount,stamp
        if len(self.distant_groups)>=48 and key not in self.distant_groups:return
        shots=self.distant_groups.setdefault(key,{})
        if sid not in shots and len(shots)<layout[mount]['barrels']:
            shots[sid]=gun,tx*unit,tn*unit,ttl

    def _round(self, stamp, source, ammo, group, row, position, enemies, unit, late=False, recovered=False):
        sid,gun,x,n,tx,ty,tn,ttl,launch=row
        key=(source,sid)
        if key in self.airborne or source in self.friendly or source in self.reassigned:
            return
        near=math.hypot(tx-position[0],tn-position[1])*unit<=1.7+.16*ttl
        enemy=self.identified.get(source)
        if not enemy:
            # A projectile can be delivered several frames before its
            # owner is visible. Never aim at it, assign a team by ammo,
            # or backdate an order based on the later confirmation.
            if near and not late and key not in self.unbound and len(self.unbound)<MAX_ROUNDS:
                self.unbound[key]=(stamp,ammo,group,row,recovered)
            return
        uid,parameter,count,base=enemy
        light=not count
        if (ammo not in main_ammo(parameter) if light else str(ammo) not in shell_catalog().get(str(parameter),{})):
            return
        mount=gun&31
        if (light and self.open_water and not late and not recovered and source in enemies and group>=0
                and gun!=UNKNOWN_BARREL and launch[-1]>0):
            layout=light_layout(parameter)
            speed=(profiles()['shells'].get(str(ammo)) or {}).get('speed')
            if (mount<len(layout) and speed and abs(launch[2]-speed)<.1
                    and ammo in layout[mount]['ammo'] and gun>>5<layout[mount]['barrels']):
                # Keep the same conservative delivery uncertainty as the
                # main BB stream. A second barrel cannot renew the clock.
                key_gun=(source,parameter,mount)
                prev=self.turrets.get(key_gun)
                fire=stamp-.75
                if not prev or fire-prev[0]>.25:
                    interval=layout[mount]['reload']
                    if prev:interval=min(interval,prev[1],fire-prev[0])
                    self.turrets[key_gun]=(fire,interval)
        if not recovered and source not in enemies and group>=0 and gun!=UNKNOWN_BARREL and mount<count:
            # A retained identity is not a current position. Keep this
            # evidence apart from current aim and visible gun controls.
            bank=indexed_main(parameter,count)
            muzzle=(profiles()['shells'].get(str(ammo)) or {}).get('speed')
            if (bank and muzzle and abs(launch[2]-muzzle)<.1 and launch[-1]>0 and
                    ammo in bank[mount]['ammo'] and gun>>5<bank[mount]['barrels']):
                prev=self.unseen_mounts.get((source,mount))
                if not prev or stamp-prev[0]>2.:
                    interval=min(base,bank[mount]['reload'])
                    if prev:
                        interval=min(interval,prev[1],stamp-prev[0])
                    self.unseen_mounts[source,mount]=stamp,interval
        if not recovered and source in enemies and group>=0 and gun!=UNKNOWN_BARREL and gun>>5<8 and mount<count:
            fire=self.masks.get((source,mount))
            if fire is None or not 0<=stamp-fire<=.75:
                fire=stamp-.75
            key_gun=(source,parameter,mount)
            prior=self.turrets.get(key_gun)
            if prior is None or fire-prior[0]>2:
                interval=min(base,prior[1],fire-prior[0]) if prior else base
                self.turrets[key_gun]=(fire,interval)
        length=math.hypot(tx-x,tn-n)
        if (not near and length>1 and not self.open_water and not recovered and not late and
                source in enemies and len(launch)==6):
            self._distant_group(stamp,source,uid,parameter,count,ammo,group,row,unit)
        if not near or length<=1 or len(self.airborne)>=MAX_ROUNDS:
            return
        y,pitch,speed,left,base_height,dist=launch
        arc=terminal_arc(Round(stamp,source,ammo,group,sid,gun,(x*30,y*30,n*30),
            (tx*30,ty*30,tn*30),pitch,speed,left,base_height*30,dist*30))
        if not arc and (light or gun==UNKNOWN_BARREL and dist==0):
            return
        self.airborne[key]=(stamp+ttl,uid,group,tx*unit,tn*unit,(tx-x)/length,(tn-n)/length,
                            ty*unit*1000,ammo,length*unit,arc,light,late or recovered)

    def review(self,packets,now,age,vehicle,position,enemies,unit=.03):
        self.distant_groups.clear()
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
        self.identified.update(enemies)
        self.unseen_mounts={k:v for k,v in self.unseen_mounts.items()
                            if k[0] in self.identified and k[0] not in enemies and
                            k[0] not in self.reassigned and k[0] not in self.friendly and 0<=clock-v[0]<v[1]}
        for key,(stamp,ammo,group,row,recovered) in tuple(self.unbound.items()):
            source=key[0]
            if source in self.friendly or source in self.reassigned or not 0<=clock-stamp<row[7]:
                self.unbound.pop(key)
            elif source in enemies:
                self.unbound.pop(key)
                self._round(stamp,source,ammo,group,row,position,enemies,unit,True,recovered)
        self.aim={vid:a for vid,a in self.aim.items() if vid in enemies and 0<=clock-a[0]<=2.5}
        self.orientations={k:v for k,v in self.orientations.items() if k[0] in enemies and 0<=clock-v[0]<=1.5}
        # Recheck only in-flight rounds from the position-matched batch.
        # A first, unconfirmed clock cannot supply aim, bearing or reloads.
        # Process in order so an end in either batch cancels the round.
        pending=len(self._review_pending)
        for index_in_batch,item in enumerate(self._review_pending+tuple(packets)):
            recovered=index_in_batch<pending
            if recovered and item.kind!=8:continue
            if item.kind in (5,7) and -.01<=clock-item.clock<=MAX_LAG_S:
                event=gun_event(item)
                if event and event[0] in enemies and event[1] in ('aim','appear'):
                    if event[1]=='appear':
                        self.orientations={k:v for k,v in self.orientations.items() if k[0]!=event[0]}
                    word=aim_estimate(event[2])
                    if word is None:
                        self.aim.pop(event[0],None)
                    else:
                        self.aim[event[0]]=(item.clock,*word)
                continue
            if item.kind!=8 or len(item.payload)<12 or not -.01<=clock-item.clock<=MAX_LAG_S:
                continue
            src,method,size=struct.unpack_from('<III',item.payload)
            if recovered and method not in (127,131):continue
            if method==69 and src in enemies:
                event=gun_event(item)
                if event and event[1]=='sync':
                    index,yaw,_,alive,_=event[2]
                    if alive and index<enemies[src][2]:
                        self.orientations[src,index]=item.clock,yaw
                    else:
                        self.orientations.pop((src,index),None)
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
                        self.unbound.pop(key,None)
                    continue
                for source,ammo,group,rounds in decode_groups(item.payload,include_launch=True):
                    if source!=vehicle:
                        for row in rounds:self._round(item.clock,source,ammo,group,row,position,enemies,unit,recovered=recovered)
            except (ValueError,struct.error):
                self.errors+=1
        for key in tuple(self.defense_rays):
            if key not in self.unbound:self.defense_rays.pop(key)
        shots=[]
        for key,(arrival,uid,group,x,n,ux,un,y,ammo,travel,arc,light,late) in list(self.airborne.items()):
            left=arrival-clock
            end=left+(arc['dt'] if arc else 0)
            if end<=0:
                del self.airborne[key]
            elif end<=18:
                visible=key[0] in enemies and enemies[key[0]][0]==uid
                shots.append(dict(source=uid,sourceVisible=visible,sourceVehicle=key[0],confirmedLate=late,
                                  light=light,shotId=key[1],group=group,eta=round(left,3),x=x,n=n,ux=ux,un=un,
                                  heightM=y,ammo=ammo,travelKm=travel,**({'terminal':arc} if arc else {})))
        sources=[]
        unseen=[]
        for source in sorted({key[0] for key in self.unseen_mounts}):
            uid,parameter,count,base=self.identified[source]
            mounts=[self.unseen_mounts.get((source,i)) for i in range(count)]
            if not mounts or not all(mounts):
                continue
            # An intervening replica and a partial volley cannot supply
            # this clock. Account for possible delay before packet creation.
            ages=[clock-t for t,_ in mounts]
            if min(ages)<0 or max(ages)-min(ages)>min(base/2,8.):
                continue
            unseen.append(dict(id=uid,parameterId=parameter,sourceVehicle=source,mounts=count,
                               fired=[dict(index=i,age=round(ages[i]+.75,3),interval=m[1])
                                      for i,m in enumerate(mounts)]))
        hints=[]
        sync=[]
        for source,(uid,parameter,count,base) in enemies.items():
            if not count:
                if self.open_water:
                    layout=light_layout(parameter)
                    if layout:
                        period=min(m['reload'] for m in layout)
                        bank=[]
                        for index in range(len(layout)):
                            fired=self.turrets.get((source,parameter,index))
                            if fired and 0<=clock-fired[0]<min(period,fired[1]):
                                bank.append(dict(index=index,age=round(clock-fired[0],3),
                                                 interval=min(period,fired[1])))
                        if bank:
                            sources.append(dict(id=uid,parameterId=parameter,light=True,
                                                mounts=len(layout),baseReload=period,fired=bank))
                continue
            aim=self.aim.get(source)
            if aim and 0<=clock-aim[0]<=2.5:
                hints.append(dict(id=uid,parameterId=parameter,age=round(clock-aim[0],3),
                                  bearing=round(aim[1],3),distance=round(.001*aim[2],4)))
            bank=[]
            for mount in range(count):
                data=self.orientations.get((source,mount))
                if data and 0<=clock-data[0]<=1.5:
                    sync.append(dict(id=uid,parameterId=parameter,index=mount,
                                     age=round(clock-data[0],3),yaw=round(data[1],4)))
                shot=self.turrets.get((source,parameter,mount))
                if shot and 0<=clock-shot[0]<base:
                    bank.append(dict(index=mount,age=round(clock-shot[0],3),interval=shot[1]))
            if bank:
                sources.append(dict(id=uid,parameterId=parameter,mounts=count,baseReload=base,fired=bank))
        # Anchor shell endpoints to this same telemetry frame. The map's
        # tactical origin may differ from the client's native space origin.
        distant=[]
        for (vehicle_id,uid,param,ammo,group,mount,stamp),rows in self.distant_groups.items():
            if len(rows)<2 or not 0<=clock-stamp<=MAX_LAG_S:continue
            barrels,x,n,flight=zip(*rows.values())
            if len(set(barrels))!=len(rows) or max(flight)-min(flight)>.9:continue
            eta=sum(flight)/len(rows)-(clock-stamp)
            if eta<=0 or math.hypot(max(x)-min(x),max(n)-min(n))>1.2:continue
            distant.append(dict(id=uid,parameterId=param,vehicle=vehicle_id,mount=mount,
                group=group,ammo=ammo,age=round(clock-stamp,3),eta=round(eta,3),
                x=round(sum(x)/len(rows),4),n=round(sum(n)/len(rows),4)))
        return dict(state='observed',lag=round(lag,3),clock=now,sources=sources,
                    nativeOwnKm=[position[0]*unit,position[1]*unit],
                    **({'distantGroups':distant} if distant else {}),
                    shells=shots,aimHints=hints,turretHints=sync,unseenBatteries=unseen,malformed=self.errors)
