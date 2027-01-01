"""Resolve native dock actions. Legacy card helpers are for offline recognition tests."""
from .port_observation import _one, chooser_hidden
from .duty_plan import ASYM, MODE_IDS, check_mode, dock_matches, allowed_ship
from .ship_identity import PORT_SHIPS, supported_ship, DUTY_CHOICES, desired_ship


def visible_ship_card(rows, width, height):
    """Bind the exact supported name to the point, even if a carousel reorders."""
    for ship,preferred in PORT_SHIPS.items():
        if not allowed_ship(ship,ASYM):continue
        points=[]
        for name,point in rows:
            label=name.replace('・','·')
            if label[:1] in ('Ⅹ','X'):label=label[1:]
            if label==preferred and .02*width<point[0]<.98*width and .78*height<point[1]<.985*height:
                points.append(point)
        if points:
            return (ship,points[0]) if len(points)==1 else None
    return None


def preparation_step(snapshot, row, opened):
    """No action on the ordinary queue path, foreign dialogs or a user's chooser."""
    if row.get('reason') not in ('unmatched_observed_pair','mode_chooser'):
        return None
    current=snapshot['changes'][-1]
    fields=current['fields']
    if not ready_for_selection(fields):
        return None
    ship=_one(fields,'shipSelection').get('currentShipId')
    mode=_one(fields,'battleType',selected=True)
    mode_id=mode.get('battleTypeGameParamId')
    if (type(ship) is not int or ship<=0 or fields.get('active_ship')!=ship
            or mode.get('selected') is not True or type(mode_id) is not int):
        return None
    flags=fields['port_routes']['flags']
    if row['reason']=='mode_chooser':
        if (opened is not None and current['seq']>opened[0] and ship==opened[1] and
                mode_id==opened[2] and flags.get('battle_type_chooser_show') is True
                and flags.get('battle_type_chooser_hide') is False):
            return 'choose_asymmetric'
        return None
    if not chooser_hidden(flags):return None
    if mode_id!=4266503088:
        return 'open_modes'
    if mode.get('type')=='EventBattle' and not allowed_ship(ship,ASYM):
        return 'choose_ship'
    return None


def choice_point(step, rows, width, height):
    """Rows are high-confidence local labels with centres in scaled client pixels."""
    if step=='open_modes':
        # Keep clear of the queue button and the account/currency strip.
        points=[p for name,p in rows if name=='更改战斗模式' and .545*width<p[0]<.70*width
                and 0<p[1]<.10*height]
        if not points:
            points=[p for name,p in rows if name in ('联合作战','随机战斗','人机战斗','训练战斗','排位战')
                    and .545*width<p[0]<.70*width and 0<p[1]<.065*height]
    elif step=='choose_asymmetric':
        points=[p for name,p in rows if name=='非对称战斗' and .05*width<p[0]<.95*width
                and .23*height<p[1]<.80*height]
    elif step=='choose_ship':
        match=visible_ship_card(rows,width,height)
        return match[1] if match else None
    else:
        return None
    return points[0] if len(points)==1 else None


def ready_for_selection(fields, *, retained_result=False, closed_survey=False):
    route=fields.get('port_routes') or {}
    flags=route.get('flags') or {}
    if (route.get('state')!='observed' or fields.get('division')!='empty'
            or fields.get('preparing_for_battle') is True or flags.get('port') is not True
            or flags.get('main') is not True or any(flags.get(k) is not False for k in
                ('balancer','research','ship_preview','default_ship_preview','collection_preview',
                 'custom_ship_preview','management','exterior','profile'))):
        return False
    for name in ('surveyData','battleResultsStructured','webBrowserGlobalState'):
        if name=='surveyData' and closed_survey:continue
        if name=='battleResultsStructured' and retained_result:
            # inspect_port established a matching quit and closed window.
            # The client retains the previous ship's result across selections.
            continue
        component=fields.get(name) or {}
        if component.get('state')!='empty' or component.get('count')!=0:return False
    if (_one(fields,'gamefaceGlobalState').get('gamefaceHasControl') is not False
            or (_one(fields,'windowManager').get('windows') or {}).get('top')!='ChatNotificationsPanel'):
        return False
    return True


def native_home(snapshot, row):
    """Another port tab covers the dock. Leave it by the client's own route."""
    if row.get('reason') not in ('preview_route','outside_main_dock'):return None
    fields=snapshot['changes'][-1]['fields']
    flags=fields['port_routes']['flags']
    if (flags.get('port') is not True or flags.get('main') is not False or flags.get('balancer') is not False
            or fields.get('division')!='empty' or fields.get('preparing_for_battle') is True
            or _one(fields,'gamefaceGlobalState').get('gamefaceHasControl') is not False
            or (_one(fields,'windowManager').get('windows') or {}).get('top')!='ChatNotificationsPanel'):
        return None
    return ('native_port',None)


def native_selection(snapshot, row, preference, duty_mode=ASYM):
    'Resolve an action by the current inventory, never by tile position.'
    if row.get('reason') not in ('unmatched_observed_pair','matches_observed_port_requires_independent_confirmation',
                                 'availability_differs'):
        return None
    fields=snapshot['changes'][-1]['fields']
    current=row.get('ship_id')
    if not current or row.get('active_ship')!=current:
        return None
    inventory=fields.get('inventory') or {}
    if type(preference) is not int or preference not in DUTY_CHOICES:
        raise RuntimeError('invalid preferred ship')
    modes=inventory.get('modes',[])
    check_mode(duty_mode)
    event=[m for m in modes if isinstance(m,dict) and dock_matches(m.get('type'),m.get('battleTypeGameParamId'),duty_mode)
           and (duty_mode!=ASYM or m.get('event')=='PCVE027')]
    if len(event)!=1 or type(event[0].get('status')) is not int:
        return ('wait_for_mode',None)
    # The client disables a mode for a dock ship it does not admit (tier V Hill
    # after an account change). Only a ship outside the roster can be the cause
    # we resolve here; the mode is judged again once the planned ship is active.
    disabled=event[0]['status']!=0
    if disabled and supported_ship(current):
        return ('wait_for_mode',None)
    wanted=desired_ship(preference)
    if wanted is not None and not allowed_ship(wanted,duty_mode):
        raise ValueError('selected ship unavailable in requested mode')
    selected=_one(fields,'battleType',selected=True)
    correct=dock_matches(selected.get('type'),row.get('mode_id'),duty_mode)
    if correct and allowed_ship(current,duty_mode) and row['phase']=='port_candidate' and (not wanted or wanted==current):
        return None
    if not ready_for_selection(fields,retained_result=row.get('previous_result_retained') is True,
            closed_survey=row.get('closed_survey_retained') is True) or not chooser_hidden(fields['port_routes']['flags']):
        return ('wait_for_dock',None)
    available=[s.get('id') for s in inventory.get('ships',[]) if s.get('locked') is False]
    if wanted and wanted!=current and available.count(wanted)!=1:
        return ('wait_for_ship',None)
    if not correct and not disabled:
        return ('native_mode',MODE_IDS[duty_mode])
    if row['reason']=='availability_differs' and (wanted==current or not wanted and allowed_ship(current,duty_mode)):
        return ('wait_for_ship',None)
    if not preference and allowed_ship(current,duty_mode):
        return None
    if wanted==current:
        return None
    for ship in PORT_SHIPS:
        if allowed_ship(ship,duty_mode) and (not wanted or wanted==ship) and available.count(ship)==1:
            return ('native_ship',ship)
    return ('wait_for_ship',None)
