"""Use the current full battle strategy, then compare the two navigation guards."""
import json
from collections import Counter
from datetime import datetime,timezone
from types import SimpleNamespace

from replay_shore_guard import ROOT,Controls,load_shared_motion,validate_navigation,evaluate
from wows_autopilot.combat_loop import CombatLoop
from wows_autopilot.director_training_bridge import DirectorTrainingBridge


def run(*,candidate=False,integrated=False):
    cap='asymmetric-battle-20261206T123500505983Z'
    folder=ROOT/'evidence/telemetry/trials'/cap
    read=lambda p:json.loads(p.read_bytes())
    public=read(folder/'director-public-map.json');profile=read(ROOT/'output/live-motion-profile.json')
    schema=read(ROOT/'assets/ui/13699633/weapon-ui-schema.json')
    model,bundle=load_shared_motion(ROOT,profile)
    provider=DirectorTrainingBridge(ROOT,public,interval=1.,use_live_weapon_ranges=True,motion_bundle=bundle)
    arena=dict(build='13699633',map=public['mapName'],scenario='asymm_3point_coop',width_km=public['widthKm'],height_km=public['heightKm'])
    import math
    def blocked(x,n):
        w,h=arena['width_km'],arena['height_km']
        return not(.5<x<w-.5 and .5<n<h-.5) or any(math.hypot(x-w/2-c['x'],n-h/2-c['n'])<c['radiusKm']+.4 for c in public['obstacles'])
    controller=CombatLoop(profile,arena,ROOT/'assets/parameters/13699633',SimpleNamespace(width=1920,height=1080),blocked,
                          verify_loadout=False,weapon_coordinator=SimpleNamespace(ui_schema=schema),decision_provider=provider,
                          allowed_auxiliary_kinds=set(),use_live_weapon_ranges=True,motion_model=model)
    rows=[]
    try:
        for line in (folder/'director-frames.jsonl').open(encoding='utf8'):
            frame=json.loads(line);seq=frame['sequence']
            if seq>797:break
            d=controller.prepare(frame,frame['game_clock'],datetime.fromisoformat(frame['utc']).replace(tzinfo=timezone.utc),planning_only=True)
            if seq<525:continue
            world=d['world'];motion=d['motion'];desired=Controls(**d['navigation']['control'])
            args=(world,frame,motion,desired,model.parameters,public,d['torpedoes'],world.game_clock)
            original=validate_navigation(*args,dynamics=model)
            if integrated:
                from wows_autopilot.navigation_validation import validate_navigation as deployed
                verdict=deployed(*args,dynamics=model,confirmed_contact=bool(d['navigation'].get('shore_release')))
            else:verdict=evaluate(*args,dynamics=model)
            rows.append(dict(sequence=seq,obstructed=motion.obstructed,
                             source=d['foundation']['proposal']['sourceSequence'],desired=d['navigation']['control'],
                             current_allowed=original['allowed'],candidate_allowed=verdict['allowed'],
                             candidate_key=verdict.get('proposed_key'),reasons=[h['kind'] for h in verdict['hazards']],
                             release=d['navigation'].get('shore_release')))
    finally:
        provider.close()
    dest='WP6-deployed-director-shore.json' if integrated else 'WP6-candidate-director-shore.json' if candidate else 'WP6-current-director-shore.json'
    (ROOT/'output/wp-reports'/dest).write_text(json.dumps(rows,indent=2))
    print(len(rows),Counter((r['desired']['telegraph'],r['candidate_allowed']) for r in rows if r['obstructed']))


if __name__=='__main__':
    import sys
    if '--integrated' in sys.argv:
        run(integrated=True)
    elif '--candidate' not in sys.argv:
        raise SystemExit('Use --integrated for the current code or --candidate for the isolated candidate.')
    else:
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        import shutil,subprocess
        with TemporaryDirectory() as td:
            root=Path(td);engine=root/'wows_autopilot';engine.mkdir()
            for js in (ROOT/'wows_autopilot').glob('*.js'):
                shutil.copyfile(js,engine/js.name)
            shutil.copyfile(ROOT/'output/wp-plans/WP6-guard-candidate/battle_director.js',engine/'battle_director.js')
            worker=root/'tools/director_training_worker.cjs';worker.parent.mkdir()
            shutil.copyfile(ROOT/'tools'/worker.name,worker)
            for p in (worker,engine/'surface_ship_catalog.js'):
                p.write_text(p.read_text().replace("root=path.resolve(__dirname,'..')","root=process.cwd()"))
            popen=subprocess.Popen
            def launch(args,*a,**kw):
                if Path(args[1]).name==worker.name:args=[args[0],str(worker),*args[2:]]
                return popen(args,*a,**kw)
            with patch.object(subprocess,'Popen',launch):run(candidate=True)
