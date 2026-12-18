"""Read own-ship events from completed replays. Legacy packets are diagnostic only.

Store no names, chat, player IDs or non-self traffic. A known shipConfig
property number never supersedes the full length, owner and equipment checks.
"""
from pathlib import Path
import argparse,sys,struct,collections,hashlib,json,math
import numpy as np
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from tools.audit_replay_motion import read_archive,packets
from tools.replay_own_motion_loadout import equipment_prefix

CONFIG_FIELDS={'13699633':47,'9531281':48,'9773198':47,'10087791':46,'10222255':46,'10846255':46}
MOTION_FIELDS={40:('rudder','f'),25:('speed','H'),4:('boost','B'),8:('sign','b'),
               9:('thrust','B'),10:('direction','b')}


def extract(path,equipment):
    headers,_,stream,digest=read_archive(path)
    head=headers[0]; build=head['clientVersionFromExe'].split(',')[-1]
    prop=CONFIG_FIELDS[build]
    ship,=[v['shipId'] for v in head['vehicles'] if v['relation']==0]
    uid,={struct.unpack('<I',d)[0] for k,t,d in packets(stream) if k==32 and len(d)==4}
    config=None
    series={name:{} for name,fmt in MOTION_FIELDS.values()}
    pose={}
    for k,t,b in packets(stream):
        if k not in (5,7,44) or len(b)<4 or struct.unpack_from('<I',b)[0]!=uid:continue
        if k==5:
            entry=equipment_prefix(b,uid,ship,equipment,property_index=prop,legacy_flat=build!='13699633')
            if entry is not None:
                if config and config!=entry:raise ValueError('equipment changed')
                config=entry
        elif k==44 and len(b)==32:
            _,parent,x,_,z,yaw,_,_=struct.unpack('<II6f',b)
            if not parent and all(math.isfinite(v) for v in (t,x,z,yaw)):pose[t]=[.03*x,.03*z,yaw]
        elif k==7 and len(b)>=13:
            _,field,length=struct.unpack_from('<III',b)
            if field not in MOTION_FIELDS:continue
            name,fmt=MOTION_FIELDS[field]
            if length==struct.calcsize('<'+fmt) and len(b)==length+12:
                value,=struct.unpack_from('<'+fmt,b,12)
                if math.isfinite(value):series[name][t]=value
    if not config:raise ValueError('unbound equipment')
    if len(pose)<30 or not series['speed']:raise ValueError('insufficient observations')
    if any(abs(a)>.8 for a in series['rudder'].values()):raise ValueError('unexpected angle')
    if max(series['speed'].values())>600:raise ValueError('unexpected speed')
    arrays={name:np.array(sorted(d.items()),dtype=float).reshape(-1,2) for name,d in series.items()}
    arrays['pose']=np.array([[t]+pose[t] for t in sorted(pose)])
    return dict(digest=digest,ship=ship,build=build,**config),arrays


def main(paths,dest):
    dest.mkdir(parents=True,exist_ok=True)
    params=json.loads((ROOT/'assets/fleet/motion.json').read_bytes())
    equipment={v['id']:k for k,v in params['equipment'].items()}
    from wows_autopilot.gameparams import decode_parameters
    source=(ROOT/'assets/parameters'/params['build']/'GameParams.pickle').read_bytes()
    if hashlib.sha256(source).hexdigest()!=params['source_sha256']:raise ValueError('catalogue mismatch')
    gp=decode_parameters(source)
    equipment.update({entry.id:name for name,entry in gp.items() if name.startswith('PCE') and hasattr(entry,'id')})
    del gp,source
    seen=set();summary=[];excluded=collections.Counter()
    for src in paths.read_text(encoding='utf-8-sig').splitlines():
        path=Path(src)
        try:
            digest=hashlib.sha256(path.read_bytes()).hexdigest()
            if digest in seen:
                excluded['duplicate']+=1
                continue
            seen.add(digest)
            result,samples=extract(path,equipment)
            if str(result['ship']) not in params['ships']:raise ValueError('unknown ship')
            result['modernizations']=[equipment[i] for i in result['modernizations']]
            result['exteriors']=[equipment[i] for i in result['exteriors'] if equipment[i].startswith('PCEF')]
            np.savez_compressed(dest/(digest+'.npz'),**samples)
            summary.append(result)
        except (ValueError,KeyError,IndexError,struct.error) as err:
            excluded[str(err)[:75]]+=1
    (dest/'summary.json').write_text(json.dumps(summary,indent=2),encoding='utf8')
    print('Matched',len(summary),'excluded',excluded)
    print(collections.Counter(params['ships'][str(r['ship'])]['index'] for r in summary))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('list',type=Path)
    parser.add_argument('output',type=Path)
    args=parser.parse_args()
    main(args.list,args.output)
