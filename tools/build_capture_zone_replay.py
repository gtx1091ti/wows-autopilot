"""Bind an official replay to an existing capture and enrich its map objectives."""
import argparse
from datetime import datetime,timezone
import hashlib,json
from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from tools.audit_replay_motion import read_archive,packets
from wows_autopilot.capture_zones import ZoneTimeline,verified_match,capture_zones
from wows_autopilot.world_state import WorldBuilder
from wows_autopilot.static_map_dimensions import load_default_static_maps


def build(folder,archive):
    headers,_,stream,digest=read_archive(archive);bound=json.loads((folder/'asymmetric-bind-frame.json').read_text(encoding='utf8'))
    if not verified_match(headers[0],bound):raise ValueError('replay header and full observed roster do not match capture')
    timeline=ZoneTimeline()
    for kind,time,payload in packets(stream):
        if kind in (5,7):timeline.observe(kind,time,payload)
    if not timeline.zones:raise ValueError('no schema-bound control zones in replay')
    builder=WorldBuilder(static_maps=load_default_static_maps());rows={}
    bound_world=builder.build(bound,datetime.fromisoformat(bound['utc']).replace(tzinfo=timezone.utc))
    with (folder/'director-frames.jsonl').open(encoding='utf8') as source:
        for line in source:
            f=json.loads(line);world=builder.build(f,datetime.fromisoformat(f['utc']).replace(tzinfo=timezone.utc))
            if (world.source_session,world.battle_serial,world.map_name)!=(bound_world.source_session,bound_world.battle_serial,bound_world.map_name):
                raise ValueError('map identity changed inside capture')
            geometry=world
            if (not (world.map_calibration or {}).get('bounds_native') and
                    (bound_world.map_calibration or {}).get('bounds_native') and
                    all(a and b and abs(a/b-1)<.005 for a,b in
                        ((world.map_width_km,bound_world.map_width_km),(world.map_height_km,bound_world.map_height_km)))):
                geometry=bound_world
            rows[str(world.sequence)]=capture_zones(f,geometry,timeline)
    report={'capture_id':folder.name,'source_file':archive.name,'source_sha256':digest,'build':'13699633',
        'source':'same-build local InteractiveZone and BattleLogic definitions; full roster, mode, scenario, zone index and map coordinates checked',
        'coverage':'by_frame covers captured frames only; transitions include the entire official replay',
        'transitions':{str(v['initial']['index']):{'entity_id':k,'initial':v['initial'],'events':v['events']} for k,v in timeline.zones.items()},'by_frame':rows}
    output=folder/'capture-zones.json';temp=output.with_suffix('.tmp');temp.write_text(json.dumps(report,ensure_ascii=False,separators=(',',':')),encoding='utf8');temp.replace(output)
    print(folder.name,'frames',len(rows),'zones',len(timeline.zones),'bound rows',sum('radius_km' in z for r in rows.values() for z in r))

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('folder',type=Path);parser.add_argument('archive',type=Path)
    args=parser.parse_args();build(args.folder,args.archive)
