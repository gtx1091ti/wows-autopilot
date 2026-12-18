"""Build-13699633 own ship equipment prefix from a completed replay's Vehicle.shipConfig field."""
import struct
from wows_autopilot.gameparams import plain

MOTION_KEYS={'speedCoef','engineForwardUpTime','engineBackwardUpTime','engineForwardForsagePower',
             'engineBackwardForsagePower','engineForwardForsageMaxSpeed','engineBackwardForsageMaxSpeed','SGRudderTime'}


def equipment_prefix(payload,entity,ship_id,index,*,property_index=47,legacy_flat=False):
    if len(payload)<43 or struct.unpack_from('<I',payload)[0]!=entity:return None
    length,=struct.unpack_from('<I',payload,38)
    if length!=len(payload)-42:return None
    candidates=[]
    # Match the build's confirmed Vehicle client property index plus its length, version, bound
    # ship ID, exact word count, selected components and per-slot allowed upgrade lists.
    for i in range(43,len(payload)-14):
        if payload[i]!=property_index:continue
        length=payload[i+1];start=i+2
        if length==255:length=int.from_bytes(payload[i+2:i+5],'little');start=i+5
        if length<24 or length%4 or start+length>len(payload):continue
        w=struct.unpack_from('<'+'I'*(length//4),payload,start)
        if w[:3]!=(1,ship_id,len(w)-3) or w[3]>32:continue
        pos=4+w[3]+1
        if pos>=len(w) or w[pos]>8:continue
        slots=w[pos];pos+=1;mods=[]
        for _ in range(slots):
            if legacy_flat:  # Explicit 14.x offline schema, no per-slot list in that format.
                if pos>=len(w):break
                item=w[pos];pos+=1
                if item and not index.get(item,'').startswith('PCM'):break
                if item:mods.append(item)
                continue
            if pos+2>len(w):break
            item,count=w[pos:pos+2];pos+=2
            if pos+count>len(w) or count>32 or (item and (item not in w[pos:pos+count] or
                not index.get(item,'').startswith('PCM'))):break
            if item:mods.append(item)
            pos+=count
        else:
            if pos>=len(w) or w[pos]>32 or pos+w[pos]+1>len(w):continue
            exterior=list(w[pos+1:pos+1+w[pos]])
            if any(not index.get(v,'').startswith('PCE') for v in exterior):continue
            candidates.append(dict(modernizations=mods,exteriors=exterior,units=[v for v in w[4:4+w[3]] if v]))
    if len(candidates)>1:raise ValueError('ambiguous own equipment blob')
    return candidates[0] if candidates else None


def motion_modifiers(config,params,index):
    values={}
    for item in config['modernizations']+config['exteriors']:
        data=plain(params[index[item]])
        for key,value in data.get('modifiers',{}).items():
            if key in MOTION_KEYS:
                if type(value) not in (int,float) or value<=0:raise ValueError('unsupported equipment motion modifier')
                values[key]=values.get(key,1.)*value
    return values
