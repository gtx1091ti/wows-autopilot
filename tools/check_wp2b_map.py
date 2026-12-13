"""Verify training map wiring against the actual 110517 opening binding."""
import sys,json,math
from pathlib import Path
from datetime import datetime,timezone
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from tools.prepare_island_training import bind_frame
from wows_autopilot.navigation_map_binding import validate_navigation_map_binding
from wows_autopilot.static_map_dimensions import load_default_static_maps
from wows_autopilot.world_state import WorldBuilder
def compare():
    folder=ROOT/'evidence/telemetry/trials/asymmetric-battle-20261206T110517292028Z'
    plan=json.loads((folder/'asymmetric-bound-plan.json').read_bytes())
    frame=json.loads((folder/'asymmetric-bind-frame.json').read_bytes())
    builder=WorldBuilder(static_maps=load_default_static_maps())
    w=builder.build(frame,datetime.fromisoformat(frame['utc']).replace(tzinfo=timezone.utc))
    env,receipt=bind_frame(frame,datetime.fromisoformat(frame['utc']).replace(tzinfo=timezone.utc),archive_reference=True)
    assert env['public_map']==plan['public_map']
    expected=validate_navigation_map_binding(plan['public_map_report'],w,frame,public_map=plan['public_map'])
    assert expected==receipt
    ship=next(s for s in w.ships if s.own)
    opened=0
    with (folder/'director-frames.jsonl').open(encoding='utf8') as stream:
        for line in stream:
            f=json.loads(line);w1=builder.build(f,datetime.fromisoformat(f['utc']).replace(tzinfo=timezone.utc))
            assert validate_navigation_map_binding(env['report'],w1,f,public_map=env['public_map'])==validate_navigation_map_binding(plan['public_map_report'],w1,f,public_map=plan['public_map'])
            opened+=1
            if opened==20:break
    return dict(identical_opening_frames=opened,receipt=receipt,reference_spawn=dict(x=(ship.map_xy[0]-.5)*w.map_width_km,n=(.5-ship.map_xy[1])*w.map_height_km,h=ship.heading_degrees),spawn_source='observed asymmetric spawn only; training spawn requires independent observation')
if __name__=='__main__':
    (ROOT/'output/wp-reports/WP2b-map.json').write_text(json.dumps(compare(),indent=2))
