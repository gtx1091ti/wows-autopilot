"""Cross predicted motions and proposed controls at each newly rejected replay frame."""
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from wows_autopilot.control_rollout import Controls, MotionParameters
from wows_autopilot.navigation_validation import validate_navigation
from wows_autopilot.motion_observer import MotionObserver
from wows_autopilot.motion_runtime import load_shared_motion
from wows_autopilot.static_map_dimensions import load_default_static_maps
from wows_autopilot.torpedo_tracking import TorpedoTracker
from wows_autopilot.world_state import WorldBuilder, component_rows


def compare(path):
    replay = json.loads(path.read_text())
    rejected = {r["sequence"]: r for r in replay["rows"]
                if r["before"]["validation_allowed"] and not r["after"]["validation_allowed"]}
    folder = ROOT/"evidence/telemetry/trials"/replay["capture_id"]
    arena = json.loads((folder/"director-public-map.json").read_text())
    width, height = arena["widthKm"], arena["heightKm"]
    profile = json.loads((ROOT/"output/live-motion-profile.json").read_text())
    shared,_ = load_shared_motion(ROOT,profile)
    kernels = {"before": (MotionParameters(**profile["parameters"]), None), "after": (shared.parameters, shared)}
    observers = {k: MotionObserver(p,width,height,allow_moving_start=True,dynamics=m) for k,(p,m) in kernels.items()}
    tracker = TorpedoTracker()
    builder = None
    result = {}
    with (folder/"director-frames.jsonl").open(encoding="utf8") as stream:
        for line in stream:
            f=json.loads(line)
            seq=f["sequence"]
            if seq > max(rejected):
                break
            if builder is None:
                builder=WorldBuilder(map_dimensions=dict(build="13699633",map=arena["mapName"],width_km=width,
                    height_km=height,scenario=component_rows(f,"battleInfo")[0]["scenario"],source="caller_supplied_arena_dimensions"),
                    static_maps=load_default_static_maps())
            w=builder.build(f,datetime.fromisoformat(f["utc"]).replace(tzinfo=timezone.utc))
            tracks=tracker.update(w,f,width,height)
            samples={k:o.update(w)[0] for k,o in observers.items()}
            if seq not in rejected:
                continue
            r=rejected[seq]
            checks={}
            for k,(params,model) in kernels.items():
                for cmd in kernels:
                    ctrl=Controls(**r[cmd]["control"])
                    verdict=validate_navigation(w,f,samples[k],ctrl,params,arena,tracks,w.game_clock,dynamics=model)
                    checks[f"{k}_model_{cmd}_command"]=verdict["allowed"]
                    if k==cmd:
                        assert verdict["allowed"] == r[k]["validation_allowed"], (seq,verdict["hazards"])
            result[seq]=checks
    return result


if __name__=="__main__":
    src=ROOT/"output/wp-reports/WP2-replay-full"
    results={p.stem:compare(p) for p in sorted(src.glob("asymmetric*.json"))}
    (src/"crossed-guard-checks.json").write_text(json.dumps(results,indent=2))
