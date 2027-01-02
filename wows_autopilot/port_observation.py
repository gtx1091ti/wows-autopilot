"""Read-only interpretation of the PortObserver snapshot. Never authorizes input."""
from .client_data import profile as client_profile
from math import isfinite
from .ship_identity import supported_ship
from .duty_plan import ASYM, MODE_LABELS, dock_matches, allowed_ship


def _number(value):
    return type(value) in (int, float) and isfinite(value)


CHOOSER_ROUTES=('battle_type_chooser_show','battle_type_chooser_hide')
SUBPAGES=('custom_ship_preview','management','exterior','profile')
RESULT_SETTLED_SECONDS=30.


def _route_veto(flags):
    if not isinstance(flags,dict) or any(type(v) is not bool for v in flags.values()):
        return 'transition','route_uncertain'
    if flags.get('balancer') is True:
        return 'transition','matchmaking_route'
    # The selector leaves port, main and ChatNotificationsPanel active.
    # In the stable dock SHOW is false and HIDE stays true.
    if flags.get('battle_type_chooser_show'):
        return 'overlay','mode_chooser'
    if any(flags.get(k) for k in ('ship_preview','default_ship_preview','collection_preview','research',*SUBPAGES)):
        return 'overlay','preview_route'
    if flags.get('port') is True:
        if flags.get('main') is False:
            return 'transition','outside_main_dock'
        if any(k in flags for k in CHOOSER_ROUTES) and not chooser_hidden(flags):
            return 'transition','route_uncertain'
    return None


def chooser_hidden(flags):
    return flags.get('battle_type_chooser_show') is False and flags.get('battle_type_chooser_hide') is True


def _one(fields, name, *, selected=False):
    entry = fields.get(name)
    if not isinstance(entry, dict) or entry.get('state') != 'observed':
        return {}
    count = entry.get('count')
    if type(count) is not int or count < 1 or (not selected and count != 1):
        return {}
    rows = entry.get('rows')
    if not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict):
        return {}
    return rows[0]


def _idle_dock(fields):
    """The dock page itself is the foreground, without the mode chooser."""
    flags=(fields.get('port_routes') or {}).get('flags') or {}
    return flags.get('main') is True and chooser_hidden(flags)


def _closed_result_proof(snapshot, changes, results, quit_event):
    """An old, unchanged result is not a visible ResultsScreen.

    The previous match can remain in the entity during a later early exit.
    After many dock changes even the matching previous selection may have
    left the eight-record ring. Require an independent observation in either
    case. Never accept this as proof of a win, a result button or a queue.
    """
    final=changes[-1]
    fields=final['fields']
    if not _idle_dock(fields):return None
    prior_ship=_one(fields,'battleResultsStructured').get('shipId')
    active=fields.get('active_ship')
    shown=next((e for e in reversed(snapshot.get('transitions',[])[:-1]) if
        isinstance(e,dict) and e.get('kind')=='shown' and e.get('serial')==quit_event['serial']),None)
    limit=final['seq']
    at=final['at']
    for old in reversed(changes[:-1]):
        if (not isinstance(old,dict) or not _number(old.get('at')) or
                not snapshot['session']<=old['at']<=at or type(old.get('seq')) is not int or
                not 0<old['seq']<limit or disconnect_since(snapshot,old['seq'])):break
        limit=old['seq'];at=old['at']
        previous=old.get('fields')
        if not isinstance(previous,dict) or previous.get('battleResultsStructured')!=results:break
        windows=_one(previous,'windowManager').get('windows') or {}
        if not isinstance(windows,dict):break
        if at<quit_event['at']:
            if (shown and _number(shown.get('at')) and snapshot['session']<=shown['at']<=at and
                    previous.get('battle') is True and previous.get('ended') is False and
                    isinstance(previous.get('own'),dict) and previous['own'].get('alive') is False and
                    windows.get('top') in ('Battle','ConfirmExitBattleModalWindow')):
                return 'unchanged_before_early_exit'
            break
        selection=previous.get('active_ship')
        if type(selection) is not int or selection!=_one(previous,'shipSelection').get('currentShipId'):
            continue
        if selection==prior_ship:return 'previous_ship_confirmed'
        if (len(changes)==8 and selection!=active and windows.get('top')=='ChatNotificationsPanel'
                and verified_routes({'changes':[old]},port=True)
                and _one(previous,'gamefaceGlobalState').get('gamefaceHasControl') is False):
            return 'unchanged_across_dock_selections'
    return None


def _postbattle_radio(snapshot, survey):
    """Accept localized radio prompts only with a matching quit and open event."""
    if survey.get('type')!='radio' or survey.get('answered') is not False:return False
    history=snapshot.get('transitions')
    incidents=snapshot.get('ui_incidents')
    serial=snapshot.get('battle_serial')
    if (type(serial) is not int or serial<1 or not isinstance(history,list) or not history
            or not isinstance(incidents,list) or not incidents or len(incidents)>8):return False
    quit_event=history[-1]
    opened=incidents[-1]
    last=snapshot['changes'][-1]
    return (isinstance(quit_event,dict) and isinstance(opened,dict)
            and quit_event.get('kind')=='quit' and quit_event.get('serial')==serial
            and opened.get('kind')=='survey_window' and opened.get('serial')==serial
            and opened.get('in_battle') is False and type(opened.get('seq')) is int
            and type(last.get('seq')) is int and 0<opened['seq']<=last['seq']
            and all(_number(t) for t in (snapshot.get('session'),quit_event.get('at'),opened.get('at'),last.get('at')))
            and snapshot['session']<=quit_event['at']<=opened['at']<=last['at']
            and not disconnect_since(snapshot,opened['seq']-1))


def known_survey(snapshot):
    """Only a frontmost verified unanswered survey with no other input owner."""
    if snapshot.get('in_battle') is not False:return False
    fields=snapshot['changes'][-1]['fields']
    survey=_one(fields,'surveyData')
    web=fields.get('webBrowserGlobalState') or {}
    return ((survey.get('satisfaction_prompt') is True or _postbattle_radio(snapshot,survey))
            and survey.get('answered') is False
            and (_one(fields,'windowManager').get('windows') or {}).get('top')=='InGameSurveyWindow'
            and _one(fields,'gamefaceGlobalState').get('gamefaceHasControl') is False
            and isinstance(web,dict) and web.get('state')=='empty' and web.get('count')==0
            and (verified_routes(snapshot,port=True) or verified_routes(snapshot,port=False)))


def _carried_radio(snapshot, fields, history, incidents, retained):
    """A closed satisfaction dialog can leave its entity across a battle.

    Require a prior open/close pair or a full retained-entity ring, recent
    battle transitions and unchanged data on a stable page. A newly
    arriving survey can precede its window by several heartbeats.
    """
    last=snapshot['changes'][-1]
    web=fields.get('webBrowserGlobalState')
    if (retained.get('kind')!='survey_entity_only' or
            _one(fields,'surveyData').get('satisfaction_prompt') is not True or
            _one(fields,'gamefaceGlobalState').get('gamefaceHasControl') is not False or
            not isinstance(web,dict) or web.get('state')!='empty' or web.get('count')!=0):
        return False
    if (not isinstance(history,list) or len(history)>12 or not isinstance(incidents,list)
            or len(incidents)>8 or any(not isinstance(e,dict) for e in incidents+history)):
        return False
    events=[e for e in incidents if e.get('kind') in ('survey_window','survey_entity_only','survey_clear')]
    if (not events or events[-1]!=retained or
            retained.get('serial')!=snapshot.get('battle_serial')):return False
    k=next((i for i in range(len(events)-1,-1,-1) if events[i]['kind']=='survey_window'),None)
    # The UI incident ring and battle transitions roll independently
    # (8 and 12 entries). An aged-out popup is not the same as a single
    # unverified entity after a new battle. Require the *entire* incident
    # ring, one retained event per consecutive serial, in that case.
    aged=k is None
    if aged:
        if (len(events)!=8 or len(history)!=12 or
                any(e['kind']!='survey_entity_only' for e in events)):return False
        chain=events
    else:
        if len(events)-k<3:return False
        chain=events[k:]
    if any(type(e.get('seq')) is not int or type(e.get('serial')) is not int or
           type(e.get('in_battle')) is not bool or not _number(e.get('at')) for e in chain):return False
    if (chain[0]['seq']<=0 or chain[0]['serial']<1 or
            (not aged and (chain[0]['in_battle'] or chain[1]['in_battle'])) or
            chain[0]['at']<snapshot['session'] or disconnect_since(snapshot,chain[0]['seq']-1)):
        return False
    # Each intervening battle must account for exactly one retained entity.
    for i,(old,new) in enumerate(zip(chain,chain[1:])):
        if (new['kind']!='survey_entity_only' or new['serial']!=old['serial']+int(aged or i>0) or
                new['at']<=old['at'] or new['seq']<=old['seq']):return False
        if not aged and not i:continue
        if len(history)==12 and new['serial']<retained['serial']-2:continue
        changes=[e for e in history if e.get('serial')==new['serial']]
        ongoing=snapshot['in_battle'] and new is retained
        shapes=(['shown'],['shown','end']) if ongoing else (['shown','quit'],['shown','end','quit'])
        if ([e.get('kind') for e in changes] not in shapes or
                not all(_number(e.get('at')) for e in changes) or
                not old['at']<changes[0]['at'] or
                any(a['at']>=b['at'] for a,b in zip(changes,changes[1:]))):
            return False
        if new['in_battle']:
            if not changes[0]['at']<new['at']<=(snapshot['at'] if ongoing else changes[-1]['at']):
                return False
        elif ongoing or not changes[-1]['at']<=new['at']<=changes[-1]['at']+1:return False
    if not (retained['seq']<=last['seq'] and retained['at']<=last['at']):return False
    unchanged=False
    for c in reversed(snapshot['changes']):
        if not isinstance(c,dict) or type(c.get('seq')) is not int:return False
        if c['seq']<retained['seq']:break
        sample=c.get('fields')
        if not isinstance(sample,dict) or sample.get('surveyData')!=fields.get('surveyData'):return False
        windows=_one(sample,'windowManager').get('windows') or {}
        if not isinstance(windows,dict) or windows.get('top')=='InGameSurveyWindow':return False
        if c['seq']==retained['seq']:
            if c.get('at')!=retained['at']:return False
            if retained['in_battle']:
                # The observer first samples post-combat widgets at ship
                # death, sometimes minutes before the quit transition.
                own=sample.get('own')
                if (sample.get('battle') is not True or not isinstance(own,dict) or
                        own.get('alive') is not False or not _number(own.get('respawn')) or
                        own['respawn']!=0 or windows.get('top')!='Battle'):return False
            unchanged=True
    # Buying and fitting a ship rolls all eight changes. The observer logs
    # every survey window, so a last event without one still proves it closed.
    return unchanged or (snapshot['in_battle'] is False and len(snapshot['changes'])==8
                         and snapshot['changes'][0]['seq']>retained['seq'])


def _closed_survey(snapshot,fields,top):
    """Radio survey data can outlive the dismissed window. A lone entity is not evidence."""
    if top=='ResultsScreen':
        if not verified_routes(snapshot,port=False):return False
    elif top=='ChatNotificationsPanel' and verified_routes(snapshot,port=True):
        flags=fields['port_routes']['flags']
        if flags.get('main') is not True or not chooser_hidden(flags):return False
    else:return False
    survey=_one(fields,'surveyData')
    if (survey.get('type')!='radio' or type(survey.get('satisfaction_prompt')) is not bool or
            survey.get('answered') is not False):return False
    history=snapshot.get('transitions')
    quit_event=history[-1] if isinstance(history,list) and history else None
    serial=snapshot.get('battle_serial')
    if (type(serial) is not int or serial<1 or not isinstance(quit_event,dict)
            or quit_event.get('serial')!=serial or quit_event.get('kind')!='quit'
            or not _number(quit_event.get('at'))):return False
    incidents=snapshot.get('ui_incidents')
    if not isinstance(incidents,list) or len(incidents)>8:return False
    pair=[e for e in incidents if isinstance(e,dict) and e.get('serial')==serial and
          e.get('in_battle') is False and e.get('kind') in ('survey_window','survey_entity_only','survey_clear')]
    if len(pair)<2:
        if not (incidents and isinstance(incidents[-1],dict) and
                _carried_radio(snapshot,fields,history,incidents,incidents[-1])):
            return False
        last=snapshot['changes'][-1]
        return True if snapshot['at']-last['at']>=3 and snapshot['seq']>last['seq'] else None
    opened,closed=pair[-2:]
    if (opened.get('kind')!='survey_window' or closed.get('kind')!='survey_entity_only' or
            not all(type(e.get('seq')) is int and _number(e.get('at')) for e in (opened,closed)) or
            not 0<opened['seq']<closed['seq']<=snapshot['changes'][-1]['seq'] or
            not snapshot['session']<=quit_event['at']<=opened['at']<closed['at']<=snapshot['changes'][-1]['at']
            or disconnect_since(snapshot,opened['seq']-1)):return False
    for c in reversed(snapshot['changes']):
        if not isinstance(c,dict) or type(c.get('seq')) is not int:return False
        if c['seq']<opened['seq']:break
        previous=c.get('fields')
        if not isinstance(previous,dict) or previous.get('surveyData')!=fields.get('surveyData'):return False
        if c['seq']==opened['seq']:
            windows=_one(previous,'windowManager').get('windows') or {}
            return isinstance(windows,dict) and windows.get('top')=='InGameSurveyWindow'
    # A matching observer incident pair can survive the bounded UI history.
    return snapshot['changes'][0]['seq']>opened['seq']


def disconnect_since(snapshot, seq):
    """Veto a receipt across an observed disconnect, including between polls.

    Call only after the heartbeat and observer session have been validated.
    Older observers have only the bounded change history.
    """
    last = snapshot.get('last_disconnect_seq', 0)
    if type(last) is not int or last < 0 or last > seq:
        return True
    changes = snapshot.get('changes')
    if not isinstance(changes, list) or len(changes)>8:
        return True
    for change in changes:
        if not isinstance(change, dict):
            continue
        index, fields = change.get('seq'), change.get('fields')
        if (type(index) is int and seq < index <= snapshot['seq'] and isinstance(fields, dict)
                and _one(fields, 'loginProgress').get('isConnected') is False):
            return True
    return False


def inspect_port(snapshot, *, session, now, build, duty_mode=ASYM):
    """Classify one heartbeat. Older change timestamps are normal in a static port."""
    info = {'phase': 'unknown', 'inputs_allowed': False}
    def outcome(phase, reason):
        return dict(info, phase=phase, reason=reason)

    if build != client_profile.build() or not isinstance(snapshot, dict) or snapshot.get('schema') != 1:
        return outcome('unknown', 'unsupported_source')
    if not _number(session) or snapshot.get('session') != session or snapshot.get('read_only') is not True:
        return outcome('unknown', 'session_mismatch')
    at, seq = snapshot.get('at'), snapshot.get('seq')
    if (not _number(now) or not _number(at) or at < session or not 0 <= now-at <= 1.5
            or type(seq) is not int or seq < 1):
        return outcome('unknown', 'invalid_heartbeat')
    info.update(seq=seq, age=now-at)
    if snapshot.get('in_battle') is True:
        return outcome('battle', 'battle_shown')
    changes = snapshot.get('changes')
    if (snapshot.get('in_battle') is not False or not isinstance(changes, list)
            or not 1 <= len(changes) <= 8 or not isinstance(changes[-1], dict)):
        return outcome('unknown', 'missing_change')
    last = changes[-1]
    fields = last.get('fields')
    if (not isinstance(fields, dict) or not _number(last.get('at')) or not session <= last['at'] <= at
            or type(last.get('seq')) is not int or not 1 <= last['seq'] <= seq):
        return outcome('unknown', 'invalid_change')
    login = _one(fields, 'loginProgress')
    if login.get('isConnected') is False:
        return outcome('offline', 'not_connected')
    if login.get('isConnected') is not True or login.get('doneLoading') is not True:
        return outcome('loading' if login.get('doneLoading') is False else 'unknown', 'login_not_ready')
    windows = _one(fields, 'windowManager').get('windows')
    top = windows.get('top') if isinstance(windows, dict) else None
    # These layers precede onBattleShown in the second recorded match.
    # They deny port actions but never acknowledge a new battle on their own.
    if fields.get('preparing_for_battle') is True:
        return outcome('transition','battle_loading')
    if top in ('WaitingWindow','LoadingBattle','Battle'):
        info.update(top=top,change_seq=last['seq'])
        return outcome('transition','awaiting_window_change' if top=='WaitingWindow' else 'battle_loading')
    # A verified active route can veto a port action. A missing route or
    # inactive flag never establishes button eligibility or a battle receipt.
    routes=fields.get('port_routes')
    if isinstance(routes,dict):
        status=routes.get('state')
        if status in ('ambiguous','overflow'):
            return outcome('transition','route_uncertain')
        if status=='observed':
            flags=routes.get('flags')
            veto=_route_veto(flags)
            if veto:return outcome(*veto)
            # In the live guest the chat layer stayed on top for eight
            # seconds between leaving matchmaking and the loading window.
            if flags.get('port') is False and top=='ChatNotificationsPanel':
                return outcome('transition','between_routes')
    ship = _one(fields, 'shipSelection')
    mode = _one(fields, 'battleType', selected=True)
    denials = mode.get('denials')
    reasons = denials.get('count') if isinstance(denials, dict) else None
    info.update(ship_id=ship.get('currentShipId'), mode_id=mode.get('battleTypeGameParamId'),
                mode_type=mode.get('type'),
                top=top, denial_count=reasons, change_seq=last['seq'])
    if 'active_ship' in fields:
        info['active_ship']=fields['active_ship']
    if top == 'EmptyWindowWithHideBelow':
        return outcome('transition', 'loading_overlay')
    for name, key in [('gamefaceGlobalState','gamefaceHasControl'),('webBrowserGlobalState','browserHasControl')]:
        if _one(fields, name).get(key) is True:
            return outcome('overlay', name)
    survey = fields.get('surveyData')
    retained=_closed_survey(snapshot,fields,top)
    if retained is None:
        # Wait for a fresh foreground page, without starting the generic
        # survey reader while its potential layer is still settling.
        return outcome('transition','survey_settling')
    if retained:
        info['closed_survey_retained']=True
    elif (top=='InGameSurveyWindow' or isinstance(survey,dict) and survey.get('state')=='observed'
            and type(survey.get('count')) is int and survey['count']>0):
        return outcome('review', 'surveyData')
    elif (not isinstance(survey,dict) or survey.get('state')!='empty'
            or type(survey.get('count')) is not int or survey['count']!=0):
        return outcome('review', 'survey_unknown')
    if 'active_ship' in info and (type(info['active_ship']) is not int or info['active_ship'] != info['ship_id']):
        return outcome('review', 'selection_sources_disagree')
    visible_results=False
    results = fields.get('battleResultsStructured')
    if not isinstance(results,dict) or results.get('state')!='empty' or results.get('count')!=0:
        # Live 13699633: the results entity persisted after ResultsScreen
        # closed. Only recognize that case with an independently observed quit.
        result = _one(fields,'battleResultsStructured')
        serial = snapshot.get('battle_serial')
        history = snapshot.get('transitions')
        quit_event = history[-1] if isinstance(history,list) and history else None
        if (type(serial) is not int or serial<1 or not isinstance(quit_event,dict)
                or quit_event.get('serial')!=serial or quit_event.get('kind')!='quit'
                or not _number(quit_event.get('at')) or not session<=quit_event['at']<=last['at']
                or type(result.get('shipId')) is not int):
            return outcome('review','battleResultsStructured')
        if result['shipId']!=info.get('active_ship'):
            retained=None
            if top=='ChatNotificationsPanel' and verified_routes(snapshot,port=True):
                # The client keeps the last result until it restarts, while the
                # proofs below leave the eight-record ring after a few clicks in
                # the dock. Long after the quit nothing can still be opening,
                # whichever ship fought and whatever was done in port since.
                if at-quit_event['at']>=RESULT_SETTLED_SECONDS and _idle_dock(fields):
                    retained='settled_dock'
                elif supported_ship(result['shipId']):
                    retained=_closed_result_proof(snapshot,changes,results,quit_event)
            if not retained:
                return outcome('review','battleResultsStructured')
            info['retained_result_basis']=retained
        if top=='ResultsScreen':
            visible_results=True
        elif top in ('ChatNotificationsPanel','ModalWindowDailyRewardsSplashScreen','ModalWindowAlmanacs'):
            # Daily rewards can open on top of a dock which still has a
            # result object. The overlay checks below still take precedence.
            info['previous_result_retained']=True
        else:
            return outcome('review','battleResultsStructured')
    if not ship or not mode or mode.get('selected') is not True:
        return outcome('unknown', 'no_unique_selection')
    if type(info['ship_id']) is not int or type(info['mode_id']) is not int:
        return outcome('unknown', 'ids_unreadable')
    # Reward dismissal has no matchmaking precondition. Never let a
    # covered ship/mode prevent the window from being dismissed.
    if top in ('ModalWindowAlmanacs','ModalWindowDailyRewardsSplashScreen'):
        if (info['ship_id']<=0 or info.get('active_ship')!=info['ship_id']
                or _one(fields,'gamefaceGlobalState').get('gamefaceHasControl') is not False
                or not isinstance(fields.get('webBrowserGlobalState'),dict)
                or (fields['webBrowserGlobalState'].get('state')!='empty'
                    and _one(fields,'webBrowserGlobalState').get('browserHasControl') is not False)):
            return outcome('review','unconfirmed_window')
        return outcome('daily_rewards','rewards_cover_port')
    allowed = MODE_LABELS if duty_mode is None else (duty_mode,)
    if not any(allowed_ship(info['ship_id'],m) and dock_matches(info['mode_type'],info['mode_id'],m) for m in allowed):
        return outcome('other_selection', 'unmatched_observed_pair')
    if type(reasons) is not int or reasons < 0 or type(mode.get('status')) is not int:
        return outcome('unknown', 'availability_unreadable')
    if ship.get('isFitForBattleType') is not True or reasons or mode['status'] != 0:
        return outcome('review', 'availability_differs')
    if (_one(fields,'gamefaceGlobalState').get('gamefaceHasControl') is not False
            or not isinstance(fields.get('webBrowserGlobalState'),dict)
            or (fields['webBrowserGlobalState'].get('state') != 'empty'
                and _one(fields,'webBrowserGlobalState').get('browserHasControl') is not False)):
        return outcome('review', 'unconfirmed_window')
    if visible_results:
        info['selection_ready']=True
        return outcome('results','visible_results')
    if top != 'ChatNotificationsPanel':
        return outcome('review', 'unconfirmed_window')
    return outcome('port_candidate', 'matches_observed_port_requires_independent_confirmation')


def inspect_continuation(snapshot, *, session, now, build):
    """Observe end screens without assuming that a control is visible or enabled."""
    row=inspect_port(snapshot,session=session,now=now,build=build,duty_mode=None)
    view=dict(inputs_allowed=False, phase='unknown')
    if row['phase']=='unknown' and row['reason']!='no_unique_selection':
        return view
    changes=snapshot.get('changes')
    serial=snapshot.get('battle_serial')
    if (type(serial) is not int or serial<1 or not isinstance(changes,list) or not changes
            or not isinstance(changes[-1],dict)):
        return view
    current=changes[-1]
    fields=current.get('fields')
    if (not isinstance(fields,dict) or type(current.get('seq')) is not int or
            not 0<current['seq']<=snapshot['seq'] or not _number(current.get('at')) or
            not session<=current['at']<=snapshot['at']):
        return view
    windows=_one(fields,'windowManager').get('windows')
    top=windows.get('top') if isinstance(windows,dict) else None
    warnings=_one(fields,'continuousBattleEnter').get('warningReasons')
    view.update(serial=serial, top=top, warning_mask=warnings if type(warnings) is int else None)
    if snapshot['in_battle']:
        if fields.get('battle') is not True:
            return view
        own=fields.get('own') or {}
        if not isinstance(own,dict):
            return view
        if fields.get('ended') is True:
            view['phase']='battle_ended'
        elif own.get('alive') is False:
            respawn=own.get('respawn')
            if _number(respawn) and respawn>=0:
                view['phase']='respawning' if respawn>0 else 'sunk'
        elif own.get('alive') is True:
            view['phase']='alive'
    else:
        view['phase']=row['phase']
    if (_one(fields,'surveyData') or {}).get('answered') is False and not row.get('closed_survey_retained'):
        incidents=snapshot.get('ui_incidents')
        if (snapshot['in_battle'] and view['phase']=='sunk' and
                snapshot['at']-current['at']>=3 and snapshot['seq']>current['seq'] and
                top in ('Battle','ConfirmExitBattleModalWindow') and
                isinstance(incidents,list) and incidents and isinstance(incidents[-1],dict) and
                _one(fields,'surveyData').get('type')=='radio' and
                _carried_radio(snapshot,fields,snapshot.get('transitions'),incidents,incidents[-1])):
            view['retained_while_sunk']=True
        else:view['phase']='survey_present'
    # A result entity can outlive its window. Keep it as independent evidence.
    view['result_present']=bool(_one(fields,'battleResultsStructured'))
    return view


def next_battle_observed(before, after, *, requested_at, now, build):
    """Only a later shown event confirms entry. A UI click or a quit is not enough."""
    if not isinstance(before,dict) or not isinstance(after,dict) or not _number(requested_at):
        return False
    session=before.get('session')
    serial=before.get('battle_serial')
    if (not _number(session) or type(serial) is not int or serial<1 or not _number(now)
            or now<requested_at or not _number(before.get('at')) or before['at']>requested_at
            or after.get('battle_serial')!=serial+1):
        return False
    if inspect_continuation(before,session=session,now=requested_at,build=build)['phase'] not in ('sunk','battle_ended','results'):
        return False
    if inspect_port(after,session=session,now=now,build=build)['phase']!='battle':
        return False
    history=after.get('transitions')
    if not isinstance(history,list) or len(history)>12 or after['seq']<=before['seq']:
        return False
    return any(isinstance(t,dict) and t.get('kind')=='shown' and t.get('serial')==serial+1 and
               _number(t.get('at')) and requested_at<t['at']<=after['at'] for t in history)


def verified_routes(snapshot, *, port):
    """Require explicit, current route flags for a nonvisual port transition."""
    routes=snapshot['changes'][-1]['fields'].get('port_routes') or {}
    if not isinstance(routes,dict) or routes.get('state')!='observed':return False
    flags=routes.get('flags')
    return (_route_veto(flags) is None and flags.get('port') is port and
            all(flags.get(k) is False for k in ('balancer','research','ship_preview',
                                                'default_ship_preview','collection_preview')))


def result_route(snapshot):
    """A closed dock or a complete idle main dock behind ResultsScreen.

    Only the bound window can authorize dismissal. In neither layout is
    this a verified return or permission to queue.
    """
    if verified_routes(snapshot,port=False):
        return True
    if not verified_routes(snapshot,port=True):
        return False
    fields=snapshot['changes'][-1]['fields']
    flags=fields['port_routes']['flags']
    return (flags.get('main') is True and chooser_hidden(flags) and
            (_one(fields,'windowManager').get('windows') or {}).get('top')=='ResultsScreen')


class PortReturnReceipt:
    """Observe one dismissal, never request or repeat a key.

    Bind to the last pre-action snapshot and require a fresh post-action
    change, then a second distinct heartbeat for the same port state.
    """
    def __init__(self, snapshot, *, session, issued_at, build, origin='daily_rewards', require_routes=False):
        before=inspect_port(snapshot, session=session, now=issued_at, build=build,duty_mode=None)
        if origin not in ('daily_rewards','results') or before['phase']!=origin or 'active_ship' not in before:
            raise ValueError('confirmed port screen and two matching ship sources required')
        if origin=='results' and not result_route(snapshot):
            raise ValueError('result routes unavailable')
        self.origin=origin
        self.require_routes=require_routes or origin=='results'
        self.serial=snapshot.get('battle_serial')
        self.session=session
        self.build=build
        self.issued_at=issued_at
        self.before=before
        self.last_seq=before['seq']
        self.last_at=snapshot['at']
        self.first=None
        self.result=None

    def observe(self, snapshot, *, now):
        if self.result is not None:
            return self.result
        if not _number(now) or now<self.issued_at or now-self.issued_at>10:
            self.result='expired'
            return self.result
        row=inspect_port(snapshot,session=self.session,now=now,build=self.build,duty_mode=None)
        if row['phase']=='unknown':
            if row['reason']=='session_mismatch':
                self.result='session_changed'
            self.first=None
            return self.result or 'pending'
        if row['seq']<=self.last_seq or snapshot['at']<=self.last_at:
            return 'pending'
        self.last_seq=row['seq']
        self.last_at=snapshot['at']
        if (snapshot.get('battle_serial')!=self.serial or row['reason']=='matchmaking_route'
                or disconnect_since(snapshot,self.before['seq'])):
            self.result='context_changed'
            return self.result
        if (self.origin=='daily_rewards' and self.before['top']=='ModalWindowDailyRewardsSplashScreen'
                and row.get('top')=='ModalWindowAlmanacs' and row['phase']=='daily_rewards'
                and row.get('active_ship')==self.before['active_ship'] and row.get('mode_id')==self.before['mode_id'] and row.get('mode_type')==self.before.get('mode_type')
                and row['change_seq']>self.before['seq'] and snapshot['changes'][-1]['at']>=self.issued_at
                and (verified_routes(snapshot,port=True) or verified_routes(snapshot,port=False))):
            self.result='reward_page_changed'
            return self.result
        dock_after_daily=(self.origin=='daily_rewards' and row.get('top')=='ChatNotificationsPanel'
                          and row['phase'] in ('other_selection','port_candidate','review')
                          and row['reason'] in ('unmatched_observed_pair','matches_observed_port_requires_independent_confirmation','availability_differs')
                          and row.get('ship_id')==self.before.get('ship_id')==row.get('active_ship')
                          and row.get('mode_id')==self.before.get('mode_id') and row.get('mode_type')==self.before.get('mode_type'))
        if (self.origin=='daily_rewards' and row['phase']=='port_candidate' and not dock_after_daily):
            self.result='context_changed'
            return self.result
        if (not dock_after_daily and row['phase'] in ('offline','battle','other_selection')) or row['reason']=='selection_sources_disagree':
            self.result='context_changed'
            return self.result
        if ((row['phase']!='port_candidate' and not dock_after_daily) or 'active_ship' not in row
                or (self.require_routes and not verified_routes(snapshot,port=True))
                or row['change_seq']<=self.before['seq']
                or snapshot['changes'][-1]['at']<self.issued_at):
            self.first=None
            return 'pending'
        if self.first==row['change_seq']:
            self.result='port_observed'
            return self.result
        self.first=row['change_seq']
        return 'pending'
