"""Public control-zone geometry and ownership from the build 13699633 replay stream."""
from collections import Counter
import json
from math import hypot,isfinite
from pathlib import Path
import struct

from .world_state import component_rows

BUILD='13699633'
RELATIONS={0:'ally',1:'ally',2:'enemy',3:'neutral'}


def verified_match(meta,frame):
    info=component_rows(frame,'battleInfo');own=frame.get('own_ship') or {};team=own.get('teamId')
    if (len(info)!=1 or type(team) is not int or str(frame.get('game_version','')).split(',')[-1].strip()!=BUILD
            or str(meta.get('clientVersionFromExe','')).split(',')[-1].strip()!=BUILD):return False
    i=info[0]
    if (meta.get('mapDisplayName','').lower()!=str(i.get('mapName','')).split('/')[-1].lower() or
            meta.get('scenario')!=i.get('scenario') or meta.get('gameTypeGameParamId')!=i.get('battleTypeGameParamsId')):return False
    roster=Counter((r.get('binding',{}).get('avatar_id'),r.get('binding',{}).get('parameter_id'),r.get('team_id')!=team)
        for r in frame.get('roster_parameters',[]))
    participants=Counter((v.get('id'),v.get('shipId'),v.get('relation')==2) for v in meta.get('vehicles',[]))
    return bool(roster and participants==roster)


def capture_zones(frame,world,timeline=None):
    result=[]
    for cap in component_rows(frame,'capturePoint'):
        point=(cap.get('map_position') or {}).get('position') or {}
        if not cap.get('active') or not all(type(point.get(k)) in (int,float) and isfinite(point[k]) for k in ('x','y')):continue
        row={'id':cap.get('id'),'label':cap.get('label'),'x':point['x'],'y':point['y'],'owner':'unknown',
             'invader':RELATIONS.get(cap.get('invaderRelation'),'unknown'),'contested':bool(cap.get('bothInside')),
             'time_left_s':cap.get('timeLeft'),'self_invader':bool(cap.get('selfInvader'))}
        result.append(timeline.apply(row,frame,world) if timeline is not None else row)
    return result


class _Cursor:
    def __init__(self,data):self.data=data;self.offset=0
    def take(self,fmt):
        value=struct.unpack_from('<'+fmt,self.data,self.offset);self.offset+=struct.calcsize('<'+fmt)
        return value[0] if len(value)==1 else value
    def packed_size(self):
        size=self.take('B');return size if size!=255 else int.from_bytes(self.take('3s'),'little')
    def skip(self,n):
        if self.offset+n>len(self.data):raise ValueError('truncated property')
        self.offset+=n
    def present(self):
        value=self.take('B')
        if value not in (0,1):raise ValueError('invalid optional field')
        return bool(value)


def _initial_zone(data):
    # Exact size-sorted InteractiveZone.def fields, including optional controlPoint
    # and captureLogic dictionaries from this build's alias.xml. Reject other layouts.
    c=_Cursor(data);count=c.take('B');out={};seen=set()
    for _ in range(count):
        k=c.take('B')
        if k in seen:raise ValueError('duplicate zone property')
        seen.add(k)
        if k==0:out['team']=c.take('b')
        elif k in (1,2,3):c.take('B')
        elif k==4:c.take('3B')
        elif k==5:out['radius']=c.take('f')
        elif k==6:out['inner']=c.take('f')
        elif k==7:c.take('q')
        elif k==8:c.skip(c.packed_size())
        elif k==9:
            if c.present():c.take('ffI')
        elif k==10:
            if c.present():
                c.take('IiB');c.skip(c.packed_size());out['index']=c.take('b')
            if c.present():
                _progress,_invader,_both,_invading,_enabled,_visible,duration,_rate=c.take('fbBBBBff')
                out['capture_seconds']=duration
        elif k==11:c.skip(c.packed_size())
        else:raise ValueError('unknown zone property')
    if c.offset!=len(data) or not {'index','team','radius','inner'}<=out.keys():return None
    if out['team'] not in (-1,0,1) or not 0<=out['inner']<out['radius'] or not isfinite(out['radius']):return None
    return out


class ZoneTimeline:
    def __init__(self):self.zones={};self.logic=None;self.left=None;self.stage=None;self.duration=None
    def observe(self,kind,time,payload):
        if kind==5 and len(payload)>=42:
            identity,entity_type=struct.unpack_from('<IH',payload)
            if entity_type==11:self.logic=identity
            if entity_type!=14:return
            length=struct.unpack_from('<I',payload,38)[0]
            if length!=len(payload)-42:return
            try:value=_initial_zone(payload[42:])
            except (ValueError,struct.error,IndexError):return
            if value is not None:
                x,_,z=struct.unpack_from('<fff',payload,14)
                self.zones[identity]=dict(initial=value,x=x,z=z,events=[],created_left=self.left if self.stage==0 else None)
        if kind!=7 or len(payload)<12:return
        identity,k,size=struct.unpack_from('<III',payload)
        if size!=len(payload)-12:return
        if identity==self.logic:
            if k==0 and size==1:self.stage=payload[12]
            if k in (3,4) and size==2:
                value=struct.unpack_from('<H',payload,12)[0]
                if k==3:self.duration=value
                else:self.left=value
        zone=self.zones.get(identity)
        if zone is None:return
        if k==0 and size==1:key,value='team',struct.unpack_from('<b',payload,12)[0]
        elif k in (5,6) and size==4:key,value=('radius' if k==5 else 'inner'),struct.unpack_from('<f',payload,12)[0]
        else:return
        if self.stage==0 and self.left is not None:zone['events'].append((self.left,key,value,time))
        elif self.stage in (None,1):zone['initial'][key]=value

    def apply(self,zone,frame,world):
        calibration=world.map_calibration or {};bounds=calibration.get('bounds_native') or {}
        if (not bounds and calibration.get('method')=='owned_projection_affine_axes' and
                calibration.get('verified') is True):
            corner=calibration.get('top_left_native') or {}
            x,z=corner.get('x'),corner.get('z')
            width,height=calibration.get('width_native'),calibration.get('height_native')
            if all(type(v) in (int,float) and isfinite(v) for v in (x,z,width,height)):
                bounds={'xmin':x,'xmax':x+width,'zmax':z,'zmin':z-height}
        if not all(k in bounds for k in ('xmin','xmax','zmin','zmax')):return zone
        dx=bounds['xmax']-bounds['xmin'];dz=bounds['zmax']-bounds['zmin']
        if dx<=0 or dz<=0 or not world.native_unit_km:return zone
        left=(frame.get('battle_statistics') or {}).get('timeLeft')
        if type(left) not in (int,float):return zone
        matches=[(i,v) for i,v in self.zones.items() if v['initial']['index']==zone['id'] and
            hypot((v['x']-bounds['xmin'])/dx-zone['x'],(bounds['zmax']-v['z'])/dz-zone['y'])<.001 and
            (v['created_left'] is None or left<=v['created_left'])]
        if len(matches)!=1:return zone
        identity,v=matches[0];value=dict(v['initial']);uncertain=set()
        for stamp,key,new,_ in v['events']:
            if left<stamp:value[key]=new;uncertain.discard(key)
            elif left==stamp and value.get(key)!=new:uncertain.add(key)
        # A clock bucket straddling a transfer and a replay stream lagging the
        # HUD cannot prove current ownership. Do not use the invader as owner.
        if self.left is None or self.left>left+1:uncertain.add('team')
        own_team=(frame.get('own_ship') or {}).get('teamId');team=value['team']
        owner=('unknown' if 'team' in uncertain or team not in (-1,0,1) or own_team not in (0,1) else
               'neutral' if team==-1 else 'ally' if team==own_team else 'enemy')
        result=dict(zone,owner=owner,owner_source='InteractiveZone.teamId',zone_entity_id=identity,
                    source_clock_transition='team' in uncertain)
        radius,inner=value['radius'],value['inner']
        if not {'radius','inner'}.intersection(uncertain) and 0<=inner<radius<=min(dx,dz):
            result.update(radius_x=radius/dx,radius_y=radius/dz,inner_x=inner/dx,inner_y=inner/dz,
                radius_km=radius*world.native_unit_km,radius_source='InteractiveZone.radius with current map bounds')
        return result


class LiveZones:
    """Tail only complete public replay packets from the bound match, without rescanning."""
    def __init__(self,directory):
        self.directory=Path(directory);self.timeline=ZoneTimeline();self.file_key=None;self.offset=0;self.tail=b'';self.verified=False
    def update(self,frame):
        path=self.directory/'temp.wowsreplay'
        try:
            stat=path.stat();key=(stat.st_dev,stat.st_ino)
            if not self.verified or key!=self.file_key or stat.st_size<self.offset:
                meta=json.loads((self.directory/'tempArenaInfo.json').read_text(encoding='utf-8-sig'))
                self.verified=verified_match(meta,frame)
                self.timeline=ZoneTimeline();self.offset=0;self.tail=b'';self.file_key=key
            if not self.verified:return None
            with path.open('rb') as stream:
                stream.seek(self.offset);chunk=stream.read(2*1024*1024)
            self.offset+=len(chunk);data=self.tail+chunk;offset=0
            while offset+12<=len(data):
                size,kind,clock=struct.unpack_from('<IIf',data,offset)
                if size>8*1024*1024:self.verified=False;return None
                end=offset+12+size
                if end>len(data):break
                if kind in (5,7):self.timeline.observe(kind,clock,data[offset+12:end])
                offset=end
            self.tail=data[offset:];return self.timeline
        except (OSError,ValueError,TypeError,struct.error):return None
