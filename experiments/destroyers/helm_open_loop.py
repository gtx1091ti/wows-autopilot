"""Reproduce open-loop DD turns from local, own-ship motion extracts.

Use only the starting state, applied orders and static loadout for integration.
Never read an intermediate position to correct a forecast. Missing native
steps can extend an interval, but cannot create an extra scored pose.
"""
import argparse
from dataclasses import dataclass
import json
from math import degrees, radians
from pathlib import Path

import numpy as np

from .helm_archive import TICK
from .helm_render_review import PASSES
from .helm_response import HelmResponse
from .motion import KNOT, XY, centre, difference
from .review import inputs
from .training import OUT
from .training_input import motion_config
from wows_autopilot.control_rollout import Controls, MotionState

END = dict(d=40, e=17, f=36, g=34, h=309*TICK, i=17, j=33)
K = 'marceau-control-k'
L = 'marceau-holdout-l'


def native_grid(pose):
    distance = np.linalg.norm(np.diff(pose[:, 1:3], axis=0), axis=1)
    speed = distance / (TICK*KNOT)
    counts = np.ones(len(speed), dtype=int)
    gaps = np.diff(pose[:,0])
    if not np.all(np.isfinite(pose)) or np.any(gaps <= 0):
        raise ValueError('invalid native track')
    for i in np.flatnonzero(speed > 65.):
        if not 0 < i < len(speed)-1 or gaps[i] < 1.55*TICK:
            raise ValueError('unexplained movement jump')
        base = .5*(speed[i-1]+speed[i+1])
        steps = round(speed[i]/base) if base > 1 else 0
        if not 2 <= steps <= 5 or abs(speed[i]/steps-base) > 2.:
            raise ValueError('cannot bound missing native steps')
        counts[i] = steps
    return np.r_[0, np.cumsum(counts)]


def trial_inputs(tag, archive, duration, phase):
    if phase is None:
        t0 = next(r['game'] for r in inputs(tag).values() if 'w' in r['actions'])
        path = OUT / ('holdout' if tag in PASSES[4:] else 'observer-raw') / (tag+'.jsonl')
    else:
        with (OUT / (tag+'-'+phase+'.jsonl')).open('rb') as src:
            t0 = json.loads(next(src))['t']
        path = archive/'raw'/(tag+'.jsonl')
    seen = []
    model = None
    with path.open('rb') as src:
        for line in src:
            r = json.loads(line)
            if r['time'] < t0:
                continue
            if r['time']-t0 > duration:
                break
            if model is None:
                _, model = motion_config(r['poses'][str(r['self'])]['parameter'], r)
            gear = next(c['state'] for c in r['controls'] if c['type']==0)
            if not seen and gear == 0:
                continue
            if not seen or gear != seen[-1][1]:
                seen.append((r['time'],gear))
    if not seen or [v for _,v in seen[:4]] != [1,2,3,4]:
        raise ValueError('missing full-ahead transition')
    return model, [(round((t-seen[0][0])/TICK),g) for t,g in seen]


@dataclass(frozen=True)
class Program:
    model: object
    initial: MotionState
    controls: tuple
    observations: dict
    gear_events: tuple


def script(data, model, gear, start, seconds):
    poses, rudder = data['pose'], data['rudder']
    stop = round(seconds/TICK)
    ticks = native_grid(poses)
    ticks -= ticks[start]
    limit = model.parameters.rudder_rate_per_second*TICK
    angles = np.searchsorted(poses[:,0], rudder[:,0])
    if np.any(angles >= len(poses)) or np.any(poses[angles,0] != rudder[:,0]):
        raise ValueError('unmatched native rudder timestamp')
    scale = radians(model.parameters.max_rudder_angle_deg)
    # A reported rudder change is already visible in the hull movement
    # of the step ending at the packet. Keep the previous order in a gap.
    events = {int(ticks[i])-1:round(raw*2/scale) for i,raw in zip(angles,rudder[:,1])}
    fraction = 0.
    order = 0
    for j in range(int(ticks[0])-1,0):
        order = events.get(j, order)
        fraction += max(-limit,min(limit,order*.5-fraction))
    _, x, z, h = poses[start]
    initial = MotionState(x,z,degrees(h),0.,fraction,0.,0.,0)
    settings = []
    change = dict(gear)
    level = 0
    for tick in range(stop):
        level = change.get(tick,level)
        order = events.get(tick,order)
        settings.append(Controls(level,order))
    observed = {int(i):(XY(a,b),degrees(theta)) for i,(_,a,b,theta) in zip(ticks,poses)
                if 0<i<=stop}
    if stop not in observed:
        raise ValueError('no actual endpoint')
    return Program(model,initial,tuple(settings),observed,tuple(gear))


def assess(program, model):
    state = program.initial
    values = {}
    for tick, command in enumerate(program.controls,1):
        for _ in range(3):
            state = model.advance(state,command,TICK/3)
        if tick in program.observations:
            point, angle = program.observations[tick]
            values[tick] = [1000*(centre(state)-point).norm(), difference(state.heading_deg, angle)]
    stop = len(program.controls)
    return dict(end=values[stop], maximum=np.max(np.abs(list(values.values())),axis=0).tolist(),
                checkpoints={str(t):values[round(t/TICK)] for t in (2,6,9,28,31,35,37,40,44,45,48,53,60,64,83,101,117,137,164,183)
                             if round(t/TICK) in values})


def cases(folder):
    for tag in (*PASSES, K, L):
        archive = folder/'holdout-l' if tag == L else folder
        with np.load(folder/(tag[-1]+'-own.npz'), allow_pickle=False) as data:
            pose = data['pose']
            moving = np.flatnonzero(np.linalg.norm(np.diff(pose[:,1:3],axis=0),axis=1) > .5*KNOT*TICK)
            starts = moving[np.r_[True,np.diff(moving)>150]]
            phases = ('boost','ordinary') if tag in (K,L) else (None,)
            if len(starts) != len(phases):
                raise ValueError('ambiguous movement boundary')
            for i, phase in zip(starts,phases):
                duration = 83 if tag==L else 183 if phase else END[tag[-1]]
                model, gear = trial_inputs(tag, archive, duration, phase)
                label = 'validation_'+phase if tag==L else phase or tag[-1]
                yield label, script(data,model,gear,i,duration)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--folder', type=Path, default=OUT.parent/'motion2')
    args = cli.parse_args()
    table = {}
    for key, program in cases(args.folder):
        candidate = HelmResponse(program.model)
        a = assess(program,program.model)
        b = assess(program,candidate)
        row = table[key] = dict(applied=len(program.controls), scored=len(program.observations),
                                gear=program.gear_events, original=a, candidate=b)
        print(key,row['scored'],np.round(a['end'],2),np.round(b['end'],2))
    (args.folder/'open-loop.json').write_text(json.dumps(table,allow_nan=False,indent=2)+'\n',encoding='utf8')


if __name__ == '__main__':
    main()
