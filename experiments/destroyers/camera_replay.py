"""Short playback of measured passive camera motion in two narrow-target duels.

No UI access. This counterfactual holds both paths, lock flags, parallax,
observed rack availability and the original firing times fixed. It estimates
alignment, never replaces actual client credits or advances a reload receipt.
"""
from dataclasses import replace
from .tracking import cue
from .motion import difference, centre
from .strike import Budget
from .clearance import Scene
from .stream import load_pass, OUT

def measured_delta(tick):
    return sum(a[1] for a in (tick or {}).get('actions', []) if isinstance(a, list) and a[0] == 'aim') / 15.897

def align(tag, archive=OUT/'observer-raw', *, delay=1, gain=1., detail=False):
    rows, logs, samples, press, acks, _, _ = load_pass(tag, archive)
    pursuit = tag.endswith('-f')
    axis = 35.5078 if pursuit else 191.6
    a, b = press
    # Replay includes all frames, not just those on which a mouse pulse ran.
    results, virtual = [], {}
    camera = None
    previous = None
    last = -100.
    for seq, s in samples.items():
        if seq > b:
            break
        truth = s.snapshot.camera
        if camera is None:
            camera = truth
        else:
            drift = difference(truth, previous) - measured_delta(logs.get(seq-1))
            camera += drift + virtual.get(seq-delay, 0.) * gain
        previous = truth
        epoch = s.row['time']
        offset = difference(camera, truth)
        statuses = {k: replace(st, world_yaw=st.world_yaw + offset)
                    for k, st in s.snapshot.status.items()}
        obs = replace(s, snapshot=replace(s.snapshot, camera=camera, status=statuses))
        x, n = (s.target.body.point-centre(s.self_state)).rotated(-axis)
        used = [k for t,k,_,_ in acks if t<=epoch]
        pending = a < seq and not used
        tick = logs.get(seq)
        if not tick or tick['order']['phase']=='exit':
            continue
        order = cue(obs, axis, tick['order']['helm'] or 0, x, n, 25., Budget(trigger=.13,time_error=.025),
                    Scene((),()), used, pending, pursuit)
        if seq in press:
            results.append(dict(seq=seq, input=round(camera%360, 3), recorded=round(truth%360,3),
                                allowed=order.click, reason=order.reason,
                                reserve=round(order.reserve or 0,4)))
        if detail and seq>=a-8:
            print(seq,round(camera%360,2),round((order.yaw or 0)%360,2),order.reason)
        if seq not in press and order.yaw is not None and epoch - last >= .025:
            err = difference(order.yaw,camera)
            if abs(err) > .1:
                dx = round(max(-54.,min(54.,err*15.897*.46)))
                if dx:
                    virtual[seq]=dx/15.897
                    last=epoch
    return results

if __name__ == '__main__':
    for tag in ('marceau-kleber-e', 'marceau-shimakaze-f'):
        print(tag,align(tag))
