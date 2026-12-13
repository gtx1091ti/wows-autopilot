"""Post-hoc WP2 comparison. Recorded future positions are diagnostic only."""
import json
from bisect import bisect_left
from collections import Counter
from math import hypot
from pathlib import Path
from statistics import median

ROOT = Path(__file__).resolve().parents[1]
import sys
sys.path.insert(0,str(ROOT))
OUTPUT = ROOT / "output/wp-reports/WP2-attribution"


def control(case):
    return tuple(case["control"][key] for key in ("telegraph", "rudder"))


def describe(rows):
    return {
        "frames": len(rows),
        "estimated_speed_knots_range": [min(r["after"]["speed_knots"] for r in rows),
                                       max(r["after"]["speed_knots"] for r in rows)],
        "median_common_endpoint_delta_m": median(r["endpoint_delta_m"] for r in rows),
        "median_common_endpoint_speed_change_kn": median(
            r["after"]["endpoint_speed_knots"] - r["before"]["endpoint_speed_knots"] for r in rows),
        "median_common_heading_change_deg": median(
            (r["after"]["endpoint_heading_deg"] - r["before"]["endpoint_heading_deg"] + 180) % 360 - 180
            for r in rows),
    }


def check_guard(rows, index, arena, raw):
    row = rows[index]
    hits = []
    for branch in row["after"]["guard_branches"]:
        for h in branch["hazards"]:
            future = [r for r in rows[index:] if 0 <= r["game_clock"] - row["game_clock"] <= 16]
            samples = []
            for r in future:
                t = r["game_clock"] - row["game_clock"]
                x, n = r["after"]["observed_xy"]
                if h["kind"] == "public_obstacle":
                    o = arena["obstacles"][h["id"]]
                    clearance = hypot(x-arena["widthKm"]/2-o["x"], n-arena["heightKm"]/2-o["n"]) - o["radiusKm"]
                    threshold = .5
                else:
                    f = raw[r["sequence"]]
                    torp = next((v for v in f["visible_torpedoes"] if [v.get("uiId"), v.get("shotId")] == h["id"]), None)
                    if torp is None:
                        continue
                    unit = f["world_units"]["native_unit_meters"]/1000
                    own = f["own_ship"]["position"]
                    p = torp["position"]
                    track = next(q for q in row["after"]["tracked_torpedoes"] if q["id"] == h["id"])
                    clearance = hypot(p["x"]-own["x"], p["z"]-own["z"])*unit - track["uncertainty_km"] - .01*t
                    threshold = .2
                samples.append((t, clearance))
            metric = "map_clearance_km" if h["kind"] == "public_obstacle" else "torpedo_clearance_km"
            old = next(b for b in row["before"]["guard_branches"] if b["mode"] == branch["mode"])
            hits.append({**h, "branch": branch["mode"], "old_branch_minimum_km": old["metrics"][metric],
                         "new_branch_minimum_km": branch["metrics"][metric],
                         "actual_observed_samples": len(samples), "last_observed_s": samples[-1][0] if samples else None,
                         "actual_minimum_km": min((v for _,v in samples),default=None),
                         "actual_envelope_crossed": any(v < threshold for _,v in samples) if samples else None,
                         "actual_controls_changed_in_window": any(r["after"]["observed_controls"] != row["after"]["observed_controls"] for r in future)})
    return {"sequence": row["sequence"], "hazards": hits}


def held_control_errors(rows):
    clocks = [r["game_clock"] for r in rows]
    errors = {"before": [], "after": []}
    for i,r in enumerate(rows):
        end = clocks[i] + 30
        j = bisect_left(clocks, end, lo=i+1)
        if j == len(rows):
            break
        current = r["after"]["observed_controls"]
        if any(rows[k]["after"]["observed_controls"] != current or clocks[k]-clocks[k-1] > 1
               for k in range(i+1,j+1)):
            continue
        weight = (end-clocks[j-1])/(clocks[j]-clocks[j-1])
        a,b = (rows[k]["after"]["observed_xy"] for k in (j-1,j))
        x,n = (v+(w-v)*weight for v,w in zip(a,b))
        for mode in errors:
            px,pn = r[mode]["endpoint_30s_common_control"]
            errors[mode].append(1000*hypot(px-x,pn-n))
    return {"frames": len(errors["after"]), "median_error_m": {k:median(v) if v else None for k,v in errors.items()}}


def analyze(file):
    data = json.loads(file.read_text())
    rows = data["rows"]
    baseline = json.loads((ROOT/"output/wp-reports/WP2-replay-full"/file.name).read_text())
    assert len(rows) == len(baseline["rows"])
    for r,original in zip(rows,baseline["rows"]):
        assert r["sequence"] == original["sequence"]
        assert r["before"]["observed_controls"] == r["after"]["observed_controls"]
        for mode in ("before","after"):
            for key in ("control", "validation_allowed", "endpoint_30s_common_control"):
                assert r[mode][key] == original[mode][key]
    source = ROOT / "evidence/telemetry/trials" / data["capture_id"]
    arena = json.loads((source / "director-public-map.json").read_text())
    guards = [i for i,r in enumerate(rows) if r["before"]["validation_allowed"] and not r["after"]["validation_allowed"]]
    windows = {s["sequence"] for i in guards for s in rows[i:] if s["game_clock"]-rows[i]["game_clock"] <= 16}
    raw = {}
    hud = {}
    from wows_autopilot.world_state import component_rows
    with (source / "director-frames.jsonl").open(encoding="utf8") as stream:
        for line in stream:
            f = json.loads(line)
            hud[f["sequence"]] = next(row["value"] for row in component_rows(f,"cruise") if row.get("type") == 0)
            if f["sequence"] in windows:
                raw[f["sequence"]] = f
    groups = {}
    reductions = []
    for r in rows:
        if not r["control_changed"]:
            continue
        a,b = r["before"],r["after"]
        groups.setdefault(f"{control(a)} -> {control(b)}", []).append(r)
        if control(a)[0] > 0 >= control(b)[0]:
            reductions.append({"sequence": r["sequence"], "from": control(a), "to": control(b),
                               "speed_knots": b["speed_knots"], "hud_speed_knots": hud[r["sequence"]], "source": b["control_source"]})
    return {"held_control_validation": held_control_errors(rows), "capture": data["capture_id"], "changed_sources": dict(Counter(r["after"]["control_source"] for r in rows if r["control_changed"])),
            "transitions": {k: describe(v) for k,v in groups.items()}, "forward_to_nonpositive": reductions,
            "top_deltas": [{k:r[k] for k in ("sequence","control_changed","endpoint_delta_m")} |
                           {"before":control(r["before"]), "after":control(r["after"]), **describe([r])}
                           for r in sorted(rows,key=lambda r:r["endpoint_delta_m"],reverse=True)[:3]],
            "guards": [check_guard(rows,i,arena,raw) for i in guards]}


if __name__ == "__main__":
    files = sorted(OUTPUT.glob("asymmetric*.json"))
    assert len(files) == 3
    results = [analyze(p) for p in files]
    (OUTPUT/"analysis.json").write_text(json.dumps(results, indent=2),encoding="utf8")
