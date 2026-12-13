"""Check a turning-drag candidate on uninterrupted training programs started from rest."""
import argparse
from dataclasses import replace
import json
import math
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from wows_autopilot.control_rollout import MotionState
from wows_autopilot.motion_dynamics import ShipMotionModel
from wows_autopilot.motion_runtime import load_shared_motion
from wows_autopilot.navigation_receipts import receipt_programs
from compare_live_turning_radius import FullGearSensitivity


def advance_interval(model,state,interval):
    for controls,duration in interval:
        count=math.ceil(duration/.1)
        for _ in range(count):
            state=model.advance(state,controls,duration/count)
    return state


def replay(path, model):
    records = [json.loads(line) for line in path.read_text(encoding='utf8').splitlines()]
    rows = [r for r in records if r['kind'] == 'sample']
    programs, _ = receipt_programs(records)
    first = rows[0]
    if first['speed_knots'] or first['telegraph'] or first['rudder_command']:
        raise ValueError('known stationary start required')
    xy = np.array([[r['native_position']['x'], r['native_position']['z']] for r in rows]) * .03
    times = np.array([r['game_clock'] for r in rows])
    # Signed central difference is a retrospective reference for speed; position and yaw are direct observations.
    vel = np.gradient(xy, times, axis=0)
    headings = np.radians([r['heading_degrees'] for r in rows])
    speeds = np.linalg.norm(vel, axis=1) * np.sign(vel[:, 0]*np.sin(headings)+vel[:, 1]*np.cos(headings)) / model.kinematics['km_per_second_per_knot']
    state = MotionState(*xy[0], first['heading_degrees'], 0., 0., 0., 0.)
    states = [state]
    errors = []
    for i, interval in enumerate(programs, 1):
        state=advance_interval(model,state,interval)
        states.append(state)
        errors.append([1000*math.hypot(state.x-xy[i, 0], state.north-xy[i, 1]),
                       abs((state.heading_deg-rows[i]['heading_degrees']+180)%360-180),
                       state.speed_knots-speeds[i]])
    error = np.array(errors)
    phases=[]
    starts=[0]+[i for i in range(1,len(rows)) if rows[i]['phase']!=rows[i-1]['phase']]
    for start,stop in zip(starts,starts[1:]+[len(rows)]):
        end=int(np.searchsorted(times,times[start]+15))
        if end>=stop or times[end]-times[start]>15.75:continue
        a,b=states[start],states[end]
        # Align each leg's initial pose; retain its inherited engine and rudder state.
        rotation=math.radians(rows[start]['heading_degrees']-a.heading_deg)
        east,north=b.x-a.x,b.north-a.north
        predicted=(east*math.cos(rotation)+north*math.sin(rotation),north*math.cos(rotation)-east*math.sin(rotation))
        heading_error=(b.heading_deg-a.heading_deg-rows[end]['heading_degrees']+rows[start]['heading_degrees']+180)%360-180
        rudder_errors=[states[i].rudder_fraction*model.parameters.max_rudder_angle_deg-math.degrees(rows[i]['rudder_radians'])
                       for i in range(start,end+1)]
        observed_leg=xy[end]-xy[start]
        residual=np.asarray(predicted)-observed_leg
        chord=math.hypot(*observed_leg)
        tangent=observed_leg/chord if chord>1e-6 else None
        reset={}
        lead_in=[]
        if start and 'center' in rows[start]['phase'] and tangent is not None:
            for seconds in (20,15,10,5,0):
                i=int(np.searchsorted(times,times[start]-seconds))
                if i==start or (i<start and rows[i]['phase']==rows[start-1]['phase']):
                    lead_in.append(dict(before_center_s=float(times[start]-times[i]),
                                        phase=rows[i]['phase'],speed_bias_kn=float(states[i].speed_knots-speeds[i])))
            previous_velocity=(xy[start]-xy[start-1])/(times[start]-times[start-1])
            forward=np.array([math.sin(headings[start]),math.cos(headings[start])])
            previous_speed=np.linalg.norm(previous_velocity)*np.sign(previous_velocity@forward)/model.kinematics['km_per_second_per_knot']
            for label,speed in [('preceding_interval',previous_speed),('central_difference',speeds[start])]:
                corrected=replace(a,speed_knots=float(speed))
                for interval in programs[start:end]:
                    corrected=advance_interval(model,corrected,interval)
                dx,dn=corrected.x-a.x,corrected.north-a.north
                leg=np.array([dx*math.cos(rotation)+dn*math.sin(rotation),dn*math.cos(rotation)-dx*math.sin(rotation)])
                along=float(1000*((leg-observed_leg)@tangent))
                reset[label]=dict(start_speed_kn=float(speed),initial_bias_kn=float(a.speed_knots-speed),
                                 along_m=along,removed_along_m=float(1000*(residual@tangent))-along,
                                 end_speed_bias_kn=float(corrected.speed_knots-speeds[end]))
        phases.append(dict(phase=rows[start]['phase'],duration_s=times[end]-times[start],
            position_m=1000*math.dist(predicted,xy[end]-xy[start]),heading_error_deg=heading_error,
            along_m=float(1000*(residual@tangent)) if tangent is not None else None,
            cross_m=float(1000*(residual[0]*tangent[1]-residual[1]*tangent[0])) if tangent is not None else None,
            speed_bias_kn=b.speed_knots-speeds[end],rudder_abs_p95_deg=float(np.percentile(np.abs(rudder_errors),95)),
            initial_speed_reset=reset,lead_in_speed_bias=lead_in))
    return dict(samples=len(error), rms=np.sqrt(np.mean(error**2, axis=0)).tolist(),
                p95=np.percentile(abs(error), 95, axis=0).tolist(),
                phase_first_15s=phases,
                phase_speed_bias={phase: float(np.mean(error[[r['phase'] == phase for r in rows[1:]], 2]))
                                  for phase in sorted({r['phase'] for r in rows[1:]})})


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    base, bundle = load_shared_motion(ROOT)
    candidate = ShipMotionModel(base.parameters, dict(base.kinematics,turn_drag_loss=.97*base.kinematics['turn_drag_loss']))
    source = json.loads((ROOT / bundle['identity']['candidate_path']).read_bytes())
    variants=[('original',base),('reduced',candidate),('full_ahead_only',FullGearSensitivity(base,candidate))]
    results = {entry['source']: {label: replay(ROOT / entry['source'], model) for label, model in variants}
               for entry in source['training']}
    args.output.write_text(json.dumps(dict(columns=['position_m','heading_deg','speed_kn'], programs=results),indent=2),encoding='utf8')
    for name, result in results.items():
        print(Path(name).name, {label: [round(x, 2) for x in stats['rms']] for label, stats in result.items()})
