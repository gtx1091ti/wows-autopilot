"""Replay both release selectors behind CombatLoop.prepare on identical strategy proposals."""
import copy
from contextlib import nullcontext
from unittest.mock import patch
from datetime import datetime,timezone
import hashlib
import importlib.util
import json
import math
from pathlib import Path
import sys
from types import SimpleNamespace
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from wows_autopilot.combat_loop import CombatLoop
from wows_autopilot.director_training_bridge import DirectorTrainingBridge
from wows_autopilot.motion_runtime import load_shared_motion

def load(p):return json.loads(p.read_bytes())

def compare(cap,*,passive=False):
    folder=ROOT/'evidence/telemetry/trials'/cap
    base=ROOT/'evidence/telemetry/trials/wp6-shore-20261207T050132Z/source-snapshot/wows_autopilot/shore_escape.py'
    digest=load(ROOT/'output/wp-plans/WP6-shore-map-bound-reference/plan.json')['source_hashes']['wows_autopilot/shore_escape.py']
    old_guard=None
    if passive:
        source=ROOT/'evidence/telemetry/trials/wp6-s3-shards-20261207T070622Z'
        manifest=load(source/'plan.json')['source_hashes']
        base=source/'source-snapshot/wows_autopilot/shore_escape.py';digest=manifest['wows_autopilot/shore_escape.py']
        guard=source/'source-snapshot/wows_autopilot/navigation_validation.py'
        if hashlib.sha256(guard.read_bytes()).hexdigest()!=manifest['wows_autopilot/navigation_validation.py']:
            raise ValueError('guard baseline mismatch')
        gs=importlib.util.spec_from_file_location('wows_autopilot.before_passive_coast',guard)
        gm=importlib.util.module_from_spec(gs);gs.loader.exec_module(gm)
        old_guard=gm.validate_navigation
    if hashlib.sha256(base.read_bytes()).hexdigest()!=digest:raise ValueError('selector baseline mismatch')
    spec=importlib.util.spec_from_file_location('wows_autopilot.baseline_shore_escape',base)
    old=importlib.util.module_from_spec(spec);spec.loader.exec_module(old)
    pub=load(folder/'director-public-map.json');profile=load(ROOT/'output/live-motion-profile.json')
    schema=load(ROOT/'assets/ui/13699633/weapon-ui-schema.json')
    model,bundle=load_shared_motion(ROOT,profile)
    provider=DirectorTrainingBridge(ROOT,pub,interval=1.,use_live_weapon_ranges=True,motion_bundle=bundle)
    w,h=pub['widthKm'],pub['heightKm']
    arena=dict(build='13699633',map=pub['mapName'],scenario='asymm_3point_coop',width_km=w,height_km=h)
    def blocked(x,n):
        return not(.5<x<w-.5 and .5<n<h-.5) or any(math.hypot(x-w/2-c['x'],n-h/2-c['n'])<c['radiusKm']+.4 for c in pub['obstacles'])
    class SameProposal:
        use_live_weapon_ranges=True
        def observe(self,*args):return copy.deepcopy(saved)
    def loop(source):
        return CombatLoop(profile,arena,ROOT/'assets/parameters/13699633',SimpleNamespace(width=1920,height=1080),blocked,
                          verify_loadout=False,weapon_coordinator=SimpleNamespace(ui_schema=schema),decision_provider=source,
                          allowed_auxiliary_kinds=set(),use_live_weapon_ranges=True,motion_model=model)
    current,previous=loop(provider),loop(SameProposal());previous.shore_escape=old.ShoreEscape()
    with (folder/'director-training.jsonl').open(encoding='utf8') as fp:
        decisions={v['source_frame'] for v in map(json.loads,fp) if v.get('kind')=='tactical_decision' and (v.get('navigation') or {}).get('control')}
    changes=[];free=0;active=0
    try:
        with (folder/'director-frames.jsonl').open(encoding='utf8') as fp:
            for f in map(json.loads,fp):
                utc=datetime.fromisoformat(f['utc']).replace(tzinfo=timezone.utc)
                now=f['game_clock'];d=current.prepare(f,now,utc,planning_only=True)
                if not d.get('foundation'):continue
                saved=d['foundation']
                with patch('wows_autopilot.combat_loop.validate_navigation',old_guard) if old_guard else nullcontext():
                    before=previous.prepare(f,now,utc,planning_only=True)
                if f['sequence'] not in decisions or d['motion'].obstructed:continue
                free+=1
                active+=int(bool(d['navigation'].get('shore_release')))
                if before['navigation']['control']!=d['navigation']['control']:
                    changes.append(dict(seq=f['sequence'],reason=(saved['proposal']['strategy'].get('navigationGuard') or {}).get('reason'),
                        actual=dict(gear=d['world'].telegraph,rudder=d['world'].rudder_command),
                        original=before['navigation']['control'],current=d['navigation']['control'],
                        original_release=before['navigation'].get('shore_release'),current_release=d['navigation'].get('shore_release')))
    finally:provider.close()
    return dict(capture=cap,free=free,active_release=active,changed=changes)

if __name__=='__main__':
    rows=[]
    for cap in load(ROOT/'output/wp-plans/WP2/plan.json')['replay_captures']:
        rows.append(compare(cap,passive='--passive' in sys.argv));print(cap,rows[-1]['free'],len(rows[-1]['changed']),flush=True)
    name='WP6-passive-free-replay.json' if '--passive' in sys.argv else 'WP6-shore-intent-free-replay.json'
    (ROOT/'output/wp-reports'/name).write_text(json.dumps(rows,indent=2))
