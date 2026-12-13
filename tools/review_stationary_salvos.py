"""Join one archived Schlieffen training trial to its matching replay salvos."""
import argparse
import hashlib
import json
from bisect import bisect_right
from math import cos, sin
from pathlib import Path
import struct
import sys

from audit_replay_motion import ROOT, packets, read_archive

SCHEMA = ROOT / "sandbox/references/motion-research/schema-audit"
sys.path.insert(0, str(SCHEMA))
from wows_replay_parser.gamedata.alias_registry import AliasRegistry
from wows_replay_parser.gamedata.def_loader import DefLoader
from wows_replay_parser.gamedata.entity_registry import EntityRegistry


class Arguments:
    def __init__(self, payload):
        self.payload = payload
        self.offset = 0

    def read(self, layout):
        fmt = struct.Struct("<"+layout)
        result = fmt.unpack_from(self.payload, self.offset)
        self.offset += fmt.size
        return result

    def count(self):
        n, = self.read("B")
        if n == 255:
            raise ValueError("extended array outside this small training trial")
        return n

    def finish(self):
        if self.offset != len(self.payload):
            raise ValueError("schema did not consume complete packet")


def decode(name, data, own, enemy, ammo):
    args = Arguments(data)
    events = []
    if name == "receiveShellInfo":
        fields = args.read("7IBBh")
        for _ in range(args.count()):
            args.read("I")
        # In this build arg3 is the matched enemy ID and arg5 matches the
        # per-shell ID. Leave the unnamed damage/material arguments uninterpreted.
        if fields[0] == ammo and fields[3] == enemy:
            events.append(("target_report", fields[5], None))
    else:
        for _ in range(args.count()):
            if name == "receiveArtilleryShots":
                params, owner, salvo = args.read("Iii")
                for _ in range(args.count()):
                    shot = args.read("8fHH3f")
                    if owner == own and params == ammo:
                        events.append(("created", shot[8], salvo))
            else:
                owner, hit_type = args.read("iB")
                for _ in range(args.count()):
                    x, y, z, shot_id, present = args.read("3fHB")
                    if present not in (0, 1):
                        raise ValueError("invalid terminal ballistics presence flag")
                    if present:
                        args.read("6f?f")
                    if owner == own:
                        events.append(("ended", shot_id, (hit_type, (x,y,z))))
    args.finish()
    return events


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("replay", type=Path)
    args = parser.parse_args()
    evidence = json.loads((ROOT/"output/final-stationary-live-review.json").read_text())
    log = Path(evidence["source"])
    raw = log.read_bytes()
    if hashlib.sha256(raw).hexdigest() != evidence["source_sha256"]:
        raise ValueError("trial log differs from reviewed capture")
    clicks = [r for line in raw.splitlines() if (r:=json.loads(line))["kind"]=="shot_outcome"]
    with (log.parent/"frames.jsonl").open(encoding="utf-8") as f:
        frame = json.loads(next(f))
    header, _, stream, digest = read_archive(args.replay)
    if frame["game_version"] != header[0]["clientVersionFromExe"] or not frame["game_version"].endswith(",13699633"):
        raise ValueError("recording build mismatch")
    own_ui = str(frame["own_ship"]["uiId"])
    vehicles = frame["components"]["visible_entities"]
    own = vehicles[own_ui]["vehicle"]["id"]
    enemy, = [v["vehicle"]["id"] for k,v in vehicles.items() if k!=own_ui]
    ammo = frame["own_ship"]["fire_control"]["selected_ammo_ids"]["main"]
    registry = EntityRegistry(AliasRegistry.from_file(SCHEMA/"defs/alias.xml"))
    registry.register(DefLoader(SCHEMA/"defs").load("Avatar"))
    wanted = {"receiveArtilleryShots", "receiveShotKills", "receiveShellInfo"}
    methods = {i:m.name for i,m in registry.get("Avatar").client_methods_by_index.items() if m.name in wanted}
    if set(methods.values()) != wanted:
        raise ValueError("incomplete event mapping")
    salvos, shells, recipients = {}, {}, set()
    pose_times, poses = [], []
    for kind, timestamp, payload in packets(stream):
        if kind==10 and len(payload)==45 and struct.unpack_from("<I",payload)[0]==enemy:
            pose_times.append(timestamp)
            poses.append((*struct.unpack_from("<3f",payload,8),struct.unpack_from("<f",payload,32)[0]))
        if kind != 8:
            continue
        recipient, method, length = struct.unpack_from("<III",payload)
        if method not in methods or recipient in (own,enemy):
            continue
        if length != len(payload)-12:
            raise ValueError("method payload size mismatch")
        events = decode(methods[method], payload[12:], own, enemy, ammo)
        for event, shot_id, value in events:
            recipients.add(recipient)
            if event=="created":
                if shot_id in shells:
                    raise ValueError("ambiguous shot ID")
                shells[shot_id]={"shot_id":shot_id,"created":timestamp}
                salvos.setdefault(value,[]).append(shells[shot_id])
            else:
                if event in shells[shot_id]:
                    raise ValueError("duplicate shot event")
                shells[shot_id][event]=timestamp
                if event=="ended":
                    shells[shot_id]["raw_hit_type"], point = value
                    pose_index=bisect_right(pose_times,timestamp)-1
                    if pose_index<0 or timestamp-pose_times[pose_index]>.6:
                        raise ValueError("target pose unavailable at terminal event")
                    x,y,z,yaw=poses[pose_index]
                    dx,dy,dz=point[0]-x,point[1]-y,point[2]-z
                    shells[shot_id]["endpoint_relative_native"]={
                        "right":cos(yaw)*dx-sin(yaw)*dz,"up":dy,"forward":sin(yaw)*dx+cos(yaw)*dz}
    if len(recipients)!=1 or len(salvos)!=len(clicks) or len(clicks)!=4:
        raise ValueError("click-to-salvo identity check failed")
    groups=sorted(salvos.values(),key=lambda group:group[0]["created"])
    offsets=[g[0]["created"]-c["input_game_clock"] for c,g in zip(clicks,groups)]
    if max(offsets)-min(offsets)>.2:
        raise ValueError("salvo timing inconsistent with click train")
    output=[]
    for click, group in zip(clicks,groups):
        ends=[s["ended"]-s["created"] for s in group if "ended" in s]
        reports=[s["target_report"]-s["created"] for s in group if "target_report" in s]
        output.append(dict(click=click["number"],shells=group,target_reports=len(reports),
                           hp_loss=click["observed_hp_loss"],ui_flight_s=click["flight_time_s"],
                           end_minus_creation_s=ends,report_minus_creation_s=reports))
    result=dict(capture=evidence["capture_id"],replay_sha256=digest,log_sha256=evidence["source_sha256"],
                click_to_creation_offset_span_s=max(offsets)-min(offsets),salvos=output,
                notes=["Two clock origins; click-to-server latency is unidentifiable from this match alone.",
                       "A missing endpoint or target report is an unknown outcome. Event times are replay packet timestamps."])
    out=ROOT/"output/stationary-salvo-event-review.json"
    out.write_text(json.dumps(result,indent=2))
    print(json.dumps(result))


if __name__=="__main__":
    main()
