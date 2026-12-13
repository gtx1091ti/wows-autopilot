"""Prepare identical observed contacts for paired baseline/candidate trajectory replay."""
from datetime import datetime,timezone
from pathlib import Path
import argparse,hashlib,json,shutil,subprocess,sys,tempfile
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.world_state import WorldBuilder
from wows_autopilot.static_map_dimensions import load_default_static_maps

def compare(folder,cap_output=None):
    def load(p):return json.loads(p.read_bytes())
    plan=load(folder/'plan.json');trial=plan['terrain_trial']
    arena=load(folder/'actual-map.json')['public_map']
    source=ROOT/'wows_autopilot/battle_director.js'
    if not cap_output and hashlib.sha256(source.read_bytes()).hexdigest()!=plan['candidate_source_sha256']:raise ValueError('candidate source mismatch')
    recorded={}
    with (folder/'route.jsonl').open(encoding='utf8') as stream:
        for line in stream:
            r=json.loads(line)
            if 'pose' in r:recorded[r['sequence']]=r
    rows=[];builder=WorldBuilder(static_maps=load_default_static_maps())
    with (folder/'probe-journal-full.jsonl').open(encoding='utf8') as stream:
        for line in stream:
            fr=json.loads(line);now=datetime.fromisoformat(fr['utc']).replace(tzinfo=timezone.utc);w=builder.build(fr,now)
            if w.sequence not in recorded:continue
            enemies=[dict(id=str(s.entity_id),x=(s.map_xy[0]-.5)*arena['widthKm'],n=(.5-s.map_xy[1])*arena['heightKm'],
                          h=s.heading_degrees or 0,speed=0,active=True,kind=s.kind) for s in w.ships if not s.own and s.alive and s.map_xy is not None]
            rows.append(dict(recorded[w.sequence],clock=w.game_clock,enemies=enemies))
    if len(rows)!=len(recorded):raise ValueError('missing observed frame')
    with tempfile.TemporaryDirectory() as temp:
        tmp=Path(temp)
        for p in (ROOT/'wows_autopilot').glob('*.js'):shutil.copyfile(p,tmp/p.name)
        old=ROOT/'output/wp-plans/WP2b/battle_director.before.js'
        if hashlib.sha256(old.read_bytes()).hexdigest()!=plan['baseline_js_sha256']:raise ValueError('baseline source mismatch')
        shutil.copyfile(old,tmp/'battle_director.js')
        src=tmp/'samples.json';src.write_text(json.dumps(dict(map=arena,via=trial['via'],end=trial['end'],rows=rows)))
        subprocess.run(['node',str(ROOT/'tools/replay_island_contact.cjs'),str(src),str(tmp),str((cap_output or folder/'paired-paths.json').resolve())]+(['--gear-cap'] if cap_output else []),cwd=ROOT,check=True)
    return len(rows)
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('folder',type=Path);p.add_argument('--gear-cap-output',type=Path)
    args=p.parse_args();print(compare(args.folder,args.gear_cap_output))
