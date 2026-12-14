from pathlib import Path
import json,collections,sys,argparse
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from types import SimpleNamespace as NS
from wows_autopilot.sandbox_replay_codec import iter_frames,capture_replay
from wows_autopilot.combat_runtime import can_start_tracking
from wows_autopilot.main_reload_observation import decode_main_reload
from wows_autopilot.weapon_ui import decode_main_ui
root=ROOT/'assets/ui/13699633'
schema=json.loads((root/'weapon-ui-schema.json').read_bytes())
unit=json.loads((root/'schlieffen-reload-seconds.json').read_bytes())
def verify(folder):
    rows={};result=collections.Counter()
    for s in iter_frames(capture_replay(folder),with_tracks=False):
        rows[s['source_frame']]=s
    for l in (folder/'director-frames.jsonl').open('rb'):
        f=json.loads(l);i=f['sequence']
        if i not in rows:continue
        rec=rows[i];uid=rec.get('target_id')
        if uid is None:continue
        board=rec['sandbox'];mapping=board['map'];ships=board['ships']
        actor=next((x for x in ships if x['team']=='own'),None)
        target=next((x for x in ships if x['id']==str(uid)),None)
        if not target or not actor:continue
        xy=lambda s:((s['x']-.5)*mapping['width_km'],(.5-s['y'])*mapping['height_km'])
        world=NS(ships=[NS(own=True,metric_xz_km=xy(actor))],sequence=i)
        subject=NS(metric_xz_km=xy(target))
        ui=decode_main_ui(f,schema)
        countdown=decode_main_reload(f,schema,f['game_clock'],unit_validation=unit)
        status=rec.get('reload_view') or {}
        left=status.get('remaining_seconds')
        result['target_frames']+=1
        ok=can_start_tracking(world,f,subject,status,ui,countdown)
        if status.get('wide_reload') and left is not None and left>status['preaim_seconds']+2:
            result['long_reload_frames']+=1
            if ok:result['long_reload_started']+=1
        if ok:result['gate_open']+=1
        if ok and status.get('wide_reload'):result['before_zoom']+=1
    return result

if __name__=='__main__':
    ap=argparse.ArgumentParser(description='Evaluate permission to begin observing the selected ship on archived HUD frames.')
    ap.add_argument('folders',nargs='+',type=Path)
    args=ap.parse_args()
    print(json.dumps({d.name:dict({'long_reload_started':0},**verify(d)) for d in args.folders},indent=2))
