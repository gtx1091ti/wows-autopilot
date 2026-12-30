"""Request another battle or finish in port from verified terminal screens.

The observer path uses distinct UI heartbeats and small visual checks. It never
presses a generic confirmation. The legacy full-screen path is available only
without PortObserver and outside results-only mode. Exit 0 records a submitted
action. The calling daemon verifies a new battle independently.
"""
import argparse
import ctypes as C
import hashlib
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from wows_autopilot.vision import character_mean_score
from wows_autopilot.post_battle_survey import SurveyDismissal, survey_action
from wows_autopilot.viewport_contract import image_content_rect
from wows_autopilot.port_flow import PortFlow
from wows_autopilot.continuation import UNPOSTED_STATES, request_record, review_results, review_terminal, review_open_exit
from wows_autopilot.runtime_paths import probe_directory
from wows_autopilot.task_focus import DutyMenuInput, ForegroundUnavailable, menu_owner, resume_menu
from wows_autopilot.windows_input import MenuCursorNotPressed
from wows_autopilot.probe_readiness import check_live_rearm
from wows_autopilot.results_view import measure_solo_result, measure_solo_exit, measure_spectator_return, scan_results, scan_exit_again

NEXT = re.compile(r'^(?:下一场|继续战斗|再次战斗|再来一局|开始新战斗)[!！]?$')
LEAVE = re.compile(r'^(?:返回港口|回到港口|离开战斗|退出战斗)$')
CONFIRM = re.compile(r'^(确定|确认|是|离开|返回港口|退出)$')


def unique_label(lines, pattern):
    hits=[(t,p) for t,p in lines if pattern.fullmatch(t)]
    return hits[0] if len(hits)==1 else None


def open_spectator_menu(check,press,*,pause=time.sleep):
    """Two distinct heartbeats on the same spectator screen before one Escape."""
    prior=check()
    if not prior:return False
    pause(.55)
    current=check()
    if (not current or current['session']!=prior['session']
            or current['battle_serial']!=prior['battle_serial']
            or current['changes'][-1]['seq']!=prior['changes'][-1]['seq']
            or current['seq']<=prior['seq'] or current['at']<=prior['at']):
        return False
    press('escape')
    pause(1.1)
    return True


def request_again(read, check, click, *, pause=time.sleep, clock=time.time, output=None, measure=None,
                  follow_quit=False):
    """At most one reservation, including a spectator-to-results transition."""
    prior=check()
    if not prior and follow_quit:
        # The modal may already be gone before the first button scan. The
        # caller's check still enforces the original session and battle.
        for _ in range(6):
            pause(.35)
            prior=check()
            if prior:break
    if not prior:
        return 'unverified'
    result=_request_on_view(prior,read,check,click,pause,clock,output,measure,follow_quit)
    if (not follow_quit or prior.get('in_battle') is not True
            or result not in ('no_unique_button','label_changed','geometry_changed','view_changed')):
        return result
    # The game can remove ConfirmExitBattleModalWindow between observations.
    # Only an independently verified ResultsScreen from this same match can
    # replace it. Never reuse the old panel's pixels, point or pending intent.
    for _ in range(6):
        pause(.35)
        current=check()
        if not current:continue
        if current.get('session')!=prior['session'] or current.get('battle_serial')!=prior['battle_serial']:
            return 'view_changed'
        if current.get('in_battle') is not False:continue
        if (current['seq']<=prior['seq'] or current['at']<=prior['at']
                or current['changes'][-1]['seq']<=prior['seq']):
            return 'view_changed'
        return _request_on_view(current,read,check,click,pause,clock,output,measure,True)
    return result


def _request_on_view(prior,read,check,click,pause,clock,output,measure,follow_quit):
    point=measure(prior) if measure else None
    if follow_quit and point is None and measure and prior.get('in_battle') is False:
        # Build 13699633 ResultsScreen IDS_AGAIN starts at 2.2 s and fades
        # in for .3 s. Never treat that time estimate as proof of visibility.
        change=prior['changes'][-1]
        for _ in range(5):
            if not 0<=clock()-change['at']<2.5:break
            pause(.55)
            fresh=check()
            if (not fresh or fresh['session']!=prior['session'] or fresh['battle_serial']!=prior['battle_serial']
                    or fresh.get('in_battle') is not False or fresh['changes'][-1]['seq']!=change['seq']):
                return 'view_changed'
            if fresh['seq']<=prior['seq'] or fresh['at']<=prior['at']:continue
            prior=fresh
            point=measure(prior)
            if point is not None:break
    if point is None:
        first=unique_label(read('results'), NEXT)
        if first is None:
            return 'no_unique_button'
    pause(.55)
    if point is None and unique_label(read('results-confirm'), NEXT)!=first:
        return 'label_changed'
    current=check()
    if (not current or current['seq']<=prior['seq'] or current['at']<=prior['at']
            or current.get('in_battle') is not prior.get('in_battle')
            or current['changes'][-1]['seq']!=prior['changes'][-1]['seq']
            or current['session']!=prior['session'] or current['battle_serial']!=prior['battle_serial']):
        return 'view_changed'
    if point is not None:
        if measure(current)!=point:
            return 'geometry_changed'
    else:
        point=first[1]
    stamp=clock()
    if not 0<=stamp-current['at']<=1.5:
        return 'stale'
    # Reserve before input: a helper failure during a click must not authorize
    # another attempt. Only the next battle's event is evidence of success.
    print(request_record(current,stamp),file=output,flush=True)
    click(point)
    return 'requested'


def finish_in_port(serial, flow, io, backend, check, terminal, read_screen, measure_back, *,
                   pause=time.sleep, clock=time.time, timeout=75, measure_exit=None, passive_sunk_wait=0):
    """Terminal path with no matchmaking capability. A menu click is not a port receipt."""
    from tools.queue_asymmetric_port import process_port, port_reader
    if flow is None or type(serial) is not int or serial<=0:
        raise RuntimeError('missing final battle binding')
    if type(passive_sunk_wait) is not int or not 0<=passive_sunk_wait<=600:
        raise ValueError('invalid post-sinking observation budget')
    start=clock()
    opened=left=False
    watching=False
    cursor_misses=0
    rejected_seq=-1

    def bound():
        check()
        current=terminal()
        if current and current[0].get('battle_serial')!=serial:
            raise RuntimeError('battle changed while returning')
        return current

    def spectator():
        current=bound()
        if review_open_exit(current,serial=serial,now=clock(),build=flow.build,returning=True):
            return current[0]

    def modal():
        current=bound()
        if current and current[0].get('in_battle') is True and review_terminal(
                current,serial=serial,now=clock(),build=flow.build,returning=True):
            return current[0]

    # If sunk before the round ends, only leave a confirmed spectator
    # screen. Never press Escape while alive, loading or able to respawn.
    while clock()-start<max(timeout,passive_sunk_wait):
        try:
            current=bound()
            if current and current[0].get('in_battle') is False:
                if passive_sunk_wait:start=clock()  # separate post-quit budget
                break
            # Re-entry only. If the sunk client does not offer a verified
            # exit, keep watching this same match for its natural quit.
            # No additional Escape, pointer transport or enrollment.
            if not watching and passive_sunk_wait and clock()-start>=timeout:
                if not (modal() or spectator()):
                    raise TimeoutError('unverified spectator at return deadline')
                watching=True
                print(json.dumps(dict(kind='waiting_for_sunk_quit',serial=serial)),flush=True)
            if watching:
                if current and current[1].get('phase') in ('alive','respawning'):
                    raise RuntimeError('spectator state was revoked')
                pause(.5)
                continue
            if not opened and not left and spectator():
                opened=open_spectator_menu(spectator,io.key_pulse,pause=pause)
            before=None if left else modal()
            if before and before['seq']>rejected_seq:
                def confirm(*,advance=False):
                    snapshot=modal()
                    if (not snapshot or snapshot['session']!=before['session'] or
                            snapshot['changes'][-1]['seq']!=before['changes'][-1]['seq'] or
                            advance and (snapshot['seq']<=before['seq'] or snapshot['at']<=before['at'])):
                        return None
                    if measure_exit is not None:
                        point=measure_exit(snapshot)
                        # On the native dialog the heading is "Confirm" and
                        # "Leave battle?" is the question. Never click either.
                        return ('btn_ok',point) if point is not None else None
                    return unique_label(read_screen('final-exit'),LEAVE)
                choice=confirm()
                if choice:
                    pause(.55)
                    if clock()-start<timeout and confirm(advance=True)==choice:
                        def recheck():
                            if confirm(advance=True)!=choice:raise RuntimeError('exit modal changed')
                        try:
                            io.click(choice[1],before_press=recheck)
                        except MenuCursorNotPressed:
                            # Estuary: the hover was displaced after two valid
                            # observations. Discard the point and require two
                            # new heartbeats. Escape and posted clicks stay spent.
                            cursor_misses+=1
                            if cursor_misses>2:raise
                            latest=bound()
                            rejected_seq=max(before['seq'],latest[0]['seq'] if latest else -1)
                            print(json.dumps(dict(kind='final_exit_cursor_miss',attempt=cursor_misses,
                                                  serial=serial,seq=rejected_seq)),flush=True)
                        else:
                            left=True
            pause(.35)
        except ForegroundUnavailable as lost:
            # A focus interruption may span the spectator/results transition.
            # Keep issued requests, drop the old modal and re-read the match.
            # 'clock' is also used to validate wall-clock heartbeats.
            # Pass the remaining budget into the monotonic waiting clock.
            resume_menu(io,lost,remaining=max(timeout,passive_sunk_wait if watching else 0)-(clock()-start))
            continue
    else:
        raise TimeoutError('no verified port or results after final match')

    visual=port_reader(backend,check,lambda _:None)
    def observe(phase=None):
        if phase=='results':
            current=bound()
            if not review_results(current,serial=serial,now=clock(),build=flow.build,returning=True):
                return 'unknown',None
            if clock()-current[0]['changes'][-1]['at']<2.5:
                return 'unknown',None
            point=measure_back(current[0])
            if point is not None:return 'return',point
        return visual(phase)

    def close_verified_window(before_press):
        # Close by the client's own menu key only after two matching
        # heartbeats and one final state check. Do not activate a guessed
        # default button; on results that could be another enrollment.
        check()
        io.key_pulse('escape',duration=.06,before_press=before_press)

    # PortFlow dismisses surveys without a rating, then checks the port
    # through two fresh observations. No enrollment arguments are supplied.
    process_port(None,None,io,backend,check,observe,flow=flow,return_only=True,
                 close_results=close_verified_window,
                 timeout=max(.1,timeout-(clock()-start)),settle_port=2.)
    return dict(verified_port=True,queue_clicks=0,battle_serial=serial)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--evidence', type=Path, default=None)
    group=parser.add_mutually_exclusive_group()
    group.add_argument('--results-only', type=int, metavar='BATTLE_SERIAL')
    group.add_argument('--final-port', type=int, metavar='BATTLE_SERIAL')
    args = parser.parse_args()
    import numpy as np
    from PIL import ImageGrab
    from wows_autopilot.windows_input import MenuInput, Win32Backend, WindowBinding, POINT, physical_client_coordinates
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    folder = args.evidence or ROOT / 'output/auto-task' / ('dead-exit-' + stamp)
    folder.mkdir(parents=True, exist_ok=True)
    backend,io=menu_owner(Win32Backend(WindowBinding(**json.loads(
        (ROOT/'evidence/live-window.json').read_bytes()))),ROOT,probe_directory())
    engine = None
    def ocr(image):
        nonlocal engine
        if engine is None:
            from rapidocr_onnxruntime import RapidOCR
            engine=RapidOCR(use_angle_cls=False)
        return engine(image)
    steps = []
    def observe_port(detail):
        if len(steps)<40:
            steps.append(dict(step='port_transition',detail=detail[:160]))
        if os.environ.get('WOWS_AUTO_TASK')=='1':
            from wows_autopilot.error_log import startup
            startup(ROOT,'port_transition',detail=detail[:160])
    flow = PortFlow.installed(probe_directory(),report=observe_port)
    def verify_reentry():
        if os.environ.get('WOWS_AUTO_TASK')=='1':
            digest=hashlib.sha256((ROOT/'sandbox/TelemetryProbe/Main.py').read_bytes()).hexdigest()
            check_live_rearm(probe_directory(),digest)
    initial_battle = (int(os.environ['WOWS_EXIT_SERIAL']) if os.environ.get('WOWS_EXIT_SERIAL')
                      and isinstance(io,DutyMenuInput) else None)
    latest = None

    def observe_phase():
        nonlocal initial_battle, latest
        latest = None
        if flow is None:
            return None
        current = flow.read(terminal=True)
        if current is None:
            return None
        sample,row = current
        latest = sample
        serial = sample.get('battle_serial')
        if type(serial) is int and serial>0:
            if initial_battle is not None and initial_battle != serial:
                raise RuntimeError('battle changed during exit observation')
            initial_battle = serial
        return row

    def grab(rect):
        io.check()
        with physical_client_coordinates(backend.user):
            origin=POINT(rect.left,rect.top)
            if not backend.user.ClientToScreen(backend.binding.hwnd,C.byref(origin)):
                raise RuntimeError('button origin unavailable')
            tile=ImageGrab.grab(bbox=(origin.x,origin.y,origin.x+rect.width,origin.y+rect.height),
                                all_screens=True)
            io.check()
            return tile

    def measure(snapshot):
        modal=snapshot.get('in_battle') is True
        if modal:
            point=measure_solo_exit(grab,snapshot,backend.binding,now=time.time(),build=flow.build,full_row=True)
            if point is None:
                point=measure_solo_exit(grab,snapshot,backend.binding,now=time.time(),build=flow.build)
        else:
            point=measure_solo_result(grab,snapshot,backend.binding,now=time.time(),build=flow.build)
        steps.append(dict(step='exit_geometry' if modal else 'result_geometry',
                          matched=point is not None,seq=snapshot['seq']))
        return point

    def read_screen(name):
        io.check()
        point = POINT(0, 0)
        bound = backend.binding
        if args.results_only is not None or (flow is not None and name in ('results','results-confirm')):
            modal=latest is not None and latest.get('in_battle') is True
            scan=scan_exit_again if modal else scan_results
            lines=scan(grab,ocr,latest,bound)
            steps.append(dict(step=name,button_pair=bool(lines) if not modal else None,
                              spectator_button=bool(lines) if modal else None,observation=observe_phase()))
            return lines
        with physical_client_coordinates(backend.user):
            if not backend.user.ClientToScreen(bound.hwnd, C.byref(point)):
                raise RuntimeError('window origin unavailable')
            image = ImageGrab.grab(bbox=(point.x, point.y, point.x + bound.width, point.y + bound.height), all_screens=True)
        image.save(folder / (name + '.png'))
        rect = image_content_rect(image)
        if image.size != (rect.width, rect.height):
            image = image.crop(rect.box)
        data, _ = ocr(np.asarray(image.convert('RGB'))[:, :, ::-1].copy())
        lines, unfiltered = [], []
        for quad, raw, score in data or ():
            text = re.sub(r'\s+', '', raw)
            center = tuple(sum(p[i] for p in quad)/4 for i in (0,1))
            if 0 <= center[0] < image.width and 0 <= center[1] < image.height:
                row = text, rect.client_point(center, image.size)
                unfiltered.append(row)
                if character_mean_score(raw, score) >= (.90 if args.results_only is not None else .85):
                    lines.append(row)
        if survey_action(unfiltered) != survey_action(lines):
            raise RuntimeError('ambiguous survey before confidence filtering')
        steps.append({'step': name, 'lines': [t for t, _ in lines], 'observation': observe_phase()})
        return lines

    def guard(*,allow_missing=False):
        # Automatic task stopped (an operator interaction outside the battle, user 2026-12-13).
        if os.environ.get('WOWS_AUTO_TASK') == '1' and (ROOT / 'output/auto-task-stop.json').exists():
            raise RuntimeError('auto task stop requested')
        phase = observe_phase()
        if flow is not None and phase is None and not allow_missing:
            raise RuntimeError('missing fresh terminal heartbeat')
        if phase and (phase.get('phase') in ('alive','respawning') or
                      not allow_missing and phase.get('phase') in ('port_candidate','daily_rewards')):
            raise RuntimeError('exit no longer applicable: '+phase['phase'])
        return (latest,phase) if latest else None

    survey=SurveyDismissal()
    def observe(name):
        return survey.observe(read_screen,name,io.click,guard)

    result = {'clicked': None, 'confirmed': None, 'next_battle': False, 'escape_pressed': False}
    try:
        if args.final_port is not None:
            owner=os.environ.get('WOWS_FINAL_SESSION')
            task_path=probe_directory().parent/'AutoTask'/'auto-task.json'
            def check_final():
                io.check()
                for attempt in range(4):
                    try:
                        state=json.loads(task_path.read_bytes())
                        break
                    except (OSError,ValueError):
                        if attempt==3:raise
                        time.sleep(.02)
                if (not owner or state.get('session')!=owner or state.get('battle_seq')!=args.final_port
                        or not 0<=time.time()-state['at']<=6 or (ROOT/'output/auto-task-stop.json').exists()):
                    raise RuntimeError('final return stopped or client changed')
            def terminal():
                return flow.read(terminal=True)
            def measure_back(snapshot):
                return measure_solo_result(grab,snapshot,backend.binding,now=time.time(),
                                           build=flow.build,return_control=True)
            def measure_exit(snapshot):
                point=measure_spectator_return(grab,snapshot,backend.binding,now=time.time(),build=flow.build)
                steps.append(dict(step='final-exit',verified_button=point is not None,serial=args.final_port,
                                  sequence=snapshot['seq']))
                return point
            receipt=finish_in_port(args.final_port,flow,io,backend,check_final,terminal,read_screen,measure_back,
                                   measure_exit=measure_exit,passive_sunk_wait=int(os.environ.get('WOWS_WAIT_SUNK','0')))
            print(json.dumps(receipt),flush=True)
            result.update(state='port_verified',**receipt)
            return 0
        def check_screen():
            # A partial heartbeat during the window change cannot authorize
            # anything. Let the bounded observer see a subsequent fresh one.
            current=guard(allow_missing=True)
            if current is None:return None
            review=review_results if args.results_only is not None else review_terminal
            serial=args.results_only if args.results_only is not None else initial_battle
            if review(current,serial=serial,now=time.time(),build=flow.build):
                verify_reentry()
                return current[0]
            return None
        if flow is not None or args.results_only is not None:
            from io import StringIO
            deadline=time.monotonic()+30.
            posted=False
            while True:
                staged=StringIO() if isinstance(io,DutyMenuInput) else None
                def reserve():
                    nonlocal posted
                    posted=True
                    print(staged.getvalue(),end='',flush=True)
                def click_again(point):
                    origin=latest
                    def recheck():
                        current=check_screen()
                        if (not current or current['session']!=origin['session']
                                or current['seq']<origin['seq'] or current['changes'][-1]['seq']!=origin['changes'][-1]['seq']):
                            raise RuntimeError('results changed during hover; no press issued')
                    if staged is None:
                        io.click(point,before_press=recheck)
                    else:
                        io.post_continuation(point,recheck,reserve)
                    result['cursor_verified_input_inserted']=True
                def spectator():
                    current=guard(allow_missing=True)
                    if review_open_exit(current,serial=initial_battle,now=time.time(),build=flow.build):
                        return current[0]
                    return None
                try:
                    follow=args.results_only is None
                    if follow and not result['escape_pressed'] and not check_screen():
                        result['escape_pressed']=open_spectator_menu(spectator,io.key_pulse)
                    try:
                        result['state']=request_again(read_screen,check_screen,click_again,measure=measure,
                                                       follow_quit=follow,output=staged)
                    except MenuCursorNotPressed:
                        if staged is None or posted or io.cancel.is_set():raise
                        result['state']='cursor_not_pressed'
                    result['next_battle']=result['state']=='requested'
                    if (staged is not None and not posted and initial_battle is not None
                            and result['state'] in UNPOSTED_STATES):
                        # Preserve an already verified spectator modal for
                        # the return-only worker. No second Escape here.
                        result.update(unposted=True,battle_serial=initial_battle)
                    elif (not result['next_battle'] and result['escape_pressed'] and
                            check_screen() and latest.get('in_battle') is True):
                        io.key_pulse('escape')
                    return 0 if result['next_battle'] else 2
                except ForegroundUnavailable as lost:
                    if posted or result.get('cursor_verified_input_inserted'):raise
                    resume_menu(io,lost,remaining=deadline-time.monotonic())
                    latest=None
                    continue
        lines = observe('screen')
        choice = unique_label(lines, NEXT) or unique_label(lines, LEAVE)
        if choice is None:
            guard()
            io.key_pulse('escape')
            result['escape_pressed'] = True
            time.sleep(.9)
            lines = observe('menu')
            choice = unique_label(lines, NEXT) or unique_label(lines, LEAVE)
        if choice is None:
            if result.get('escape_pressed'):
                guard()
                io.key_pulse('escape')  # close the menu again; nothing recognizable
            result['state'] = 'no_exit_button'
            return 2
        guard()
        if NEXT.search(choice[0]):
            verify_reentry()
            print(request_record(latest,time.time()),flush=True)
        io.click(choice[1])
        result['clicked'] = choice[0]
        result['next_battle'] = bool(NEXT.search(choice[0]))
        time.sleep(1.0)
        confirm = unique_label(observe('confirm'), CONFIRM)
        if confirm is not None:
            guard()
            io.click(confirm[1])
            result['confirmed'] = confirm[0]
            time.sleep(.8)
            observe('after')
        result['state'] = 'exit_clicked'
        return 0
    finally:
        io.release_all()
        result['ocr_loaded']='rapidocr_onnxruntime' in sys.modules
        result['steps'] = steps
        (folder / 'result.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
        print(json.dumps(result, ensure_ascii=False), flush=True)


if __name__ == '__main__':
    sys.exit(main())
