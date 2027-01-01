"""Run one bounded asymmetric battle; optionally verify the port and queue a new stage."""
import argparse
import json
import os
import subprocess
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from tools import run_director_training as host
from wows_autopilot.queue_return import QueueReturned
from wows_autopilot.error_log import startup


def _warm_geometry():
    # Compilation needs no capture, no simulated pose and no game input. It
    # overlaps the separate port worker rather than consuming the first lease.
    from time import perf_counter
    start=perf_counter()
    from wows_autopilot.alpha_capsule import warm_readonly_kernel
    warm_readonly_kernel()
    return round((perf_counter()-start)*1000,2)


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--execute',action='store_true')
    entry=parser.add_mutually_exclusive_group()
    entry.add_argument('--plan',default=str(ROOT/'output/asymmetric-battle-live-plan.json'))
    entry.add_argument('--next-battle',action='store_true',help='stage a fresh capture, then wait for and execute the next asymmetric match')
    entry.add_argument('--await-staged',action='store_true',help='wait before queue for the first playable HUD, bind once and execute')
    entry.add_argument('--take-over',action='store_true',help='stage a fresh capture inside the battle already running and take it over (feedback.md 33)')
    parser.add_argument('--auto-queue',action='store_true',help='with --next-battle, verify port/ship/mode and click Battle once')
    parser.add_argument('--queue-wait-seconds',type=int,default=900)
    parser.add_argument('--seconds',type=int);parser.add_argument('--shots',type=int)
    parser.add_argument('--fire-mode',choices=('single','salvo'));parser.add_argument('--wait-seconds',type=int,default=30)
    parser.add_argument('--torpedoes',action=argparse.BooleanOptionalAction,default=None,
                        help='automatic queue and takeover enable torpedo mode by default')
    args=parser.parse_args(argv)
    if not args.execute:raise ValueError('explicit --execute required; preparing code does not authorize inputs')
    if args.auto_queue and not args.next_battle:raise ValueError('--auto-queue requires --next-battle')
    from wows_autopilot.client_data.profile import local_required
    from wows_autopilot.client_data.worker import VARIABLE,DutyWorker,wait_ready
    token=os.environ.get(VARIABLE)
    local=None
    if local_required(ROOT):
        if not token:
            local=DutyWorker(ROOT)
            token=local.token
        try:
            receipt=wait_ready(ROOT,token)
            print(json.dumps(dict(contact_worker=receipt)),flush=True)
        except BaseException:
            if local:local.close()
            raise
    else:token=None
    try:
        return run_battle(args,token)
    finally:
        if local:local.close()


def run_battle(args,token):
    if args.await_staged or args.next_battle or args.take_over:
        from tools.prepare_asymmetric_battle import stage,await_binding
        if not 1<=args.queue_wait_seconds<=1800:raise ValueError('bounded prequeue wait required')
        if args.next_battle or args.take_over:
            from types import SimpleNamespace
            startup(ROOT,'preparing_battle',takeover=args.take_over)
            staged=stage(SimpleNamespace(deploy=True,authorized_capture=True,take_over=args.take_over,auto_queue=args.auto_queue,seconds=1800 if args.seconds is None else args.seconds,
                shots=200 if args.shots is None else args.shots,role_default=args.shots is None,fire_mode=args.fire_mode or 'salvo',no_secondary=False,no_consumables=False))
            print('Take over running battle:' if args.take_over else 'Next asymmetric battle:',staged['capture_id'],
                'current_battle_poll' if args.take_over else staged['probe_activation'],flush=True)
        staged_path=ROOT/'output/asymmetric-battle-staged-plan.json'
        if not args.take_over and not args.auto_queue:
            print('Queue owner: operator. Return to port, verify the requested supported ship and Asymmetric Battle, then click Battle. Waiting for the bound HUD.',flush=True)
        staged_id=host.read(staged_path).get('capture_id')
        try:
            if args.auto_queue:
                from concurrent.futures import ThreadPoolExecutor
                with ThreadPoolExecutor(max_workers=1,thread_name_prefix='shore-kernel') as pool:
                    warm=pool.submit(_warm_geometry)
                    vision_python=ROOT/'.venv/Scripts/python.exe'
                    try:
                        subprocess.run([str(vision_python),'-X','utf8','-X','faulthandler','-u',
                                        str(ROOT/'tools/queue_asymmetric_port.py'),staged_id,'--source',str(host.SOURCE)],
                                       check=True,stdout=sys.stderr,stderr=subprocess.STDOUT,
                                       creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
                    except subprocess.CalledProcessError as exc:
                        print(f'port worker exit: {exc.returncode} (0x{exc.returncode & 0xffffffff:08X})',file=sys.stderr,flush=True)
                        raise
                    try:
                        elapsed=warm.result()
                    except Exception as exc:
                        # This job holds no map. The normal bound geometry
                        # constructor still has to succeed before steering.
                        print('Shore kernel precompile failed',type(exc).__name__,str(exc),file=sys.stderr,flush=True)
                    else:
                        print(json.dumps({'shore_kernel_warm_ms':elapsed}),flush=True)
            startup(ROOT,'waiting_for_hud',capture=staged_id)
            bound=await_binding(staged_path,args.queue_wait_seconds)
            startup(ROOT,'hud_bound',capture=staged_id)
        except QueueReturned as returned:
            # A return is terminal even if cleanup fails. Never turn it into
            # an automatic retry, and never call this a completed battle.
            origin,evidence=returned.args
            print(json.dumps(dict(completion='matchmaking_returned',capture_id=staged_id,
                                  queue_return=evidence)),flush=True)
            finish_returned_attempt(staged_id,origin)
            return
        except (TimeoutError,OSError,subprocess.CalledProcessError):
            from tools.cancel_unstarted_asymmetric import cancel
            try:
                attempt=ROOT/'evidence/telemetry/trials'/staged_id/'port-queue-attempt.json'
                resolved=None
                if attempt.exists():
                    intervention=operator_intervention()
                    if intervention is None:
                        raise ValueError('queue click was reserved; its outcome must be resolved before cancelling')
                    resolved=resolve_queue_attempt(attempt,intervention)
                try:cancelled=cancel(staged_id)
                except BaseException:
                    if resolved is not None:resolved.replace(attempt)  # the battle may have started: keep the marker
                    raise
                if resolved is None and os.environ.get('WOWS_REPLAY_ONLY','1')=='1':
                    from wows_autopilot.replay_retention import discard_cancelled_preflight
                    discard_cancelled_preflight(ROOT,cancelled)
            except (ValueError,OSError) as error:
                print('Preflight cancellation could not verify an unused capture:',error,flush=True)
            raise
        args.plan=bound['plan']
    plan=host.read(Path(args.plan))
    if not isinstance(plan,dict):raise ValueError('bound asymmetric plan unavailable')
    knife=(plan.get('combat_profile') or {}).get('solver')=='knife_destroyer'
    modes=plan.get('authorized_fire_modes') or []
    if len(modes)!=1:raise ValueError('one explicit formal firing mode required')
    call=['--execute','--navigation','--seconds',str(args.seconds if args.seconds is not None else plan.get('training_seconds')),
        '--shots',str(args.shots if args.shots is not None else plan.get('max_main_fire_events')),
        '--fire-mode',args.fire_mode or modes[0],'--wait-seconds',str(args.wait_seconds)]
    if plan.get('secondary_lock_authorized') is True:call.append('--secondary')
    if plan.get('consumables_authorized') is True:call.append('--consumables')
    automatic=args.auto_queue or args.take_over
    torpedoes=(automatic or knife) if args.torpedoes is None else args.torpedoes
    if (plan.get('combat_profile') or {}).get('solver')=='open_water_gunnery':
        torpedoes=torpedoes and plan.get('firing_allowed') is True and args.shots!=0
    if torpedoes:
        from wows_autopilot.fleet_weapons import battery
        parameter=(plan.get('battle_identity') or {}).get('own_parameter_id')
        torpedoes=bool(parameter is not None and battery(parameter)['torpedo'])
    if torpedoes:call.append('--torpedo-cycle-trial')
    print('Asymmetric run: torpedo mode', 'enabled' if torpedoes else 'disabled',flush=True)
    from wows_autopilot.replay_retention import compact, snapshots
    packing = os.environ.get('WOWS_REPLAY_ONLY','1') == '1'
    previous = snapshots(ROOT) if packing else set()
    from wows_autopilot.sandbox_replay_codec import REPLAY_NAMES
    if packing and any((ROOT/'evidence/telemetry/trials'/plan['capture_id']/name).exists() for name in REPLAY_NAMES):
        raise ValueError('replay already exists, cannot reuse capture')
    from wows_autopilot.client_data.worker import Ticket
    ticket=Ticket(ROOT,plan,token) if token else None
    try:
        report = host.main(call,battle_mode='asymmetric',plan_path=Path(args.plan),contact_ticket=ticket)
    finally:
        if ticket:ticket.close()
    if packing and isinstance(report,dict) and report.get('capture_id')==plan.get('capture_id'):
        published={}
        count=compact(ROOT,host.SOURCE,report['capture_id'],previous,published=published)
        print(json.dumps({'verified_replay_frames':count,**published}),flush=True)
        if published and os.environ.get('WOWS_AUTO_TASK')!='1':
            # Single-run CLI has no persistent daemon. Only run after the host has exited.
            from wows_autopilot.replay_finalizer import ReplayFinalizer
            from wows_autopilot.runtime_paths import replay_directory
            worker=ReplayFinalizer(replay_directory(),lambda file,error:print('replay retained:',file,error))
            try:worker.submit(published['replay_capture'],published['replay_sha256']).result()
            finally:worker.close()
    return report


def finish_returned_attempt(identity,origin):
    from tools.cancel_unstarted_asymmetric import cancel
    from wows_autopilot.replay_retention import discard_cancelled_preflight
    folder=ROOT/'evidence/telemetry/trials'/identity
    attempt=folder/'port-queue-attempt.json'
    record=json.loads(attempt.read_bytes())
    if (record.get('capture_id')!=identity or record.get('state')!='reserved'
            or record.get('origin')!=origin or not origin):
        raise ValueError('queue reservation changed during return')
    resolved=folder/'port-queue-returned.json'
    if resolved.exists():raise ValueError('return already recorded')
    attempt.rename(resolved)
    try:
        cancelled=cancel(identity,root=ROOT,source=host.SOURCE)
    except BaseException:
        resolved.rename(attempt)
        raise
    if os.environ.get('WOWS_REPLAY_ONLY','1')=='1':
        resolved.unlink()
        discard_cancelled_preflight(ROOT,cancelled)


def operator_intervention():
    """The automatic task's stop request when it was an operator interaction outside the battle."""
    if os.environ.get('WOWS_AUTO_TASK')!='1':return None
    try:stop=json.loads((ROOT/'output/auto-task-stop.json').read_bytes())
    except (OSError,ValueError):return None
    return stop.get('operator_intervention') if isinstance(stop,dict) else None


def resolve_queue_attempt(attempt,intervention):
    """The operator took over the port after our queue click (user 2026-12-13): the click's outcome is theirs."""
    record=json.loads(attempt.read_bytes())
    record.update(state='resolved_operator_intervention',operator_intervention=intervention)
    resolved=attempt.with_name('port-queue-attempt-resolved.json')
    resolved.write_text(json.dumps(record,ensure_ascii=False),encoding='utf8')
    attempt.unlink()
    return resolved


if __name__=='__main__':main()
