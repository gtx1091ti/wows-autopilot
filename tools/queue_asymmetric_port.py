"""Verified, one-shot port return and queue for an already staged asymmetric battle."""
from pathlib import Path
import argparse,ctypes as C,json,os,re,sys,time
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from wows_autopilot.vision import character_mean_score
from wows_autopilot.post_battle_survey import survey_action
from wows_autopilot.port_flow import PortFlow, PortPreparationBlocked
from wows_autopilot.port_button import header_region, measure_header
from wows_autopilot.probe_readiness import check_live_rearm
from wows_autopilot.queue_return import queue_origin
from wows_autopilot.viewport_contract import image_content_rect
from wows_autopilot.task_focus import DutyMenuInput, ForegroundUnavailable, menu_owner, resume_menu
from wows_autopilot.windows_input import MenuCursorNotPressed


def port_letterbox(image):
    """Compatibility accessor for the original vertical-only diagnostics."""
    rect=image_content_rect(image)
    return rect.top,image.height-rect.box[3]


def locate_port_button(image,engine):
    """Visual cross-check only after two verified port heartbeats.

    A colored region cannot authorize a click. Require one centered, filled
    button with the exact label inside it. Unknown layouts use full OCR.
    """
    import cv2
    import numpy as np
    from PIL import Image
    rect=image_content_rect(image)
    w,h=rect.width,rect.height
    if w<600 or h<350:return None
    span=min(w,h*16/9)
    pad=(.12 if h>=1440 else .15)*span
    left,right=int(w/2-pad),int(w/2+pad)
    top=rect.top
    crop=image.crop((rect.left+left,top,rect.left+right,top+int(h*.10))).convert('RGB')
    if h>2160:
        # Bound the input to the local OCR engine without resizing the full frame.
        crop=crop.resize((round(crop.width*2160/h),216),Image.Resampling.LANCZOS)
    rgb=np.asarray(crop)
    mask=cv2.inRange(rgb,(140,35,0),(245,115,50))
    _,_,stats,_=cv2.connectedComponentsWithStats(mask)
    cw,ch=crop.size
    boxes=[(x,y,bw,bh) for x,y,bw,bh,area in stats[1:].tolist()
           if .30*ch<=bh<=.58*ch and 2.7<=bw/bh<=3.65 and area>=.55*bw*bh
           and abs(x+bw/2-cw/2)<=.06*cw and 0<=y<.18*ch]
    if len(boxes)!=1:return None
    x,y,bw,bh=boxes[0]
    data,_=engine(rgb[:,:,::-1].copy())
    hits=[]
    for quad,raw,score in data or ():
        text=''.join(raw.split())
        if character_mean_score(raw,score)<.90:continue
        if text in ('随机战斗','人机战斗','训练战斗','排位战','对决','返回港口','回到港口'):
            return 'unknown',None
        if text=='加入战斗':
            hits.append(tuple(sum(p[i] for p in quad)/4 for i in (0,1)))
    if len(hits)>1:return 'unknown',None
    if not hits:return None
    u,v=hits[0]
    if abs(u-x-bw/2)>.18*bw or abs(v-y-bh/2)>.25*bh:return 'unknown',None
    return 'queue',rect.client_point((left+u*(right-left)/cw,v*int(h*.10)/ch),(w,h))


def classify(image,engine,*,observations=None,review=None,phase=None):
    import numpy as np
    from PIL import Image
    original_width,original_height=image.size
    if review is not None:
        review.clear()
        review.update(size=image.size,threshold=.90,regions=[])
    if min(original_width,original_height)<=0:return 'unknown',None
    rect=image_content_rect(image)
    if review is not None:
        review.update(top_pad=rect.top,bottom_pad=image.height-rect.box[3],
                      left_pad=rect.left,right_pad=image.width-rect.box[2])
    if (rect.width,rect.height)!=image.size:
        image=image.crop(rect.box)
    native=image
    original_width,original_height=image.size
    height=1440
    width=max(1,round(original_width*height/original_height))
    image=image.resize((width,height),Image.Resampling.LANCZOS)
    def client(point):
        return rect.client_point(point,(width,height))
    def labels(box,*,original=False,unfiltered=None,card_center=None):
        x,y,r,b=box
        # Keep text proportions; the queue button is centred, ship panel right anchored.
        anchor=1 if x>=.75 else .5
        span=min(width,2560)
        left=max(0,int(width*anchor+(x-anchor)*span))
        right=min(width,int(width*anchor+(r-anchor)*span))
        if x==0 and r==1:left,right=0,width
        area=(left,int(y*height),right,int(b*height))
        if card_center is not None:
            cx,cy=card_center
            area=(max(left,cx-164),max(area[1],cy-52),min(right,cx+164),min(area[3],cy+52))
        if original:
            actual=tuple(round(v*(original_width/width if i%2==0 else original_height/height))
                         for i,v in enumerate(area))
            tile=native.crop(actual)
        else:
            tile=image.crop(area)
        crop=np.asarray(tile.convert('RGB'))[:,:,::-1].copy()
        data,_=engine(crop)
        if review is not None:
            # Fixed categories only. Do not write account names or raw OCR output.
            region=dict(box=box,lines=len(data or ()),scores={})
            if original:region['original_pixels']=True
            review['regions'].append(region)
        result=[]
        for quad,raw,score in data or ():
            text=re.sub(r'\s+','',raw)
            confidence=character_mean_score(raw,score)
            if review is not None:
                category={'加入战斗':'button','非对称战斗':'mode','更改战斗模式':'mode_selector',
                          '随机战斗':'other_mode','人机战斗':'other_mode','训练战斗':'other_mode',
                          '排位战':'other_mode','关闭':'close','返回港口':'return','回到港口':'return',
                          '登录':'login','重新连接':'reconnect'}.get(text)
                if ship_label(text):category='ship'
                if category:
                    scores=region['scores']
                    scores[category]=max(scores.get(category,0),round(confidence,4))
            if observations is not None and re.search(
                    r'战斗|港口|登录|连接|返回|继续|关闭|奖励|确认|领取|活动|结算|对称|施里|导航仪|跳过|重新|战绩|取消|退出|服务器|胜利|失败|战败|平局',text):
                observations.append(dict(text=text[:32],score=round(confidence,3),area=box))
            if confidence<.90 and unfiltered is None:continue
            x,y=(sum(p[i] for p in quad)/4 for i in (0,1))
            if original:
                xy=(round((actual[0]+x)*width/original_width),round((actual[1]+y)*height/original_height))
            else:
                xy=(area[0]+round(x),area[1]+round(y))
            if unfiltered is not None:unfiltered.append((text,xy))
            if confidence>=.90:result.append((text,xy))
        return result
    def ship_label(t):
        from wows_autopilot.ship_identity import PORT_SHIPS
        label=re.sub(r'^(?:X|Ⅹ|10)','',t).replace('・','·')
        return label in PORT_SHIPS.values() or label=='冯祖克霍夫'
    if phase in ('open_modes','choose_asymmetric','choose_ship'):
        from wows_autopilot.port_preparation import choice_point, visible_ship_card
        region={'open_modes':(.53,0,.74,.115),'choose_asymmetric':(0,.21,1,.82),
                'choose_ship':(0,.76,1,1)}[phase]
        if phase=='choose_ship':
            raw=[]
            rows=labels(region,unfiltered=raw)
            candidate=visible_ship_card(raw,width,height)
            # Count names before thresholding. A renamed clone can otherwise
            # disappear at low confidence and leave a false unique match.
            if candidate is None:return 'unknown',None
            if visible_ship_card(rows,width,height)!=candidate:
                # Re-read only the expected card label. No second
                # full screen scan and no borrowing a different card's score.
                x,y=candidate[1]
                retry=[]
                verified=labels(region,unfiltered=retry,card_center=(x,y))
                match=visible_ship_card(verified,width,height)
                if (not match or match!=visible_ship_card(retry,width,height) or match[0]!=candidate[0]
                        or abs(match[1][0]-x)>12 or abs(match[1][1]-y)>12):
                    return 'unknown',None
                candidate=match
            return phase,client(candidate[1]),candidate[0]
        rows=labels(region)
        point=choice_point(phase,rows,width,height)
        if phase=='open_modes' and point is None and original_height!=height and not any(
                t in ('更改战斗模式','联合作战','随机战斗','人机战斗','训练战斗','排位战') for t,_ in rows):
            point=choice_point(phase,labels(region,original=True),width,height)
        return (phase,client(point)) if point else ('unknown',None)
    def queue_buttons(rows):
        return [p for t,p in rows if t=='加入战斗' and .44*width<p[0]<.56*width and p[1]<.06*height]
    def survey_panel():
        area=(.2,.25,.8,.98)
        raw=[]
        panel=labels(area,unfiltered=raw)
        candidate=survey_action(raw)
        # A second close label remains a veto even if its score is low.
        if not candidate or candidate[0]!='dismiss_survey':
            return panel,candidate
        if survey_action(panel)==candidate:
            return panel,candidate
        # Scaling can blur short labels. Require the entire pair independently
        # at native resolution, with the same unique close position.
        if original_height!=height and original_height<=2160:
            native_raw=[]
            verified=survey_action(labels(area,original=True,unfiltered=native_raw))
            if (verified and verified[0]=='dismiss_survey' and survey_action(native_raw)==verified
                    and max(abs(a-b) for a,b in zip(verified[1],candidate[1]))<=12):
                return panel,verified
        return panel,('unknown',None)
    if phase=='survey':
        _,survey=survey_panel()
        if review is not None:review['survey']=survey[0] if survey else None
        if survey and survey[0]=='dismiss_survey' and survey[1] is not None:
            return 'dismiss_survey',client(survey[1])
        return 'unknown',None
    if phase=='daily_rewards':
        # The left-arrow glyph sometimes becomes a leading 个. Only accept
        # this variant on the independently identified daily rewards screen.
        header=labels((0,0,1,.25))
        back=[p for t,p in header if t in ('返回港口','个返回港口') and
              0<p[0]<width*.25 and 0<p[1]<height*.15]
        if (len(back)==1 and any(t=='每日奖励' for t,_ in header)
                and not any(t in ('加入战斗','关闭问卷') for t,_ in header)):
            return 'daily_return',client(back[0])
        return 'unknown',None
    bar=labels((.31,0,.67,.10));ships=labels((.76,.06,.96,.21))
    if not any(ship_label(t) for t,_ in ships):
        ships=labels((.82,.05,1,.16))
    buttons=queue_buttons(bar)
    # A survey can cover the results or leave the port buttons visible behind it.
    panel,survey=survey_panel()
    if review is not None:
        review.update(local_buttons=len(buttons),local_mode=any(t=='非对称战斗' for t,_ in bar),
                      local_ship=any(ship_label(t) for t,_ in ships),survey=survey[0] if survey else None)
    if survey is not None:
        return (survey[0],client(survey[1])) if survey[1] is not None else survey
    port_bar=len(buttons)==1 and any(t=='非对称战斗' for t,_ in bar)
    if port_bar and any(ship_label(t) for t,_ in ships):
        return 'queue',client(buttons[0])
    # At 900p the tight crop can reduce the mode score below .90. Reuse
    # the same frame's full header. Require a complete independent match.
    top=labels((0,0,1,.25))
    wide=queue_buttons(top)
    span=min(width,2560)
    modes=[t for t,(x,y) in top if width/2<x<width/2+.17*span and y<.10*height and t=='非对称战斗']
    names=[t for t,(x,y) in top if x>=width-.24*span and .05*height<=y<.21*height and ship_label(t)]
    conflict=any(t in ('随机战斗','人机战斗','训练战斗','排位战','对决','返回港口','回到港口',
                       '个人成绩','团队成绩','详细报告') for t,_ in bar+top)
    # The regular port includes a left sidebar shortcut with this same title.
    conflict=conflict or any(t=='版本导航仪' and x>.20*width or t=='关闭' and x>.80*width
                             for t,(x,_) in top)
    disagreement=bool(buttons and wide and max(abs(a-b) for a,b in zip(buttons[0],wide[0]))>12)
    if review is not None:
        review.update(header_buttons=len(wide),header_modes=len(modes),header_ships=len(names),
                      conflicting_screen=conflict,button_mismatch=disagreement)
    if len(buttons)>1 or len(wide)>1 or disagreement:
        return 'unknown',None
    if not conflict and len(wide)==len(modes)==len(names)==1:
        return 'queue',client(buttons[0] if buttons else wide[0])
    # A second resize can erase strokes. Retry just the central strip at its
    # original scale only when both the HUD and the observer agree on identity.
    if (phase=='port_candidate' and not conflict and not buttons and not wide
            and len(modes)==len(names)==1 and original_height!=height):
        strip=labels((.31,0,.67,.10),original=True)
        retry=queue_buttons(strip)
        if (len(retry)==1 and sum(t=='非对称战斗' for t,_ in strip)==1 and
                not any(t in ('随机战斗','人机战斗','训练战斗','排位战','对决') for t,_ in strip)):
            return 'queue',client(retry[0])
    if port_bar and not conflict:
        # VM: hovering over the credits counter hid the ship name for 30 s.
        # Hover only. Never treat the mode/button pair as proof of the ship.
        return 'clear_hover',client((width*.5,height*.43))
    back=[p for t,p in top if t in ('返回港口','回到港口')]
    if len(back)==1:return 'return',client(back[0])
    # The personal results screen places its return button below the report.
    # Do not confuse it with the adjacent button for starting another battle.
    results_tabs={t for t,_ in top} & {'个人成绩','团队成绩','详细报告','银币与经验'}
    if not buttons and (any(t.startswith('战斗开始时间') for t,_ in top) or len(results_tabs)>=2):
        bottom=[p for t,p in panel if t in ('回到港口','返回港口') and p[1]>=height*.6]
        if not bottom and len(results_tabs)>=2:
            bottom=[p for t,p in labels((.40,.86,.60,.98)) if t in ('回到港口','返回港口')]
        if len(bottom)==1:return 'return',client(bottom[0])
    close=[p for text,p in top if text=='关闭' and p[0]>.8*width]
    if (len(close)==1 and any(t=='版本导航仪' for t,_ in top) and not buttons
            and not any(t in ('更改战斗模式','加入战斗','非对称战斗') for t,_ in bar)):
        return 'return',client(close[0])
    return 'unknown',None


def read_client(backend,rect=None):
    from PIL import ImageGrab
    from wows_autopilot.windows_input import POINT,physical_client_coordinates
    bound=backend.binding
    if rect is None:
        point=POINT(0,0);width,height=bound.width,bound.height
    else:
        if rect.box[2]>bound.width or rect.box[3]>bound.height:
            raise ValueError('header outside current client')
        point=POINT(rect.left,rect.top);width,height=rect.width,rect.height
    with physical_client_coordinates(backend.user):
        if not backend.user.ClientToScreen(bound.hwnd,C.byref(point)):raise RuntimeError('window origin unavailable')
        return ImageGrab.grab(bbox=(point.x,point.y,point.x+width,point.y+height),all_screens=True)


def diagnose():
    """Bound game window only. No input owner, no stored screenshots or unrelated UI labels."""
    from rapidocr_onnxruntime import RapidOCR
    from wows_autopilot.windows_input import Win32Backend,WindowBinding
    backend=Win32Backend(WindowBinding(**json.loads((ROOT/'evidence/live-window.json').read_bytes()))).after_client_reload()
    backend.assert_target()
    im=read_client(backend)
    backend.assert_target()
    evidence=[]
    action,_=classify(im,RapidOCR(use_angle_cls=False),observations=evidence)
    print(json.dumps(dict(state=action,observations=evidence,dimensions=im.size,inputs=0)))


def port_reader(backend,check,stage):
    engine=None
    def observe(phase=None):
        nonlocal engine
        check()
        if engine is None:
            stage('import RapidOCR')
            from rapidocr_onnxruntime import RapidOCR
            stage('initialize RapidOCR')
            engine=RapidOCR(use_angle_cls=False)
            check()
        stage('grab client')
        im=read_client(backend)
        check()
        stage('classify port image %sx%s' % im.size)
        if phase=='port_candidate':
            result=locate_port_button(im,engine)
            if result is not None:
                check()
                stage('structured port header '+result[0])
                return result
        review={}
        result=classify(im,engine,review=review,phase=phase)
        check()
        if result[0] in ('unknown','clear_hover'):
            stage('review '+json.dumps(review,separators=(',',':')))
        stage('classified '+result[0])
        return result
    return observe


def run(capture,source):
    from wows_autopilot.error_log import startup
    previous=None
    def stage(name):
        nonlocal previous
        if name!=previous:
            startup(ROOT,'port',capture=capture,detail=name[:240])
            previous=name
        print('[port]',name,flush=True,file=sys.stderr)
    stage('load window binding')
    from wows_autopilot.windows_input import MenuInput,Win32Backend,WindowBinding
    plan=json.loads((ROOT/'output/asymmetric-battle-staged-plan.json').read_bytes())
    if plan['capture_id']!=capture or plan.get('deployed') is not True or plan.get('status')=='cancelled_before_start':
        raise ValueError('a matching deployed asymmetric stage is required')
    backend,io=menu_owner(Win32Backend(WindowBinding(**json.loads(
        (ROOT/'evidence/live-window.json').read_bytes()))),ROOT,source)
    folder=ROOT/'evidence/telemetry/trials'/capture;receipt=folder/'port-queue-attempt.json'
    from wows_autopilot.battle_keys import check_before_queue
    card=plan.get('duty_step') or dict(mode=1,ship_choice=0)
    def check():
        io.check()
        check_before_queue(source,plan.get('control_preflight'),card)
        # Automatic task stopped (an operator interaction outside the battle, user 2026-12-13): no queue click.
        if os.environ.get('WOWS_AUTO_TASK')=='1' and (ROOT/'output/auto-task-stop.json').exists():
            raise RuntimeError('auto task stop requested')
        fields=json.loads((source/'fields.json').read_bytes())
        paused=check_live_rearm(source,plan['source_sha256'],capture=capture,fields=fields)
        try:used=json.loads((source/'capture-used.json').read_bytes())
        except FileNotFoundError:
            # A fresh, paused guest installation has never consumed any capture.
            if paused.get('capture_limits'):raise
            used={}
        if fields['capture_limits']['id']!=capture or used.get('id')==capture or (source/'pause.json').exists():
            raise ValueError('stage changed, paused, or already entered battle')
    return prepare_dock(source,io,backend,check,stage,capture=capture,receipt=receipt,duty_step=plan.get('duty_step'))


def prepare_dock(source,io,backend,check,stage,*,capture=None,receipt=None,duty_step=None):
    ticket=(os.environ.get('WOWS_DOCK_TICKET') if capture and isinstance(io,DutyMenuInput)
            and io.handoff is not None else None)
    flow=PortFlow.installed(source,report=stage,prepare=True,native=True,duty_step=duty_step,dock_ticket=ticket)
    if flow is None:raise RuntimeError('PortObserver is required for OCR-free startup')
    def header(sample):
        rect=header_region(sample,backend.binding,now=time.time(),build=flow.build,duty_mode=flow.mode)
        if rect is None:return None
        check()
        measured=measure_header(read_client(backend,rect),rect)
        check()
        if measured is not None:
            stage('verified solo dock header geometry')
            return measured['center_px']
    try:
        return process_port(capture,receipt,io,backend,check,lambda phase:('unknown',None),flow=flow,
                            staged_return=True,header=header,timeout=90,preview=capture is None)
    except PortPreparationBlocked as exc:
        print(json.dumps(dict(completion='port_preparation_blocked',reason=str(exc),
                              observation=flow.last_report,
                              queue_clicks=0,ocr_loaded='rapidocr_onnxruntime' in sys.modules)),flush=True)
        raise SystemExit(3) from None


def preview(source):
    # Exercise the same port owner up to, but never including, queue reservation.
    from wows_autopilot.windows_input import MenuInput,Win32Backend,WindowBinding
    backend=Win32Backend(WindowBinding(**json.loads((ROOT/'evidence/live-window.json').read_bytes()))).after_client_reload()
    io=MenuInput(backend)
    def check():
        io.check()
        if not (source/'pause.json').is_file() or (ROOT/'output/auto-task-stop.json').exists():
            raise RuntimeError('preview requires idle task and paused capture')
    print(json.dumps(prepare_dock(source,io,backend,check,lambda s:print('[preview]',s,flush=True))))


def return_only(source,*,timeout=30):
    """Leave a verified results screen and stop in port. Never arm a queue."""
    from wows_autopilot.windows_input import MenuInput,Win32Backend,WindowBinding
    backend=Win32Backend(WindowBinding(**json.loads((ROOT/'evidence/live-window.json').read_bytes()))).after_client_reload()
    io=MenuInput(backend)
    def check():
        io.check()
        state=json.loads((source.parent/'AutoTask'/'auto-task.json').read_bytes())
        status=json.loads((ROOT/'output/auto-task-status.json').read_bytes())
        pause=json.loads((source/'paused-status.json').read_bytes())
        if (not 0<=time.time()-state['at']<=10 or state.get('in_battle') is not False
                or status.get('task') or status.get('run_pid') or pause.get('state')!='paused'
                or not (source/'pause.json').exists() or (ROOT/'output/auto-task-stop.json').exists()):
            raise ValueError('port requires an idle client and paused capture')
    def stage(name):
        print('[port]',name,flush=True,file=sys.stderr)
    def close_results(before_press):
        # This helper cannot own a staged queue.
        if os.environ.get('WOWS_AUTO_TASK')=='1':
            raise RuntimeError('cannot request idle close during automatic task')
        check()
        io.key_pulse('escape',duration=.06,before_press=before_press)
    flow=PortFlow.installed(source,report=stage)
    process_port(None,None,io,backend,check,port_reader(backend,check,stage),
                 return_only=True,timeout=timeout,flow=flow,close_results=close_results)
    print(json.dumps(dict(verified_port=True,queue_clicks=0)))


def reserve_queue_press(receipt, reservation):
    """Claim once, and revoke only this unchanged file on proven non-delivery."""
    payload = json.dumps(reservation).encode('utf8')
    with receipt.open('xb') as fp:
        fp.write(payload)
        fp.flush()
        owner = os.fstat(fp.fileno())

    def revoke():
        if not os.path.samestat(owner, receipt.stat()) or receipt.read_bytes() != payload:
            raise RuntimeError('queue reservation changed before press')
        receipt.unlink()
    return revoke


def recover_results_focus(flow,io,backend,check,observed,deadline):
    """One guarded recovery for an unchanged result, never a second join."""
    check()
    if not io.focus.require_task() or flow.unchanged_results()!=observed:return
    refreshed=backend.refresh_game_activation()
    if not refreshed.get('restored'):return
    after=flow.clock()
    flow.report_once('results focus restored, verifying fresh window, ime='+str(refreshed.get('ime')))
    until=min(time.monotonic()+2.5,deadline)
    while time.monotonic()<until:
        time.sleep(.1)
        check()
        sample=flow.unchanged_results()
        if sample is None:return
        if sample[0]<=observed[0] or sample[1]<=after:continue
        def confirm():
            check()
            latest=flow.unchanged_results()
            if (not latest or latest[0]<sample[0] or latest[1]<sample[1]
                    or time.monotonic()>=deadline or not io.focus.require_task()):
                raise RuntimeError('result changed during activation recovery')
        io.key_pulse('escape',duration=.12,before_press=confirm)
        flow.report_once('close_results sent after focus recovery, awaiting port')
        return


def process_port(capture,receipt,io,backend,check,observe,*,return_only=False,timeout=30,flow=None,
                 close_results=None,staged_return=False,header=None,settle_port=0,preview=False):
    if not 0<timeout<=90:raise ValueError('bounded port wait required')
    if preview and (not staged_return or capture is not None or receipt is not None or not flow or not flow.native):
        raise ValueError('preview cannot own a queue')
    if staged_return and ((not preview and (not capture or receipt is None)) or flow is None or return_only or close_results is not None):
        raise ValueError('staged return requires a bound queue owner')
    stable_since=None
    cursor_misses=0
    recovery_seen=None
    recovery_spent=False
    previous=None;returned=False;hover_cleared=False;survey_closed=False;deadline=time.monotonic()+timeout
    try:
        while time.monotonic()<deadline:
            pending=None
            try:
                if flow is not None:
                    check()
                    action=flow.observe(observe,return_only=return_only,idle_close=close_results is not None,
                                        staged_return=staged_return,header=header)
                    if (returned and not recovery_spent and isinstance(io,DutyMenuInput)
                            and getattr(io.focus,'owner',None) and action==('unknown',None)):
                        observed=flow.unchanged_results()
                        if (observed and recovery_seen and observed[0]>recovery_seen[0]
                                and observed[1]>recovery_seen[1]):
                            recovery_spent=True
                            recover_results_focus(flow,io,backend,check,observed,deadline)
                            previous=None
                            continue
                        recovery_seen=observed
                    if action is None:
                        time.sleep(.1)
                        continue
                    if action[0]=='port_verified' and return_only:
                        check()
                        flow.guard(action)
                        if stable_since is None:stable_since=time.monotonic()
                        if time.monotonic()-stable_since>=settle_port:return
                        time.sleep(.2)
                        continue
                    stable_since=None
                else:
                    action=observe()
                if time.monotonic()>=deadline:break
                if action==previous and action[0]!='unknown':
                    kind,point=action[:2]
                    before_press=check
                    if flow is not None:
                        check()
                        if isinstance(io,DutyMenuInput):
                            # guard() reserves a few single-use transitions. An
                            # interruption before transport must not consume one.
                            pending=flow.unposted_intent()
                        origin=flow.guard(action)
                        def before_press():
                            check()
                            flow.recheck(action)
                    if kind in ('native_port','native_ship','native_mode'):
                        if not staged_return or flow is None:raise RuntimeError('missing selection owner')
                        flow.send_selection(action,check)
                        previous=None;time.sleep(.25);continue
                    if kind=='close_survey':
                        if flow is None:raise RuntimeError('missing survey confirmation')
                        io.key_pulse('escape',duration=.06,before_press=before_press)
                        flow.report_once('closed verified survey via Escape')
                        previous=None;time.sleep(.5);continue
                    if kind in ('open_modes','choose_asymmetric','choose_ship'):
                        if not staged_return or flow is None:raise RuntimeError('unbound port preparation')
                        io.click(point,before_press=before_press)
                        previous=None;time.sleep(.6);continue
                    if kind in ('close_results','close_daily'):
                        if flow is None or (returned and (kind!='close_daily' or not flow.closed_rewards)):
                            raise RuntimeError('unverified or duplicate return request')
                        if staged_return:
                            io.key_pulse('escape',duration=.06,before_press=before_press)
                        elif return_only and close_results is not None and capture is None:
                            close_results(before_press)
                        else:
                            raise RuntimeError('missing port return owner')
                        flow.report_once(kind+' sent via Escape')
                        returned=True;previous=None;time.sleep(.5);continue
                    elif kind=='clear_hover':
                        if not hover_cleared:
                            check()
                            backend.send('move_absolute',*point)
                            hover_cleared=True
                            previous=None
                            time.sleep(.5)
                            continue
                    elif kind=='dismiss_survey' and not survey_closed:
                        # Never select a rating or submit an opinion for the user.
                        io.click(point,before_press=before_press)
                        survey_closed=True;previous=None;time.sleep(.5);continue
                    elif kind=='daily_return' and flow is not None:
                        io.click(point,before_press=before_press)
                        previous=None;time.sleep(.5);continue
                    elif kind in ('queue','queue_header','native_queue'):
                        if return_only:
                            if settle_port:raise RuntimeError('final return requires verified port heartbeat')
                            check()
                            return
                        if kind=='native_queue' and not (staged_return and flow and flow.native
                                and isinstance(io,DutyMenuInput) and io.handoff is not None
                                and capture and receipt and not preview):
                            raise RuntimeError('unbound native battle request')
                        if kind=='queue_header' and not (staged_return and flow and header):
                            raise RuntimeError('unbound header observation')
                        if preview:
                            before_press()
                            if kind!='queue_header':raise RuntimeError('preview requires a verified native header')
                            return dict(ready=True,ship=origin['changes'][-1]['fields']['active_ship'],
                                        mode=origin['changes'][-1]['fields']['battleType']['rows'][0]['battleTypeGameParamId'],
                                        queue_clicks=0,ocr_loaded='rapidocr_onnxruntime' in sys.modules)
                        # Reserve before mouse-down: an ambiguous click cannot be repeated on retry.
                        reservation=dict(capture_id=capture,point=point,state='reserved',
                                         detector={'queue_header':'solo_header','native_queue':'native_dock'}.get(kind,'ocr'),
                                         ocr_loaded='rapidocr_onnxruntime' in sys.modules)
                        if flow is not None:
                            reservation['origin']=queue_origin(origin,time.time())
                            if flow.native:
                                reservation['selected_ship_id']=origin['changes'][-1]['fields']['active_ship']
                                reservation['origin']['duty_mode']=flow.mode
                                reservation['duty_step']=flow.duty_step
                            elif flow.requested_ship:
                                reservation['selected_ship_id']=flow.requested_ship[0]
                        if receipt.exists():
                            raise FileExistsError('queue attempt already reserved')
                        if kind=='native_queue':
                            from wows_autopilot.error_log import startup
                            from wows_autopilot.duty_ime import GameIME
                            from wows_autopilot.windows_input import Win32Backend
                            ime=None
                            if isinstance(backend,Win32Backend):
                                ime=GameIME(backend.binding.hwnd,backend.binding.pid)
                            def trace_ime(result,**fields):
                                startup(ROOT,'dock_input_focus',capture=capture,result=result,**fields)
                            confirmation=flow.queue_request(action,check,
                                lambda:reserve_queue_press(receipt,reservation),io.handoff.mark_submitted,
                                ime=ime,trace=trace_ime)
                            startup(ROOT,'native_queue_request',capture=capture,
                                    ship=reservation['selected_ship_id'],result=confirmation)
                            return
                        io.click(point, before_press=before_press,
                                 reserve_press=lambda: reserve_queue_press(receipt, reservation))
                        if os.environ.get('WOWS_AUTO_TASK')=='1':
                            from wows_autopilot.error_log import startup
                            startup(ROOT,'queue_click_sent',capture=capture,ship=reservation.get('selected_ship_id'))
                        return
                    elif kind=='return' and not returned:
                        io.click(point,before_press=before_press)
                        returned=True;previous=None;time.sleep(.5);continue
                previous=action;time.sleep(.15)
            except MenuCursorNotPressed:
                # This result is only issued *before* down, including after
                # verified revocation of an unposted queue receipt. Do not
                # restage the match, reuse the point or retry a transport.
                if (not isinstance(io,DutyMenuInput) or io.cancel.is_set()
                        or (receipt is not None and receipt.exists()) or not io.focus.require_task()):
                    raise
                if cursor_misses>=2:
                    if flow is not None and flow.native:
                        raise PortPreparationBlocked('menu_cursor_unconfirmed')
                    raise
                cursor_misses+=1
                if flow is not None:flow.discard_screen(pending)
                previous=stable_since=None
                print(json.dumps(dict(kind='menu_cursor_not_pressed',action=kind,
                                      attempt=cursor_misses)),flush=True)
                time.sleep(.15)
                continue
            except ForegroundUnavailable as lost:
                # DutyMenuInput keeps completed down/up pairs committed.
                # Here no down was issued. Discard all old screen points and
                # re-read the same session, mode, ship and client on resume.
                resume_menu(io,lost,remaining=deadline-time.monotonic())
                if flow is not None:
                    flow.discard_screen(pending)
                previous=stable_since=None
                continue
        if flow is not None and flow.native:
            raise PortPreparationBlocked('port_not_verified')
        if return_only:
            raise TimeoutError('return to port unconfirmed; last observation: '+str(getattr(flow,'last_report',None)))
        raise TimeoutError('verified supported-ship asymmetric port button was not observed')
    finally:
        io.release_all()
        if flow is not None and flow.native is True and flow.sent_request:
            path,raw=flow.sent_request
            try:
                if path.read_bytes()==raw:path.unlink()
            except OSError:
                pass  # Already consumed, or expires in the client after two seconds.

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('capture',nargs='?');p.add_argument('--source',type=Path)
    modes=p.add_mutually_exclusive_group()
    modes.add_argument('--preview',action='store_true')
    modes.add_argument('--diagnose',action='store_true')
    modes.add_argument('--return-only',action='store_true')
    args=p.parse_args()
    if args.preview and not args.capture and args.source:preview(args.source)
    elif args.diagnose and args.capture is None and args.source is None:diagnose()
    elif args.return_only and args.source and not args.capture:return_only(args.source)
    elif not args.preview and not args.return_only and not args.diagnose and args.capture and args.source:run(args.capture,args.source)
    else:p.error('use --diagnose, --preview or --return-only with --source, or a capture and --source')
