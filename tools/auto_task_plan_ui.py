"""Native port controls shared by the task window and the isolated UI preview.

Use stable mode and ship identities, never slot numbers, for a local drag.
The planner stores a ranked list for each mode. The daemon freezes it at start.
"""
from __future__ import annotations

from html import escape

from wows_autopilot.duty_plan import allowed_ship
from wows_autopilot.ship_identity import SCHLIEFFEN, VON_ZUCKERHOFF, PORT_SHIPS, SHIP_CHOICES
from wows_autopilot.fleet_motion import catalogue
from wows_autopilot.ship_roles import role_for

MODES = {1:('非对称战斗', 'PCVE027'), 2:('联合作战', 'CooperativeBattle')}
# Fixed selectors. Operations has no inventory or queue and cannot be sorted.
TABS = {**MODES, 3:('行动', 'PVEBattle')}
# Retain the order of playable modes from all six earlier top-tab layouts.
LEGACY_ORDERS = {123:123, 132:123, 312:123, 213:213, 231:213, 321:213}
# 13/23 are the persisted any-ship cells. They must not turn into Libertad.
SLOTS = {1:SCHLIEFFEN, 2:VON_ZUCKERHOFF,
         **{n+1:ship for n,ship in enumerate(SHIP_CHOICES) if n>=3 and ship is not None}, 3:None}
VISIBLE = 3  # Three visible ship cards per mode, with independent offsets.
MODE_WIDTH, MODE_HEIGHT, MODE_GAP = 300, 64, 12
PICK_COLUMNS = 3
PICK_WIDTH, PICK_HEIGHT = 222, 60
PICK_GAP = 8
PICK_STEP = PICK_HEIGHT + PICK_GAP
PICK_SCROLL = 'pvFleet'
# The stock thumb is centred four logical pixels in from its viewport's
# right edge. The arrows share that x, above and below the viewport.
ARROW_WIDTH, ARROW_HEIGHT = 28, 22
RAIL_CENTRE = 904
THUMB_INSET = 4
RAIL_PAD = ARROW_HEIGHT + 2
VIEW_LEFT = 16
PICK_VIEW = RAIL_CENTRE + THUMB_INSET - VIEW_LEFT
PICK_LEFT = 198
GRID_WIDTH = PICK_COLUMNS*(PICK_WIDTH + PICK_GAP) + 4
# A single set of column positions and ship artwork for picker and queue.
CARD_WIDTH, CARD_HEIGHT, STEP = PICK_WIDTH, PICK_HEIGHT, PICK_WIDTH + PICK_GAP
QUEUE_LEFT, QUEUE_HEIGHT = PICK_LEFT, 76
QUEUE_STEP = QUEUE_HEIGHT + 8
FILTER_HEIGHT, FILTER_BAR = 92, 42
# The native compiler rejects the isolated ASCII letter I as a reserved
# constant. Use the Roman numeral glyph for the first tier.
TIERS=('', 'Ⅰ','II','III','IV','V','VI','VII','VIII','IX','X','★')

# The task weapon describes a role, not the shell currently in the guns or
# every weapon installed on a ship. Unclassified styles match neither filter.
FILTERS = {
    'Tier': ('等级', TIERS[1:]),
    'Class': ('舰种', ('战列舰','巡洋舰','驱逐舰','潜艇')),
    'Weapon': ('武器类型', ('副炮','穿甲主炮','高爆主炮','鱼雷')),
    'Style': ('战斗风格', ('阵地','公海')),
}
CLASS_TAGS = {'Battleship':'战列舰', 'Cruiser':'巡洋舰', 'Destroyer':'驱逐舰', 'Submarine':'潜艇'}
TASK_TAGS = {
    'secondary_battleship': ('副炮', None),
    'secondary_cruiser': ('副炮', None),
    'knife_destroyer': ('鱼雷', '公海'),
    'open_water_destroyer': ('高爆主炮', '公海'),
}
FILTER_ART = {
    '筛选':'service_kit/unified_status_icons/filter.png',
    '★':'service_kit/ship_classes/icon_tier_special.png',
    **{title:'service_kit/ship_classes/ship_classes_big/icon_'+kind.lower()+'_big.png'
       for kind,title in CLASS_TAGS.items()},
    **{title:'ships_tree_features/main_features/'+key+'_small.png' for title,key in (
        ('副炮','main_atbarangedamage'), ('穿甲主炮','main_appenetration'),
        ('高爆主炮','main_hehighdamage'), ('鱼雷','class_torpedo'),
        ('阵地','main_consumable_smokegenerator_timebased'), ('公海','main_consumable_speedboosterimp'))},
}


def picker_tags(parameter):
    role = role_for(parameter)
    hull = catalogue()['ships'][str(parameter)]
    if hull['kind'] != role.ship_class or not 1 <= hull['level'] < len(TIERS):
        raise ValueError('duty filter and hull identity disagree')
    weapon, strategy = TASK_TAGS[role.role]
    return dict(Tier=TIERS[hull['level']], Class=CLASS_TAGS[role.ship_class],
                Weapon=weapon, Style=strategy)


def verify_filter_art(resources):
    for path in FILTER_ART.values():
        if not resources.read('gui/'+path).startswith(b'\x89PNG\r\n\x1a\n'):
            raise ValueError('missing native ship filter texture: '+path)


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
    groups.sort(key=lambda group:not allowed_ship(SLOTS[group[1][0]],1))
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
TEAL, WHITE, DIM, GOLD, WARN = ('$FontColorTurquoise','$FontColorWhite','$FontColorStrongBlueish','$FontColorGolden','$FontColorOrange')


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
WIDTH = 924
TAB_WIDTH = 146
PAGES = ('每日计划', '自选任务', '研发任务', '基本设置')
ACTIVE = "0xFF72EAD8"
LIFTED = "0xFF0D2435"   # below a row in the hand, whose own colour lets the rows under it show
TALLEST = 696  # header, the highest page and the command bar
HIGHEST = 568  # the highest page alone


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
    body += shade(TAB_WIDTH, 44, '0xBD18525B', '_active')
    body += shade(TAB_WIDTH, 44, '0x294AB7CC', 'rollOver')
    body += shade(TAB_WIDTH, 44, '0x38011321', 'mouseDown')
    body += label('_title', 'TextDefaultBold19NM', position='absolute', left=0,
                  top=13, width=TAB_WIDTH, textAlign='center')
    return block(body, style(width=TAB_WIDTH, height=44, backgroundColor='0xA3081D2A'), cls='AutoTaskTab')


def centered(content, width, height, x=0, y=0):
    """Size content in a native horizontal flow, accounting for font margins.

    $TextDefaultNM and $TextDefaultBoldNM have negative marginText. An
    assumed 18 px line box lifts their ink above the middle of an adjacent icon.
    """
    return block(content, style(position='absolute', left=x, top=y, width=width, height=height,
                                align='center|middle', flow='horizontal', hitTest='false'))


def mode_caption(asset, title, amount, height):
    """One original horizontal icon / name / count layout in both locations."""
    inset = (height - MODE_HEIGHT)//2
    return (emblem(asset, 52, 16, 6+inset)
            + label(title, 'TextDefaultBold19NM', position='absolute', top=11+inset, left=74)
            + label(amount, 'TextDefault17NM', DIM, position='absolute', top=36+inset, left=74))


def mode_tile():
    # The top row only selects an editor. Its native Remove button is a
    # sibling, so pressing it cannot open the editor or move the mode.
    w, h = MODE_WIDTH, MODE_HEIGHT
    body = interactive(enabled='!_blocked && !_busy')
    body += bind('alpha', '_blocked ? 0.49 : 1')
    body += shade(w, h, '0xCF1C555B', '_active')
    body += shade(w, h, '0x303BABC7', 'rollOver && !_blocked')
    body += shade(w, h, '0x36041925', 'mouseDown')
    body += rect(w, 1, 0, 0, '0x527EAFBD')
    body += shade(w, 2, ACTIVE, '_active', y=h-2)
    body += mode_caption('_asset','_title',
        "_blocked ? '待开放' : _qty > 0 ? _qty + ' 局' : '添加舰船'",h)
    body += block(label("'＋'",'TextDefaultBold21NM',DIM,position='absolute',top=21,right=18),
                  style(position='absolute',width=w,height=h,hitTest='false'),
                  visible='!_blocked && !_removable')
    return block(body,style(width=w,height=h,backgroundColor='0xDA0D263A'),cls='AutoTaskPlanMode')


def reorder_bindings(lift='pvLift', end='pvEnd'):
    """Use the client's offset-preserving same-layer gesture.

    In 13699633 'draggable' always pins its bitmap's top-left to the
    cursor. The one-argument window gesture instead subtracts the actual
    stage-space grab offset (and does not save a window position). Only
    the transparent child inside a fixed seat is movable. Reset its local
    translation on *all* stops; the outer rank animation owns the layout.
    A name that is ever empty stops the client from building the whole
    window, so a part that may not move needs a class without this.
    """
    return (bind('var','{pvWasDrag: false}')
            + bind('draggableWindow', "'this'")
            + hook('mouseDown',dict(pvWasDrag='false'))
            + bind('catch', "'dragging' + varChanged; {pvWasDrag: dragging || pvWasDrag}")
            + bind('catchProperty', "'dragging' + varChanged; dragging ? null : {x: 0, y: 0}")
            + bind('dispatch', f"'dragging' + varChanged; dragging ? '{lift}' + _key : ''; {{}}; {UP}")
            # The manager issues accept before stop. Let the receiver consume
            # the gesture ID first, including on a release in the same tick.
            + bind('dispatch', f"'dragging' + varChanged; !dragging && pvWasDrag ? '{end}' + _key : ''; {{}}; {UP}; 0"))


def drop_bindings(target, guard, event='pvMove'):
    # Window drags carry no user payload or type. Only accept them while
    # our own source is alive, and derive its lane from this panel's state.
    kinds = "(_receiving ? [null] : [])"
    body = bind('droppable',f"'this'; {kinds}; {kinds}; 'dropResult'")
    body += bind('dispatch',f"'dropResult' + varChanged; dropResult == 'accept' && "
                 f"dropResultData == null && _receiving && _origin > 0 && ({guard}) ? "
                 f"'{event}' + _origin + 'To' + {target} : ''; {{}}; {UP}")
    return body+bind('style',"'hitTest'; _receiving")


def mode_drop():
    body = drop_bindings('_key', '_pair && _key > 0 && _origin == 3 - _key')
    return block(body,style(width=QUEUE_LEFT,height=QUEUE_HEIGHT,backgroundColor='0x01000000'),
                 cls='AutoTaskPlanHead')


def drop_zone():
    # The same non-overlapping rectangles accept either the other mode
    # or an occupied seat of THIS lane. Empty seats cannot move a ship.
    body = bind('controller', "'lesta.unbound.controls.UbInteractiveController'")
    end = "'Seat' + _seat" if len(SLOTS)>VISIBLE else '_key'
    body += drop_bindings(f"(_origin < 10 ? _lane : {end})",
        "_lane > 0 && (_origin < 10 ? _pair && _origin == 3 - _lane : "
        "_shipDrag && _key > 0 && _origin != _key)")
    cue = frame(CARD_WIDTH,CARD_HEIGHT,ACTIVE,
                "_shipDrag && _receiving && _key > 0 && (rollOver || dropResult == 'fadeIn')")
    body += block(cue,style(position='absolute',left=0,top=8,width=CARD_WIDTH,height=CARD_HEIGHT,hitTest='false'))
    return block(body,style(width='100%',height=QUEUE_HEIGHT,backgroundColor='0x01000000'),
                 cls='AutoTaskPlanDrop')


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
    body += rect(38, 25, 0, 3, '0x90061624', '!_any')
    body += label("_any ? '⇄' : _tier", 'TextDefaultBold17NM', position='absolute', left=7, top=5)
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
    # A planned ship that has left the port stays in its seat, marked. 2: in port, but without a commander.
    cover = style(position='absolute', left=0, top=0, width=222, height=60, hitTest='false')
    body += block(tween('_gone == 1', dict(alpha=0), dict(alpha=1), .15)+rect(222, 60, 0, 0, '0xA0051220'), cover)
    body += block(tween('_gone > 0', dict(alpha=0), dict(alpha=1), .15)+rect(60, 25, 38, 4, '0xC8051220')
                  + label("_gone == 2 ? '无舰长' : '不可用'", 'TextDefaultBold17NM', WARN, position='absolute', left=44, top=5), cover)
    return block(body, style(width=222, height=60, overflow='hidden', hitTest='false'),
                 cls='AutoTaskPlanFace')


def face_props(s, qty, gone='0'):
    param = SLOTS[s] or SCHLIEFFEN
    tier=TIERS[catalogue()['ships'][str(param)]['level']] if SLOTS[s] else ''
    return dict(_param=f'{param}.0', _title=quoted(PORT_SHIPS.get(SLOTS[s], '任意舰船')),
                _any='true' if SLOTS[s] is None else 'false', _qty=qty,
                _tier=quoted(tier), _gone=gone)


def ship_tile(*, drag, fixed=False):
    face = instance('AutoTaskPlanFace', _param='_param', _title='_title', _any='_any', _qty='_qty',_tier='_tier',_gone='_gone')
    css = style(width=CARD_WIDTH,height=CARD_HEIGHT,hitTest='false')
    if drag:
        name = 'AutoTaskPlanFixedCard' if fixed else 'AutoTaskPlanCard'
        body = '' if fixed else reorder_bindings()
        body += interactive("!_busy ? _press : ''" if fixed else
                            "!pvWasDrag && !dragging && !_busy ? _press : ''")
        # Keep hit surfaces transparent. All static faces live in the lower
        # layer so no stationary neighbour obscures a card going past it.
        if not fixed:
            body += block(face,css,visible='dragging')
    else:
        name = 'AutoTaskPlanPick'
        body = interactive()+block(face,css)
    body += shade(CARD_WIDTH,CARD_HEIGHT,'0x2F54CDD2','rollOver && !_busy' if drag else 'rollOver')
    body += shade(CARD_WIDTH,CARD_HEIGHT,'0x1811504F','_active')
    active = '(rollOver && !_busy) || _active' if drag else 'rollOver || _active'
    if drag and not fixed:
        active+=' || dragging'
    body += frame(CARD_WIDTH,CARD_HEIGHT,'0xE7AFFFE8',active)
    return block(body,style(width=CARD_WIDTH,height=CARD_HEIGHT,backgroundColor='0x01000000'),cls=name)


def slide(rank, content):
    """One seat grid for the drag image and the live ship buttons."""
    for place in range(VISIBLE,1,-1):
        slide_by = tween(f'{rank} >= {place*1000}',dict(left=0),dict(left=STEP),.20)
        content = block(slide_by + content,style(position='absolute',top=0,width=CARD_WIDTH,height=CARD_HEIGHT))
    return content


def mode_line():
    # Separate stationary and lifted artwork. A window drag moves in its
    # original layer, so draw the stationary copies below ALL moving sources.
    body = rect(WIDTH,1,0,0,'0x4978AEBD')
    dots = ''.join(rect(3,3,x,y,'0xD6B7CED9') for x in (4,10) for y in (30,36,42))
    body += block(bind('alpha','_sortable ? 1 : 0.42') + dots,
                  style(position='absolute',left=0,top=0,width=16,height=QUEUE_HEIGHT,hitTest='false'),
                  visible='_overview')
    body += mode_caption('_asset','_title',"_qty + ' 局'",QUEUE_HEIGHT)
    images = ''
    props = {k:k for k in ('_title','_asset','_qty','_overview','_sortable','_receiving','_held')}
    for s in SLOTS:
        rank = f'_rank{s}'
        qty = f'_qty{s}'
        key = f'_id{s}'
        gone = f'_gone{s}'
        props.update({rank:rank,qty:qty,key:key,gone:gone})
        face = instance('AutoTaskPlanFace',**face_props(s,qty,gone))
        image = block(bind('alpha',f'_held == {key} ? 0.22 : 1')+face,
                      style(width=CARD_WIDTH,height=CARD_HEIGHT,hitTest='false'),visible=f'{rank} > 0')
        images += slide(rank,image)
    body += block(images,style(position='absolute',left=QUEUE_LEFT,top=8,width=STEP*VISIBLE,
                               height=CARD_HEIGHT,hitTest='false'))
    body += frame(WIDTH,QUEUE_HEIGHT,ACTIVE,'_receiving')
    face = block(body,style(width=WIDTH,height=QUEUE_HEIGHT,backgroundColor='0xCF102A3E',hitTest='false'),
                 cls='AutoTaskPlanBand')
    handle = (reorder_bindings() +
              interactive("!pvWasDrag && !dragging && !_busy && _overview ? _press : ''") +
              block(instance('AutoTaskPlanBand',**props),
                    style(position='absolute',left=0,top=0,width=WIDTH,height=QUEUE_HEIGHT,hitTest='false',backgroundColor=LIFTED),
                    visible='dragging'))
    return face+block(handle,style(width=WIDTH,height=QUEUE_HEIGHT,backgroundColor='0x01000000'),cls='AutoTaskPlanRow')


def choose(source, choices, default='0'):
    return '('+''.join(f'{source} == {k} ? {v} : ' for k, v in choices.items())+str(default)+')'


def pref(key, default=0):
    name = 'apSection.gtxap_plan_' + key
    return f'(apSection && {name} != null ? {name} : {default})'


def saved_cells():
    return {f'pvCode{c}': f'pvLive{c}' for c in CELLS}


def filter_key(group, index):
    return f'pv{group}On{index}'


def filter_fields():
    """One mask per facet and mode. Selection never changes plan eligibility."""
    out = ''
    masks = []
    for group, (_, labels) in FILTERS.items():
        mask = 'pvMask' + group
        masks.append(mask)
        out += watch(mask, f'pvEdit == 1 ? {mask}1 : {mask}2')
        chosen = []
        for i, value in enumerate(labels):
            key = filter_key(group, i)
            chosen.append(key)
            bit = 1 << i
            out += watch(key, f'{mask} % {bit*2} >= {bit}')
        out += watch('pvN'+group, ' + '.join(f'({k} ? 1 : 0)' for k in chosen))
    out += watch('pvFiltered', ' || '.join(m+' > 0' for m in masks))
    hulls = {s:picker_tags(ship) for s,ship in SLOTS.items() if ship is not None}
    # OR within a facet, AND across facets. A hull without a style never
    # masquerades as either open-water or stationary when a style is requested.
    for s, tags in hulls.items():
        criteria = []
        for group, (_, labels) in FILTERS.items():
            cond = 'pvMask'+group+' == 0'
            if tags[group] is not None:
                cond += ' || '+filter_key(group, labels.index(tags[group]))
            criteria.append('('+cond+')')
        out += watch(f'pvShow{s}',f'pvHas{s} && '+' && '.join(criteria))
    # The unrestricted wildcard is not a saved filter query.
    out += watch('pvShow3','pvHas3 && !pvFiltered')
    out += watch('pvFleetTotal',' + '.join(f'(pvHas{s} ? 1 : 0)' for s in hulls))
    out += watch('pvMatches',' + '.join(f'(pvShow{s} ? 1 : 0)' for s in hulls))
    # Keep unsupported tiers and roles visible and let the user inspect the
    # empty state. No fabricated ships or inventory data enter the panel.
    for group, (_, labels) in FILTERS.items():
        for i, value in enumerate(labels):
            options = [f'pvHas{s}' for s,tags in hulls.items() if tags[group] == value]
            out += watch(f'pvOffers{group}{i}', ' || '.join(options) or 'false')
    return out


def picker_fields():
    # The original left caption rail shares the first ship row of its group.
    # One wheel step, one reveal index and one rendered row are always 68 px.
    out = filter_fields() + watch('pvPoolSize', 'pvMatches + (pvShow3 ? 1 : 0)')
    rows = []
    for i, (_, slots) in enumerate(picker_groups(), 1):
        size, row = f'pvGroupSize{i}', f'pvGroupRows{i}'
        out += watch(size, ' + '.join(f'(pvShow{s} ? 1 : 0)' for s in slots))
        n = f'({size} + {PICK_COLUMNS-1})'
        out += watch(row, f'({n} - {n} % {PICK_COLUMNS}) / {PICK_COLUMNS}')
        out += watch(f'pvGroupStart{i}', ' + '.join(rows) or '0')
        rows.append(row)
    out += watch('pvPoolRows', ' + '.join(rows))
    # Keep filter targets stationary within a stage. Opening filters on
    # short stages may use the space of one card row, never part of one.
    out += watch('pvRowsShown', 'pvFilterOpen ? (stageHeight >= 856 ? 3 : stageHeight >= 768 ? 2 : 1) : '
                 '(stageHeight >= 736 ? 3 : stageHeight >= 688 ? 2 : 1)')
    out += watch('pvOverflow', 'pvPoolRows > pvRowsShown')
    out += watch('pvViewHeight', f'pvRowsShown * {PICK_STEP}')
    out += watch('pvPoolHeight', f'pvViewHeight + {2*RAIL_PAD}')
    out += watch('pvSheetHeight', f'{7 + FILTER_BAR + 48} + pvPoolHeight + (pvFilterOpen ? {FILTER_HEIGHT} : 0)')
    return out


def starting_order():
    legacy = f'{pref("first")} == 2 ? 213 : 123'
    return choose(pref('order'),LEGACY_ORDERS,legacy)


def queue_fields():
    # Physical receivers are positioned by row, but always route a drop
    # to the underlying mode. pvEdit identifies only the open editor.
    out = watch('pvStacked','apPlan && !pvExpanded && pvSum1 > 0 && pvSum2 > 0')
    out += watch('pvLane1','!apPlan ? 0 : pvExpanded ? pvEdit : pvTotal > 0 ? pvRow1 : 0')
    out += watch('pvLane2','pvStacked ? 3 - pvRow1 : 0')
    out += watch('pvShownTotal','pvSheet ? (pvEdit == 1 ? pvSum1 : pvSum2) : pvTotal')
    for m in MODES:
        out += watch(f'pvVisible{m}', f'pvLane1 == {m} || pvLane2 == {m}')
        out += watch(f'pvDragging{m}', ' || '.join(f'pvDrag == {cell_id(m,s)}' for s in SLOTS))
        prefix = 'pvSeat' if len(SLOTS) > VISIBLE else 'pvRank'
        for i in range(1,VISIBLE+1):
            seat = ''.join(f'{prefix}{m}{s} == {1000*i} ? {cell_id(m,s)} : ' for s in SLOTS)
            out += watch(f'pvCard{m}_{i}', seat+'0')
    return out


def available_for_mode(slot, mode, field='apHas'):
    """An any-ship option needs at least one available hull in this mode."""
    def eligible(pid):
        # Unregistered preview cards can be rendered in the layout simulator.
        # Only real SHIP_CHOICES are allowed to start a task (plan_fields).
        return pid not in PORT_SHIPS or allowed_ship(pid,mode)
    if SLOTS[slot] is None:
        return '(' + ' || '.join(f'{field}{s}' for s,p in SLOTS.items()
                                   if p is not None and eligible(p)) + ')'
    return f'{field}{slot}' if eligible(SLOTS[slot]) else 'false'


def plan_fields():
    # Stored cell = rank * 1000 + 1..999 matches. Absent = 0. rank is normalized
    # on read. A ship that left the port keeps its card: it is marked and passed over.
    data = dict(apPage=1, apClosingNow='false', pvEdit=f'{pref("first")} == 2 ? 2 : 1',
                pvFocus=0, pvDrag=0, pvInput=1, pvEditing='false', pvOrder=starting_order(),
                pvExpanded='false', pvFilterOpen='false', pvJustSaved='false')
    for m in MODES:
        data[f'pvRemoved{m}'] = 'false'
        data[f'pvLast{m}'] = 0
        data[f'pvSavedFocus{m}'] = 0
        data[f'pvSavedRemoved{m}'] = 'false'
        data[f'pvSavedOffset{m}'] = 0
        for group in FILTERS:
            data[f'pvMask{group}{m}'] = 0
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
    out = bind('var', expr(data)) + watch('apPlan', 'apPage == 2') + watch('apSet', 'apPage == 4')
    out += watch('pvFirst', 'pvOrder == 213 ? 2 : 1')
    out += watch('pvInputValid', 'Number(pvInput) >= 1 && Number(pvInput) <= 999 && Number(pvInput) % 1 == 0')
    out += watch('pvCount', 'pvInputValid ? Number(pvInput) : 1')
    for s in SLOTS:
        a,b = (available_for_mode(s,m) for m in MODES)
        out += watch(f'pvHas{s}', a if a == b else f'(pvEdit == 2 ? {b} : {a})')
    out += picker_fields()
    for m in MODES:
        for s in SLOTS:
            c = cell_id(m, s)
            mine = available_for_mode(s, m, 'apMine')
            out += watch(f'pvRaw{c}', f'{"false" if mine == "false" else "true"} && pvCode{c} >= 1001 && pvCode{c} < {(len(SLOTS)+1)*1000} && '
                         f'pvCode{c} % 1 == 0 && pvCode{c} % 1000 > 0 ? pvCode{c} - pvCode{c} % 1000 : 0')
        for s in SLOTS:
            c = cell_id(m, s)
            ahead = ''.join(f' + (pvRaw{m}{t} > 0 && pvRaw{m}{t} {"<=" if t < s else "<"} '
                            f'pvRaw{c} ? 1000 : 0)' for t in SLOTS if s != t)
            out += watch(f'pvRank{c}', f'pvRaw{c} > 0 ? 1000{ahead} : 0')
            out += watch(f'pvQty{c}', f'pvRank{c} > 0 ? (pvEdit == {m} && pvFocus == {s} && '
                         f'pvInputValid ? pvCount : pvCode{c} % 1000) : 0')
            out += watch(f'pvLive{c}', f'pvRank{c} + pvQty{c}')
            bare = f'!apCrew{s}' if SLOTS[s] else 'false'
            out += watch(f'pvGone{c}', f'pvRank{c} <= 0 ? 0 : !({available_for_mode(s, m, "apMine")}) ? 1 : {bare} ? 2 : 0')
        out += watch(f'pvSum{m}', ' + '.join(f'pvQty{m}{s}' for s in SLOTS))
        out += watch(f'pvSize{m}', ' + '.join(f'(pvRank{m}{s} > 0 ? 1 : 0)' for s in SLOTS))
        out += watch(f'pvLost{m}', ' + '.join(f'(pvGone{m}{s} == 1 ? 1 : 0)' for s in SLOTS))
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
        last = f'pvLast{m}'
        live = choose(last, {s:f'pvRank{m}{s}' for s in SLOTS})
        first = ''.join(f'pvRank{m}{s} == 1000 ? {s} : ' for s in SLOTS) + '0'
        out += watch(f'pvResume{m}', f'{live} > 0 ? {last} : {first}')
    out += watch('pvTotal', 'pvSum1 + pvSum2')
    out += watch('pvRow1', 'pvSum1 == 0 && pvSum2 > 0 ? 2 : pvSum2 == 0 && pvSum1 > 0 ? 1 : pvFirst')
    out += watch('pvFocused', 'pvEdit > 0 && pvFocus > 0 && ' +
                 choose('pvFocus', {s:f'(pvHas{s} || (pvEdit == 1 ? pvRank1{s} : pvRank2{s}) > 0)' for s in SLOTS}, 'false'))
    out += watch('pvSheet', 'apPlan && pvExpanded')
    out += queue_fields()
    out += watch('pvIndex', 'pvEdit == 1 ? pvSelected1 : pvSelected2')
    out += watch('pvExtent', 'pvEdit == 1 ? pvSize1 : pvSize2')
    for s in SLOTS:
        out += watch(f'pvPicker{s}', f'pvEdit == 1 ? pvQty1{s} : pvQty2{s}')
    out += watch('pvReady', '!pvFocused || pvInputValid')
    # Older readers only understand a single card. Mirror the first card,
    # never the grand total, which can exceed a single-card limit.
    selectable = {s:SHIP_CHOICES.index(p) for s,p in SLOTS.items() if p in SHIP_CHOICES}
    heads = [(m,s,v) for m in MODES for s,v in selectable.items() if not v or allowed_ship(SLOTS[s],m)]
    def head(field):
        return ''.join(f'pvRow1 == {m} && pvRank{m}{s} == 1000 ? {field(m,s,v)} : '
                       for m,s,v in heads) + '0'
    out += watch('apDCount', head(lambda m,s,v: f'pvQty{m}{s}'))
    out += watch('apDShip', head(lambda m,s,v: v))
    allowed = ' + '.join(f'pvQty{m}{s}' for m,s,_ in heads)
    # The research duty may also sail alone.
    out += watch('rsRun', 'apData && apData.research ? apData.research : null')
    out += watch('rsGo', 'rsRun != null && !rsRun.done && rsRun.missing.length == 0')
    out += watch('apCanStart', 'pvReady && (pvTotal > 0 ? pvTotal == (' + allowed + ') && (apHasFleet && pvLost1 + pvLost2 < pvSize1 + pvSize2 || rsGo) : rsGo)')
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


def focus_values(mode, slot=0):
    """Commit the editor before switching. Look up identities, never grid indices."""
    state = saved_cells()
    if slot:
        focus, amount = slot, f'pvQty{mode}{slot}'
        state[f'pvLast{mode}'] = slot
    else:
        focus = f'pvResume{mode}'
        # A ship may have been sold or locked while another mode was open.
        amount = choose(focus,{s:f'pvQty{mode}{s}' for s in SLOTS},'1')
    # One checkpoint per visit. Switching cards within the open editor
    # cannot replace the Cancel point. Mode order belongs to the top row.
    same = f'pvExpanded && pvEdit == {mode}'
    for s in SLOTS:
        c = cell_id(mode,s)
        state[f'pvWas{c}'] = f'{same} ? pvWas{c} : pvLive{c}'
    for saved, current in [('Focus','Last'),('Removed','Removed'),('Offset','Offset')]:
        if current == 'Offset' and len(SLOTS) <= VISIBLE:
            continue
        name = f'pvSaved{saved}{mode}'
        state[name] = f'{same} ? {name} : pv{current}{mode}'
    state.update(pvEdit=mode, pvExpanded='true', pvFocus=focus, pvInput=amount,
                 pvEditing='false', pvJustSaved='false')
    return state


def filter_events():
    """Filters are local to the open panel, independently per battle mode."""
    out = hook('pvFilterToggle',dict(pvFilterOpen='!pvFilterOpen'))
    reset = {}
    for group, (_, labels) in FILTERS.items():
        clear = {}
        for mode in MODES:
            key = f'pvMask{group}{mode}'
            clear[key] = f'pvEdit == {mode} ? 0 : {key}'
        reset.update(clear)
        out += hook('pvClear'+group,clear)
        for i in range(len(labels)):
            bit = 1 << i
            on = filter_key(group,i)
            out += hook(f'pvToggle{group}{i}',{
                key:f'pvEdit == {m} ? ({on} ? {key} - {bit} : {key} + {bit}) : {key}'
                for m,key in zip(MODES,clear)})
    return out + hook('pvFilterReset', reset)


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
        out += hook(f'pvLift{source}',dict(pvDrag=source))
        out += hook(f'pvEnd{source}',dict(pvDrag=f'pvDrag == {source} ? 0 : pvDrag'))
        if source in MODES:
            # Even a late accept must not reorder modes in an open editor.
            out += hook(f'pvMove{source}To{3-source}',dict(
                pvOrder='pvStacked && pvReady ? (pvFirst == 1 ? 213 : 123) : pvOrder',
                pvDrag=0,pvJustSaved='pvStacked ? false : pvJustSaved'))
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
            state = {f'pvCode{c}': (f'pvVisible{m} && pvReady ? '
                                    f'({move_rank(c,origin,rank)}) : pvCode{c}') for c in cells}
            out += hook(f'pvMove{source}To{dest}', dict(state, pvDrag=0, pvJustSaved='false'))
    return out


def mode_removal(m):
    # Undo is local: never revert the other mode or a later queue reorder.
    removing = {f'pvRemoved{m}': 'true', 'pvFocus': f'pvEdit == {m} ? 0 : pvFocus',
                'pvExpanded': f'pvEdit == {m} ? false : pvExpanded',
                'pvEditing':'false', 'pvJustSaved':'false', 'pvDrag':0}
    restoring = {f'pvRemoved{m}':'false','pvJustSaved':'false'}
    for s in SLOTS:
        c = cell_id(m, s)
        removing[f'pvBin{c}'] = f'pvLive{c}'
        removing[f'pvCode{c}'] = 0
        restoring[f'pvCode{c}'] = f'pvBin{c}'
        # Cancelling an edit opened on the empty mode restores its Undo
        # state as well. Keep the corresponding data until that checkpoint ends.
        restoring[f'pvBin{c}'] = f'pvExpanded && pvEdit == {m} ? pvBin{c} : 0'
    return hook(f'pvRemoveMode{m}',removing) + hook(f'pvRestoreMode{m}',restoring)


def events():
    done = dict(saved_cells(), pvEditing='false', pvExpanded='false', pvFocus=0, pvDrag=0)
    out = hook('startHide', dict(apClosingNow='true'))
    for suffix, _, _ in OPTIONS:
        key = 'apD'+suffix
        out += hook('apTgl'+suffix, {key: f'!{key}', 'pvJustSaved':'false'})
    for kind in BOX_TYPES:
        out += hook('apBox'+str(kind), dict(apDBox=f'apSet && apDCollect ? {kind} : apDBox',
                    pvJustSaved='apSet && apDCollect ? false : pvJustSaved'))
    out += hook('pvDecrease', dict(pvEditing='false', pvInput='pvCount > 1 ? pvCount - 1 : 1', pvJustSaved='false'))
    out += hook('pvIncrease', dict(pvEditing='false', pvInput='pvCount < 999 ? pvCount + 1 : 999', pvJustSaved='false'))
    out += filter_events()
    out += hook('pvApply',dict(done,pvJustSaved='false'))
    revert = {f'pvCode{c}':f'pvEdit == {m} ? pvWas{c} : pvLive{c}' for c,(m,_) in CELLS.items()}
    for m in MODES:
        for key,saved in [('Last','Focus'),('Removed','Removed'),('Scroll','Offset')]:
            if key == 'Scroll' and len(SLOTS) <= VISIBLE:
                continue
            name = f'pv{key}{m}'
            revert[name] = f'pvEdit == {m} ? pvSaved{saved}{m} : {name}'
    out += hook('pvBack',dict(revert,pvExpanded='false',pvFocus=0,pvDrag=0,
                              pvEditing='false',pvJustSaved='false'))
    for m in MODES:
        out += hook(f'pvOpen{m}',focus_values(m))
        for s in SLOTS:
            out += hook(f'pvModify{m}{s}',focus_values(m,s))
    for s in SLOTS:
        values = saved_cells()
        eligible = f'pvShow{s} && pvReady'
        for m in MODES:
            key = cell_id(m,s)
            accept = f'pvEdit == {m} && {eligible}'
            values[f'pvCode{key}'] = (f'{accept} && pvQty{key} == 0 ? '
                                      f'(pvSize{m}+1)*1000+1 : pvLive{key}')
            values[f'pvLast{m}'] = f'{accept} ? {s} : pvLast{m}'
            values[f'pvRemoved{m}'] = f'{accept} ? false : pvRemoved{m}'
            if len(SLOTS) > VISIBLE:
                pos = f'(pvRank{key} > 0 ? pvRank{key}/1000 : pvSize{m}+1)'
                values[f'pvScroll{m}'] = (f'{accept} ? ('
                    f'{pos} <= pvOffset{m} ? {pos}-1 : {pos} > pvOffset{m}+{VISIBLE} ? '
                    f'{pos}-{VISIBLE} : pvOffset{m}) : pvOffset{m}')
        values.update(pvFocus=f'{eligible} ? {s} : pvFocus',
                      pvInput=f'{eligible} ? (pvPicker{s} > 0 ? pvPicker{s} : 1) : pvInput',
                      pvEditing='false', pvJustSaved='false')
        out += hook('pvPick'+str(s), values)
    removed = {f'pvCode{c}': f'pvEdit == {m} && pvFocus == {s} ? 0 : pvLive{c}'
               for c,(m,s) in CELLS.items()}
    out += hook('pvClear', dict(removed,pvFocus=0,pvEditing='false',pvJustSaved='false'))
    out += reorder_events() + advance_events()
    for m in MODES:
        out += mode_removal(m)
    return out + task_actions(done)


def user_write(event, key, value, gate=None):
    op = f"{gate} ? 'setUserPref' : null" if gate else "'setUserPref'"
    return bind('action', f"'{event}'; {op}; {{name: 'chatBoxWidth', subName: '{key}', value: {value}}}")


def task_actions(done):
    # Commit all ranks and quantities before publishing the run token.
    draft = [('first', 'pvRow1'), ('order', 'pvOrder')] + [(f'c{c}', f'pvLive{c}') for c in CELLS]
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
        out += user_write(ev, 'gtxap_count', 'Number(apDCount)', 'apCanStart && pvTotal > 0')
        out += user_write(ev, 'gtxap_ship', 'apDShip', 'apCanStart && pvTotal > 0')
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
    for page, title in enumerate(PAGES, 1):
        buttons += block(instance('AutoTaskTab', _title=quoted(title), _press=quoted(f'apPage{page}'),
                                  _active=f'apPage == {page}', _blocked='pvDrag > 0 || dyDrag > 0'), style(width=TAB_WIDTH, height=44))
    # One step per page, all with the same clock, so the line glides across any distance.
    underline = rect(TAB_WIDTH, 2, 0, 0, ACTIVE)
    for page in range(len(PAGES), 1, -1):
        underline = block(tween(f'apPage >= {page}', dict(left=0), dict(left=TAB_WIDTH), .21) + underline,
                          style(position='absolute', top=0 if page > 2 else 42, width=TAB_WIDTH, height=2, hitTest='false'))
    status = label("'当前状态'", 'TextDefault17NM', DIM, marginLeft=18, width=78)
    status += block('<styleClass value="$TextDefault17NM"/>'
                    + bind('class', "apRunning ? '$FontColorTurquoise' : '$FontColorWhite'")
                    + bind('text', 'apStatus'),
                    style(multiline='false', width=228, textAlign='right', hitTest='false'), text=True)
    body = buttons + underline + status
    return reveal(body, 0, width=WIDTH, height=44, flow='horizontal', align='middle',
                  backgroundColor='0xA60B2132', marginBottom=12)


def mode_tabs():
    items = ''
    for m,(title,asset) in TABS.items():
        available = m in MODES
        removable = f'pvSum{m} > 0 || pvRemoved{m}' if available else 'false'
        selected = f'pvSheet && pvEdit == {m}'
        args = dict(_title=quoted(title), _asset=quoted(asset), _removable=removable,
                    _blocked='false' if available else 'true',
                    _press=f"{selected} ? 'pvApply' : 'pvOpen{m}'" if available else "''",
                    _busy='pvDrag > 0 || !pvReady', _active=selected,
                    _qty=f'pvSum{m}' if available else 0)
        tile = block(instance('AutoTaskPlanMode',**args),style(width=MODE_WIDTH,height=MODE_HEIGHT))
        if available:
            remove = instance('DefaultButton', _width="'68px'", _name=quoted(f'btn_remove_mode_{m}'),
                              _enabled='pvDrag == 0', _defaultFocused='false',
                              _label=f"pvSum{m} > 0 ? '移除' : '撤销'",
                              _dispatch=f"pvSum{m} > 0 ? 'pvRemoveMode{m}' : 'pvRestoreMode{m}'")
            tile += block(remove,style(position='absolute',top=16,right=14,width=68),visible=removable)
        items += block(tile,style(width=MODE_WIDTH,height=MODE_HEIGHT,
                                  marginRight=MODE_GAP if m!=3 else 0))
    return block(items,style(width=WIDTH,height=MODE_HEIGHT,flow='horizontal'))


# Caption x, choice x, button width, button height, horizontal gap.
FILTER_LAYOUT = {'Tier':(14,60,36,34,4), 'Class':(518,566,83,34,4),
                 'Weapon':(14,92,116,38,6), 'Style':(594,672,116,38,6)}


def filter_tile(group):
    _, _, w, h, _ = FILTER_LAYOUT[group]
    body = interactive()
    body += bind('alpha', '_available || _active || rollOver ? 1 : 0.57')
    body += rect(w,1,0,0,'0x486A8D9C')
    body += frame(w,h,'0x5B79A1B3','true',line=1)
    body += shade(w,h,'0x3C4AB7CC','rollOver')
    body += shade(w,h,'0xC8256765','_active')
    body += shade(w,2,ACTIVE,'_active',y=h-2)
    body += frame(w,h,'0xD185E6D6','_active || rollOver',line=1)
    # Align the complete icon + caption, letting the native font determine
    # its own advance. A two-glyph caption must not inherit a four-glyph gap.
    dim = {'Tier':20,'Class':24,'Weapon':32,'Style':32}[group]
    icon = bind('style',"'backgroundImage'; _image")
    content = block(icon,style(width=dim,height=dim,backgroundSize='fill',hitTest='false',
                               marginRight={'Tier':0,'Class':4,'Weapon':6,'Style':6}[group]),
                    visible="_image != ''")
    caption = label('_title','TextDefaultBoldNM' if group=='Tier' else 'TextDefaultNM')
    content += block(caption,style(hitTest='false'),visible="_title != '★'")
    body += centered(content,w,h)
    return block(body,style(width=w,height=h,backgroundColor='0xF2102635'),cls='AutoTaskFilter'+group)


def filter_choices():
    body = ''
    for group,(name,labels) in FILTERS.items():
        lx, x, w, h, gap = FILTER_LAYOUT[group]
        y = 7 if group in ('Tier','Class') else 47
        body += block(label(quoted(name),'TextDefaultNM',DIM),
                      style(position='absolute',left=lx,top=y,width=x-lx,height=h,
                            align='left|middle',flow='horizontal',hitTest='false'))
        for i,title in enumerate(labels):
            icon = 'url:../'+FILTER_ART[title] if title in FILTER_ART else ''
            tile = instance('AutoTaskFilter'+group,_title=quoted(title),_image=quoted(icon),
                            _available=f'pvOffers{group}{i}',_active=filter_key(group,i),
                            _blocked='!pvSheet || !pvFilterOpen || pvDrag > 0',
                            _press=quoted(f'pvToggle{group}{i}'))
            body += block(tile,style(position='absolute',left=x+i*(w+gap),top=y,width=w,height=h))
    body += rect(1,28,505,10,'0x507891A0')+rect(1,30,582,51,'0x507891A0')
    body += rect(WIDTH,1,0,FILTER_HEIGHT-1,'0x91799EAD')
    return block(body,style(width=WIDTH,height=FILTER_HEIGHT,backgroundColor='0xEB132F41'))


def filter_bar():
    icon = block('',style(width=19,height=19,marginRight=6,backgroundSize='fill',
                          backgroundImage='url:../'+FILTER_ART['筛选'],hitTest='false'))
    toggle = interactive("'pvFilterToggle'",'pvDrag == 0')
    toggle += shade(104,30,'0xB11A5D62','pvFilterOpen || rollOver')
    toggle += frame(104,30,'0xB684CFCE','true',line=1)
    chevron = ''
    for x in range(-4,5):
        chevron += rect(2,2,4+x,abs(x),'0xFF9EEADA','pvFilterOpen')
        chevron += rect(2,2,4+x,4-abs(x),'0xFF9EEADA','!pvFilterOpen')
    arrow = block(chevron,style(width=10,height=6,marginLeft=9,hitTest='false'))
    toggle += centered(icon+label("'筛选'",'TextDefaultBoldNM')+arrow,104,30)
    body = block(toggle,style(position='absolute',left=10,top=6,width=104,height=30,backgroundColor='0x99163744'))
    summary = block(label("'全部舰船'",'TextDefaultNM',DIM),
                    style(width=116,height=26,align='left|middle',flow='horizontal',hitTest='false'),
                    visible='!pvFiltered')
    for group,(name,labels) in FILTERS.items():
        single = ''.join(f'{filter_key(group,i)} ? {quoted(v+(" 级" if group=="Tier" else ""))} : '
                         for i,v in enumerate(labels)) + "''"
        compact = f"pvN{group} > 1 ? '{name} ' + pvN{group} : {single}"
        chip = interactive(quoted('pvClear'+group),'pvDrag == 0')
        chip += shade(121,26,'0x364AB7CC','rollOver')
        chip += frame(121,26,'0x705F99B0','true',line=1)
        chip += centered(label(compact,'TextDefaultNM') +
                         label("'×'",'TextDefaultBold17NM',DIM,marginLeft=10),121,26)
        summary += block(chip,style(width=121,height=26,marginRight=6,backgroundColor='0xCB29505B'),
                         visible=f'pvN{group} > 0')
    body += block(summary,style(position='absolute',left=127,top=8,width=516,height=26,flow='horizontal'))
    body += block(label("pvMatches + ' / ' + pvFleetTotal + ' 艘'",'TextDefaultBoldNM',TEAL),
                  style(position='absolute',top=0,left=667,width=135,height=FILTER_BAR,flow='horizontal',
                        align='right|middle',hitTest='false'))
    body += rect(1,21,819,10,'0x8097ACB7')
    reset = interactive("'pvFilterReset'",'pvFiltered && pvDrag == 0')
    reset += bind('alpha','pvFiltered ? 1 : 0.58')
    reset += shade(85,30,'0x364AB7CC','rollOver')
    reset += centered(label("'重置'",'TextDefaultNM'),85,30)
    body += block(reset,style(position='absolute',left=828,top=6,width=85,height=30,align='middle',
                              backgroundColor='0x01000000'))
    return block(body,style(width=WIDTH,height=FILTER_BAR,backgroundColor='0xF0183647'))


def picker_navigation():
    # Titles share the first ship row. The arrows and the mouse wheel
    # use the same native controller and the same visible-row index.
    out = bind('scrollController',f"'{PICK_SCROLL}'; {PICK_STEP}; 1")
    reset = [f'pvOpen{m}' for m in MODES] + ['pvFilterReset']
    for group,(_,labels) in FILTERS.items():
        reset += ['pvClear'+group] + [f'pvToggle{group}{i}' for i in range(len(labels))]
    for event in reset:
        out += bind('dispatch',f"'{event}'; '{PICK_SCROLL}ScrollToTop'; {{}}; {NONE}; 0")
    for group,(_,slots) in enumerate(picker_groups(),1):
        preceding = []
        for s in slots:
            n = '('+' + '.join(preceding)+')' if preceding else '0'
            row = f'pvGroupStart{group} + ({n} - {n} % {PICK_COLUMNS}) / {PICK_COLUMNS}'
            for m in MODES:
                out += bind('dispatch',f"'pvModify{m}{s}'; pvShow{s} ? '{PICK_SCROLL}ScrollToIndex' : ''; "
                            f"{row}; {NONE}; 0")
            preceding.append(f'(pvShow{s} ? 1 : 0)')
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
        y = h//2 - 1 + (abs(x)-3 if up else 3-abs(x))
        body += rect(2, 2, w//2 - 1 + x, y, '0xFFE3F7FA')
    return block(body, style(width=w, height=h, backgroundColor='0xA3184252'),
                 cls='AutoTaskPoolUp' if up else 'AutoTaskPoolDown')


def picker_buttons():
    # One vertical axis for all three controls, and no overlay on the thumb
    # (even at its top/bottom stop or on the shortest supported viewport).
    controls = ''
    for direction,step in [('Up','Prev'),('Down','Next')]:
        action = instance('AutoTaskPool'+direction,_press=quoted(PICK_SCROLL+'Scroll'+step),
                          _blocked='!pvSheet || !pvOverflow || pvDrag > 0')
        anchor = {'top':0} if direction=='Up' else {'bottom':0}
        controls += block(action,style(position='absolute',left=RAIL_CENTRE-ARROW_WIDTH//2,
                                      width=ARROW_WIDTH,height=ARROW_HEIGHT,**anchor),
                          visible='pvSheet && pvOverflow')
    return controls


def picker_height(length):
    # Unbound's scroll layout expects a CSS length, not a bare UI number.
    return bind('style', f"'height'; ({length}) + 'px'")


def picker_group(index,role,slots):
    cards = ''
    for s in slots:
        args = dict(**face_props(s,f'pvPicker{s}'),_blocked='!pvReady || pvDrag > 0 || !pvSheet',
                    _press=quoted(f'pvPick{s}'),_active=f'pvFocused && pvFocus == {s}')
        entrance = tween('pvSheet',dict(alpha=0,top=7),dict(alpha=1,top=0),
                         .17,f'pvSheet ? {min(s,VISIBLE)*.031:.3f} : 0')
        cards += block(entrance+instance('AutoTaskPlanPick',**args),
                       style(width=PICK_WIDTH,height=PICK_HEIGHT,marginRight=PICK_GAP,
                             marginBottom=PICK_GAP),visible=f'pvShow{s}')
    size = f'pvGroupSize{index}'
    height = picker_height(f'pvGroupRows{index} * {PICK_STEP}')
    color = ACTIVE if index==1 else '0xFF85CBED' if 3 not in slots else '0xFFEDC780'
    caption = rect(3,42,0,9,color)
    caption += label(quoted(role),'TextDefaultBold17NM',position='absolute',left=11,top=9)
    hint = f"{size} + ' 艘可用'" if 3 not in slots else "'任意已解锁舰船'"
    caption += label(hint,'TextDefault13NM',DIM,position='absolute',left=11,top=33)
    rail = block(caption,style(position='absolute',left=0,top=0,width=PICK_LEFT-VIEW_LEFT-8,
                               height=PICK_HEIGHT,hitTest='false'))
    tiles = block(height+cards,style(position='absolute',left=PICK_LEFT-VIEW_LEFT,top=0,
                                     width=GRID_WIDTH,flow='htile',align='left'))
    return block(height+rail+tiles,style(width=880),visible=size+' > 0')


def editor(ui):
    groups = ''.join(picker_group(i,title,slots) for i,(title,slots) in enumerate(picker_groups(),1))
    grid = block(picker_height(f'pvPoolRows * {PICK_STEP}')+groups,
                 style(width=880,flow='vertical',align='left'))
    fleet = block('<styleClass value="$DefaultScrollBar"/>'
                  + style(position='absolute',left=VIEW_LEFT,top=RAIL_PAD,width=PICK_VIEW,backgroundColor='0x01000000')
                  + picker_height('pvViewHeight')
                  + bind('style',"'hitTest'; pvSheet && pvMatches > 0")
                  + picker_navigation()+grid,visible='pvMatches > 0')
    none = label("pvFleetTotal > 0 ? '当前筛选条件下没有匹配的舰船' : '当前没有可用的受支持舰船'",
                 'TextDefault17NM',DIM,width=WIDTH,textAlign='center')
    none = block(picker_height('pvPoolHeight')+none,
                 style(position='absolute',left=0,top=0,width=WIDTH,align='middle',hitTest='false'),
                 visible='pvMatches == 0')
    pool = block(picker_height('pvPoolHeight')+fleet+picker_buttons()+none,
                 style(width=WIDTH,backgroundColor='0xDC0C2434'))
    names = {s:quoted(PORT_SHIPS.get(param,'任意舰船')) for s,param in SLOTS.items()}
    selected = label(choose('pvFocus',names,"''"),'TextDefaultBold17NM',width=154)
    selected += label("'值守局数'",'TextDefault17NM',DIM,width=86)
    selected += ui.count_control()
    selected += button("'移除'",'remove','pvClear',72,marginLeft=12)
    paging = button("'前移'",'earlier','pvEarlier',68,enabled='pvReady && pvIndex > 1000')
    paging += button("'后移'",'later','pvLater',68,enabled='pvReady && pvIndex < pvExtent * 1000',marginLeft=8)
    selected += block(paging,style(width=144,marginLeft=12,flow='horizontal'),visible=f'pvExtent > {VISIBLE}')
    fields = block(selected,style(position='absolute',left=0,top=0,width=616,height=42,
                                  flow='horizontal',align='middle'),visible='pvFocused')
    hint = label("'点击上方船卡即可添加，再次点击可修改局数。'",'TextDefault17NM',DIM)
    fields += block(hint,style(width=530,height=42,align='middle',hitTest='false'),
                    visible='!pvFocused && pvMatches > 0')
    actions = block(fields,style(width=638,height=42))
    actions += button("'取消'",'cancel','pvBack',116,marginRight=12)
    actions += button("'确定'",'apply','pvApply',124,enabled='pvReady')
    edit = block(block(actions,style(position='absolute',top=0,left=16,width=896,height=42,
                                    flow='horizontal',align='middle')),
                 style(width=WIDTH,height=48,backgroundColor='0xDC0C2434'))
    filters = (bind('style',"'hitTest'; pvSheet && pvFilterOpen")
               + tween('pvFilterOpen',dict(height=0,alpha=0),dict(height=FILTER_HEIGHT,alpha=1),.14)
               + filter_choices())
    panel = filter_bar()+block(filters,style(width=WIDTH,height=0,overflow='hidden'))+pool+edit
    inner = block(panel,style(width=WIDTH,flow='vertical',marginTop=7))
    return block(tween('pvSheet ? pvSheetHeight : 0',dict(height=0,alpha=0),
                       dict(height='pvSheetHeight',alpha=1),.20)
                 + bind('style',"'hitTest'; pvSheet")+inner,
                 style(width=WIDTH,height=0,overflow='hidden'))


def order_row(m,*,base=False):
    """An anchored lower layer plus zero-origin movable hit surfaces."""
    name,asset=MODES[m]
    sorter=dict(_title=quoted(name),_asset=quoted(asset),_qty=f'pvSum{m}',_key=m,
                _overview='!pvExpanded',_press=quoted(f'pvOpen{m}'),_blocked='false',
                _busy='pvDrag > 0 || !pvReady',_sortable='pvStacked && pvReady',
                _receiving=f'pvStacked && pvDrag == {3-m}',_held='pvDrag')
    cards=''
    for s in SLOTS:
        c=cell_id(m,s)
        rank=f'pvSeat{c}' if len(SLOTS)>VISIBLE else f'pvRank{c}'
        sorter.update({f'_id{s}':c,f'_qty{s}':f'pvQty{c}',f'_rank{s}':rank,f'_gone{s}':f'pvGone{c}'})
        if base:
            continue
        props=dict(**face_props(s,f'pvQty{c}',f'pvGone{c}'),_key=c,_blocked='false',
                   _busy='pvDrag > 0 || !pvReady',_active=f'pvSheet && pvEdit == {m} && pvFocus == {s}',
                   _press=quoted(f'pvModify{c}'))
        can_drag=f'pvReady && pvSize{m} > 1 && {rank} > 0'
        tile=bind('instance', f"{can_drag} ? 'AutoTaskPlanCard' : 'AutoTaskPlanFixedCard'; "+expr(props))
        # Never move the sliding parent. A zero-origin child can return
        # to (0,0) independent of column, scrolling, UI scale and animation.
        hit=bind('style',f"'hitTest'; pvVisible{m} && {rank} > 0 && (pvDrag == 0 || pvDrag == {c})")
        card=block(hit+tile,style(position='absolute',top=0,left=0,width=CARD_WIDTH,height=CARD_HEIGHT),
                   visible=f'{rank} > 0')
        cards+=slide(rank,card)
    if base:
        body=bind('alpha',f'pvDrag == {m} ? 0.24 : 1')+instance('AutoTaskPlanBand',**sorter)
    else:
        layer=instance('AutoTaskPlanRow',**sorter)
        body=block(layer,style(position='absolute',left=0,top=0,width=WIDTH,height=QUEUE_HEIGHT),
                   visible='pvStacked && pvReady')
        body+=block(cards,style(position='absolute',left=QUEUE_LEFT,top=8,width=STEP*VISIBLE,height=CARD_HEIGHT))
        if len(SLOTS)>VISIBLE:
            for key,x,glyph,test in [('Left',177,'‹',f'pvOffset{m} > 0'),
                                     ('Right',RAIL_CENTRE-10,'›',f'pvOffset{m} < pvMax{m}')]:
                control=interactive(quoted('pv'+key+str(m)),'pvDrag == 0')
                control+=centered(label(quoted(glyph),'TextDefaultBold21NM'),20,CARD_HEIGHT)
                body+=block(control,style(position='absolute',left=x,top=8,width=20,height=CARD_HEIGHT,
                                           backgroundColor='0x7C226579'),visible=f'pvDrag == 0 && {test}')
    motion=tween(f'pvLane2 == {m}',dict(top=0),dict(top=QUEUE_STEP),.20)
    hit=bind('style',"'hitTest'; "+('false' if base else f'pvVisible{m}'))
    return block(motion+hit+body,style(position='absolute',left=0,width=WIDTH,height=QUEUE_HEIGHT),
                 visible=f'pvVisible{m}')


def ship_receivers():
    """Fixed, non-overlapping target areas independent of the animated sources."""
    rows = ''
    for row in (1,2):
        lane = f'pvLane{row}'
        other = f'pvStacked && pvDrag > 0 && pvDrag < 10 && pvDrag != {lane}'
        head = instance('AutoTaskPlanHead',_key=lane,_pair='pvStacked',_receiving=other,_origin='pvDrag')
        zones = block(head,style(position='absolute',left=0,top=0,width=QUEUE_LEFT,height=QUEUE_HEIGHT))
        for i in range(1,VISIBLE+1):
            key = f'({lane} == 1 ? pvCard1_{i} : {lane} == 2 ? pvCard2_{i} : 0)'
            same = f'({lane} == 1 ? pvDragging1 : {lane} == 2 && pvDragging2)'
            zone = instance('AutoTaskPlanDrop',_key=key,_lane=lane,_seat=i,
                            _pair='pvStacked',_origin='pvDrag',_shipDrag=same,_receiving=f'({other}) || {same}')
            left = QUEUE_LEFT+(i-1)*STEP
            width = STEP if i<VISIBLE else WIDTH-left
            zones += block(zone,style(position='absolute',left=left,top=0,width=width,height=QUEUE_HEIGHT))
        rows += block(zones,style(position='absolute',left=0,top=(row-1)*QUEUE_STEP,
                                  width=WIDTH,height=QUEUE_HEIGHT),visible=f'{lane} > 0')
    return rows


def timeline():
    title = label("'出航顺序'",'TextDefaultBold17NM',width=106)
    title += label("pvStacked ? '上下拖动模式，左右拖动船卡' : "
                   "pvShownTotal > 0 ? '左右拖动船卡调整顺序' : ''",
                   'TextDefault17NM',DIM,width=544)
    title += label("pvShownTotal > 0 ? '共 ' + pvShownTotal + ' 局' : '尚未安排'",
                   'TextDefaultBold19NM',GOLD,width=244,textAlign='right')
    summary = block(title,style(width=894,height=48,flow='horizontal',align='middle',marginLeft=14))
    prompt = label("'选择上方模式，再为舰船分配局数。'",'TextDefault17NM',DIM)
    empty = block(prompt,style(position='absolute',top=0,left=0,width=WIDTH,height=QUEUE_HEIGHT,
                               align='center|middle',backgroundColor='0x99081A2D',hitTest='false'),
                  visible='pvLane1 == 0')
    height = tween('pvStacked',dict(height=QUEUE_HEIGHT),dict(height=QUEUE_HEIGHT+QUEUE_STEP),.20)
    rows = ''.join(order_row(m,base=base) for base in (True,False) for m in MODES)
    return summary+block(height+empty+rows+ship_receivers(),style(width=WIDTH,height=QUEUE_HEIGHT))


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
                    _blocked='!apSet || !apDCollect'), style(width=BOX_WIDTH, height=BOX_HEIGHT))
                    for kind,title in BOX_TYPES.items())
    row = block(choices, style(width=WIDTH, height=BOX_HEIGHT, flow='horizontal'))
    strip = (bind('style', "'hitTest'; apSet && apDCollect")
             + tween('apDCollect', dict(height=0,alpha=0),
                     dict(height=BOX_STRIP_HEIGHT,alpha=1), .18)
             + ui.DIVIDER + row)
    return block(strip, style(width=WIDTH, height=0, overflow='hidden'))


def options(ui):
    hints = [
        ('Login', '登录后自动值守', '登录并进入港口后，自动开始可执行的每日计划。'),
        ('Exit', '完成后退出游戏', '全部计划完成并返回港口后，自动退出游戏。'),
        ('Guard', '前台守护', "保持游戏在前台。按 ' + (apData != null &amp;&amp; apData.toggleKey ? "
         "apData.toggleKey : 'Insert') + ' 停止任务，匹配和战斗中切换接管。"),
        ('Collect', '自动收集补给箱', '计划完成回港后领取，不自动开箱。'),
    ]
    body = ''
    for n, (key, title, hint) in enumerate(hints):
        if n:
            body += ui.DIVIDER
        line = ui.check_row('apD'+key, 'apTgl'+key, title, hint, width=WIDTH)
        lift = tween('apSet', dict(alpha=0, top=6), dict(alpha=1, top=0),
                     .16, f'apSet ? {0.05+n*.035:.3f} : 0')
        body += block(lift+line, style(width=WIDTH))
    from tools.auto_task_research_ui import pace_rows
    return block(body + box_strip(ui) + pace_rows(ui), style(width=WIDTH, flow='vertical', backgroundColor='0xD30A2032'))


def pages(ui):
    """All pages start at the same place. Only the open one is drawn and takes clicks."""
    from tools import auto_task_research_ui as research
    bodies = (research.plan_page(), mode_tabs()+editor(ui)+timeline(), research.research_page(), options(ui))
    out = ''
    for page, body in enumerate(bodies, 1):
        when = f'apPage == {page}'
        motion = (bind('style', f"'hitTest'; {when}")
                  + tween(when, dict(alpha=0, left=-10 if page == 1 else 10), dict(alpha=1, left=0), .16))
        out += block(motion+body, style(position='absolute', top=0, width=WIDTH, flow='vertical'), visible=when)
    # The command bar follows the height of the open page.
    # Without a height of its own the client would not lay the page out by the tween.
    return reveal(block(research.glide('height', 'apHeight')+out, style(width=WIDTH, height=300)), 1.1, width=WIDTH)


def footer(ui):
    from tools.auto_task_research_ui import commands
    row = block(commands(), style(width=WIDTH, height=36, marginTop=14))
    return reveal(ui.DIVIDER + row, 3.7, width=WIDTH, marginTop=20)


def contents(ui):
    # Follow the client's battle-mode renderer: physical and Unbound
    # transforms have to agree, otherwise small screens click the wrong card.
    viewport = ('<bind name="stageSize"/>\n'
                + watch('pvWidthScale', 'stageWidth < 956 ? stageWidth / 956 : 1')
                + watch('pvHeightScale', f'stageHeight < {TALLEST+64} ? (stageHeight > 64 ? (stageHeight - 64) / {TALLEST} : stageHeight / {TALLEST+64}) : 1')
                + watch('pvScale', 'pvWidthScale < pvHeightScale ? pvWidthScale : pvHeightScale')
                + ''.join(bind(prop, 'pvScale') for prop in ('scaleX','scaleY','ubScaleX','ubScaleY')))
    from tools import auto_task_research_ui as research
    controls = (viewport + ui.ship_bindings() + plan_fields() + research.fields() + events() + research.events()
                + bind('style', "'hitTest'; !apClosingNow") + style(width=WIDTH, align='center')
                + header() + pages(ui) + footer(ui)
                # The client centres the window. Keep its height, so the tabs never move.
                + block(research.glide('height', f'apHeight < {HIGHEST} ? {HIGHEST} - apHeight : 0'),
                        style(width=1, height=HIGHEST-300, hitTest='false')))
    return (controls + '</block>\n' + tab_tile() + box_option() + mode_tile() + ship_face()
            + ''.join(filter_tile(g) for g in FILTERS) + picker_arrow(True) + picker_arrow(False)
            + ship_tile(drag=False) + ship_tile(drag=True) + ship_tile(drag=True,fixed=True)
            + mode_line() + mode_drop() + drop_zone() + research.parts() + research.duty_extras())
