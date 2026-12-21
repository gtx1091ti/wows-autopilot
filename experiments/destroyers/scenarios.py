"""Deterministic timing and geometry experiments, not live input latencies."""
import argparse
from collections import Counter
from dataclasses import replace
from functools import lru_cache
import json
from pathlib import Path

from wows_autopilot.fleet_motion import fleet_model, resolve
from wows_autopilot.control_rollout import Controls, MotionState
from .clearance import Scene
from .effects import armed_profile, speed_branches
from .motion import Contact, Course, KNOT, centre, origin, unit
from .profiles import bind_positions
from .window import MountStatus, Selection, Snapshot, Timing, search

KLEBER, MARCEAU, HARUGUMO = 4179507024, 4074649424, 4074649296
FLAG = 'PCEF005_SM_SignalFlag'
ENGINE = 'PCM024_Engine_Mod_II'
STEERING = 'PCM025_SteeringGear_Mod_II'
KIT = ('PCM030_MainWeapon_Mod_I', 'PCM036_SpeedBooster_Mod_I', 'PCM033_Guidance_Mod_I',
       ENGINE, 'PCM027_ConcealmentMeasures_Mod_I', 'PCM013_MainGun_Mod_III',
       FLAG, 'PCEF030_CK_SignalFlag')
TIMING = Timing(.18, .03, 180., .08, .02, 1 / 60)


def open_sea():
    return Scene((), (), lambda *args: True)


@lru_cache(maxsize=48)
def platform(parameter, kit=(), learned=False, detected=True, boost=False):
    cfg = resolve(parameter, kit, boost=boost)
    choice, = speed_branches(cfg, learned=learned, detected=detected).values()
    model, _ = fleet_model(choice)
    guns = armed_profile(cfg, learned=learned)
    p = model.parameters.propulsion
    own = MotionState(0., 0., 0., p.max_forward, 0., 0., p.power_forward, 4)
    return guns, model, own


def synthetic_mounts(ship, pose):
    """Give the simulated observer mock world coordinates. No real confirmation."""
    points = [origin(pose, m.offset) for m in reversed(ship.tubes.mounts)]
    tubes = bind_positions(ship.tubes, pose, points, uncertainty_km=.002)
    if tubes is None:
        raise ValueError('ambiguous synthetic positions')
    return replace(ship, tubes=tubes)


def broadside(ship, own, *, distance=1., side=1, along=0., camera_delta=0.,
              tube_delta=0., aim_radius=.075, selected=False):
    angle = own.heading_deg + side * 90
    target = Contact(23, centre(own) + unit(angle) * distance,
                     unit(own.heading_deg) * (along * KNOT))
    status = {m.key: MountStatus(angle, 0., True, 0., True)
              for m in ship.main.mounts}
    if ship.tubes:
        for m in ship.tubes.mounts:
            world = own.heading_deg + (90. if m.offset.x > 0 else -90.) + tube_delta
            status[m.key] = MountStatus(world, 0., True, 0., True)
    return Snapshot(target, (target.uid, 9), .18, aim_radius, angle + camera_delta,
                    Selection(2 if selected else 0, ship.main.ammo_id,
                              ship.tubes.ammo_id if ship.tubes else None),
                    status, True, True)


def matrix():
    """Same scene sweep with two hulls and two explicit equipment hypotheses."""
    summary = {}
    for name, parameter, kit, learned in (('kleber_stock', KLEBER, (), False),
                                          ('kleber_observed_kit', KLEBER, KIT, True),
                                          ('marceau_stock', MARCEAU, (), False)):
        ship, model, own = platform(parameter, kit, learned, False, True)
        for tick in (1 / 30, 1 / 60):
            timing = replace(TIMING, tick_s=tick)
            totals = Counter()
            times = []
            for rudder in (-2, 0, 2):
                course = Course(model, own, Controls(4, rudder), 1.)
                for side in (-1, 1):
                    for distance in (.55, 1., 1.9):
                        for along in (-30., 0., 30.):
                            for yaw in (0., 25.):
                                for camera in (0., 45.):
                                    frame = broadside(ship, own, side=side, distance=distance, along=along,
                                                      camera_delta=camera * side, tube_delta=yaw * side)
                                    result = search(ship, course, frame, open_sea(), timing, 1.)
                                    weapon = result.plan.weapon if result.plan else 'none'
                                    totals[weapon] += 1
                                    if weapon == 'torpedo':
                                        times.append(result.plan.release_in)
            if not times:
                raise ValueError('no detectable windows')
            times.sort()
            summary[name + '_' + str(round(1 / tick))] = dict(
                scans=sum(totals.values()), opportunities=dict(totals),
                torpedo_median_s=round(times[len(times) // 2], 4),
                torpedo_p90_s=round(times[int(.9 * (len(times) - 1))], 4))
    return summary


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    results = matrix()
    args.out.parent.mkdir(exist_ok=True, parents=True)
    args.out.write_text(json.dumps(results, indent=2) + '\n', encoding='utf8')
    for label, row in results.items():
        print(label, row)
