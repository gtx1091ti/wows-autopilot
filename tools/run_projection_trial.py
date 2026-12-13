"""Chain bounded camera acquisition and reference sampling without agent waits."""
import argparse,json,subprocess,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
SOURCE=Path('D:/Games/World_of_Warships/bin/13699633/res_mods/PnFMods/TelemetryProbe')


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--run-prefix',required=True);parser.add_argument('--aim-parts',action='store_true')
    parser.add_argument('--fire-shots',type=int,choices=(0,1,2),default=0);args=parser.parse_args()
    if args.aim_parts and args.fire_shots:raise ValueError('choose body placement or bounded firing')
    prefix=args.run_prefix
    if not prefix or any(c not in 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_' for c in prefix):raise ValueError('safe run prefix required')
    plan=json.loads((ROOT/'output/fire-control-live-trial-plan.json').read_text());capture=plan['capture_id']
    if not plan.get('projection_reference_authorized') or not plan.get('camera_inputs_authorized') or plan.get('manual_restart_pending'):
        raise ValueError('current authorized projection trial required')
    folder=ROOT/'evidence/telemetry/trials'/capture
    if any((folder/(prefix+suffix+'-summary.json')).exists() for suffix in ('-acquire','-reference')):raise ValueError('trial prefix already used')
    try:
        print(json.dumps({'phase':'acquiring_target','capture':capture}),flush=True)
        result=subprocess.run([sys.executable,str(ROOT/'tools/run_moving_aim_lab.py'),'--execute','--target-ship','PGSB210_Schlieffen',
            '--hold-seconds','0','--preaim-refresh','0.8','--parts','upper_belt','--seconds','35','--run-name',prefix+'-acquire'],
            cwd=ROOT,capture_output=True,text=True)
        if result.returncode:raise RuntimeError('acquisition process failed: '+result.stderr[-500:])
        acquired=json.loads((folder/(prefix+'-acquire-summary.json')).read_text())
        if acquired['capture_id']!=capture or acquired.get('failure') or not acquired.get('finished_all_parts'):
            raise RuntimeError('acquisition incomplete: '+str(acquired.get('failure')))
        print(json.dumps({'phase':'structured_firing' if args.fire_shots else 'sampling_reference','acquisition_packets':acquired['mouse_packets']}),flush=True)
        command=([sys.executable,str(ROOT/'tools/run_structured_fire_lab.py'),'--seconds','90','--shots',str(args.fire_shots),'--run-name',prefix+'-fire'] if args.fire_shots else
            [sys.executable,str(ROOT/'tools/run_projection_reference_lab.py'),'--seconds','40','--run-name',prefix+'-reference']+(['--aim-parts'] if args.aim_parts else []))
        result=subprocess.run(command,
            cwd=ROOT,capture_output=True,text=True)
        if result.returncode:raise RuntimeError('reference process failed: '+result.stderr[-500:])
        print(result.stdout.strip(),flush=True)
    finally:
        # Never resume or extend a capture. Close the probe after this bounded
        # sequence, including when one of its phases failed.
        (SOURCE/'pause.json').write_text(json.dumps({'state':'paused','reason':'projection_reference_trial_finished',
                                                   'resume_requires_user_confirmation':True}))


if __name__=='__main__':main()
