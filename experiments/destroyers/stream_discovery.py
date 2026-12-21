"""Infer the two streams offline without a timing template or ordered shot IDs.

Assumptions: two distinct time-ordered reload receipts on the same side,
three rays per rack, and the same discharge sequence in each rack. Neither
flight direction nor shot numbering determines the association.
"""
import argparse
from dataclasses import dataclass
from itertools import combinations
import json
from math import isfinite, sqrt
from pathlib import Path

from .helm_archive import TICK
from .motion import KNOT
from .stream import extract_pass
from .training import OUT


@dataclass(frozen=True)
class Match:
    rays: tuple
    residual_m: float
    alternative_m: float


def associate(rays, racks, speed_kn):
    if (len(racks) != 2 or len(rays) != 6 or len({ray.shot for ray in rays}) != 6
            or not 0 < speed_kn < float('inf')
            or not all(isfinite(u) for t,p in racks for u in (t,*p))
            or racks[0][0] >= racks[1][0]):
        raise ValueError('two ordered receipts and six distinct rays required')
    if any(not (ray.end-ray.start >= .10 and
                abs(ray.velocity.norm()/(KNOT*speed_kn)-1) < .005) for ray in rays):
        raise ValueError('ambiguous trajectory or inconsistent speed')
    velocity = KNOT*speed_kn*1000
    projections = [[ray.intercept(t, pos) for ray in rays] for t, pos in racks]
    candidates = []
    for first in combinations(range(6),3):
        assignments = (first, tuple(i for i in range(6) if i not in first))
        a,b = [sorted(indices,key=lambda i:lookup[i][0])
               for indices,lookup in zip(assignments,projections)]
        # Components in metres. A common unknown absolute delay and common
        # lateral offset cancel; the registration is relative to each pivot.
        errors = []
        for i,j in zip(a,b):
            t,x = projections[0][i]
            u,y = projections[1][j]
            errors.append(((t-u)*velocity)**2+(x-y)**2)
        candidates.append((sqrt(sum(errors)/3),a+b))
    candidates.sort(key=lambda row:row[0])
    best, chosen = candidates[0]
    other = candidates[1][0]
    if (not best < velocity*TICK/2 or not other > max(2*best,best+velocity/30)
            or not all(isfinite(c[0]) for c in candidates)):
        raise ValueError('no unique paired stream')
    for group,(time,_) in enumerate(racks):
        indices = chosen[group*3:group*3+3]
        delays = [projections[group][i][0] for i in indices]
        if (not 0 < delays[0] < delays[1] < delays[2]
                or any(rays[i].start < time for i in indices)):
            raise ValueError('unphysical or unresolved sequence')
    return Match(tuple(rays[i] for i in chosen),best,other)


def discover(tag, archive):
    _, trace, samples, presses, receipts, raw = extract_pass(tag, archive)
    ship = samples[presses[0]].ship
    speed = ship.tubes.speed_kn
    racks = [(t,p) for t,_,_,p in receipts]
    match = associate(raw, racks, speed)
    result = []
    for group,(t,name,_,pos) in enumerate(receipts):
        shots = match.rays[3*group:3*group+3]
        result.append(dict(rack=name, command_to_reload_s=t-trace[presses[group]]['game'],
            slots=[dict(shot=r.shot, equivalent_delay_from_reload_s=r.intercept(t,pos)[0],
                        offset_m=r.intercept(t,pos)[1], speed_kn=r.velocity.norm()/KNOT)
                   for r in shots]))
    return dict(offline_only=True,ammo=ship.tubes.ammo_id,speed_kn=speed,
                paired_rms_m=match.residual_m,alternative_rms_m=match.alternative_m,
                groups=result)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('tags',nargs='+')
    p.add_argument('--archive',type=Path,default=OUT/'observer-raw')
    p.add_argument('--out',type=Path,required=True)
    args=p.parse_args()
    report={tag:discover(tag,args.archive) for tag in args.tags}
    args.out.parent.mkdir(parents=True,exist_ok=True)
    args.out.write_text(json.dumps(report,indent=2,allow_nan=False)+'\n',encoding='utf8')
    for tag,data in report.items():
        print(tag,round(data['paired_rms_m'],3),round(data['alternative_rms_m'],3))
