"""Compile incoming battleship shell arcs using the same RK4 model as the gunner."""
import base64
import hashlib
import json
from pathlib import Path
import sys
import zlib

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools.fit_shell_arcs import fly
from wows_autopilot.gameparams import decode_parameters
from wows_autopilot.fleet_weapons import BUILD

HEIGHT_M = 18.     # Enemy turret height is not observed. Common approximation, not a plate model.
RANGES = np.arange(.5,18.01,.25)
FRACTIONS = np.linspace(0.,1.,51)


def calculate(parameters):
    """Invert the low trajectory, grouped into batches to amortise integration."""
    args=np.asarray(parameters,dtype=float).T
    probe=np.arange(-4.,30.01,.025)
    def integrate(angles,measure=False):
        v,m,c,d=(np.repeat(values,angles.shape[1]) for values in args)
        return fly(angles.flatten(),HEIGHT_M,9.8,1.,v,m,c,d,dt=.02,
                   fractions=FRACTIONS if measure else None)
    distances=integrate(np.tile(probe,(len(parameters),1))).reshape(len(parameters),-1)
    # Find the ascending branch only. If a shell cannot reach a distance,
    # retain the shorter valid part of its table.
    limits=[]
    angles=[]
    for row in distances:
        last=int(np.nanargmax(row))+1
        trace=row[:last]
        if not np.all(np.diff(trace)>0) or trace[0]>RANGES[0]*1000:
            raise ValueError('invalid low-arc inversion')
        limits.append(int(np.searchsorted(RANGES*1000,trace[-1],side='right')))
        angles.append(np.interp(RANGES*1000,trace,probe[:last]))
    landing,heights,flight=integrate(np.asarray(angles),True)
    for i,(params,n) in enumerate(zip(parameters,limits)):
        start=i*len(RANGES)
        sl=slice(start,start+n)
        err=abs(landing[sl]-RANGES[:n]*1000)
        if n==0 or not np.isfinite(err).all() or max(err)>1.:
            raise ValueError((params,'invalid shell curve',n,max(err,default=None)))
        h=heights[sl].copy()
        h[:,-1]=0.
        if not np.isfinite(h).all() or h.min()<-.01 or h.max()>6553.5:
            raise ValueError('unrepresentable shell height')
        raw=np.rint(h*10).astype('<u2').tobytes()
        yield dict(params=params,rows=n,dm=base64.b64encode(zlib.compress(raw,9)).decode('ascii'),
                   flight=np.round(flight[sl]/2.75,4).tolist(),landing_error_m=round(float(max(err)),4))


def build():
    raw=(ROOT/'assets/parameters'/BUILD/'GameParams.pickle').read_bytes()
    catalog=json.loads((ROOT/'output/live-expanded-ship-catalog.json').read_bytes())
    if catalog['build']!=BUILD or catalog['source_sha256']!=hashlib.sha256(raw).hexdigest():
        raise ValueError('ship catalog and projectile parameters differ')
    return from_parameters(decode_parameters(raw),catalog)


def from_parameters(gp,catalog,*,known=()):
    profiles={}
    ships={}
    for parameter,ship in sorted(catalog['ships'].items()):
        if ship['kind']!='Battleship':continue
        options={}
        for battery in ship['batteries']['artillery']:
            for mount in battery['mounts']:
                for ammo in mount['ammo']:
                    obj=gp[ammo['name']]
                    params=tuple(float(getattr(obj,k)) for k in ('bulletSpeed','bulletMass','bulletDiametr','bulletAirDrag'))
                    if not all(np.isfinite(v) and v>0 for v in params):raise ValueError('invalid incoming ammunition')
                    index=profiles.setdefault(params,len(profiles))
                    options[str(obj.id)]=index
        if options:ships[parameter]=options
    rows=list(profiles)
    reuse={tuple(c['params']):c for c in known}
    missing=[p for p in rows if p not in reuse]
    for i in range(0,len(missing),8):
        for curve in calculate(missing[i:i+8]):
            reuse[tuple(curve['params'])]=curve
    curves=[reuse[key] for key in rows]
    data=dict(schema=1,build=catalog['build'],source_sha256=catalog['source_sha256'],gun_height_m=HEIGHT_M,
              ranges_km=RANGES.tolist(),fractions=len(FRACTIONS),ships=ships,curves=curves)
    return data


if __name__=='__main__':
    data=build()
    path=ROOT/'assets/fleet/incoming-arcs.json'
    path.write_text(json.dumps(data,separators=(',',':'))+'\n',encoding='ascii')
    print(len(data['ships']),'hulls',len(data['curves']),'unique curves',path.stat().st_size,'bytes')
