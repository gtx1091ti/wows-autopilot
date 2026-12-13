"""Bind a WP2b observation to the existing map pipeline; read-only preflight."""
import argparse,json,sys
from datetime import datetime,timezone
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from wows_autopilot.island_training_binding import bind_island_navigation
from wows_autopilot.static_map_dimensions import load_default_static_maps
from wows_autopilot.world_state import WorldBuilder,component_rows

def bind_frame(frame,now,*,archive_reference=False):
    info=component_rows(frame,'battleInfo')
    if len(info)!=1 or info[0].get('mapName')!='IDS_SPACES/22_TIERRA_DEL_FUEGO' or info[0].get('isReplayPlaying') is not False:
        raise ValueError('expected a live-captured Tierra del Fuego frame')
    if not archive_reference and info[0].get('battleType')!='TrainingBattle':
        raise ValueError('training mode required')
    world=WorldBuilder(static_maps=load_default_static_maps()).build(frame,now)
    return bind_island_navigation(ROOT,world,frame)

if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('frame',type=Path);ap.add_argument('--historical-reference',action='store_true')
    args=ap.parse_args()
    frame=json.loads(args.frame.read_bytes())
    stamp=datetime.fromisoformat(frame['utc']).replace(tzinfo=timezone.utc) if args.historical_reference else datetime.now(timezone.utc)
    _,receipt=bind_frame(frame,stamp,archive_reference=args.historical_reference)
    print(json.dumps(receipt))
