"""Offline audit of recorded motion only. Future samples are for scoring."""
from bisect import bisect_left
from collections import defaultdict
from pathlib import Path
import json
import sys

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools.replay_two_second_motion import records, SPEED_SCALE

REPORTS = ROOT / "output/wp-reports"


def split_track(track, rows):
    times = [point["game_clock"] for point in track]

    def position(t):
        i = bisect_left(times, t)
        if i < len(times) and times[i] == t:
            return np.array(track[i]["position_km"])
        if not 0 < i < len(times) or times[i] - times[i-1] > .35:
            return None
        f = (t - times[i-1]) / (times[i] - times[i-1])
        return (1-f)*np.array(track[i-1]["position_km"]) + f*np.array(track[i]["position_km"])

    for t in times:
        if t not in rows:
            continue
        r = rows[t]
        h = r["h"]
        if h < 3 or any(b-a > .35 for a, b in zip(
                times[bisect_left(times,t):bisect_left(times,t+h)],
                times[bisect_left(times,t)+1:bisect_left(times,t+h)+1])):
            continue
        start, one, end = position(t), position(t+1), position(t+h)
        if any(p is None for p in (start, one, end)):
            continue
        speed = r["diagnostic"]["v_new"]
        first = float(np.linalg.norm(one-start)/SPEED_SCALE)
        chord = float(np.linalg.norm(end-start)/(h*SPEED_SCALE))
        if abs(chord-r["diagnostic"]["future_chord_kn"]) > .0001:
            raise ValueError("record mismatch")
        # Piecewise chords separate visible bending from speed variation approximately.
        # Split into equal intervals of 1 to <1.34 s to avoid short, noisy end slices.
        samples = np.array([position(time) for time in np.linspace(t, t+h, int(h)+1)])
        path_speed = float(np.linalg.norm(np.diff(samples,axis=0),axis=1).sum()/h/SPEED_SCALE)
        yield dict(path_gap=abs(speed-path_speed), bend=path_speed-chord,
                   capture=r["capture"], target=r["target"], t=t, h=h,
                   first_gap=abs(speed-first), drift=abs(first-chord),
                   whole_gap=abs(speed-chord), error=r["short"],
                   residual=r["diagnostic"]["residual_m"])


def quant(values):
    return [round(float(v), 3) for v in np.percentile(values, [50, 95])]


def summarize(rows):
    if not rows:
        return {"n": 0}
    return dict(n=len(rows), battles=len({r["capture"] for r in rows}),
                first_within_1=sum(r["first_gap"] <= 1 for r in rows),
                first_over_3=sum(r["first_gap"] > 3 for r in rows),
                **{k:quant([r[k] for r in rows]) for k in
                   ("first_gap", "drift", "whole_gap", "path_gap", "bend", "error", "residual")})


def main():
    windows = json.loads((REPORTS/"two-second-bounded.json").read_bytes())["windows"]
    assert all(0 < r["span"] <= 2 for r in windows)
    by_battle = defaultdict(lambda: defaultdict(dict))
    for r in windows:
        bucket = by_battle[r["capture"]][r["target"]]
        if r["t"] in bucket:
            raise ValueError("duplicate")
        bucket[r["t"]] = r
    matched, battles = [], []
    for name, ships in by_battle.items():
        rows = [r for group in ships.values() for r in group.values()]
        battles.append(dict(capture=name, n=len(rows),
                            old=quant([r["original"] for r in rows]),
                            new=quant([r["short"] for r in rows])))
        for key, track in records(ROOT/"evidence/telemetry/trials"/name).items():
            matched.extend(split_track(track, ships.get(key[-1], {})))
    assert len(set((r["capture"],r["target"],r["t"]) for r in matched)) == len(matched)
    tail = sorted(matched, key=lambda r:-r["error"])[:int(np.ceil(len(matched)*.05))]
    d = dict(total=len(windows), max_span=max(r["span"] for r in windows),
             n_battles=len(battles), improved=[sum(b["new"][i]<b["old"][i] for b in battles) for i in (0,1)],
             overall=summarize(matched), worst_5pct=summarize(tail),
             large_gap=summarize([r for r in matched if r["whole_gap"]>3]),
             worst_with_large_gap=summarize([r for r in tail if r["whole_gap"]>3]))
    conditions = {}
    for yaw_changed in (False, True):
        for speed_changed in (False, True):
            subset = [r["short"] for r in windows if
                      (abs(r["diagnostic"]["yaw_future"]-r["diagnostic"]["yaw_new"])>=1)==yaw_changed and
                      (abs(r["diagnostic"]["v_new"]-r["diagnostic"]["future_chord_kn"])>3)==speed_changed]
            conditions[f"yaw_{int(yaw_changed)}_speed_{int(speed_changed)}"] = dict(n=len(subset), error=quant(subset))
    d.update(conditions=conditions, along_fraction=sum(r["diagnostic"]["new_along"]**2 for r in windows)
             /sum(r["short"]**2 for r in windows))
    print(json.dumps(d))
    (REPORTS/"trajectory-drift-audit.json").write_text(json.dumps(
        dict(summary=d, battles=battles, rows=matched),indent=2), encoding="utf8")


if __name__ == "__main__":
    main()
