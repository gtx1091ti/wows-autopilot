"""Reconcile fresh port heartbeats with UI evidence. This module sends no input."""
from datetime import datetime, timezone
import json
import time

from .port_observation import (_one, disconnect_since, inspect_port, inspect_continuation, PortReturnReceipt,
                               verified_routes, known_survey, result_route)
from .port_button import solo_dock
from .port_preparation import preparation_step, native_selection, native_home
from .ship_identity import supported_ship, DUTY_CHOICES, desired_ship
from .duty_plan import ASYM, MODE_LABELS, dock_matches, step_matches, validate_step, allowed_ship


WAIT = ('unknown', None)


class PortPreparationBlocked(RuntimeError):
    """A known unavailable target or unresolved UI action terminates this task."""


class PortFlow:
    def __init__(self, source, *, clock=time.time, report=None, prepare=False, native=False, duty_step=None,
                 dock_ticket=None):
        self.sent_request = None
        self.dock_ticket=dock_ticket
        self.native_queue=False
        self.path = source.parent/'PortObserver'/'port-observation.json'
        self.task = source.parent/'AutoTask'/'auto-task.json'
        self.clock = clock
        self.report = report
        self.build = source.parents[2].name
        self.session = None
        self.previous = None
        self.accepted = None
        self.last_seq = 0
        self.pending = None
        self.survey_request = None
        self.survey_escape = None
        self.native = native
        self.duty_step = None if duty_step is None else dict(validate_step(duty_step))
        self.mode = self.duty_step['mode'] if self.duty_step else ASYM
        self.choice = None
        self.native_pending = None
        self.blocked = None
        self.prepare = prepare
        self.prepared = set()
        self.opened_modes = None
        self.requested_ship = None
        self.returned = False
        self.closed_rewards = set()
        self.last_report = None

    @classmethod
    def installed(cls, source, **options):
        if (source.parent/'PortObserver'/'Main.py').is_file():
            return cls(source, **options)
        return None

    @classmethod
    def queue_label(cls,source,state,*,clock=time.time,duty_step=None):
        """Display only. Do not mutate the continuation or authorization reader."""
        if not state or state.get('in_battle') is not False:return None
        try:
            flow=cls.installed(source,clock=clock,duty_step=duty_step)
            if flow is None:return None
            current=flow.read()
            if not current:return None
            sample,row=current
            session=datetime.fromisoformat(state['session']).replace(tzinfo=timezone.utc).timestamp()
            if abs(session-sample['session'])>5 or state.get('battle_seq')!=sample.get('battle_serial'):
                return None
            if row['phase']=='offline':return '等待重新连接'
            if row['reason']=='mode_chooser':return '等待关闭模式选择页'
            if row['reason'] in ('preview_route','outside_main_dock'):return '等待返回港口主页'
            if row['phase']=='other_selection':return '等待选择受支持的舰船和'+MODE_LABELS[flow.mode]
            if row.get('phase')!='transition':return None
            return {'matchmaking_route':'正在匹配','between_routes':'等待页面切换',
                    'awaiting_window_change':'等待页面切换','battle_loading':'正在加载战斗',
                    'loading_overlay':'等待港口加载'}.get(row.get('reason'))
        except (OSError,RuntimeError,ValueError,KeyError,TypeError,OverflowError):
            return None

    def report_once(self, reason):
        if self.last_report != reason and self.report:
            self.report(reason)
        self.last_report = reason

    def dock_permitted(self, task, now):
        # The worker may start before the resident owner has published its
        # card. Wait for both sides to agree instead of spending a ticket
        # during that gap or dropping down to a header click.
        try:
            with self.task.with_name('auto-task-daemon.json').open('rb') as handle:
                card=json.loads(handle.read(65536))
            lease=card.get('dock_start') if isinstance(card,dict) else None
            return (isinstance(lease,dict) and card.get('session')==task['session']
                    and card.get('running') is True and 0<=now-card['at']<=3
                    and lease.get('ticket')==self.dock_ticket
                    and lease.get('serial')==task['battle_seq'] and lease.get('step')==self.duty_step
                    and lease.get('run')==task['run_token'] and lease.get('halt')==task['halt_token'])
        except (OSError,ValueError,KeyError,TypeError,OverflowError):
            return False

    def read(self, *, terminal=False, return_only=False):
        # The game publishes by replacing the contents in place. A torn read
        # is an unavailable sample, never permission to fall back to a click.
        try:
            with self.path.open('rb') as f:
                sample = json.loads(f.read(65536))
            with self.task.open('rb') as f:
                task = json.loads(f.read(8192))
            if not isinstance(sample,dict) or not isinstance(task,dict):
                return None
            now = self.clock()
            epoch = datetime.fromisoformat(task['session']).replace(tzinfo=timezone.utc).timestamp()
            if (task.get('schema') != 3 or type(task.get('in_battle')) is not bool
                    or task['in_battle'] is not sample.get('in_battle')
                    or (task['in_battle'] and not terminal)
                    or not 0 <= now-task['at'] <= 10
                    or not abs(epoch-sample['session']) <= 5):
                return None
            if 'battle_serial' in sample and (type(sample['battle_serial']) is not int
                    or type(task.get('battle_seq')) is not int
                    or task['battle_seq'] != sample['battle_serial']):
                return None
            session = sample['session']
            if self.session is not None and session != self.session:
                raise RuntimeError('port observer session changed')
            expected = None if terminal or return_only else self.mode
            row = inspect_port(sample,session=session,now=now,build=self.build,duty_mode=expected)
            if row['phase']=='unknown' or sample['seq']<self.last_seq:
                return None
            if self.native:
                if task.get('prefs_ready') is False:return None
                choice=task.get('ship_choice',0)
                if self.duty_step:
                    try:
                        matches=step_matches(task,self.duty_step)
                    except ValueError:
                        matches=False
                    if not matches:raise PortPreparationBlocked('schedule_changed')
                    choice=self.duty_step['ship_choice']
                if task.get('native_selection')!=1 or type(choice) is not int or choice not in DUTY_CHOICES:
                    raise RuntimeError('native port module or preference unavailable')
                if self.choice is None:self.choice=choice
                if self.choice!=choice:raise RuntimeError('preferred ship changed during preparation')
                self.owner=task['session']
                self.native_queue=bool(self.dock_ticket and self.duty_step and task.get('native_queue')==1)
                if self.native_queue and (task.get('panel_open') is not False or task.get('key_capture') is not False
                                          or not self.dock_permitted(task,now)):
                    self.report_once('waiting for matching dock authorization')
                    return None
            self.session = session
            self.last_seq = sample['seq']
            if terminal:
                return sample,inspect_continuation(sample,session=session,now=now,build=self.build)
            return sample,row
        except (OSError,ValueError,TypeError,KeyError,OverflowError):
            return None

    @staticmethod
    def signature(row):
        return tuple(row.get(k) for k in ('phase','reason','change_seq','ship_id','active_ship','mode_id','mode_type','top'))

    def unchanged_results(self):
        """Only an unacknowledged dismissal of the identical result layer.

        A new result, overlay or even a transient route invalidates the
        original change sequence. Keep the original receipt deadline.
        """
        pending=self.pending
        if (not isinstance(pending,PortReturnReceipt) or pending.origin!='results'
                or pending.first is not None or pending.result is not None or not self.returned
                or not 3.<=self.clock()-pending.issued_at<9.):
            return None
        current=self.read(return_only=True)
        if not current:return None
        sample,row=current
        if (sample.get('battle_serial')!=pending.serial or sample.get('session')!=pending.session
                or sample['seq']<=pending.before['seq'] or sample['at']<pending.issued_at+3.
                or self.signature(pending.before)!=self.signature(row)
                or disconnect_since(sample,pending.before['seq'])
                or not self.can_close_results(sample,now=self.clock(),build=self.build)):
            return None
        return sample['seq'],sample['at']

    def observe(self, visual, *, return_only=False, idle_close=False, staged_return=False, header=None):
        self.accepted = None
        current = self.read(return_only=return_only)
        if self.pending:
            status = self.pending.observe(current[0] if current else None,now=self.clock())
            self.report_once('return '+status)
            if status == 'pending':
                # A survey can open *after* the results window was dismissed.
                # Keep the same deadline and return receipt. Only its own
                # confirmed survey layer can be acted on during this wait.
                if (current is None or current[1].get('reason') not in ('surveyData','survey_unknown')
                        or current[0]['changes'][-1]['seq']<=self.pending.before['seq']
                        or current[0]['changes'][-1]['at']<self.pending.issued_at):
                    self.previous=None
                    return WAIT
            elif status=='reward_page_changed':
                self.pending=None
                self.previous=None
                self.returned=False
            elif status != 'port_observed':
                if self.native:
                    # A dismiss action has already been posted. A generic
                    # exception would restage another queue worker and press
                    # Escape on this same screen for every backoff interval.
                    if current:
                        row=current[1]
                        self.report_once('return %s %s %s %s'%(status,row.get('phase'),
                                         row.get('reason'),row.get('top')))
                    raise PortPreparationBlocked('port_return_unconfirmed')
                raise RuntimeError('port return '+status)
            else:
                self.pending = None
                self.previous = None
        if current is None:
            self.report_once('waiting for current port heartbeat')
            self.previous = None
            return WAIT
        sample,row = current
        phase = row['phase']
        if not self.blocked:self.report_once(phase+' '+row['reason'])
        if phase == 'battle':
            raise RuntimeError('port task already in battle')
        if self.requested_ship is not None:
            expected,seq,serial=self.requested_ship
            if sample.get('battle_serial')!=serial or disconnect_since(sample,seq):
                raise RuntimeError('port context changed after ship selection')
            if row['reason'] not in ('surveyData','survey_unknown') and (
                    sample['changes'][-1]['seq']<=seq or row.get('ship_id')!=expected
                    or row.get('active_ship')!=expected or not dock_matches(row.get('mode_type'),row.get('mode_id'),self.mode)):
                self.previous=None
                self.report_once('waiting for the selected ship and mode')
                return WAIT
        if self.survey_request is not None:
            seq,serial=self.survey_request
            if sample.get('battle_serial')!=serial or disconnect_since(sample,seq):
                raise RuntimeError('port context changed after survey close request')
            # Do not keep loading OCR while the same modal is closing. Only
            # a later heartbeat with an explicit empty survey and readable
            # foreground may start the normal independent checks again.
            survey=sample['changes'][-1]['fields'].get('surveyData')
            clear=row.get('closed_survey_retained') is True or (isinstance(survey,dict) and
                survey.get('state')=='empty' and type(survey.get('count')) is int and survey['count']==0)
            if (sample['seq']<=seq or not clear
                    or not isinstance(row.get('top'),str) or not row['top']
                    or row['top']=='InGameSurveyWindow' or phase in ('loading','transition','offline','overlay')):
                self.previous=None
                return WAIT
            self.survey_request=None
        if self.survey_escape is not None:
            seq,serial,issued=self.survey_escape
            if sample.get('battle_serial')!=serial or disconnect_since(sample,seq):
                raise RuntimeError('port context changed after survey escape')
            if sample['seq']<=seq or (row['reason'] in ('surveyData','survey_unknown') and sample['at']<issued+2.):
                self.previous=None
                return WAIT
        step=None
        selection=None
        if self.native and staged_return and not return_only:
            if self.native_pending:
                kind,target,seq,serial,issued=self.native_pending
                if sample.get('battle_serial')!=serial or disconnect_since(sample,seq):
                    raise RuntimeError('session changed during selection')
                if self.clock()-issued>12:
                    raise PortPreparationBlocked('unconfirmed_'+kind)
                if row['reason'] not in ('surveyData','survey_unknown') and phase!='daily_rewards':
                    if (sample['changes'][-1]['seq']<=seq or
                            (kind=='native_port' and ((sample['changes'][-1]['fields'].get('port_routes') or {})
                                                      .get('flags') or {}).get('main') is not True) or
                            (kind=='native_mode' and not dock_matches(row.get('mode_type'),row.get('mode_id'),self.mode)) or
                            (kind=='native_ship' and (row.get('active_ship')!=target or row.get('ship_id')!=target))):
                        self.previous=None
                        return WAIT
                    self.report_once('confirmed '+kind+' '+str(target))
                    self.native_pending=None
                    self.previous=None
            selection=native_home(sample,row)
            # One request per queue. Do not fight a user who opens a page again.
            if selection and selection[0] in self.prepared:
                self.previous=None
                return WAIT
            selection=selection or native_selection(sample,row,self.choice,self.mode)
            if selection and selection[0].startswith('wait_for'):
                reason=selection[0]
                self.previous=None
                modes=(sample['changes'][-1]['fields'].get('inventory') or {}).get('modes') or []
                states=[m.get('status') for m in modes if isinstance(m,dict)
                        and dock_matches(m.get('type'),m.get('battleTypeGameParamId'),self.mode)]
                self.report_once('%s ship=%s mode=%s status=%s'%(reason,row.get('ship_id'),row.get('mode_type'),states))
                key=(reason,row.get('ship_id'),row.get('mode_id'),sample.get('battle_serial'))
                if not self.blocked or self.blocked[0]!=key:
                    self.blocked=key,sample['seq'],self.clock()
                elif (reason in ('wait_for_mode','wait_for_ship') and sample['seq']>self.blocked[1]
                      and self.clock()-self.blocked[2]>=6):
                    raise PortPreparationBlocked(reason)
                return WAIT
            self.blocked=None
        elif self.prepare and staged_return and not return_only:
            step=preparation_step(sample,row,self.opened_modes)
        signature = self.signature(row),sample.get('battle_serial')
        if selection is not None:signature+=(selection,)
        elif self.native and phase in ('port_candidate','other_selection','review') and row['reason'] not in ('surveyData','survey_unknown'):
            if phase!='port_candidate':return WAIT
            elif self.choice and row.get('ship_id')!=desired_ship(self.choice):return WAIT
        if step:
            signature += (sample['changes'][-1]['seq'],step)
        previous = self.previous
        self.previous = signature,sample['seq']
        if not step and not selection and phase in ('loading','transition','offline','overlay','other_selection'):
            return WAIT
        if phase in ('port_candidate','daily_rewards') and 'active_ship' not in row:
            return WAIT
        if previous is None or previous[0]!=signature:
            return WAIT
        if previous[1]==sample['seq']:
            return None  # Repeated read of the same heartbeat. Not another observation.
        if selection:
            if selection[0] in self.prepared:raise RuntimeError('native selection lost')
            action=selection
        elif step:
            if step in self.prepared:return WAIT
            action=visual(step)
            if action[0]!=step or action[1] is None:return WAIT
            if step=='choose_ship' and (len(action)!=3 or not allowed_ship(action[2],self.mode)):
                return WAIT
        elif row['reason'] in ('surveyData','survey_unknown'):
            # A visible return button can belong to the page behind a survey.
            # No background action until the client reports the layer gone.
            if self.survey_escape is None and row['reason']=='surveyData' and known_survey(sample):
                action=('close_survey',None)
            else:
                if self.native:return WAIT
                action=visual('survey')
                if action[0]!='dismiss_survey' or action[1] is None:
                    return WAIT
        elif ((return_only and idle_close or staged_return) and not self.returned
                and self._can_return(sample,phase)):
            action=('close_results' if phase=='results' else 'close_daily',None)
        elif phase=='port_candidate' and return_only and 'active_ship' in row:
            # The return-only owner cannot queue. Two independent matching
            # heartbeats suffice to end observation without instantiating OCR.
            action = ('port_verified',None)
        elif phase=='port_candidate' and staged_return and self.native_queue:
            if not solo_dock(sample):return WAIT
            action=('native_queue',None)
        else:
            point=None
            if phase=='port_candidate' and staged_return and header is not None and solo_dock(sample):
                point=header(sample)
            # Distinct action types cannot lend one another a second observation.
            if self.native and point is None:return WAIT
            action = ('queue_header',point) if point is not None else visual(phase)
            if action[0]=='queue_header' and point is None:
                return WAIT
            if action[0] in ('queue','clear_hover') and phase!='port_candidate':
                return WAIT
            if action[0]=='daily_return' and (phase!='daily_rewards' or self.returned):
                return WAIT
            if phase=='daily_rewards' and action[0]!='daily_return':
                return WAIT
            if phase in ('review','results') and action[0] not in ('return','dismiss_survey'):
                return WAIT
            if action==WAIT:
                return WAIT
        self.accepted = signature,action
        return action

    @staticmethod
    def can_close_results(sample,*,now,build):
        """Only the live results window of a completed match.

        The game can retain the result entity after closing the window.
        The current window, route, matching ship and quit are all required.
        No assumption about a screen position or the focused control.
        """
        if not isinstance(sample,dict) or sample.get('in_battle') is not False:return False
        view=inspect_continuation(sample,session=sample.get('session'),now=now,build=build)
        return (view.get('phase')=='results' and view.get('top')=='ResultsScreen'
                and view.get('warning_mask')==0 and result_route(sample)
                and type(sample['changes'][-1]['fields'].get('active_ship')) is int)

    def _can_return(self,sample,phase):
        if phase=='daily_rewards':
            top=_one(sample['changes'][-1]['fields'],'windowManager').get('windows',{}).get('top')
            if top in self.closed_rewards and self.pending is None:return False
            # The observed Almanacs overlay may cover an active dock. No
            # shortcut when matchmaking or a preview route is uncertain.
            return (type(sample.get('battle_serial')) is int and sample['battle_serial']>=0
                    and (verified_routes(sample,port=True) or verified_routes(sample,port=False)))
        if phase=='results':
            return self.can_close_results(sample,now=self.clock(),build=self.build)
        return False

    def recheck(self, action):
        current = self.read(return_only=action[0] in ('port_verified','close_results','close_daily','dismiss_survey','return'))
        if current is None:raise RuntimeError('port state changed before action')
        signature=self.signature(current[1]),current[0].get('battle_serial')
        if self.native and action[0] in ('native_port','native_ship','native_mode','queue_header','native_queue'):
            selection=native_home(*current) or native_selection(*current,self.choice,self.mode)
            if selection:signature+=(selection,)
            if action[0] in ('queue_header','native_queue'):
                if (selection is not None or (action[0]=='native_queue')!=self.native_queue
                        or not solo_dock(current[0]) or current[1]['phase']!='port_candidate'):
                    raise RuntimeError('port no longer ready')
            elif selection!=action:
                raise RuntimeError('port selection changed')
        if action[0] in ('open_modes','choose_asymmetric','choose_ship'):
            step=preparation_step(*current,self.opened_modes)
            if not self.prepare or step!=action[0]:raise RuntimeError('port state changed before preparation')
            signature+=(current[0]['changes'][-1]['seq'],step)
        if self.accepted != (signature,action):
            raise RuntimeError('port state changed before action')
        if self.pending and action[0] in ('close_survey','dismiss_survey'):
            if (not 0<=self.clock()-self.pending.issued_at<=10
                    or current[0].get('battle_serial')!=self.pending.serial
                    or disconnect_since(current[0],self.pending.before['seq'])):
                raise RuntimeError('port return expired or changed before survey close')
        if action[0]=='close_survey' and not known_survey(current[0]):
            raise RuntimeError('survey changed before close')
        if action[0] in ('close_results','close_daily') and not self._can_return(current[0],current[1]['phase']):
            raise RuntimeError('return state changed before close')
        if action[0]=='queue_header' and not solo_dock(current[0]):
            raise RuntimeError('dock route or division changed before queue')
        return current

    def queue_request(self, action, check, reserve, submitted, *, ime=None, trace=None):
        """Use the dock's bound action exactly once. Never mix with a pointer click."""
        if (action!=('native_queue',None) or not self.native_queue or not self.duty_step
                or not self.dock_ticket or 'native_queue' in self.prepared):
            raise RuntimeError('unbound or repeated native entry')
        check()
        sample,row=self.recheck(action)
        req=dict(session=self.owner,serial=sample['battle_serial'],at=self.clock(),
                 ticket=self.dock_ticket,action='queue',step=self.duty_step,
                 from_ship=row['ship_id'],from_mode=row['mode_id'],from_type=row['mode_type'])
        if row.get('closed_survey_retained') is True:req['closed_survey']=True
        path=self.task.with_name('port-request.json')
        if ime is not None:
            def checked():
                check()
                self.recheck(action)
            self.prepare_input(req, path, ime, checked, trace)
            checked()
            req['at']=self.clock()
        tmp=path.with_suffix('.tmp')
        raw=json.dumps(req).encode('ascii')
        tmp.write_bytes(raw)
        try:
            revoke=reserve()
            try:
                check()
                self.recheck(action)
            except BaseException:
                revoke()
                raise
            # After publishing, a late receipt can never justify a second
            # send. The client consumes the ticket only once, within 2s.
            tmp.replace(path)
            self.sent_request=(path,raw)
            self.prepared.add('native_queue')
            submitted()
        finally:
            tmp.unlink(missing_ok=True)
        for _ in range(50):
            try:
                status=json.loads(self.task.read_bytes())
                receipt=status.get('queue_receipt') if isinstance(status,dict) else None
                if (isinstance(receipt,dict) and status.get('session')==self.owner
                        and receipt.get('ticket')==self.dock_ticket):
                    if receipt.get('state')=='rejected':
                        revoke()
                        raise PortPreparationBlocked('native_start_rejected')
                    if receipt.get('state')=='dispatched':return 'dispatched'
                    break
            except (ValueError,OSError):
                pass
            time.sleep(.05)
        # The worker still needs to bind an actual new HUD. An interrupted
        # status write must not abandon a battle that could already be loading.
        return 'unconfirmed'

    def prepare_input(self, req, path, ime, check, trace):
        """Only a verified dock may lend focus. No queue reservation or click here."""
        prior=ime.read()
        if prior is None:
            if ime.identity() is not None:
                trace('unreadable')
                raise PortPreparationBlocked('dock_ime_unreadable')
            trace('not_applicable')
            return
        if not prior.opened:
            trace('already_closed',conversion=prior.conversion)
            return
        # Even conversion=0 is unsafe while open: Shift toggles it back to Chinese.
        if 'prepare_input' in self.prepared:
            raise PortPreparationBlocked('dock_ime_repeated')
        check()
        trace('prepare',conversion=prior.conversion)
        raw=json.dumps(dict(req,action='prepare_input',at=self.clock())).encode('ascii')
        tmp=path.with_suffix('.tmp')
        try:
            tmp.write_bytes(raw)
            check()
            tmp.replace(path)
            self.sent_request=(path,raw)
            self.prepared.add('prepare_input')
        finally:
            tmp.unlink(missing_ok=True)
        started=time.monotonic()
        released=False
        closed=None
        while time.monotonic()-started<2.5:
            time.sleep(.055)
            check()
            if not released:
                try:
                    status=json.loads(self.task.read_bytes())
                except (ValueError,OSError):
                    continue
                receipt=status.get('focus_receipt') or {}
                if (status.get('session')!=self.owner or status.get('battle_seq')!=req['serial']
                        or receipt.get('ticket')!=self.dock_ticket):
                    continue
                if receipt.get('state')=='rejected':
                    trace('rejected')
                    raise PortPreparationBlocked('dock_ime_rejected')
                released=receipt.get('state')=='released'
                if not released:continue
            after=ime.read()
            if after and after[:5]!=prior[:5]:
                trace('owner_changed')
                raise PortPreparationBlocked('dock_ime_owner_changed')
            if after and not after.opened and after==closed:
                trace('closed',elapsed_ms=round((time.monotonic()-started)*1000),
                      conversion=after.conversion)
                return
            closed=after
        trace('unconfirmed',released=released)
        raise PortPreparationBlocked('dock_ime_unconfirmed')

    def send_selection(self,action,check):
        if not self.native or action[0] not in ('native_port','native_ship','native_mode') or action[0] in self.prepared:
            raise RuntimeError('unbound selection')
        check()
        sample,row=self.recheck(action)
        name=action[0][len('native_'):]
        issued=self.clock()
        req=dict(session=self.owner,serial=sample['battle_serial'],at=issued,action=name)
        # Another page reports no ship or mode, and leaving it changes neither.
        if name!='port':req.update(from_ship=row['ship_id'],from_mode=row['mode_id'],from_type=row['mode_type'])
        if row.get('closed_survey_retained') is True:req['closed_survey']=True
        if self.duty_step:req['step']=self.duty_step
        if name=='ship':req['ship']=action[1]
        self.prepared.add(action[0])
        self.native_pending=action[0],action[1],sample['seq'],sample['battle_serial'],issued
        self.previous=None
        path=self.task.with_name('port-request.json')
        tmp=path.with_suffix('.tmp')
        raw=json.dumps(req).encode('ascii')
        tmp.write_bytes(raw)
        try:
            check()
            self.recheck(action)
            tmp.replace(path)
            self.sent_request=(path,raw)
        finally:
            tmp.unlink(missing_ok=True)
        self.report_once('requested '+action[0]+' '+str(action[1]))

    def unposted_intent(self):
        # No client observation, monotonic sequence or queue receipt is
        # rewound. Save only provisional state changed by guard/send_selection.
        from copy import copy
        return {k:copy(getattr(self,k)) for k in (
            'survey_escape','survey_request','pending','returned','closed_rewards',
            'prepared','opened_modes','requested_ship','native_pending')}

    def discard_screen(self, pending=None):
        if pending is not None:
            for k,v in pending.items():
                setattr(self,k,v)
        self.previous=None
        self.accepted=None

    def guard(self, action):
        current=self.recheck(action)
        if action[0]=='close_survey':
            if self.survey_escape is not None:raise RuntimeError('duplicate survey close')
            self.survey_escape=current[0]['seq'],current[0].get('battle_serial'),self.clock()
            self.previous=None
        if action[0] in ('open_modes','choose_asymmetric','choose_ship'):
            if action[0] in self.prepared:raise RuntimeError('duplicate preparation request')
            self.prepared.add(action[0])
            if action[0]=='open_modes':
                self.opened_modes=(current[0]['seq'],current[1]['ship_id'],current[1]['mode_id'])
            if action[0]=='choose_ship':
                self.requested_ship=(action[2],current[0]['seq'],current[0].get('battle_serial'))
            self.previous=None
        if action[0]=='dismiss_survey':
            self.survey_request=current[0]['seq'],current[0].get('battle_serial')
            self.previous=None
        if action[0] in ('daily_return','close_daily','close_results'):
            if self.returned:
                raise RuntimeError('already requested port return')
            self.pending = PortReturnReceipt(current[0],session=self.session,
                                              issued_at=self.clock(),build=self.build,
                                              origin='results' if action[0]=='close_results' else 'daily_rewards',
                                              require_routes=action[0]!='daily_return')
            if action[0]=='close_daily':self.closed_rewards.add(current[1]['top'])
            self.returned = True
            self.previous = None
        return current[0]
