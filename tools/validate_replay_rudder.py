"""Cross-encounter ablation of rudder information. All distances are game metres."""
import argparse
import json
import struct
from pathlib import Path

import numpy as np

from audit_replay_motion import ROOT, packets, read_archive


def read_track(path, schema):
    blocks, _, stream, digest = read_archive(path)
    ships = sorted((ship["relation"], ship["shipId"]) for ship in blocks[0]["vehicles"])
    if blocks[0]["clientVersionFromExe"] != "15,11,0,13699633" or ships != [(0, 4074714928), (2, 4074714928)]:
        raise ValueError("requires two Schlieffens in the verified build")
    positions = []
    entities = set()
    updates = {}
    for kind, time, payload in packets(stream):
        if kind == 10 and len(payload) == 45:
            entity, _, x, _, z = struct.unpack_from("<IIfff", payload)
            heading, = struct.unpack_from("<f", payload, 32)
            entities.add(entity)
            positions.append((time, x*30, z*30, heading))
        if kind == 7:
            entity, prop, length = struct.unpack_from("<III", payload)
            field, ty = schema.get(str(prop), ("", ""))
            if field in ("serverSpeedRaw", "ruddersAngle", "engineDir", "enginePower"):
                fmt = {"UINT16":"<H", "FLOAT32":"<f", "INT8":"<b", "UINT8":"<B"}[ty]
                if length == struct.calcsize(fmt) and len(payload) == 12+length:
                    value, = struct.unpack_from(fmt, payload, 12)
                    updates.setdefault((entity, field), []).append((time, value))
    entity, = entities
    return (np.array(positions), np.array(updates[entity, "serverSpeedRaw"]),
            np.array(updates[entity, "ruddersAngle"]), np.array(updates[entity, "engineDir"]),
            np.array(updates[entity, "enginePower"]), digest)


def observations(track, speed_scale):
    positions, speeds, rudders, directions, powers, _ = track
    times, east, north, heading = positions.T
    heading = np.unwrap(heading)
    if any(np.any(np.diff(stamps)<0) for stamps in (times, speeds[:,0], rudders[:,0], directions[:,0], powers[:,0])):
        raise ValueError("unordered replay timestamps")
    rows = []
    next_time = times[0]+3
    for i, t in enumerate(times):
        if t < next_time or t+6 > times[-1]:
            continue
        first = times.searchsorted(t-3)
        end = times.searchsorted(t+6)
        if i-first < 8 or np.max(np.diff(times[first:end+1])) > .45:
            continue
        si = speeds[:,0].searchsorted(t, side="right")-1
        ri = rudders[:,0].searchsorted(t, side="right")-1
        di = directions[:,0].searchsorted(t, side="right")-1
        pi = powers[:,0].searchsorted(t, side="right")-1
        if min(di, pi, ri, si) < 0 or speeds[si,1]*speed_scale < 5:
            continue
        def point(epoch):
            return np.array([np.interp(epoch,times,east), np.interp(epoch,times,north)])
        here = point(t)
        past = (here-point(t-1.5))/1.5
        if np.linalg.norm(past) < 1:
            continue
        forward = past/np.linalg.norm(past)
        right = np.array([forward[1],-forward[0]])
        # All predictors end at this packet. Future samples below are used
        # exclusively as the label or to classify the realized test interval.
        omega = (heading[i]-np.interp(t-1.5,times,heading))/1.5
        speed = speeds[si,1]*speed_scale*2.6854
        rudder = rudders[ri,1]
        yaw_delta = (heading[i]-np.arctan2(*forward)+np.pi)%(2*np.pi)-np.pi
        displacement = point(t+6)-here
        truth = [displacement@forward,displacement@right]
        recent = t-rudders[ri,0] <= 3
        rows.append((speed, omega, yaw_delta, rudder, truth, recent,
                     np.linalg.norm(here-point(t-1.5))/1.5/2.6854, directions[di,1], powers[pi,1]))
        next_time = t+6
    return rows


def arrays(rows, use_rudder, use_engine):
    x, y = [], []
    for speed, omega, slip, rudder, truth, _, _, direction, power in rows:
        features = [1., speed, speed*omega, speed*np.sin(slip)]
        if use_rudder:
            features.append(speed*speed*rudder)
        if use_engine:
            features.extend([direction, power, direction*power])
        x.append(features)
        y.append(truth)
    return np.array(x), np.array(y)


def errors(prediction, truth, mask):
    residual = prediction[mask]-truth[mask]
    if not len(residual):
        return {"samples": 0}
    distance = np.linalg.norm(residual, axis=1)
    return {"samples":len(distance), "median_horizontal_m":float(np.median(distance)),
            "p90_horizontal_m":float(np.percentile(distance,90)),
            "median_abs_along_track_m":float(np.median(abs(residual[:,0]))),
            "median_abs_cross_track_m":float(np.median(abs(residual[:,1])))}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fit",type=Path)
    parser.add_argument("test",type=Path)
    args=parser.parse_args()
    output=ROOT/"output"
    audit=json.loads((output/"enemy-replay-property-updates.json").read_text())
    schema=json.loads((ROOT/"sandbox/references/motion-research/schema-audit/field-index.json").read_text())
    scale=audit["speed_scale_check"]["knots_per_raw_unit"]
    fit,test=(read_track(path,schema) for path in (args.fit,args.test))
    if fit[-1]!=audit["replay_sha256"] or test[-1]==fit[-1]:
        raise ValueError("speed calibration and test must come from separate encounters")
    train,holdout=(observations(track,scale) for track in (fit,test))
    all_rows=np.ones(len(holdout),dtype=bool)
    recent=np.array([r[5] for r in holdout])
    report={"fit_replay":args.fit.name,"fit_sha256":fit[-1],"test_replay":args.test.name,"test_sha256":test[-1],
            "training_windows":len(train),"knots_per_raw_unit":scale,"horizon_s":6,"test_models":{}}
    # Constant turn with measured packet speed. The recent chord's direction
    # is centered 0.75 s before the forecast origin.
    arc = []
    for row in holdout:
        speed, omega = row[:2]
        mean_angle = omega*(.75+3)
        length = speed*6*np.sinc(omega*3/np.pi)
        arc.append(length*np.array([np.cos(mean_angle), np.sin(mean_angle)]))
    labels = np.array([row[4] for row in holdout])
    report["constant_turn_reference"] = errors(np.array(arc), labels, all_rows)
    for extended, engine in ((False,False),(True,False),(False,True),(True,True)):
        x,y=arrays(train,extended,engine)
        weights,_,rank,_=np.linalg.lstsq(x,y,rcond=None)
        if rank!=x.shape[1]:
            raise ValueError("training features not identifiable")
        xt,yt=arrays(holdout,extended,engine)
        predicted=xt@weights
        name="including_rudder" if extended else "position_heading_and_speed"
        if engine:name += "_with_engine"
        report["test_models"][name]={k:errors(predicted,yt,m) for k,m in
            (("all",all_rows),("rudder_updated_in_last_3s",recent),("other_windows",~recent))}
    # Independent speed check at each test origin; compare the held raw value
    # against the previous 1.5 s of travel, which can lag during acceleration.
    speed_diff=[abs(row[0]/2.6854-row[6]) for row in holdout]
    report["test_speed_difference_kn"]={"median":float(np.median(speed_diff)),
                                        "p90":float(np.percentile(speed_diff,90))}
    report["scope"]="One train and one test replay. Non-overlapping six-second windows at speeds above five knots. Retrospective replay-only field access."
    (output/"replay-rudder-cross-validation.json").write_text(json.dumps(report,indent=2))
    print(json.dumps(report))


if __name__ == "__main__":
    main()
