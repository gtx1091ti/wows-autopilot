"""Choose a visible ship card or mode only in the verified solo dock."""
from .port_observation import _one, chooser_hidden
from .ship_identity import PORT_SHIPS, supported_ship


def visible_ship_card(rows, width, height):
    """Bind the exact supported name to the point, even if a carousel reorders."""
    for ship,preferred in PORT_SHIPS.items():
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
    route=fields.get('port_routes') or {}
    flags=route.get('flags') or {}
    if (route.get('state')!='observed' or fields.get('division')!='empty'
            or fields.get('preparing_for_battle') is True or flags.get('port') is not True
            or flags.get('main') is not True or any(flags.get(k) is not False for k in
                ('balancer','research','ship_preview','default_ship_preview','collection_preview',
                 'custom_ship_preview','management','exterior','profile'))):
        return None
    for name in ('surveyData','battleResultsStructured','webBrowserGlobalState'):
        component=fields.get(name) or {}
        if component.get('state')!='empty' or component.get('count')!=0:return None
    if (_one(fields,'gamefaceGlobalState').get('gamefaceHasControl') is not False
            or (_one(fields,'windowManager').get('windows') or {}).get('top')!='ChatNotificationsPanel'):
        return None
    ship=_one(fields,'shipSelection').get('currentShipId')
    mode=_one(fields,'battleType',selected=True)
    mode_id=mode.get('battleTypeGameParamId')
    if (type(ship) is not int or ship<=0 or fields.get('active_ship')!=ship
            or mode.get('selected') is not True or type(mode_id) is not int):
        return None
    if row['reason']=='mode_chooser':
        if (opened is not None and current['seq']>opened[0] and ship==opened[1] and
                mode_id==opened[2] and flags.get('battle_type_chooser_show') is True
                and flags.get('battle_type_chooser_hide') is False):
            return 'choose_asymmetric'
        return None
    if not chooser_hidden(flags):return None
    if mode_id!=4266503088:
        return 'open_modes'
    if mode.get('type')=='EventBattle' and not supported_ship(ship):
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
