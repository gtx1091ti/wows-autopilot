"""Offline. Rebuild protection and waterline summaries from the bound local game data."""
from pathlib import Path
from argparse import ArgumentParser
import base64
import hashlib
import json
import sys
import zlib

import numpy as np

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from wows_autopilot.gameparams import decode_parameters
from wows_autopilot.fleet_weapons import BUILD


def outline(section):
    raw=zlib.decompress(base64.b64decode(section['data'],validate=True))
    if hashlib.sha256(raw).hexdigest()!=section['sha256']:
        raise ValueError('waterline checksum mismatch')
    values=np.frombuffer(raw,dtype='<u2').reshape((section['rows'],section['cols']))[:,0]
    indices=np.flatnonzero(values)
    if len(indices)<9:
        return None
    # Retain regularly spaced measured stations, including both ends.
    stations=indices[np.rint(np.linspace(0,len(indices)-1,13)).astype(int)]
    return [[int(i-len(values)//2)*3,int(values[i])] for i in stations]


def build(section_path):
    fleet=ROOT/'assets/fleet'
    motion=json.loads((fleet/'motion.json').read_bytes())
    raw=(ROOT/'assets/parameters'/BUILD/'GameParams.pickle').read_bytes()
    sections=json.loads(section_path.read_bytes())
    digest=hashlib.sha256(raw).hexdigest()
    if (not all(x['build']==BUILD and x['source_sha256']==digest for x in (sections,motion))
            or (sections['station_m'],sections['level_m'])!=(3,1)):
        raise ValueError('incompatible ship or section data')
    result=from_parameters(decode_parameters(raw),motion,sections,hashlib.sha256(section_path.read_bytes()).hexdigest())
    profiles=result['ships']
    (fleet/'knife-targets.json').write_text(json.dumps(result,separators=(',',':'),sort_keys=True)+'\n',
                                          encoding='utf8',newline='\n')
    print(len(profiles),'hulls,',sum('profile'in x for x in profiles.values()),'measured waterlines')


def from_parameters(gp,motion,sections,section_hash):
    profiles={}
    for key,item in motion['ships'].items():
        ship=gp[item['parameter_name']]
        if ship.id!=int(key):
            raise ValueError('ship identity mismatch')
        hulls=[getattr(ship,name) for name in item['hull']]
        if not hulls:
            continue
        factors=[float(row[0]) for h in hulls for row in getattr(h,'floodNodes',())]
        if not factors or min(factors)<=0 or max(factors)>.334:
            continue
        r={'centre':[min(factors),max(factors)]}
        for part in ('Bow','St','Hull'):
            modules=[getattr(h,part,None) for h in hulls]
            if all(m and m.maxHP and m.volumeCoeff for m in modules):
                r[part]=[min(int(m.maxHP) for m in modules), min(float(m.volumeCoeff) for m in modules)]
        index=sections['ships'].get(key)
        if index:
            profile=outline(sections['sections'][index])
            if profile:
                r['profile']=profile
        profiles[key]=r
    result=dict(build=motion['build'],schema=1,source_sha256=motion['source_sha256'],
                sections_sha256=section_hash,ships=profiles)
    return result


if __name__=='__main__':
    parser=ArgumentParser()
    parser.add_argument('--sections',type=Path,default=ROOT/'assets/fleet/fire-sections.json')
    build(parser.parse_args().sections)
