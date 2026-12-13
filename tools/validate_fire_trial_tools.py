"""Exercise the inspection CLI on explicit synthetic success/failure captures."""
import json,subprocess,sys,tempfile,hashlib
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'tests'));sys.path.insert(0,str(ROOT))
from test_fire_trial_validation import FireTrialTests


def main():
    fixture=FireTrialTests();fixture.setUp()
    bundle=json.loads((ROOT/'assets/parameters/13699633/PGSB210_Schlieffen.json').read_text())
    mount=next(v for k,v in bundle['raw_ship']['A_Artillery'].items() if k.startswith('HP_') and isinstance(v,dict) and v.get('ammoList'))
    ammo=bundle['ammunition'][mount['ammoList'][0]]['id']
    for f in fixture.frames:
        f['own_ship']['fire_control']['selected_ammo_ids']['main']=ammo
        f['own_ship']['fire_control']['ammo_parameters']['main']['id']=ammo
    results=[]
    with tempfile.TemporaryDirectory() as directory:
        folder=Path(directory);frames=folder/'frames.jsonl';pause=folder/'pause.json';actions=folder/'actions.json';plan=folder/'plan.json'
        pause.write_text(json.dumps(fixture.pause));actions.write_text(json.dumps(fixture.actions))
        plan.write_text(json.dumps({'build':'13699633','capture_id':'trial-1'}))
        for name,expected in (('synthetic_complete_fields',0),('synthetic_missing_landing_point',2)):
            if expected==2:
                for f in fixture.frames:f['own_ship']['fire_control']['hoop'].pop('hitPos')
            frames.write_text('\n'.join(json.dumps(f) for f in fixture.frames))
            output=folder/(name+'.json')
            command=[sys.executable,str(ROOT/'tools/inspect_fire_control_capture.py'),'--frames',str(frames),
                     '--pause-status',str(pause),'--actions',str(actions),'--plan',str(plan),'--output',str(output)]
            completed=subprocess.run(command,capture_output=True,text=True,timeout=20)
            if completed.returncode!=expected:raise AssertionError(completed.stderr or completed.stdout)
            report=json.loads(output.read_text())
            assert report['weapon_release_authorized'] is False and report['main_lock_semantics_verified'] is False
            results.append({'case':name,'exit_code':completed.returncode,'trial_steps_supported':report['trial_steps_supported'],
                            'complete_query_records':report['complete_query_records'],'missing':report['missing_field_counts'],
                            'weapon_release_authorized':False})
    result={'synthetic_inputs_only':True,'live_capture_reviewed':False,'game_inputs_sent':0,'cases':results,
            'validator_sha256':hashlib.sha256((ROOT/'wows_autopilot/fire_trial_validation.py').read_bytes()).hexdigest()}
    (ROOT/'output/fire-trial-validator-check.json').write_text(json.dumps(result,indent=2))
    print(json.dumps(result,indent=2))


if __name__=='__main__':main()
