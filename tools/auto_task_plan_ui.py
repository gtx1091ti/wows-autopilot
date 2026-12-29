"""Native port controls shared by the task window and the isolated UI preview.

Use stable mode and ship identities, never slot numbers, for the drag payload.
The planner stores a ranked list for each mode. The daemon freezes it at start.
"""
from __future__ import annotations

from html import escape

from wows_autopilot.ship_identity import SCHLIEFFEN, VON_ZUCKERHOFF, PORT_SHIPS, SHIP_CHOICES
from wows_autopilot.fleet_motion import catalogue
from wows_autopilot.ship_roles import role_for

MODES = {1:('非对称战斗', 'PCVE027'), 2:('联合作战', 'CooperativeBattle')}
# 13/23 are the persisted any-ship cells. They must not turn into Libertad.
SLOTS = {1:SCHLIEFFEN, 2:VON_ZUCKERHOFF,
         **{n+1:ship for n,ship in enumerate(SHIP_CHOICES) if n>=3 and ship is not None}, 3:None}
VISIBLE = 3  # Drag seats per queue row, independent of the ship picker.

PICK_COLUMNS = 3
PICK_HEIGHT = 60
PICK_GAP = 8
PICK_STEP = PICK_HEIGHT + PICK_GAP
PICK_SCROLL = 'pvFleet'
PICK_LEFT = 198
ARROW_WIDTH, ARROW_HEIGHT = 38, 28
TIERS=('', 'I','II','III','IV','V','VI','VII','VIII','IX','X','★')


def picker_groups():
    """Stable slot keys and user-defined sailing order are independent of display order."""
    grouped={}
    for slot,ship in SLOTS.items():
        if ship is not None:
            grouped.setdefault(role_for(ship).label,[]).append(slot)
    groups=[]
    for label,slots in grouped.items():
        slots.sort(key=lambda s:(-catalogue()['ships'][str(SLOTS[s])]['level'],s))
        groups.append((label,slots))
    if 3 in SLOTS:groups.append(('自动选择',[3]))
    return groups


def cell_id(mode, slot):
    # Existing preference keys (11..13, 21..23) must survive an upgrade.
    # Slot 11 in mode 1 is 111, never 21 (the first ship in mode 2).
    if not 1 <= mode <= 9 or slot < 1:
        raise ValueError('A one-digit mode and a positive slot are required')
    return int(f'{mode}{slot}')


def cell_map():
    return {cell_id(m, s): (m, s) for m in MODES for s in SLOTS}


CELLS = cell_map()
UP = 'SC.Common.UBSCOPE_EVENT_DIRECTIONS.UP'
NONE = 'SC.Common.UBSCOPE_EVENT_DIRECTIONS.NONE'
TEAL, WHITE, DIM, GOLD = ('$FontColorTurquoise','$FontColorWhite','$FontColorStrongBlueish','$FontColorGolden')


def quoted(text):
    assert "'" not in str(text)
    return f"'{text}'"


def expr(values):
    return '{'+', '.join(f'{k}: {v}' for k,v in values.items())+'}'


def bind(kind, value):
    return f'<bind name="{kind}" value="{escape(str(value),quote=True)}"/>\n'


def watch(key, value):
    return bind('watch',f"'{key}'; {value}")


def hook(name, values):
    return bind('catch',f"'{name}'; {expr(values)}")


def style(**attrs):
    body=''
    for key,value in attrs.items():
        text=f'{value}px' if isinstance(value,int) else str(value)
        body+=f'<{key} value="{text}"/>'
    return '<style>'+body+'</style>\n'


def block(body, css='', *, cls='', text=False, visible=None):
    extra=' type="text"' if text else ''
    if cls:extra+=f' className="{cls}"'
    return f'<block{extra}>\n'+css+(bind('visible',visible) if visible else '')+body+'</block>\n'


def label(value, font='TextDefault17NM', color=WHITE, **attrs):
    cls=f'<styleClass value="${font}"/>'
    return block(cls+bind('class',quoted(color))+bind('text',value),
                 style(hitTest='false',multiline='false',**attrs), text=True)


def instance(name, **props):
    return bind('instance',quoted(name)+'; '+expr(props))


def button(caption, name, event, width, enabled='true', **css):
    args=dict(_width=quoted(f'{width}px'),_name=quoted('btn_plan_'+name),
              _enabled=enabled,_label=caption,_dispatch=quoted(event),_defaultFocused='false')
    return block(instance('DefaultButton',**args),style(width=width,**css))


def rect(w,h,x,y,color,visible=None):
    return block('',style(position='absolute',left=x,top=y,width=w,height=h,hitTest='false',backgroundColor=color),visible=visible)


EASE = 'SC.Common.EASING_FUNCTIONS'
STEP = 232
ROW_STEP = 84
WIDTH = 924
ACTIVE = "0xFF72EAD8"
TYPE_ROW = "apPlanMode"
TYPE_SHIP = "apPlanFleet"


def tween(when, initial, final, duration=0.16, delay=0, back=None):
    """Never compete for a tween's property. Slide parents and fade their children."""
    return bind('transition', f'{when}; {duration}; {expr(initial)}; {expr(final)}; '
                f'{expr(initial if back is None else back)}; {EASE}.OUT_QUAD; {delay}')


def fade(when, duration=0.14, delay=0):
    return tween(when, dict(alpha=0), dict(alpha=1), duration, delay)


def reveal(body, step, **attrs):
    """Match the client's header, then trail it by a few frames, in reading order."""
    delay = round(0.09 + step * 0.041, 3)
    end_delay = round(max(0, 5-step) * 0.017, 3)
    events = bind('appear', f"'addedToStage'; 0; 0; {{alpha: 0}}; {{alpha: 0}}; {EASE}.OUT_QUAD")
    events += bind('appear', f"'lagAfterAddedToStage'; 0.19; {delay}; "
                   f"{{alpha: 0, top: 9}}; {{alpha: 1, top: 0}}; {EASE}.OUT_QUAD")
    events += bind('appear', f"'startHide'; 0.14; {end_delay}; "
                   f"{{alpha: 1, top: 0}}; {{alpha: 0, top: -6}}; {EASE}.IN_QUAD")
    return block(events + body, style(**attrs))


def interactive(press='_press', enabled='!_blocked', sound='button_secondary'):
    return (bind('controller', quoted('lesta.unbound.controls.UbInteractiveController'))
            + bind('soundSet', f"({enabled}) ? '{sound}' : ''")
            + bind('style', f"'hitTest'; {enabled}")
            + bind('dispatch', f"'click'; ({enabled}) ? {press} : ''; {{}}; {UP}"))


def shade(w, h, color, when, *, x=0, y=0, duration=0.11):
    return block(fade(when, duration), style(position='absolute', left=x, top=y,
                 width=w, height=h, hitTest='false', backgroundColor=color))


def frame(w, h, color, when, line=2):
    body = (rect(w, line, 0, 0, color) + rect(w, line, 0, h-line, color)
            + rect(line, h-2*line, 0, line, color) + rect(line, h-2*line, w-line, line, color))
    return block(fade(when, .11)+body, style(position='absolute', width=w, height=h,
                 left=0, top=0, hitTest='false'))


def emblem(asset, dim=48, x=16, y=8):
    image = bind('style', "'backgroundImage'; 'url:../service_kit/battle_types/' + "+asset+" + '_big.png'")
    return block(image, style(position='absolute', left=x, top=y, width=dim, height=dim,
                              backgroundSize='fill', hitTest='false'))


def tab_tile():
    body = interactive()
    body += shade(174, 44, '0xBD18525B', '_active')
    body += shade(174, 44, '0x294AB7CC', 'rollOver')
    body += shade(174, 44, '0x38011321', 'mouseDown')
    body += label('_title', 'TextDefaultBold19NM', position='absolute', left=0,
                  top=13, width=174, textAlign='center')
    return block(body, style(width=174, height=44, backgroundColor='0xA3081D2A'), cls='AutoTaskTab')


def mode_tile():
    body = interactive()
    body += bind('alpha', '_blocked ? 0.49 : 1')
    body += shade(300, 64, '0xCF1C555B', '_active')
    body += shade(300, 64, '0x303BABC7', 'rollOver && !_blocked')
    body += shade(300, 64, '0x36041925', 'mouseDown')
    body += rect(300, 1, 0, 0, '0x527EAFBD')
    body += shade(300, 2, ACTIVE, '_active', y=62)
    body += emblem('_asset', 52, 16, 6)
    body += label('_title', 'TextDefaultBold19NM', position='absolute', top=11, left=74)
    body += label("_blocked ? '待开放' : _qty > 0 ? _qty + ' 局' : '添加舰船'",
                  'TextDefault17NM', DIM, position='absolute', top=36, left=74)
    body += block(label("'＋'", 'TextDefaultBold21NM', DIM, position='absolute', top=21, right=18),
                  style(position='absolute', width=300, height=64, hitTest='false'),
                  visible='!_blocked && !_removable')
    return block(body, style(width=300, height=64, backgroundColor='0xDA0D263A'), cls='AutoTaskPlanMode')


def accept_drop(target, guard='true'):
    return bind('dispatch', f"'dropResult' + varChanged; dropResult == 'accept' && dropResultData && {guard} ? "
               f"'pvMove' + dropResultData['origin'] + 'To' + {target} : ''; {{}}; {UP}")


def reorder_bindings(group, *, is_row):
    # The mode has its own rectangular receiver. The individual card is
    # an animated source; its fixed receivers live in the row (below).
    payload = '{origin: _key}' if is_row else '{origin: _key, lane: _lane}'
    body = bind('draggable', f"_sortable ? 'this' : null; {group}; {payload}")
    return (body
            + bind('dispatch', f"'dragging' + varChanged; dragging ? 'pvLift' + _key : 'pvEnd' + _key; {{}}; {UP}")
            + bind('var', '{pvWasDrag: false}')
            + hook('mouseDown', dict(pvWasDrag='false'))
            + bind('catch', "'dragging' + varChanged; {pvWasDrag: dragging || pvWasDrag}"))


def mode_drop():
    # First matching native rectangle wins, even when another child is
    # painted above it. Never register the 924 px drag image as a target.
    types = f"['{TYPE_ROW}']"
    body = bind('droppable', f"'this'; {types}; {types}; 'dropResult'")
    body += accept_drop('_key', "_pair && dropResultData['origin'] != _key")
    body += bind('style', "'hitTest'; _receiving")
    body += frame(216, 76, ACTIVE, "_receiving && dropResult == 'fadeIn'")
    return block(body, style(width=216, height=76, backgroundColor='0x01000000'), cls='AutoTaskPlanHead')


def drop_zone():
    # Drag manager bounds must stay stationary. Moving the outer ship
    # surface with a tween cannot move the registered drop rectangle.
    types = f"['{TYPE_SHIP}', '{TYPE_ROW}']"
    body = bind('controller', "'lesta.unbound.controls.UbInteractiveController'")
    body += bind('droppable', f"'this'; {types}; {types}; 'dropResult'")
    end = "'Seat' + _seat" if len(SLOTS)>VISIBLE else '_key'
    body += accept_drop(f"(dropResultData['origin'] < 10 ? _lane : {end})",
        "(dropResultData['origin'] < 10 ? _pair && dropResultData['origin'] != _lane : "
        "_key > 0 && dropResultData['lane'] == _lane && dropResultData['origin'] != _key)")
    body += bind('style', "'hitTest'; _receiving")
    body += frame(222, 60, ACTIVE, "_receiving && _key > 0 && (rollOver || dropResult == 'fadeIn')")
    return block(body, style(width=222, height=60, backgroundColor='0x01000000'), cls='AutoTaskPlanDrop')


def ship_face():
    """Use in-client art. This class has no controller or actions, including reward actions."""
    body = bind('primaryEntityDH', "'pvEntity'; CC.ship; _param; 'evUpdate'")
    body += bind('watchDH', "'pvShip'; ['pvEntity.ship.evUpdate','pvEntity.ship.evCurrentSkinChanged']; "
                           "pvEntity ? pvEntity.ship : null")
    body += rect(222, 60, 0, 0, '0xFF0B2031')
    flag = instance('NationFlagsSmall', shipCountry='pvShip ? pvShip.flagName : null',
                    _alpha='0.86', _width="'112px'", _height="'69px'")
    body += block(flag, style(position='absolute', left=0, top=-5, width=112, height=69,
                              hitTest='false'), visible='!_any && pvShip != null')
    body += rect(222, 28, 0, 32, '0xA6051220')
    body += rect(222, 1, 0, 0, '0x4474ABBB')
    body += rect(107, 25, 0, 3, '0x90061624', '!_any')
    body += label("_any ? '⇄' : _tier", 'TextDefaultBold17NM', position='absolute', left=7, top=5)
    body += label('_role', 'TextDefault13NM', TEAL, position='absolute', right=118, top=8)
    hull = bind('style', "'backgroundImage'; pvShip ? 'url:' + pvShip.pathTinyIcon : ''")
    body += block(hull, style(position='absolute', right=9, top=5, width=105, height=20,
                              backgroundSize='fill', hitTest='false'))
    body += label('_title', 'TextDefaultBold17NM', position='absolute', right=10, top=35)
    glow = (bind('style', "'dropShadowFilter'; '0 0 0x28CCF2 1 7 7 2 1'")
            + '<styleClass value="$TextDefaultBold21NM"/>' + bind('class', quoted(WHITE))
            + bind('text', "'×' + _qty"))
    badge = block(glow, style(position='absolute', left=10, top=33, hitTest='false',
                              multiline='false'), text=True)
    body += block(tween('_qty > 0', dict(alpha=0, top=4), dict(alpha=1, top=0), .15) + badge,
                  style(position='absolute', left=0, width=64, height=60, hitTest='false'))
    return block(body, style(width=222, height=60, overflow='hidden', hitTest='false'),
                 cls='AutoTaskPlanFace')


def face_props(s, qty):
    param = SLOTS[s] or SCHLIEFFEN
    tier=TIERS[catalogue()['ships'][str(param)]['level']] if SLOTS[s] else ''
    role=role_for(param).label if SLOTS[s] else ''
    return dict(_param=f'{param}.0', _title=quoted(PORT_SHIPS.get(SLOTS[s], '任意舰船')),
                _any='true' if SLOTS[s] is None else 'false', _qty=qty,
                _tier=quoted(tier), _role=quoted(role))


def ship_tile(*, drag):
    if drag:
        body = reorder_bindings(quoted(TYPE_SHIP), is_row=False)
        body += interactive('!pvWasDrag && !dragging && !_busy ? _press : null')
        active = "_active"
        name = 'AutoTaskPlanCard'
    else:
        body = interactive()
        active = '_active'
        name = 'AutoTaskPlanPick'
    face = instance('AutoTaskPlanFace', _param='_param', _title='_title', _any='_any', _qty='_qty',
                    _role='_role', _tier='_tier')
    body += block(face, style(width=222, height=60, hitTest='false'))
    body += shade(222, 60, '0x2F54CDD2', 'rollOver')
    body += shade(222, 60, '0x1811504F', active)
    body += frame(222, 60, '0xE7AFFFE8', 'rollOver || ('+active+')')
    if drag:
        body += shade(222, 60, '0xAD081B2B', 'dragging', duration=.08)
    return block(body, style(width=222, height=60, backgroundColor='0x01000000'), cls=name)


def slot_position(rank, content, *, x=220, y=8):
    """Each rank contributes a 232 px offset. Nested transitions add even for 1 → 3."""
    for minimum in reversed(range(2, min(VISIBLE, len(SLOTS))+1)):
        slide = tween(f'{rank} >= {minimum*1000}', dict(left=0), dict(left=STEP), .23)
        content = block(slide + content, style(position='absolute', top=0, width=222, height=60))
    return block(content, style(position='absolute', left=x, top=y, width=222, height=60))


def mode_line():
    # The drag manager renders the entire bound block into a cursor bitmap. Keep
    # the mode + every card on that surface. Actual ship handles are its siblings
    # (below in order_row), so they never compete with the row for mouseDown.
    body = reorder_bindings(quoted(TYPE_ROW), is_row=True)
    body += interactive('!pvWasDrag && !dragging && !_busy ? _press : null')
    body += rect(WIDTH, 76, 0, 0, '0xCF102A3E')
    body += rect(206, 60, 0, 8, '0xC2184052')
    body += rect(WIDTH, 1, 0, 0, '0x4978AEBD')
    body += shade(WIDTH, 76, '0x2A55CCD2', 'rollOver')
    body += shade(206, 60, '0x3037CBC8', '_chosen', y=8)
    for x in (11, 16):
        for y in range(27, 50, 5):
            body += rect(2, 2, x, y, '0xCEABC9D6')
    body += label('_number', 'TextDefault17NM', DIM, position='absolute', left=28, top=29)
    body += emblem('_asset', 46, 58, 15)
    body += label('_title', 'TextDefaultBold17NM', position='absolute', left=111, top=18)
    sub = "_qty + ' 局'"
    if len(SLOTS) > VISIBLE:
        sub = "_size > 3 ? (_offset+1) + '–' + (_offset+3) + '/' + _size : " + sub
    body += label(sub, 'TextDefault17NM', DIM, position='absolute', left=111, top=43)
    # The visual copy is kept in sync with the independent ship handles. No
    # duplicate controllers, drop targets or UI actions are attached to it.
    for s in SLOTS:
        rank = f'_rank{s}'
        image = instance('AutoTaskPlanFace', **face_props(s, f'_qty{s}'))
        surface = block(fade(f'{rank} > 0') + image, style(width=222, height=60, hitTest='false'))
        body += slot_position(rank, surface)
    body += frame(WIDTH, 76, ACTIVE, "_receiving")
    body += shade(WIDTH, 76, '0xAD061A28', 'dragging', duration=.08)
    return block(body, style(width=WIDTH, height=76, backgroundColor='0x01000000'),
                 cls='AutoTaskPlanRow')


def choose(source, choices, default='0'):
    return '('+''.join(f'{source} == {k} ? {v} : ' for k, v in choices.items())+str(default)+')'


def pref(key, default=0):
    name = 'apSection.gtxap_plan_' + key
    return f'(apSection && {name} != null ? {name} : {default})'


def saved_cells():
    return {f'pvCode{c}': f'pvLive{c}' for c in CELLS}


def picker_fields():
    # Size by unlocked cards (including "any"), never by queue length. Keep
    # room for both queue rows even when the second mode is still empty, so
    # picking the first ship in that mode cannot move the card under the mouse.
    count = ' + '.join(f'(pvHas{s} ? 1 : 0)' for s in SLOTS)
    out = watch('pvPoolSize', count)
    previous=[]
    for i,(_,slots) in enumerate(picker_groups(),1):
        out+=watch(f'pvGroupSize{i}',' + '.join(f'(pvHas{s} ? 1 : 0)' for s in slots))
        n=f'(pvGroupSize{i} + {PICK_COLUMNS-1})'
        out+=watch(f'pvGroupRows{i}',f'({n} - {n} % {PICK_COLUMNS}) / {PICK_COLUMNS}')
        out+=watch(f'pvGroupStart{i}',' + '.join(previous) or '0')
        previous.append(f'pvGroupRows{i}')
    out += watch('pvPoolRows',' + '.join(previous))
    # Logical stage units, as used by stageSize and the modal's own scaler.
    # The full two-mode panel is 545, 613 or 681 px before the native header.
    out += watch('pvRowLimit', 'stageHeight >= 768 ? 3 : stageHeight >= 688 ? 2 : 1')
    out += watch('pvOverflow', 'pvPoolRows > pvRowLimit')
    out += watch('pvRowsShown', 'pvOverflow ? pvRowLimit : pvPoolRows > 0 ? pvPoolRows : 1')
    out += watch('pvPickExtra', f'(pvRowsShown - 1) * {PICK_STEP}')
    out += watch('pvSheetHeight', '145 + pvPickExtra')
    return out


def plan_fields():
    # Stored cell = rank * 1000 + 1..999 matches. Absent = 0. rank is normalized
    # from owned, available cells on read, so losing a ship never leaves a gap.
    data = dict(apPlan='true', apClosingNow='false', pvEdit=0, pvFocus=0, pvDrag=0,
                pvInput=1, pvEditing='false', pvFirst=f'{pref("first")} == 2 ? 2 : 1',
                pvWasFirst=1, pvJustSaved='false')
    for m in MODES:
        data[f'pvRemoved{m}'] = 'false'
        data[f'pvBinFirst{m}'] = 1
        if len(SLOTS) > VISIBLE:
            data[f'pvScroll{m}'] = 0
    for c in CELLS:
        legacy = 0
        mode, slot = CELLS[c]
        if mode == 1 and SLOTS[slot] in SHIP_CHOICES:
            ship = SHIP_CHOICES.index(SLOTS[slot])
            # Old 0/unbounded sessions never become a new unbounded plan.
            legacy = (f'apSection && apSection.gtxap_plan_first == null && '
                      f'apSection.gtxap_count != null && (apSection.gtxap_ship != null ? apSection.gtxap_ship : 0) == {ship} '
                      f'? 1000 + (apSection.gtxap_count > 0 && apSection.gtxap_count <= 999 '
                      f'? Number(apSection.gtxap_count) : 1) : 0')
        data[f'pvCode{c}'] = pref('c'+str(c), legacy)
        data[f'pvWas{c}'] = 0
        data[f'pvBin{c}'] = 0
    for suffix, key, initial in OPTIONS:
        legacy = f'apSection && apSection.gtxap_{key} != null ? apSection.gtxap_{key} : {initial}'
        data['apD'+suffix] = f'{pref(key, legacy)} == 1'
    data['apDBox'] = choose(pref('box', 3), {i:i for i in BOX_TYPES}, 3)
    out = bind('var', expr(data))
    out += watch('pvInputValid', 'Number(pvInput) >= 1 && Number(pvInput) <= 999 && Number(pvInput) % 1 == 0')
    out += watch('pvCount', 'pvInputValid ? Number(pvInput) : 1')
    for s in SLOTS:
        out += watch(f'pvHas{s}', 'apHasFleet' if SLOTS[s] is None else f'apHas{s}')
    out += picker_fields()
    for m in MODES:
        for s in SLOTS:
            c = cell_id(m, s)
            out += watch(f'pvRaw{c}', f'pvHas{s} && pvCode{c} >= 1001 && pvCode{c} < {(len(SLOTS)+1)*1000} && '
                         f'pvCode{c} % 1 == 0 && pvCode{c} % 1000 > 0 ? pvCode{c} - pvCode{c} % 1000 : 0')
        for s in SLOTS:
            c = cell_id(m, s)
            ahead = ''.join(f' + (pvRaw{m}{t} > 0 && pvRaw{m}{t} {"<=" if t < s else "<"} '
                            f'pvRaw{c} ? 1000 : 0)' for t in SLOTS if s != t)
            out += watch(f'pvRank{c}', f'pvRaw{c} > 0 ? 1000{ahead} : 0')
            out += watch(f'pvQty{c}', f'pvRank{c} > 0 ? (pvEdit == {m} && pvFocus == {s} && '
                         f'pvInputValid ? pvCount : pvCode{c} % 1000) : 0')
            out += watch(f'pvLive{c}', f'pvRank{c} + pvQty{c}')
        out += watch(f'pvSum{m}', ' + '.join(f'pvQty{m}{s}' for s in SLOTS))
        out += watch(f'pvSize{m}', ' + '.join(f'(pvRank{m}{s} > 0 ? 1 : 0)' for s in SLOTS))
        # Ranks are permanent. Offscreen cards have no local seat or hit
        # target, but remain part of the total and of the saved plan.
        if len(SLOTS) > VISIBLE:
            out += watch(f'pvMax{m}', f'pvSize{m} > {VISIBLE} ? pvSize{m} - {VISIBLE} : 0')
            out += watch(f'pvOffset{m}', f'pvScroll{m} > pvMax{m} ? pvMax{m} : pvScroll{m}')
            for i in range(1, VISIBLE+1):
                out += watch(f'pvAt{m}_{i}', f'pvOffset{m} + {i} <= pvSize{m} ? (pvOffset{m} + {i}) * 1000 : 0')
            for s in SLOTS:
                c = cell_id(m, s)
                pos = f'pvRank{c} - 1000 * pvOffset{m}'
                out += watch(f'pvSeat{c}', f'{pos} >= 1000 && {pos} <= {VISIBLE*1000} ? {pos} : 0')
                out += watch(f'pvSource{c}', f'pvSeat{c} > 0 ? pvRank{c} : 0')
        out += watch(f'pvSelected{m}', choose('pvFocus', {s:f'pvRank{m}{s}' for s in SLOTS}))
    out += watch('pvTotal', 'pvSum1 + pvSum2')
    out += watch('pvPair', 'pvSum1 > 0 && pvSum2 > 0')
    out += watch('pvRow1', 'pvSum1 > 0 && (pvFirst == 1 || pvSum2 == 0) ? 1 : 2')
    out += watch('pvFocused', 'pvEdit > 0 && pvFocus > 0 && ' +
                 choose('pvFocus', {s:f'pvHas{s}' for s in SLOTS}, 'false'))
    out += watch('pvSheet', 'apPlan && pvEdit > 0')
    out += watch('pvIndex', 'pvEdit == 1 ? pvSelected1 : pvSelected2')
    out += watch('pvExtent', 'pvEdit == 1 ? pvSize1 : pvSize2')
    for s in SLOTS:
        out += watch(f'pvPicker{s}', f'pvEdit == 1 ? pvQty1{s} : pvQty2{s}')
    out += watch('pvReady', '!pvFocused || pvInputValid')
    # Older readers only understand a single card. Mirror the first card,
    # never the grand total, which can exceed a single-card limit.
    selectable = {s:SHIP_CHOICES.index(p) for s,p in SLOTS.items() if p in SHIP_CHOICES}
    heads = [(m,s,v) for m in MODES for s,v in selectable.items()]
    def head(field):
        return ''.join(f'pvRow1 == {m} && pvRank{m}{s} == 1000 ? {field(m,s,v)} : '
                       for m,s,v in heads) + '0'
    out += watch('apDCount', head(lambda m,s,v: f'pvQty{m}{s}'))
    out += watch('apDShip', head(lambda m,s,v: v))
    allowed = ' + '.join(f'pvQty{m}{s}' for m,s,_ in heads)
    out += watch('apCanStart', 'apHasFleet && pvTotal > 0 && pvReady && pvTotal == (' + allowed + ')')
    for name in ('run', 'halt'):
        out += watch('apNext'+name.title(), f'(apSection && apSection.gtxap_{name} > 0 ? '
                     f'apSection.gtxap_{name} : 0) % 1000 + 1')
    return out


OPTIONS = (('Login', 'login', 0), ('Exit', 'exit', 0), ('Guard', 'guard', 1),
           ('Collect', 'collect', 0))
BOX_TYPES = {1:'更多经济奖励', 2:'更多信号旗', 3:'更多煤炭', 4:'试试您的运气'}
# Same mapping as the client's ChooseDailyLootbox. Refer to installed
# textures by name. No account or reward actions belong to the picker.
BOX_ICONS = {1:'ecoboost', 2:'signals', 3:'coal', 4:'random'}
BOX_WIDTH = WIDTH // len(BOX_TYPES)
BOX_HEIGHT = 72
BOX_STRIP_HEIGHT = BOX_HEIGHT + 2
BOX_RADIO = ('default', 'over', 'check')
BOX_PANEL = 'panel_backgrounds/menu_item_panel.png'


def verify_box_art(resources):
    paths = ([f'lootbox_types/{name}.png' for name in BOX_ICONS.values()]
             + [f'buttons/radio_button/{name}.png' for name in BOX_RADIO] + [BOX_PANEL])
    for path in paths:
        if not resources.read('gui/service_kit/'+path).startswith(b'\x89PNG\r\n\x1a\n'):
            raise ValueError('incompatible daily reward texture: '+path)


def enter_mode(m, slot=0):
    state = saved_cells()
    state.update(pvEdit=m, pvFocus=slot, pvInput=f'pvQty{m}{slot}' if slot else 1,
                 pvEditing='false', pvJustSaved='false')
    for c in CELLS:
        # Re-selecting another ship on the same row must not discard the
        # original Cancel point. Switching modes commits that row to the draft.
        state['pvWas'+str(c)] = f'pvEdit == {m} ? pvWas{c} : pvLive{c}'
    state['pvWasFirst'] = f'pvEdit == {m} ? pvWasFirst : pvFirst'
    return state


def advance_events():
    # The same stable-ID move is also available one position at a time.
    # Remote displays can coalesce an entire drag into a single click.
    out = ''
    for step, event in [(-1, 'pvEarlier'), (1, 'pvLater')]:
        sign = '+' if step == 1 else '-'
        valid = 'pvIndex > 1000' if step == -1 else 'pvIndex > 0 && pvIndex < pvExtent * 1000'
        state = dict(pvEditing='false', pvJustSaved='false')
        for c, (m, _) in CELLS.items():
            state[f'pvCode{c}'] = (f'pvEdit == {m} && {valid} && pvReady && pvRank{c} > 0 ? '
                f'(pvRank{c} == pvIndex ? pvIndex {sign} 1000 : '
                f'pvRank{c} == pvIndex {sign} 1000 ? pvIndex : pvRank{c}) + pvQty{c} : pvLive{c}')
        if len(SLOTS) > VISIBLE:
            for m in MODES:
                pos = f'(pvIndex / 1000 {sign} 1)'
                state[f'pvScroll{m}'] = (f'pvEdit == {m} && {valid} && pvReady ? ('
                    f'{pos} <= pvOffset{m} ? {pos}-1 : {pos} > pvOffset{m}+{VISIBLE} ? '
                    f'{pos}-{VISIBLE} : pvOffset{m}) : pvOffset{m}')
        out += hook(event, state)
    if len(SLOTS) > VISIBLE:
        for m in MODES:
            out += hook(f'pvLeft{m}', {f'pvScroll{m}': f'pvOffset{m} > 0 ? pvOffset{m} - 1 : 0'})
            out += hook(f'pvRight{m}', {f'pvScroll{m}': f'pvOffset{m} < pvMax{m} ? pvOffset{m} + 1 : pvMax{m}'})
    return out


def move_rank(cell, origin, end):
    rank = f'pvRank{cell}'
    return (f'{origin} > 0 && {end} > 0 && {rank} > 0 ? ('
            f'{rank} == {origin} ? {end} : '
            f'{origin} < {rank} && {rank} <= {end} ? {rank} - 1000 : '
            f'{origin} > {rank} && {rank} >= {end} ? {rank} + 1000 : {rank}) + '
            f'pvQty{cell} : pvLive{cell}')


def reorder_events():
    # No shared global mouseUp and no change on mouseDown. The typed origin
    # from the drop receipt is the only authority, even if dragging already ended.
    out = ''
    for source in [*MODES, *CELLS]:
        out += hook(f'pvLift{source}', dict(pvDrag=source))
        out += hook(f'pvEnd{source}', dict(pvDrag=f'pvDrag == {source} ? 0 : pvDrag'))
        if source in MODES:
            out += hook(f'pvMove{source}To{3-source}',
                        dict(pvFirst='pvPair ? 3 - pvRow1 : pvFirst', pvDrag=0, pvJustSaved='false'))
            continue
        m = CELLS[source][0]
        cells = [c for c, (owner, _) in CELLS.items() if owner == m]
        if len(SLOTS) > VISIBLE:
            # Commit all codes on accept. A second, varChanged-based pass
            # can run before both drag ranks are published by Unbound.
            destinations = [(f'Seat{i}', f'pvAt{m}_{i}')
                            for i in range(1, VISIBLE + 1)]
        else:
            destinations = [(str(c), f'pvRank{c}') for c in cells if c != source]
        for dest, rank in destinations:
            origin = f'pvRank{source}'
            if len(SLOTS) > VISIBLE:
                origin = f'pvSource{source}'
            state = {f'pvCode{c}': move_rank(c, origin, rank) for c in cells}
            out += hook(f'pvMove{source}To{dest}', dict(state, pvDrag=0, pvJustSaved='false'))
    return out


def mode_removal(m):
    # Undo belongs to its mode. It must not roll back another row, its count or a
    # later selection. Clear that row in any active editor's cancel snapshot too.
    removing = {f'pvRemoved{m}': 'true', f'pvBinFirst{m}':'pvRow1',
                'pvEdit': f'pvEdit == {m} ? 0 : pvEdit',
                'pvFocus': f'pvEdit == {m} ? 0 : pvFocus',
                'pvEditing':'false', 'pvJustSaved':'false', 'pvDrag':0}
    restoring = {f'pvRemoved{m}':'false', 'pvFirst':f'pvBinFirst{m}',
                 'pvWasFirst':f'pvBinFirst{m}', 'pvJustSaved':'false'}
    for s in SLOTS:
        c = cell_id(m, s)
        removing[f'pvBin{c}'] = f'pvLive{c}'
        for prefix in ('pvCode', 'pvWas'):
            removing[prefix+str(c)] = 0
            restoring[prefix+str(c)] = f'pvBin{c}'
    return hook(f'pvRemoveMode{m}', removing) + hook(f'pvRestoreMode{m}', restoring)


def events():
    end = dict(pvFocus=0, pvEdit=0, pvEditing='false', pvDrag=0)
    done = dict(saved_cells(), **end)
    out = hook('apOptionsPage', dict(apPlan='false', pvEditing='false', pvDrag=0))
    out += hook('apPlanPage', dict(apPlan='true'))
    out += hook('startHide', dict(apClosingNow='true'))
    for suffix, _, _ in OPTIONS:
        key = 'apD'+suffix
        out += hook('apTgl'+suffix, {key: f'!{key}', 'pvJustSaved':'false'})
    for kind in BOX_TYPES:
        out += hook('apBox'+str(kind), dict(apDBox=f'!apPlan && apDCollect ? {kind} : apDBox',
                    pvJustSaved='!apPlan && apDCollect ? false : pvJustSaved'))
    out += hook('pvDecrease', dict(pvEditing='false', pvInput='pvCount > 1 ? pvCount - 1 : 1'))
    out += hook('pvIncrease', dict(pvEditing='false', pvInput='pvCount < 999 ? pvCount + 1 : 999'))
    out += hook('pvApply', dict(done, pvJustSaved='false'))
    out += hook('pvBack', dict({f'pvCode{c}':f'pvWas{c}' for c in CELLS}, pvFirst='pvWasFirst', **end))
    for m in MODES:
        out += hook(f'pvOpen{m}', enter_mode(m))
        for s in SLOTS:
            out += hook(f'pvModify{m}{s}', enter_mode(m, s))
    for s in SLOTS:
        values = saved_cells()
        for m in MODES:
            key = f'{m}{s}'
            values['pvCode'+key] = (f'pvEdit == {m} && pvHas{s} && pvQty{key} == 0 ? '
                                    f'(pvSize{m}+1)*1000+1 : pvLive{key}')
            if len(SLOTS) > VISIBLE:
                # Reveal the clicked ship. A newly added one appends to the tail.
                pos = f'(pvRank{key} > 0 ? pvRank{key}/1000 : pvSize{m}+1)'
                values[f'pvScroll{m}'] = (f'pvEdit != {m} ? pvOffset{m} : '
                    f'{pos} <= pvOffset{m} ? {pos}-1 : {pos} > pvOffset{m}+{VISIBLE} ? '
                    f'{pos}-{VISIBLE} : pvOffset{m}')
        values.update(pvFocus=s, pvInput=f'pvPicker{s} > 0 ? pvPicker{s} : 1',
                      pvFirst='pvTotal > 0 ? pvRow1 : pvEdit', pvEditing='false', pvJustSaved='false')
        out += hook('pvPick'+str(s), values)
    removed = {f'pvCode{c}': f'pvEdit == {CELLS[c][0]} && pvFocus == {CELLS[c][1]} ? 0 : pvLive{c}' for c in CELLS}
    out += hook('pvClear', dict(removed, pvFocus=0, pvEditing='false', pvJustSaved='false'))
    out += reorder_events() + advance_events()
    for m in MODES:
        out += mode_removal(m)
    return out + task_actions(done)


def user_write(event, key, value, gate=None):
    op = f"{gate} ? 'setUserPref' : null" if gate else "'setUserPref'"
    return bind('action', f"'{event}'; {op}; {{name: 'chatBoxWidth', subName: '{key}', value: {value}}}")


def task_actions(done):
    # Commit all ranks and quantities before publishing the run token.
    draft = [('first', 'pvRow1')] + [(f'c{c}', f'pvLive{c}') for c in CELLS]
    # Only an explicit save replaces a plan left by the independent DD trial.
    draft += [(f'c{m}{s}', '0') for m in MODES for s in (8,9) if s not in SLOTS]
    draft += [('box', 'apDBox')]
    draft += [(key, 'apD'+suffix+' ? 1 : 0') for suffix, key, _ in OPTIONS]
    out = ''
    for ev in ('apSave', 'apStart'):
        for key, value in draft:
            out += user_write(ev, 'gtxap_plan_'+key, value)
        out += user_write(ev, 'gtxap_login', 'apCanStart && apDLogin ? 1 : 0')
        out += user_write(ev, 'gtxap_exit', 'apDExit ? 1 : 0')
        out += user_write(ev, 'gtxap_guard', 'apDGuard ? 1 : 0')
        out += user_write(ev, 'gtxap_count', 'Number(apDCount)', 'apCanStart')
        out += user_write(ev, 'gtxap_ship', 'apDShip', 'apCanStart')
    out += user_write('apStart', 'gtxap_run', 'apNextRun', 'apOnline && apCanStart && !apRunning && !apClosingNow')
    out += user_write('apHalt', 'gtxap_halt', 'apNextHalt', 'apRunning && !apClosingNow')
    out += user_write('apCommitClose', 'gtxap_open', 0)
    for ev in ('apStart', 'apHalt', 'apCancel'):
        out += bind('dispatch', f"'{ev}'; 'apClosing'; {{}}; {UP}")
        out += bind('dispatch', f"'{ev}'; 'apCommitClose'; {{}}; {NONE}; 0.39")
    out += hook('apSave', dict(done, pvRemoved1='false', pvRemoved2='false', pvJustSaved='true'))
    out += bind('dispatchDelayReset', f"'apSave'; 'pvSavedDismiss'; {{}}; {NONE}; 2")
    out += hook('pvSavedDismiss', dict(pvJustSaved='false'))
    return out


def header():
    buttons = ''
    for title, ev, active in [('每日计划', 'apPlanPage', 'apPlan'), ('基本设置', 'apOptionsPage', '!apPlan')]:
        buttons += block(instance('AutoTaskTab', _title=quoted(title), _press=quoted(ev),
                                  _active=active, _blocked='false'), style(width=174, height=44))
    underline = block(tween('!apPlan', dict(left=0), dict(left=174), .21),
                      style(position='absolute', top=42, width=174, height=2,
                            hitTest='false', backgroundColor=ACTIVE))
    status = label("'当前状态'", 'TextDefault17NM', DIM, marginLeft=18, width=122)
    status += block('<styleClass value="$TextDefault17NM"/>'
                    + bind('class', "apRunning ? '$FontColorTurquoise' : '$FontColorWhite'")
                    + bind('text', 'apStatus'),
                    style(multiline='false', width=408, textAlign='right', hitTest='false'), text=True)
    body = buttons + underline + status
    return reveal(body, 0, width=WIDTH, height=44, flow='horizontal', align='middle',
                  backgroundColor='0xA60B2132', marginBottom=12)


def mode_tabs():
    items = ''
    for m, (title, asset) in {**MODES, 3: ('行动', 'PVEBattle')}.items():
        available = f'pvSum{m} > 0 || pvRemoved{m}' if m in MODES else 'false'
        args = dict(_title=quoted(title), _asset=quoted(asset), _removable=available,
                    _blocked='true' if m == 3 else 'false',
                    _press=f"pvEdit == {m} ? 'pvApply' : 'pvOpen{m}'" if m < 3 else "''",
                    _active=f'pvEdit == {m}', _qty=f'pvSum{m}' if m < 3 else 0)
        appear = tween('apPlan', dict(alpha=0, top=6), dict(alpha=1, top=0),
                       .17, f'apPlan ? {m*.034:.3f} : 0')
        tile = block(instance('AutoTaskPlanMode', **args), style(width=300, height=64))
        if m in MODES:
            # The remove button is a sibling of the mode hit surface, so the
            # same click cannot also expand it or commit a partially edited row.
            remove = instance('DefaultButton', _width="'68px'", _name=quoted(f'btn_remove_mode_{m}'),
                              _enabled=available, _defaultFocused='false',
                              _label=f"pvSum{m} > 0 ? '移除' : '撤销'",
                              _dispatch=f"pvSum{m} > 0 ? 'pvRemoveMode{m}' : 'pvRestoreMode{m}'")
            tile += block(remove, style(position='absolute', top=16, right=14, width=68), visible=available)
        items += block(appear + tile, style(width=300, height=64, marginRight=12 if m != 3 else 0))
    return block(items, style(width=WIDTH, height=64, flow='horizontal'))


def picker_navigation():
    # One native scroll position for the wheel, thumb and the two buttons.
    # The controller needs both a nonzero item size and a row count. One
    # vertical step here means one complete line of the tiled child.
    out = bind('scrollController', f"'{PICK_SCROLL}'; {PICK_STEP}; 1")
    for m in MODES:
        out += bind('dispatch', f"'pvOpen{m}'; '{PICK_SCROLL}ScrollToTop'; {{}}; {NONE}; 0")
    # Opening a queued card should reveal it in inventory order, even if the
    # player moved it to a different position in the queue. Normal card clicks
    # must not reset a wheel/drag in progress.
    for group,(_,slots) in enumerate(picker_groups(),1):
        preceding = []
        for s in slots:
            before = '(' + ' + '.join(preceding) + ')' if preceding else '0'
            row = f'pvGroupStart{group} + ({before} - {before} % {PICK_COLUMNS}) / {PICK_COLUMNS}'
            for m in MODES:
                out += bind('dispatch', f"'pvModify{m}{s}'; '{PICK_SCROLL}ScrollToIndex'; {row}; {NONE}; 0")
            preceding.append(f'(pvHas{s} ? 1 : 0)')
    return out


def picker_arrow(up):
    # One hit surface per arrow. Draw the chevron in logical pixels just like
    # the Armory counter, so it does not depend on fallback fonts.
    w, h = ARROW_WIDTH, ARROW_HEIGHT
    body = interactive()
    body += bind('name', "'btn_pv_pool_up'" if up else "'btn_pv_pool_down'")
    body += bind('alpha', '_blocked ? 0.36 : 1')
    body += shade(w, h, '0x384AB7CC', 'rollOver && !_blocked')
    body += shade(w, h, '0x49041925', 'mouseDown && !_blocked', duration=.06)
    body += frame(w, h, ACTIVE, 'rollOver && !_blocked', line=1)
    body += rect(w, 1, 0, 0, '0x507EAFBD')
    for x in range(-6, 7):
        y = 10 + abs(x) if up else 16 - abs(x)
        body += rect(2, 2, w//2 - 1 + x, y, '0xFFE3F7FA')
    return block(body, style(width=w, height=h, backgroundColor='0xA3184252'),
                 cls='AutoTaskPoolUp' if up else 'AutoTaskPoolDown')


def picker_buttons():
    # Fixed gutter between the caption and first card, outside the scroll
    # clipping area. Both arrows together are exactly one card high.
    controls = ''
    for direction, step, top in [('Up', 'Prev', 0), ('Down', 'Next', PICK_HEIGHT - ARROW_HEIGHT)]:
        action = instance('AutoTaskPool' + direction, _press=quoted(PICK_SCROLL + 'Scroll' + step),
                          _blocked='!pvSheet || !pvOverflow || pvDrag > 0')
        controls += block(action, style(position='absolute', left=0, top=top,
                                        width=ARROW_WIDTH, height=ARROW_HEIGHT))
    return block(controls, style(position='absolute', left=PICK_LEFT-10-ARROW_WIDTH, top=14,
                                 width=ARROW_WIDTH, height=PICK_HEIGHT),
                 visible='pvSheet && pvOverflow')


def picker_height(length):
    # Like the port's stock reward lists, pass a CSS length to the scroll
    # layout. Transitions and scrollController still take numeric row units.
    return bind('style', f"'height'; ({length}) + 'px'")


def picker_group(index,role,slots):
    cards=''
    for s in slots:
        args = dict(**face_props(s, f'pvPicker{s}'), _blocked='false', _press=quoted(f'pvPick{s}'),
                    _active=f'pvFocus == {s}')
        entrance = tween('pvSheet', dict(alpha=0, top=7), dict(alpha=1, top=0),
                         .17, f'pvSheet ? {min(s, VISIBLE)*.031:.3f} : 0')
        cards += block(entrance + instance('AutoTaskPlanPick', **args),
                       style(width=222, height=PICK_HEIGHT, marginRight=PICK_GAP,
                             marginBottom=PICK_GAP), visible=f'pvHas{s}')
    size=f'pvGroupSize{index}'
    height=picker_height(f'pvGroupRows{index} * {PICK_STEP}')
    color='0xFF72EAD8' if index==1 else '0xFF85CBED' if 3 not in slots else '0xFFEDC780'
    caption=rect(3,42,0,9,color)
    caption+=label(quoted(role),'TextDefaultBold17NM',position='absolute',left=11,top=9)
    hint=f"{size} + ' 艘可用'" if 3 not in slots else "'任意已解锁舰船'"
    caption+=label(hint,'TextDefault13NM',DIM,position='absolute',left=11,top=33)
    rail=block(caption,style(position='absolute',left=0,top=0,width=126,height=60,hitTest='false'))
    tiles=block(height+cards,style(position='absolute',left=PICK_LEFT-16,top=0,
                                   width=PICK_COLUMNS*(222+PICK_GAP)+4,flow='htile',align='left'))
    return block(height+rail+tiles,style(width=880),visible=size+' > 0')


def editor(ui):
    # Match the stock port selector. An almost transparent background keeps
    # the space between cards inside the wheel hit area. Account for the last
    # gutter in both heights to avoid a spurious partial row at the bottom.
    sections=''.join(picker_group(i,title,slots) for i,(title,slots) in enumerate(picker_groups(),1))
    grid = block(picker_height(f'pvPoolRows * {PICK_STEP}') + sections,
                 style(width=880, flow='vertical', align='left'))
    fleet = block('<styleClass value="$DefaultScrollBar"/>'
                  + style(position='absolute', left=16, top=14, width=896,
                          backgroundColor='0x01000000')
                  + picker_height(f'pvRowsShown * {PICK_STEP}')
                  + bind('style', "'hitTest'; pvSheet") + picker_navigation() + grid,
                  visible='pvHas3')
    none = label("'当前没有可用的受支持舰船'", 'TextDefault17NM', DIM,
                 position='absolute', left=PICK_LEFT, top=35)
    names = {s:quoted(PORT_SHIPS.get(param, '任意舰船')) for s, param in SLOTS.items()}
    selected = label(choose('pvFocus', names, "''"), 'TextDefaultBold17NM', width=154)
    selected += label("'值守局数'", 'TextDefault17NM', DIM, width=86)
    selected += ui.count_control()
    selected += button("'移除'", 'remove', 'pvClear', 72, marginLeft=12)
    earlier = button("'前移'", 'earlier', 'pvEarlier', 68, enabled='pvReady && pvIndex > 1000')
    later = button("'后移'", 'later', 'pvLater', 68, enabled='pvReady && pvIndex < pvExtent * 1000', marginLeft=8)
    selected += block(earlier + later, style(width=144, marginLeft=12, flow='horizontal'), visible='pvExtent > 1')
    selected = (tween('pvFocused', dict(alpha=0, left=9), dict(alpha=1, left=0), .16)
                + bind('style', "'hitTest'; pvSheet && pvFocused") + selected)
    selected = block(selected, style(position='absolute', top=0, width=616, height=42,
                                     flow='horizontal', align='middle'))
    prompt = block(fade('!pvFocused') +
                   label("'点击上方船卡即可添加，再次点击可修改局数。'", 'TextDefault17NM', DIM),
                   style(width=530, height=42, align='middle', hitTest='false'), visible='pvHas3')
    actions = block(selected + prompt, style(width=638, height=42))
    actions += button("'取消'", 'cancel', 'pvBack', 116, marginRight=12)
    actions += button("'确定'", 'apply', 'pvApply', 124, enabled='!pvFocused || pvInputValid')
    actions = block(bind('style', "'top'; 85 + pvPickExtra") + actions,
                    style(position='absolute', left=16, width=896, height=42,
                          flow='horizontal', align='middle'))
    contents = fleet + picker_buttons() + block(none, visible='!pvHas3') + actions
    inner = block(picker_height("pvSheetHeight - 7") + contents,
                  style(width=WIDTH, marginTop=7, backgroundColor='0xDC0C2434'))
    shell = (tween('pvSheet ? pvSheetHeight : 0', dict(height=0, alpha=0),
                   dict(height='pvSheetHeight', alpha=1), .22)
             + bind('style', "'hitTest'; pvSheet") + inner)
    return block(shell, style(width=WIDTH, height=0, overflow='hidden'))


def order_row(m):
    shown = f'pvSum{m} > 0'
    bottom = f'pvRow1 != {m} && pvPair'
    chosen = f'pvEdit == {m}'
    sorter = dict(_title=quoted(MODES[m][0]), _number=f"pvRow1 == {m} ? '01' : '02'",
                  _asset=quoted(MODES[m][1]), _qty=f'pvSum{m}', _key=m, _chosen=chosen,
                  _press=f"{chosen} ? 'pvApply' : 'pvOpen{m}'", _busy='pvDrag > 0',
                  _sortable='pvPair', _receiving=f'pvDrag == {3-m}', _blocked='false')
    cards = ''
    for s in SLOTS:
        c = cell_id(m, s)
        rank = f'pvSeat{c}' if len(SLOTS) > VISIBLE else f'pvRank{c}'
        sorter['_qty'+str(s)] = f'pvQty{c}'
        sorter['_rank'+str(s)] = rank
        props = dict(**face_props(s, f'pvQty{c}'), _lane=m, _key=c, _blocked='false',
                     _sortable=f'pvSize{m} > 1 && {rank} > 0', _busy='pvDrag > 0',
                     _active=f'pvEdit == {m} && pvFocus == {s}', _press=quoted(f'pvModify{c}'))
        # Ship controllers sit above the row snapshot, never inside another draggable.
        tile = (bind('style', f"'hitTest'; {rank} > 0 && (pvDrag == 0 || pvDrag >= 10)")
                + fade(f'{rank} > 0 && pvDrag != {m}')
                + instance('AutoTaskPlanCard', **props))
        cards += slot_position(rank, block(tile, style(width=222, height=60)))
    head = instance('AutoTaskPlanHead', _key=m, _pair='pvPair', _receiving=f'pvPair && pvDrag == {3-m}')
    cards += block(head, style(position='absolute', left=0, top=0, width=216, height=76))
    same_mode = '(' + ' || '.join(f'pvDrag == {cell_id(m, s)}' for s in SLOTS) + ')'
    for i in range(1, VISIBLE+1):
        prefix = 'pvSeat' if len(SLOTS) > VISIBLE else 'pvRank'
        key = '(' + ''.join(f'{prefix}{m}{s} == {i*1000} ? {cell_id(m,s)} : ' for s in SLOTS) + '0)'
        zone = instance('AutoTaskPlanDrop', _key=key, _lane=m, _seat=i,
                        _pair='pvPair', _receiving=f'pvDrag == {3-m} || {same_mode}')
        cards += block(zone, style(position='absolute', left=220+(i-1)*STEP, top=8, width=222, height=60))
    if len(SLOTS) > VISIBLE:
        sorter.update(_size=f'pvSize{m}', _offset=f'pvOffset{m}')
        # A one-ship step preserves two anchors with the previous view.
        for key, x, glyph, enabled in [('Left', 207, '‹', f'pvOffset{m} > 0'),
                                       ('Right', 907, '›', f'pvOffset{m} < pvMax{m}')]:
            control = interactive(quoted('pv'+key+str(m)), 'pvDrag == 0', 'button_secondary')
            control += label(quoted(glyph), 'TextDefaultBold21NM', WHITE, width=16, textAlign='center')
            cards += block(control, style(position='absolute', left=x, top=8, width=16, height=60,
                                           align='middle', backgroundColor='0x7C226579'), visible=enabled)
    surface = block(bind('style', "'hitTest'; pvDrag < 10") + instance('AutoTaskPlanRow', **sorter),
                    style(width=WIDTH, height=76))
    body = (bind('style', f"'hitTest'; {shown}")
            + tween(bottom, dict(top=0), dict(top=ROW_STEP), .24)
            + fade(shown, .17) + surface + cards)
    return block(body, style(position='absolute', left=0, width=WIDTH, height=76))


def timeline():
    title = label("'出战顺序'", 'TextDefaultBold17NM', width=106)
    title += label("pvTotal > 0 ? '上下拖动整行，左右拖动船卡' : ''",
                   'TextDefault17NM', DIM, width=544)
    title += label("pvTotal > 0 ? '共 ' + pvTotal + ' 局' : '尚未安排'",
                   'TextDefaultBold19NM', GOLD, width=244, textAlign='right')
    header_row = block(title, style(width=WIDTH, height=48, flow='horizontal', align='middle', marginLeft=14))
    placeholder = label("'选择上方模式，再为舰船分配局数。'", 'TextDefault17NM', DIM, width=WIDTH, textAlign='center')
    empty = block(fade('pvTotal == 0') + placeholder,
                  style(position='absolute', left=0, top=0, width=WIDTH, height=76, align='middle',
                        backgroundColor='0x99081A2D', hitTest='false'))
    rows = (tween('pvPair', dict(height=76), dict(height=160), .22)
            + empty + ''.join(order_row(m) for m in MODES))
    return header_row + block(rows, style(width=WIDTH, height=76, overflow='hidden'))


def box_option():
    # The daily reward dialog uses 48 px monochrome symbols. Keep the
    # entire cell clickable, including its passive native radio indicator.
    w, h = BOX_WIDTH, BOX_HEIGHT
    body = interactive()
    body += block(fade('_active', .16), style(position='absolute', left=0, top=0,
                  width=w, height=h, hitTest='false', background9Slice='[3,3]',
                  backgroundImage='url:../service_kit/'+BOX_PANEL))
    body += shade(w, h, '0x394AB7CC', 'rollOver && !_blocked')
    body += shade(w, h, '0x49041925', 'mouseDown && !_blocked', duration=.06)
    body += shade(w, 2, ACTIVE, '_active', y=h-2)
    body += rect(1, h-28, 0, 14, '0x387EA9B9', '!_first')
    opacity = tween('_active || rollOver', dict(alpha=.76), dict(alpha=1), .12)
    icon = bind('style', "'backgroundImage'; 'url:../service_kit/lootbox_types/' + _asset + '.png'")
    body += block(opacity + icon, style(position='absolute', left=12, top=12,
                  width=48, height=48, backgroundSize='fill', hitTest='false'))
    caption = label('_title', 'TextDefaultBold19NM', width=120)
    body += block(opacity + caption, style(position='absolute', left=67, top=0,
                  width=120, height=h, align='middle', hitTest='false'))
    # Mirror the 25px RadioButtonView from the client's settings. It uses
    # the whole option's rollover and never takes the click from it.
    radio = ('', tween('rollOver && !_active && !_blocked',dict(alpha=0),dict(alpha=.7),.18),
             fade('_active', .10))
    for layer, animation in zip(BOX_RADIO, radio):
        body += block(animation, style(position='absolute', right=16, top=(h-25)//2,
                      width=25, height=25, hitTest='false', backgroundSize='fill',
                      backgroundImage='url:../service_kit/buttons/radio_button/'+layer+'.png'))
    return block(body, style(width=w, height=h, backgroundColor='0x5903111E'),
                 cls='AutoTaskBoxOption')


def box_strip(ui):
    choices = ''.join(block(instance('AutoTaskBoxOption', _title=quoted(title),
                    _asset=quoted(BOX_ICONS[kind]), _first='true' if kind == 1 else 'false',
                    _press=quoted('apBox'+str(kind)), _active=f'apDBox == {kind}',
                    _blocked='apPlan || !apDCollect'), style(width=BOX_WIDTH, height=BOX_HEIGHT))
                    for kind,title in BOX_TYPES.items())
    row = block(choices, style(width=WIDTH, height=BOX_HEIGHT, flow='horizontal'))
    strip = (bind('style', "'hitTest'; !apPlan && apDCollect")
             + tween('!apPlan && apDCollect', dict(height=0,alpha=0),
                     dict(height=BOX_STRIP_HEIGHT,alpha=1), .18)
             + ui.DIVIDER + row)
    return block(strip, style(width=WIDTH, height=0, overflow='hidden'))


def options(ui):
    hints = [
        ('Login', '登录后自动值守', '登录并进入港口后，自动开始可执行的每日计划。'),
        ('Exit', '完成后退出游戏', '完成全部局数并返回港口后，自动退出游戏。'),
        ('Guard', '前台守护', "保持游戏窗口在前台。局外按 ' + (apData != null &amp;&amp; apData.toggleKey ? "
         "apData.toggleKey : 'Insert') + ' 可停止任务。"),
        ('Collect', '自动收集补给箱', '计划完成回港后领取，不自动开箱。'),
    ]
    body = ''
    for n, (key, title, hint) in enumerate(hints):
        if n:
            body += ui.DIVIDER
        line = ui.check_row('apD'+key, 'apTgl'+key, title, hint, width=WIDTH)
        lift = tween('!apPlan', dict(alpha=0, top=6), dict(alpha=1, top=0),
                     .16, f'apPlan ? 0 : {0.05+n*.035:.3f}')
        body += block(lift+line, style(width=WIDTH))
    return block(body + box_strip(ui), style(width=WIDTH, backgroundColor='0xD30A2032'))


def pages(ui):
    # The options pane reuses the plan's footprint, with a single clipped
    # animated drawer. Both pages always point at the same draft.
    settings = (bind('style', "'hitTest'; !apPlan") +
                tween('!apPlan', dict(alpha=0, left=10), dict(alpha=1, left=0), .15,
                      'apPlan ? 0 : 0.07') + options(ui))
    settings = block(settings, style(position='absolute', top=0, width=WIDTH))
    plan = (bind('style', "'hitTest'; apPlan")
            + tween('apPlan', dict(alpha=0, left=-10), dict(alpha=1, left=0), .16,
                    'apPlan ? 0.06 : 0') + mode_tabs() + editor(ui) + timeline())
    plan = block(plan, style(width=WIDTH, marginBottom=8))
    # A one-row plan is 196 px high. Extend its footprint only when
    # settings are visible, so the last control can never overlap the footer.
    spacer = block(tween('!apPlan && !pvPair', dict(height=0), dict(height=66), .15),
                   style(width=WIDTH, height=0, hitTest='false'))
    spacer += block(tween('!apPlan && apDCollect', dict(height=0), dict(height=BOX_STRIP_HEIGHT), .18),
                    style(width=WIDTH, height=0, hitTest='false'))
    return reveal(settings + plan + spacer, 1.1, width=WIDTH)


def footer(ui):
    # 3 × 139 + 2 × 16 = 449. Put the gap on the outside of each native button
    # once. No extra action slots appear on settings or when a row is removed.
    commands = ui.button("apRunning ? '停止' : '开始'", "apRunning ? 'apHalt' : apOnline ? 'apStart' : 'apOffline'",
                         'btn_ap_start', 2, enabled='apRunning || apCanStart &amp;&amp; apOnline')
    commands += ui.button("'保存'", "'apSave'", 'btn_ap_save', 3, enabled='pvReady')
    commands += ui.button("'关闭'", "'apCancel'", 'btn_ap_cancel', 4, margin='0px')
    help_text = ("!apOnline ? '请运行游戏目录中 WoWSAutopilot 下的 Start.cmd' : "
                 "pvJustSaved ? '已保存' : !pvReady ? '请输入 1 至 999 局' : "
                 "pvTotal == 0 ? '请选择战斗模式和舰船' : "
                 "!apCanStart ? '请选择舰船并确认值守局数。' : "
                 "apPlan ? '' : '共 ' + pvTotal + ' 局'")
    feedback = label(help_text, 'TextDefault17NM', DIM, width=WIDTH-449)
    row = block(feedback + commands, style(width=WIDTH, height=36, align='middle',
                                            flow='horizontal', marginTop=14))
    return reveal(ui.DIVIDER + row, 3.7, width=WIDTH, marginTop=12)


def contents(ui):
    # Follow the client's battle-mode renderer: physical and Unbound
    # transforms have to agree, otherwise small screens click the wrong card.
    viewport = ('<bind name="stageSize"/>\n'
                + watch('pvWidthScale', 'stageWidth < 956 ? stageWidth / 956 : 1')
                + watch('pvHeightScale', 'stageHeight < 688 ? stageHeight / 688 : 1')
                + watch('pvScale', 'pvWidthScale < pvHeightScale ? pvWidthScale : pvHeightScale')
                + ''.join(bind(prop, 'pvScale') for prop in ('scaleX','scaleY','ubScaleX','ubScaleY')))
    controls = (viewport + ui.ship_bindings() + plan_fields() + events()
                + bind('style', "'hitTest'; !apClosingNow") + style(width=WIDTH, align='center')
                + header() + pages(ui) + footer(ui))
    return (controls + '</block>\n' + tab_tile() + box_option() + mode_tile() + ship_face()
            + picker_arrow(True) + picker_arrow(False)
            + ship_tile(drag=False) + ship_tile(drag=True) + mode_line() + mode_drop() + drop_zone())
