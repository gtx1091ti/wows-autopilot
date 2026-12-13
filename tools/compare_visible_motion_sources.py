"""Paired offline comparison of UI-only forecasts against archived replay tracks."""
import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
import sys
import xml.etree.ElementTree as ET

import numpy as np

from validate_replay_rudder import ROOT, read_track
sys.path.insert(0, str(ROOT))
from wows_autopilot.world_state import WorldBuilder


def encounter(capture, replay, schema):
    packets, _, _, _, _, digest = read_track(replay, schema)
    rt, east, north, _ = packets.T
    builder = WorldBuilder()
    rows = []
    counts = Counter()
    for line in (ROOT / "evidence/telemetry/trials" / capture / "frames.jsonl").read_bytes().splitlines():
        frame = json.loads(line)
        world = builder.build(frame, datetime.fromisoformat(frame["utc"]).replace(tzinfo=timezone.utc))
        enemy, = [s for s in world.ships if not s.own and s.alive]
        own, = [s for s in world.ships if s.own]
        fields = frame["components"]["visible_entities"][str(enemy.entity_id)]
        counts.update(fields.keys())
        if enemy.metric_xz_km and own.metric_xz_km and enemy.distance_km and enemy.heading_degrees is not None:
            rows.append((world.game_clock, *enemy.metric_xz_km, *own.metric_xz_km,
                         enemy.distance_km, np.radians(enemy.heading_degrees)))
    t, x, z, ox, oz, distance, yaw = np.array(rows).T
    xy = np.column_stack((x,z))*1000
    yaw = np.unwrap(yaw)
    # Fit clock origins on the first half only. Use identical calibrated metric
    # coordinates and unmodified observations to align both predictor variants.
    split = len(t)//2
    def replay_at(query):
        return np.column_stack((np.interp(query,rt,east),np.interp(query,rt,north)))
    def covered(query):
        i = rt.searchsorted(query).clip(1,len(rt)-1)
        return (query>=rt[0]) & (query<=rt[-1]) & (rt[i]-rt[i-1]<=.6)
    def loss(offset):
        q = t[:split]+offset
        ok = covered(q)
        if ok.mean()<.95:return np.inf
        return np.median(np.linalg.norm(xy[:split][ok]-replay_at(q[ok]),axis=1))
    coarse = min(range(-300,301),key=loss)
    offset = min((coarse+k/100 for k in range(-100,101)),key=loss)
    if not np.isfinite(loss(offset)):raise ValueError("could not align recording")
    own_xy = np.column_stack((ox,oz))*1000
    delta = xy-own_xy
    radial = np.linalg.norm(delta,axis=1)
    if np.any(radial<=0):raise ValueError("invalid radial distance")
    ranged = own_xy + delta * (distance*1000/radial)[:,None]
    errors = {"map":[], "range_and_map_bearing":[]}
    next_time = t[split]
    for i in range(split,len(t)):
        if t[i]<next_time or not covered(np.array([t[i]+offset+6]))[0]:continue
        start=t.searchsorted(t[i]-4)
        if i-start<5 or np.max(np.diff(t[start:i+1]))>1:continue
        stamps=t[start:i+1]-t[i]
        stamps-=stamps.mean()
        rate=(stamps@yaw[start:i+1])/(stamps@stamps)
        truth=replay_at([t[i]+offset+6])[0]
        for key,positions in (("map",xy),("range_and_map_bearing",ranged)):
            velocity=stamps@positions[start:i+1]/(stamps@stamps)
            # The regression velocity is centered on the window. Rotate it to
            # the middle of the flight and integrate the constant-turn arc.
            age=t[i]-np.mean(t[start:i+1])
            angle=rate*(age+3)
            c,s=np.cos(angle),np.sin(angle)
            v=np.array([c*velocity[0]+s*velocity[1],-s*velocity[0]+c*velocity[1]])
            predicted=positions[i]+6*np.sinc(3*rate/np.pi)*v
            errors[key].append(float(np.linalg.norm(predicted-truth)))
        next_time=t[i]+6
    return dict(capture=capture,replay_sha256=digest,offset_s=offset,enemy_component_counts=dict(counts),
                windows=len(errors["map"]),radial_difference_median_m=float(np.median(abs(distance*1000-radial))),
                metrics={key:dict(median_m=float(np.median(vals)),p90_m=float(np.percentile(vals,90)))
                         for key,vals in errors.items()})


if __name__=="__main__":
    schema=json.loads((ROOT/"sandbox/references/motion-research/schema-audit/field-index.json").read_text())
    archive=Path("D:/Games/World_of_Warships/replays")
    pairs=[("moving-aim-20261204T064907925535Z","155227"),("moving-aim-20261204T061652224503Z","152027")]
    results=[encounter(cap,next(archive.glob("20261204_"+stamp+"_*Schlieffen*")),schema) for cap,stamp in pairs]
    xml=ET.parse(ROOT/"assets/ui/13699633/gui/data/Components.xml")
    names={p.get("name") for p in xml.iter("property")}
    replay_names=[v[0] for v in schema.values()]
    report=dict(encounters=results,exact_replay_names_in_ui_schema=sorted(names.intersection(replay_names)),
                scope="Second half per encounter, same test origins and same constant-turn algorithm. No training or live input. Only exact UI property names checked.")
    (ROOT/"output/visible-motion-sources-review.json").write_text(json.dumps(report,indent=2))
    print(json.dumps(report))
