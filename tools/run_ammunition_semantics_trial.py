"""One authorized bounded live ammo-only experiment, using fresh public UI data.

No mouse, fire, navigation, or consumable inputs. Only number-row 1/2 are probed
under the existing foreground/process binding; all observations are archived.
"""
import argparse,json,time,sys,hashlib
from pathlib import Path
from datetime import datetime,timezone
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.windows_input import WindowBinding,Win32Backend,BoundedInput
from wows_autopilot.world_state import component_rows
from wows_autopilot.weapon_ui import decode_main_ui


def read(path):
    try:return json.loads(path.read_text(encoding='utf-8'))
    except (OSError,ValueError):return None


def signature(frame):
    own=frame['own_ship'];fire=own.get('fire_control',{});rows=component_rows(frame,'selfVehicle')
    vehicle=rows[0] if len(rows)==1 else {}
    guns=[g for g in component_rows(frame,'gun') if g.get('type')==0]
    return {'ammo_id':fire.get('selected_ammo_ids',{}).get('main'),
        'ammo_type':fire.get('ammo_parameters',{}).get('main',{}).get('ammoType'),
        'selected_weapon':vehicle.get('selectedWeapon'),'selected_ammo':vehicle.get('selectedAmmo'),
        'selected_next_ammo':vehicle.get('selectedNextAmmo'),'gun_states':[g.get('state') for g in guns],
        'can_force_reload':[w.get('canForceReload') for w in component_rows(frame,'weapon') if w.get('type')==0]}


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--execute',action='store_true');parser.add_argument('--wait-seconds',type=int,default=300);args=parser.parse_args()
    plan_path=ROOT/'output/ammunition-observation-plan.json';plan=read(plan_path)
    if not args.execute or not plan or not plan.get('automatic_tests_authorized'):raise ValueError('explicit restored automatic-test authorization required')
    if not 1<=args.wait_seconds<=300:raise ValueError('bounded initial wait required')
    identity=plan['capture_id'];limits=plan['capture_limits']
    if not 0<limits['wall_seconds']<=90 or not 0<limits['samples']<=180:raise ValueError('read-only probe budget mismatch')
    max_keys=plan.get('max_ammunition_calibration_key_pulses',0)
    if not 5<=max_keys<=8:raise ValueError('bounded ammo-key quota required')
    source=Path('D:/Games/World_of_Warships/bin/13699633/res_mods/PnFMods/TelemetryProbe')
    if hashlib.sha256((source/'Main.py').read_bytes()).hexdigest()!=plan['source_sha256']:raise ValueError('probe source changed')
    out=ROOT/'evidence/telemetry/trials'/identity;out.mkdir(parents=True,exist_ok=True)
    path=out/'frames.jsonl'
    if path.exists():raise ValueError('capture archive already exists; do not renew used budgets')
    binding=WindowBinding(**read(ROOT/'evidence/live-window.json'));io=BoundedInput(Win32Backend(binding))
    schema=read(ROOT/'assets/ui/13699633/weapon-ui-schema.json')
    begun=time.monotonic();first=None;context=None;seen=set();inputs=[];observations=[];phase='waiting_ready';phase_at=None;busy=False;baseline=None;key1_loaded=None;failure=None;completed=False
    def current():
        f=read(source/'snapshot.json')
        if not f or (f.get('probe_sampling',{}).get('capture_limits') or {}).get('id')!=identity:return None
        if not f.get('battle_started'):raise ValueError('active battle unavailable')
        info=component_rows(f,'battleInfo')
        if len(info)!=1 or info[0].get('battleType')!='TrainingBattle' or info[0].get('scenario')!='ST_Test' or info[0].get('isReplayPlaying') is not False:
            raise ValueError('armour training context required')
        if str(f['game_version']).split(',')[-1]!=plan['build'] or f['own_ship']['parameter_binding']['parameter_id']!=4074714928:raise ValueError('build or own ship changed')
        age=(datetime.now(timezone.utc)-datetime.fromisoformat(f['utc']).replace(tzinfo=timezone.utc)).total_seconds()
        if not -.1<=age<=1:raise ValueError('fresh capture required before any input')
        if context and (f['session'],f['battle_serial'])!=context:raise ValueError('battle changed')
        if io.backend.user.GetAsyncKeyState(0x1B)&0x8000:raise ValueError('Escape stop requested')
        io.check();return f
    def pulse(key,count):
        nonlocal busy
        for _ in range(count):
            f=current()
            if f is None or len(inputs)>=max_keys:raise ValueError('fresh frame and remaining key quota required')
            if (f.get('probe_sampling',{}).get('capture_elapsed_wall_seconds') or 0)>limits['wall_seconds']-2:raise ValueError('capture deadline too close for another key')
            if (source/'pause.json').exists():raise ValueError('probe already paused')
            row={'key':key,'sequence':f['sequence'],'game_clock':f['game_clock'],'at_utc':datetime.now(timezone.utc).isoformat(),'before':signature(f),'input_inserted':False}
            inputs.append(row);io.key_pulse(key,.06);row['input_inserted']=True
            (out/'ammo-inputs.json').write_text(json.dumps(inputs,ensure_ascii=False,indent=2),encoding='utf-8')
            time.sleep(.06)
        busy=False
    def same_loaded(a,b):return all(a.get(k)==b.get(k) for k in ('ammo_id','selected_weapon','selected_ammo','selected_next_ammo'))
    try:
        with path.open('x',encoding='utf-8') as archive:
            while True:
                ack=read(source/'paused-status.json')
                if ack and (ack.get('capture_limits') or {}).get('id')==identity and ack.get('sampling_active') is False:break
                if first is None and time.monotonic()-begun>args.wait_seconds:raise TimeoutError('capture never started')
                f=current()
                if f is None:time.sleep(.1);continue
                if first is None:first=time.monotonic();context=(f['session'],f['battle_serial']);print('capture_started',flush=True)
                if time.monotonic()-first>limits['wall_seconds']+5:raise TimeoutError('external capture deadline')
                marker=(f['session'],f['battle_serial'],f['sequence'])
                if marker not in seen:
                    seen.add(marker);archive.write(json.dumps(f,ensure_ascii=False)+'\n');archive.flush()
                    s=signature(f);now=f['game_clock'];ready=len(s['gun_states'])==4 and all(v==1 for v in s['gun_states'])
                    observations.append({'sequence':f['sequence'],'game_clock':now,'phase':phase,**s})
                    if any(v in (3,4) for v in s['gun_states']):busy=True
                    marker_ready=read(ROOT/'output/ammunition-hud-ready.json') or {}
                    hud_ready=(marker_ready.get('capture_id')==identity and marker_ready.get('session')==f['session'] and
                        marker_ready.get('battle_serial')==f['battle_serial'] and marker_ready.get('hwnd')==binding.hwnd)
                    if phase=='waiting_ready' and ready and hud_ready and decode_main_ui(f,schema)['state']=='decoded_ui_observation':
                        baseline=s;pulse('1',1);phase='after_single_one';phase_at=now
                        print(json.dumps({'phase':phase,'baseline':baseline}),flush=True)
                    elif phase=='after_single_one' and now-phase_at>=2:
                        pulse('1',2);phase='force_one';phase_at=now
                    elif phase=='force_one' and ready and (busy or now-phase_at>=3):
                        key1_loaded=s;pulse('2',2);phase='force_two';phase_at=now
                        print(json.dumps({'phase':phase,'loaded_after_one':s}),flush=True)
                    elif phase=='force_two' and ready and (busy or now-phase_at>=3):
                        if same_loaded(s,baseline):completed=True;phase='completed'
                        elif same_loaded(key1_loaded,baseline):pulse('1',2);phase='restore_one';phase_at=now
                        else:raise ValueError('neither calibrated key restored initial loaded signature')
                        print(json.dumps({'phase':phase,'loaded_after_two':s}),flush=True)
                    elif phase=='restore_one' and ready and (busy or now-phase_at>=3):
                        if not same_loaded(s,baseline):raise ValueError('initial loaded signature not restored')
                        completed=True;phase='completed'
                    if completed:break
                time.sleep(.08)
    except Exception as error:failure=str(error)
    finally:
        io.stop();io.release_all()
        current_fields=read(source/'fields.json')
        if current_fields and (current_fields.get('capture_limits') or {}).get('id')==identity:
            (source/'pause.json').write_text(json.dumps({'state':'paused','reason':'ammo_semantics_trial_finished','capture_id':identity}),encoding='utf-8')
        (out/'ammo-inputs.json').write_text(json.dumps(inputs,ensure_ascii=False,indent=2),encoding='utf-8')
        (out/'ammo-observations.json').write_text(json.dumps(observations,ensure_ascii=False,indent=2),encoding='utf-8')
        report={'capture_id':identity,'context':context,'records':len(seen),'completed':completed,'failure':failure,
            'last_phase':phase,'native_key_pulses':len(inputs),'main_fire_inputs':0,'navigation_inputs':0,
            'initial':baseline,'final':observations[-1] if observations else None,
            'key_mapping_or_loaded_semantics_verified':False,'notes':'Inspect recorded transitions; experiment completion alone is not semantic validation.'}
        (out/'ammo-trial-summary.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
        print(json.dumps(report,ensure_ascii=False),flush=True)


if __name__=='__main__':main()
