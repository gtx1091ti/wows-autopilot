"""Compare the archived minimap track and the same entity's replay positions.

Fit one effective clock offset using only the first half of the encounter.
Interpolation is for retrospective comparison, never live prediction.
"""
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from wows_autopilot.world_state import WorldBuilder


def main():
    output = ROOT / "output"
    capture = "moving-aim-20261204T064907925535Z"
    frames = (ROOT / "evidence/telemetry/trials" / capture / "frames.jsonl").read_bytes()
    audit = json.loads((output / "replay-motion-packet-audit.json").read_text())
    replay = Path(audit["source"])
    if hashlib.sha256(replay.read_bytes()).hexdigest() != audit["sha256"]:
        raise ValueError("archived replay differs from audited replay")
    packets = (output / "replay-position-packets.jsonl").read_bytes()
    rows = [json.loads(line) for line in packets.splitlines()]
    vehicle, = {row["entity_id"] for row in rows}
    if len(rows) != audit["position_packets"] or vehicle != audit["positions"][0]["entity_id"]:
        raise ValueError("unexpected replay track")
    rt = np.array([row["clock"] for row in rows])
    if np.any(np.diff(rt) < 0):
        raise ValueError("unordered replay timeline")
    rp = np.array([row["position"][::2] for row in rows])
    ry = np.unwrap([row["rotation"][0] for row in rows])
    builder = WorldBuilder()
    track = []
    frame_clocks = {}
    for line in frames.splitlines():
        frame = json.loads(line)
        if frame["game_version"] != audit["game_version"]:
            raise ValueError("build mismatch")
        world = builder.build(frame, datetime.fromisoformat(frame["utc"]).replace(tzinfo=timezone.utc))
        frame_clocks[world.sequence] = world.game_clock
        enemy, = (s for s in world.ships if not s.own and s.alive)
        components = frame["components"]["visible_entities"][str(enemy.entity_id)]
        if components["vehicle"]["id"] != vehicle or enemy.native_xz is not None:
            raise ValueError("wrong entity or position source")
        if enemy.metric_xz_km and world.native_unit_km and enemy.heading_degrees is not None:
            track.append((world.game_clock, *enemy.metric_xz_km, world.native_unit_km, enemy.heading_degrees))
    clock, x, z, scale, yaw = np.array(track).T
    split = len(track) // 2

    def errors(offset, section):
        times = clock[section] + offset
        indices = np.searchsorted(rt, times).clip(1, len(rt)-1)
        ok = (times >= rt[0]) & (times <= rt[-1]) & ((rt[indices]-rt[indices-1]) <= .6)
        dx = x[section] - np.interp(times, rt, rp[:, 0]) * scale[section]
        dz = z[section] - np.interp(times, rt, rp[:, 1]) * scale[section]
        rotation = np.degrees(np.interp(times, rt, ry))
        return np.hypot(dx, dz)[ok]*1000, np.abs((yaw[section]-rotation+180)%360-180)[ok]

    def score(offset):
        spatial, _ = errors(offset, slice(0, split))
        return np.median(spatial) if len(spatial) >= .95*split else float("inf")

    coarse = min(range(-150, 151), key=score)
    offset = min((coarse+i/100 for i in range(-100, 101)), key=score)
    if not np.isfinite(score(offset)):
        raise ValueError("insufficient overlapping position updates")

    def describe(section):
        distance, angle = errors(offset, section)
        return dict(frames=len(clock[section]), matched=len(distance),
                    median_distance_m=float(np.median(distance)), p95_distance_m=float(np.percentile(distance, 95)),
                    median_heading_difference_deg=float(np.median(angle)))

    report = dict(capture=capture, replay_sha256=audit["sha256"], frames_sha256=hashlib.sha256(frames).hexdigest(),
                  position_packets_sha256=hashlib.sha256(packets).hexdigest(), vehicle_id=vehicle,
                  effective_offset_replay_minus_probe_s=offset, fit=describe(slice(0, split)),
                  held_out=describe(slice(split, None)), maximum_interpolation_gap_s=.6,
                  interpretation="Effective offset includes clock origins and observation delays. A replay position is a recorded observation, not independent server truth.")
    # The upper belt anchor is at hull center in XZ. Evaluate only the final
    # plan preceding a logged release check, never an intermediate placement.
    checks = []
    for path in sorted((ROOT / "evidence/telemetry/trials" / capture).glob("moving-final*.jsonl")):
        plan = None
        for line in path.read_bytes().splitlines():
            entry = json.loads(line)
            if entry.get("kind") == "final_plan":
                plan = entry["feedback"]
                command = entry["command"]["decision"]
            if entry.get("kind") != "scheduled_release_check" or plan is None:
                continue
            if plan["height_reference_id"] != "coarse:4074714928:upper_belt":
                raise ValueError("expected hull-center horizontal reference")
            arrival = plan["aim_request_fire_at_game_clock"] + plan["flight_time_game_s"]
            index = np.searchsorted(rt, arrival + offset)
            if not (0 < index < len(rt)) or rt[index]-rt[index-1] > .6:
                raise ValueError("missing replay coverage at projected arrival")
            predicted = np.array(plan["desired_impact_position_km"])
            actual = np.array([np.interp(arrival+offset, rt, axis) for axis in rp.T])
            unit = np.interp(arrival, clock, scale)
            difference = (predicted - actual*unit)*1000
            later = arrival + offset + entry["lateness_seconds"]
            later_index = np.searchsorted(rt, later)
            if not (index <= later_index < len(rt)) or np.max(np.diff(rt[index-1:later_index+1])) > .6:
                raise ValueError("missing replay coverage for timing comparison")
            later_position = np.array([np.interp(later, rt, axis) for axis in rp.T])
            source_time = frame_clocks[plan["source_frame"]]
            start = source_time + offset
            end = arrival + offset
            left = np.searchsorted(rt, start-2)-1
            if left < 0 or np.max(np.diff(rt[left:index+1])) > .6:
                raise ValueError("replay gap in motion comparison")
            def position(t):
                return np.array([np.interp(t, rt, axis) for axis in rp.T])*unit*1000

            # Forward is the replay's net direction of travel during this
            # forecast. Both error vectors use exactly the same fixed axes.
            travel = position(end)-position(start)
            distance = np.linalg.norm(travel)
            if distance <= 1:
                raise ValueError("travel direction unresolved")
            forward = travel/distance
            right = np.array([forward[1], -forward[0]])
            def components(vector):
                return {"along_m": float(vector@forward), "right_m": float(vector@right)}

            # The recorded desired lead is relative to the modeled center at
            # release. Recover that center from the logged values directly.
            lead = np.array(plan["desired_reticle_offset_km"])*1000
            release = plan["aim_request_fire_at_game_clock"] + offset
            release_error = predicted*1000-lead-position(release)
            lead_error = lead-(position(end)-position(release))
            if not np.allclose(release_error+lead_error, difference):
                raise ValueError("displacement decomposition failed")
            motion = command["observed_motion_at_preparation"]
            def speed_over(a, b):
                return float(np.linalg.norm(position(b)-position(a))/(b-a)/2.6854)
            def yaw_rate_over(a, b):
                return float(np.degrees(np.interp(b,rt,ry)-np.interp(a,rt,ry))/(b-a))
            checks.append(dict(run=path.stem, flight_s=plan["flight_time_game_s"],
                               signed_error=components(difference), release_center_error=components(release_error),
                               flight_displacement_error=components(lead_error),
                               estimated_speed_kn=float(np.linalg.norm(motion["velocity_km_s"])/.0026854),
                               replay_chord_speed_kn_before=speed_over(start-2,start),
                               replay_chord_speed_kn_during_flight=speed_over(release,end),
                               estimated_turn_rate_deg_s=float(np.degrees(motion["turn_rate_rad_s"])),
                               replay_turn_rate_deg_s_before=yaw_rate_over(start-2,start),
                               replay_turn_rate_deg_s_during_flight=yaw_rate_over(release,end),
                               horizontal_forecast_error_m=float(np.linalg.norm(difference)),
                               travel_during_check_lateness_m=float(np.linalg.norm(later_position-actual)*unit*1000),
                               screen_error_px=entry["error_ui_pixels"], release_check_lateness_s=entry["lateness_seconds"]))
    report["scheduled_checks"] = checks
    (output / "training-track-comparison.json").write_text(json.dumps(report, indent=2))
    print(json.dumps(report))


if __name__ == "__main__":
    main()
