"""Daily plan, research duty and pace pages of the task window.

Prefixes: rs is the draft of the research settings, rv its saved copy, dy the running plan and
pa the pace. Every page has fixed rows in logical pixels, so the window knows the height of
each page and glides between them.
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT/'sandbox/AutoTask')]
import AutoTaskResearch as rules  # noqa: E402
from tools.auto_task_plan_ui import (  # noqa: E402
    ACTIVE, ARROW_HEIGHT, ARROW_WIDTH, BOX_RADIO, BOX_STRIP_HEIGHT, CARD_HEIGHT, CARD_WIDTH, CELLS, DIM, EASE, GOLD, LIFTED,
    MODES, NONE, QUEUE_HEIGHT, QUEUE_LEFT, QUEUE_STEP, RAIL_CENTRE, RAIL_PAD, SCHLIEFFEN, SLOTS, STEP, TEAL, THUMB_INSET,
    TIERS, UP, VIEW_LEFT, VISIBLE, WARN as AMBER, WHITE, WIDTH, PORT_SHIPS, SHIP_CHOICES, bind, block, button, catalogue, cell_id, centered, choose,
    drop_bindings, emblem, expr, face_props, fade, frame, hook, instance, interactive, label, mode_caption, picker_height,
    pref, quoted, rect, reorder_bindings, shade, style, tween, user_write, watch)

INK = '$FontColorAlmostBlack'
WELL, BAND, PLATE = '0xDC0C2434', '0xCF102A3E', '0x99081A2D'
CLEAR = '0x01000000'
KIT = 'service_kit/'
COINS = {'gold': 'currencies/icon_gold', 'credits': 'currencies/icon_credits', 'free': 'currencies/icon_freeXP',
         'elite': 'currencies/icon_eliteXP', 'xp': 'currencies/icon_exp'}
LINE_TITLES = {k: PORT_SHIPS[row[-1]] for k, row in rules.LINES.items()}   # a line goes by its last ship
STEPS = ('线路', '配件&消耗品', '信号旗', '加成', '舰长')
STEP_TOP = 68
LAST = {k: len(row)-1 for k, row in rules.LINES.items()}
LONGEST = max(LAST.values())
FACE, FACE_STEP = 138, 141       # a line of five ships side by side
MODE_ROW, MODE_STEP = QUEUE_HEIGHT, QUEUE_HEIGHT+8
RESEARCH_ROW = 148
PACE = {'Cap': ('单日最大局数', '局', 'Capped', 1, 999, 1, 20), 'Play': ('单次游玩上限', '分钟', 'Timed', 10, 720, 10, 120),
        'Rest': ('休息时间', '分钟', None, 5, 720, 5, 30)}
PACE_ROW = 52
PHASES = ('重置', '直达', '研发', '购买', '配件', '信号旗', '加成', '舰长', '出航')


@lru_cache(maxsize=1)
def catalog():
    from tools.research_catalog import catalog as read
    return read()


def code(ship):
    return catalog()['ships'][ship].split('_')[0]


def class_icon(ship):
    return kit('ship_classes/icon_default_'+{'B': 'battleship', 'C': 'cruiser'}[code(ship)[3]])


# ---- drawing ---------------------------------------------------------------------------------
FONTS = {(13, 0): 'TextDefault13NM', (15, 0): 'TextDefaultNM', (17, 0): 'TextDefault17NM', (13, 1): 'TextDefaultBold13NM',
         (15, 1): 'TextDefaultBoldNM', (17, 1): 'TextDefaultBold17NM', (19, 1): 'TextDefaultBold19NM', (21, 1): 'TextDefaultBold21NM'}
SINK = {13: 2, 15: 2, 17: 3, 19: 3, 21: 3}   # the client draws a glyph this much above the middle of its font size


def words(value, x, y, w=None, h=None, *, size=15, bold=False, color=WHITE, align='left', right=None, lines=1, visible=None):
    """One caption. y is the top of its row when the row height h is given."""
    css = dict(position='absolute', top=y if h is None else y+(h-size)//2+SINK[size], hitTest='false', multiline=str(lines > 1).lower())
    css.update({'left': x} if right is None else {'right': right})
    if w is not None:
        css.update(width=w, textAlign=align)
    tint = quoted(color) if color.startswith('$') else color
    return block('<styleClass value="$%s"/>' % FONTS[size, int(bold)]+bind('class', tint)+bind('text', value),
                 style(**css), text=True, visible=visible)


def place(body, x=0, y=0, w=None, h=None, *, hit=False, visible=None, **css):
    css = dict(position='absolute', left=x, top=y, **({'width': w} if w is not None else {}),
               **({'height': h} if h is not None else {}), **css)
    if not hit:
        css['hitTest'] = 'false'
    return block(body, style(**css), visible=visible)


def art(path, x, y, w, h, *, visible=None, alpha=None):
    extra = {'alpha': alpha} if alpha else {}
    return place('', x, y, w, h, visible=visible, backgroundSize='fill', backgroundImage='url:../'+path, **extra)


def live_art(source, x, y, w, h, *, visible=None):
    """source is an expression for a path below gui, or an empty string."""
    return place(bind('style', f"'backgroundImage'; {source} ? 'url:../' + {source} : ''"), x, y, w, h,
                 visible=visible, backgroundSize='fill')


def kit(name):
    return KIT+name+'.png'


def glide(prop, value, duration=.20):
    """Follow a changing length. Both ends are the current value, so nothing moves when the page opens.

    The client only lays out by a tweened height or width that the style also names. It adds a tweened top to one the
    style names, so a block that glides down has none of its own."""
    return tween(value, {prop: value}, {prop: value}, duration)


def expand(when, height, body, y, *, w=WIDTH, duration=.18):
    return block(bind('style', f"'hitTest'; {when}")+tween(when, dict(height=0, alpha=0), dict(height=height, alpha=1), duration)+body,
                 style(position='absolute', left=0, top=y, width=w, height=0, overflow='hidden'))


def shift(when, by, body, duration=.18):
    return block(tween(when, dict(top=0), dict(top=by), duration)+body, style(width=WIDTH))


def control(name, w, h, body, *, enabled='!_blocked', background=CLEAR, sound='button_secondary', hover='0x294AB7CC'):
    """A reusable hit surface. Hover and press stay within its own scope."""
    body = (interactive(enabled=enabled, sound=sound)+body+shade(w, h, hover, f'rollOver && ({enabled})')
            + shade(w, h, '0x38041925', f'mouseDown && ({enabled})', duration=.06))
    return block(body, style(width=w, height=h, backgroundColor=background), cls=name)


def use(name, x, y, w, h, *, visible=None, before='', **props):
    props.setdefault('_blocked', 'false')
    return block(before+instance(name, **props), style(position='absolute', left=x, top=y, width=w, height=h), visible=visible)


def native_button(title, name, event, x, *, enabled='true', visible=None, width=139, y=0):
    props = dict(_width=quoted(f'{width}px'), _name=quoted('btn_'+name), _enabled=enabled, _label=title,
                 _dispatch=quoted(event) if not event.startswith('(') else event, _defaultFocused='false')
    return block(instance('DefaultButton', **props), style(position='absolute', left=x, top=y, width=width), visible=visible)


def heading(title, y=0, h=44, x=14):
    return words(quoted(title), x, y, h=h, size=17, bold=True)


def tick(title, event, state, y, *, note=None, blocked='false', visible=None):
    return use('AutoTaskTick', 0, y, WIDTH, 44, visible=visible, _title=quoted(title), _press=quoted(event), _on=state,
               _note=quoted(note or ''), _blocked=blocked)


def choices(rows, y, h=58):
    """Radio tiles of equal width in one row: (title, event, active, picture, note, coin)."""
    w = (WIDTH-10*(len(rows)-1))//len(rows)
    return ''.join(use(f'AutoTaskChoice{len(rows)}', i*(w+10), y, w, h, _title=quoted(title), _press=quoted(event), _active=active,
                       _image=quoted(image), _note=note or "''", _coin=quoted(coin or ''))
                   for i, (title, event, active, image, note, coin) in enumerate(rows))


def rail(prefix, x, y, h, overflow):
    """The picker's own arrows around a native scroll area. Without overflow they stay, dimmed."""
    out = ''
    for direction, action, top in (('Up', 'Prev', y), ('Down', 'Next', y+h-ARROW_HEIGHT)):
        out += block(instance('AutoTaskPool'+direction, _press=quoted(prefix+'Scroll'+action), _blocked=f'!({overflow})'),
                     style(position='absolute', left=x-ARROW_WIDTH//2, top=top, width=ARROW_WIDTH, height=ARROW_HEIGHT))
    return out+rect(6, h-2*RAIL_PAD-8, x-3, y+RAIL_PAD+4, '0x59394A52', f'!({overflow})')


# ---- draft, saved copy and derived state -----------------------------------------------------
def saved(key, default=0):
    name = 'apSection.gtxap_rs_'+key
    return f'(apSection && {name} != null ? {name} : {default})'


DEFAULTS = {'mode': 1, 'rounds': 1, 'swap': rules.SELL, 'flagbuy': 1, 'at': 3}
# Draft variable of every saved key. Switches hold true or false, everything else a number.
DRAFT = {'line': 'rsLine', 'mode': 'rsMode', 'rounds': 'rsRounds', 'swap': 'rsSwap', 'flags': 'rsFlags', 'retrain': 'rsRetrain',
         **{f'm{i}': f'rsM{i}' for i in range(1, 7)}, **{f'b{i}': f'rsB{i}' for i in range(1, 5)}}
# Keys whose meaning depends on the line: the draft variable and what the saved plan means by it.
LATER = {'start': ('rsStart', lambda k: start_of(k)), 'item': ('rsItem', lambda k: item_of(k))}
MEN = sorted({key for row in rules.CREW.values() for key in row})
SWITCH = {'agree': 'rsAgree', 'stock': 'rsStock', 'noflags': 'rsNoflags', 'flagbuy': 'rsFlagbuy', 'boostbuy': 'rsBoostbuy', 'all': 'rsAll'}


def written(key):
    """What saving stores for a key. Consent is stored only together with a reset it is needed for."""
    if key == 'agree':
        return '(rsAhead > 0 && rsAgree ? 1 : 0)'
    if key in MEN:                # the draft counts ships from the lowest one, the saved keys do not
        return each_line({k: f'rsC{row.index(key)+1}' for k, row in rules.CREW.items() if key in row})
    if key in LATER:
        return LATER[key][0]
    return f'({SWITCH[key]} ? 1 : 0)' if key in SWITCH else DRAFT[key]


def start_of(k):
    """Where the saved plan of this line begins. One from before the choice has no such key."""
    return f'({saved("start")} >= {rules.LEVELS[k][0]} && {saved("start")} < {rules.LEVELS[k][-1]} ? {saved("start")} : {rules.OLD_START[k]})'


def item_of(k):
    fit = rules.CHOICES.get(k, (0, (0,)))[1]
    return f'({any_of(f"{saved("item")} == {n}" for n in fit[1:])} ? {saved("item")} : {fit[0]})' if len(fit) > 1 else fit[0]


def man_of(k, berth):
    return saved(rules.CREW[k][berth-1]) if berth <= LAST[k] else 0


def bit(i):
    return f'rsFlags % {2 << i} >= {1 << i}'


def any_of(parts):
    return ' || '.join(f'({p})' for p in parts) or 'false'


def each_line(values):
    return choose('rsLine', values)


def ceiling(x):
    return f'(({x}) % 1 > 0 ? ({x}) - ({x}) % 1 + 1 : ({x}))'


def fields():
    data = {DRAFT[k]: saved(k, DEFAULTS.get(k, 0)) for k in DRAFT}
    data.update({v: f'{saved(k, DEFAULTS.get(k, 0))} == 1' for k, v in SWITCH.items()})
    data.update({name: choose(saved('line'), {k: of(k) for k in rules.LINES}) for name, of in LATER.values()})
    data.update({f'rsC{i}': choose(saved('line'), {k: man_of(k, i) for k in rules.LINES}) for i in range(1, LONGEST+1)})
    data.update(rsAgree=f'{saved("agree")} == 1 && !(apData && apData.research && (apData.research.done || apData.research.lost) ? true : false)',
                rsAt=f'({saved("at")} == 1 || {saved("at")} == 2 ? {saved("at")} : 3)',
                rsPage=1, rsSlot=0, rsKind=2, rsBerth=0, rsPicked=0, dyDrag=0)
    for key, (_, _, flag, low, high, _, initial) in PACE.items():
        name = 'apSection.gtxap_pace_'+key.lower()
        data['pa'+key] = f'(apSection && {name} >= {low} && {name} <= {high} ? {name} : {initial})'
        data['paEdit'+key] = 'false'
        if flag:
            data['pa'+flag] = f'apSection != null && apSection.gtxap_pace_{flag.lower()} == 1'
    out = bind('primaryEntityDH', "'apFactOwner'; CC.mods_DataComponent; 'autotask.facts'")
    out += bind('watchDH', "'apFacts'; ['apFactOwner.mods_DataComponent.evDataChanged']; "
                "apFactOwner && apFactOwner.mods_DataComponent ? apFactOwner.mods_DataComponent.data : null")
    out += bind('var', expr(data))
    out += watch('rvLine', saved('line'))
    # A running plan goes on when its settings change. Another line, a finished plan or one
    # whose record was lost starts anew and needs its own consent.
    out += watch('rsSpent', 'rsRun != null && (rsRun.done || rsRun.lost) ? true : false')
    out += watch('rsCont', 'rsRun != null && rvLine == rsLine && rsRun.line == rsLine && !rsRun.done && !rsRun.lost')
    for k in rules.LINES:
        for name, key, default in (('rsState', 'line', -2), ('rsFull', 'full', 0), ('rsXp', 'xp', 0)):
            out += watch(f'{name}{k}', f'apFacts && apFacts.{key}{k} != null ? apFacts.{key}{k} : {default}')
    out += watch('rsHere', choose('rsLine', {k: f'rsState{k}' for k in rules.LINES}, '-2'))
    out += watch('rsKnown', 'rsHere > -2 || rsHere == -3')
    out += watch('rsLast', each_line(LAST))
    out += watch('rsCycles', 'rsCont ? rsRun.cycles : 0')
    out += watch('rsOpen', f'rsCont ? rsRun.open == 1 : rsHere >= -1 && ({each_line({k: f"rsFull{k}" for k in rules.LINES})}) == 0')
    out += watch('rsAhead', 'rsKnown && rsRounds > rsCycles ? rsRounds - rsCycles - (rsOpen ? 1 : 0) : 0')
    # A better ship goes on first. Below the chosen one the line is still to be reached.
    out += watch('rsFirst', f"(rsStart > 0 ? {each_line({k: f'rsStart - {row[0]}' for k, row in rules.LEVELS.items()})} : 0)")
    out += watch('rsNow', 'rsHere > rsFirst ? rsHere : rsFirst')
    out += watch('rsFrom', 'rsAhead > 0 ? rsFirst : rsNow')
    for i in range(len(rules.SIGNALS)):
        out += watch(f'rsF{i}', bit(i))
    out += watch('rsFlagN', ' + '.join(f'(rsF{i} ? 1 : 0)' for i in range(len(rules.SIGNALS))))
    out += watch('rsModN', ' + '.join(f'(rsM{i} > 0 ? 1 : 0)' for i in range(1, 7)))
    out += watch('rsBoostN', ' + '.join(f'(rsB{i} > 0 ? 1 : 0)' for i in range(1, 5)))
    out += watch('rsBare', ' && '.join(f'rsB{i} == {rules.NO_BOOST}' for i in range(1, 5)))
    # Ships still to be sailed, with their commanders.
    berths = range(1, LONGEST+1)
    for i in berths:
        out += watch(f'rsOn{i}', f'rsLine > 0 && {i} > rsFrom && {i} <= rsLast')
        out += watch(f'rsMan{i}', f'rsC{i} > 0 && apFacts && apFacts.men ? apFacts.men[rsC{i}] : null')
        ships = each_line({k: row[i-1] if i <= LAST[k] else 0 for k, row in rules.LINES.items()})
        out += watch(f'rsShip{i}', ships)
        out += watch(f'rsTrain{i}', f'rsOn{i} && rsMan{i} != null && rsMan{i}.spec != rsShip{i}')
    out += watch('rsBerths', 'rsLast - rsFrom')
    out += watch('rsCrewN', ' + '.join(f'(rsOn{i} && rsMan{i} != null ? 1 : 0)' for i in berths))
    out += watch('rsSeat', 'rsBerth > rsFrom ? (rsBerth > rsLast ? rsLast : rsBerth) : rsFrom + 1')
    out += watch('rsSeatMan', choose('rsSeat', {i: f'rsMan{i}' for i in berths}, 'null'))
    out += watch('rsSeatShip', choose('rsSeat', {i: f'rsShip{i}' for i in berths}))
    # Costs and battles ahead.
    first, course, left, sail, reach = {}, {}, {}, {}, {}
    for k, row in rules.LINES.items():
        last = LAST[k]
        hulls = [(rules.HULLS[k][i] or (0, 0, 0))[2] for i in range(last)]
        price = [rules.SHIP_COST[k][i][1] for i in range(last)]
        needs = [ceiling(f'{rules.need(k, i)} / rsPer') for i in range(last)]
        cost = lambda i, j: f'({sum(price[j:])} + (rsStock ? 0 : {sum(hulls[i:])}))'
        course[k] = choose('rsFirst', {i: cost(i, i) for i in range(last)})
        first[k] = choose('rsNow', {i: f'(rsHere == {i} ? {cost(i, i+1)} : {cost(i, i)})' for i in range(last)})
        rest = lambda i: f'({rules.need(k, i)} > rsXp{k} ? {rules.need(k, i)} - rsXp{k} : 0)'
        sail[k] = choose('rsFirst', {i: '('+' + '.join(needs[i:])+')' for i in range(last)})
        left[k] = choose('rsNow', {i: '('+' + '.join([f'(rsHere == {i} ? {ceiling(rest(i)+" / rsPer")} : {needs[i]})', *needs[i+1:]])+')' for i in range(last)})
        reach[k] = lambda key, k=k, last=last: choose(key, {i: rules.reach(k, i) for i in range(last)})
    out += watch('rsPer', '12350 * (0.55 + '+choose('rsB2', {i+1: f for i, f in enumerate(rules.FACTORS)},
                                                  f'(rsB2 == {rules.NO_BOOST} ? 1 : 9)')+') / 9.55')
    out += watch('rsPay', f'(rsOpen ? {each_line(first)} : 0) + rsAhead * ({each_line(course)})')
    out += watch('rsWay', each_line({k: way('rsFirst') for k, way in reach.items()}))
    out += watch('rsPast', each_line({k: f'(rsHere < 0 ? 0 : {way("rsHere")} + rsXp{k})' for k, way in reach.items()}))
    out += watch('rsDirect', 'rsAhead * rsWay + (rsOpen && rsHere < rsFirst && rsWay > rsPast ? rsWay - rsPast : 0)')
    out += watch('rsSail', f'(rsOpen ? {each_line(left)} : 0) + rsAhead * ({each_line(sail)})')
    # What is still missing, in the order of the steps.
    gaps = (('rsGapLine', 'rsLine == 0', '线路'), ('rsGapStart', 'rsLine > 0 && rsStart == 0', '起点'), ('rsGapAgree', 'rsAhead > 0 && !rsAgree', '同意自动重置'),
            ('rsGapMods', 'rsModN < 6', '配件'), ('rsGapFlags', 'rsFlagN == 0 && !rsNoflags', '信号旗'),
            ('rsGapBoosts', 'rsBoostN < 4', '加成'), ('rsGapCrew', 'rsLine == 0 || rsCrewN < rsBerths', '舰长'),
            ('rsGapTrain', '!rsGapCrew && rsRetrain == 0 && ('+any_of(f'rsTrain{i}' for i in berths)+')', '重新训练方式'))
    tip = ''
    for i, (name, test, title) in enumerate(gaps):
        out += watch(name, test)
        before = any_of(g[0] for g in gaps[:i])
        tip += (' + ' if tip else '')+f"({name} ? ({before} ? '、' : '') + '{title}' : '')"
    out += watch('rsGaps', tip)
    out += watch('rsReady', "rsKnown && rsGaps == ''")
    # A consent that has been used up is no open change.
    same = [('rsAhead == 0 || ' if k == 'agree' else '')+f'{written(k)} == {saved(k, DEFAULTS.get(k, 0))}' for k in (*DRAFT, *SWITCH, *MEN)]
    same += [f"{name} == {choose('rvLine', {k: of(k) for k in rules.LINES})}" for name, of in LATER.values()]
    out += watch('rsSame', 'rvLine > 0 && !rsSpent && '+' && '.join(f'({s})' for s in same))
    for i, done in enumerate(('!rsGapLine && !rsGapStart && !rsGapAgree', '!rsGapMods', '!rsGapFlags', '!rsGapBoosts', '!rsGapCrew && !rsGapTrain'), 1):
        out += watch(f'rsDone{i}', done)
    return out+upgrade_fields()+duty_fields()+heights()


def heights():
    """Every page is laid out at fixed rows, so its height is known before it shows."""
    line = f'(rsLine == 0 ? {LINE_MODES} : {LINE_MODES+LINE_OPEN} + (rsAhead > 0 ? 44 : 0)) + 98'
    steps = {1: line, 2: f'{FIT_TOP+36} + {FIT_ROW} * rsFits + {SWAP_ROW}', 3: SIGNAL_HEIGHT, 4: BOOST_HEIGHT, 5: CREW_HEIGHT}
    out = watch('rsHeight', f'{STEP_TOP} + (rsLine == 0 && rsPage > 1 ? 170 : {choose("rsPage", steps)})')
    out += watch('dyHeight', f'dyEnd + {40+84}')
    out += watch('pvHeight', f'112 + (pvSheet ? pvSheetHeight : 0) + (pvStacked ? {QUEUE_HEIGHT+QUEUE_STEP} : {QUEUE_HEIGHT})')
    out += watch('paHeight', f'{4*64+3*2} + (apDCollect ? {BOX_STRIP_HEIGHT} : 0) + {2*PACE_ROW} + (paTimed ? {PACE_ROW} : 0)')
    return out+watch('apHeight', choose('apPage', {1: 'dyHeight', 2: 'pvHeight', 3: 'rsHeight'}, 'paHeight'))


def upgrade_fields():
    mods, out = catalog()['mods'], ''
    for slot in range(6):
        rows = {n: m for n, m in mods.items() if m['slot'] == slot}
        key = f'rsM{slot+1}'
        fallback = next(m['price'] for n, m in rows.items() if m['recommended'])
        out += watch(f'rsArt{slot+1}', choose(key, {n: quoted(m['image']) for n, m in rows.items()}, "''"))
        out += watch(f'rsPrice{slot+1}', choose(key, {n: m['price'] or fallback for n, m in rows.items()}))
        out += watch(f'rsStock{slot+1}', choose(key, {n: f'(apFacts ? apFacts.mod{n} : 0)' for n in rows}))
    # Ships of one plan draw on the same stock, in sailing order.
    for i in range(1, LONGEST+1):
        parts = []
        for slot, level in enumerate(rules.SLOT_LEVELS):
            per = {}
            for k in rules.LINES:
                levels = rules.LEVELS[k]
                start = next(j for j, v in enumerate(levels) if v >= level)
                per[k] = f'(rsM{slot+1} > 0 && rsStock{slot+1} <= {i-1} - (rsFrom > {start} ? rsFrom : {start}) ? rsPrice{slot+1} : 0)' \
                    if i <= LAST[k] and levels[i-1] >= level else 0
            parts.append(f'({each_line(per)})')
        out += watch(f'rsCost{i}', ' + '.join(parts))
    for name, field in (('rsItemArt', 'image'), ('rsItemName', 'title')):
        out += watch(name, choose('rsItem', {n: quoted(item(i)[field]) for n, i in rules.CONSUMABLES.items()}, "''"))
    return out+watch('rsFits', 'rsBerths')


def item(parameter):
    """The client's picture and name of a consumable."""
    return next(row for row in catalog()['items'].values() if row['id'] == parameter)


def duty_fields():
    """The plan page: three rows in order, and how far each one is."""
    out = watch('dyPace', 'apData && apData.duty ? apData.duty : null')
    intact = [f'pvLive{c} == {pref(f"c{c}")}' for c in CELLS]+[f'pvRow1 == {pref("first")}']
    out += watch('dyIntact', ' && '.join(intact))
    out += watch('dyDone', 'dyIntact && dyPace && dyPace.done ? dyPace.done : 0')
    out += watch('dyOver', 'dyIntact && dyPace != null && dyPace.finished == true')
    out += watch('dyMore', '!dyOver && dyDone > 0')
    out += watch('dyWork', "dyPace && dyPace.research ? dyPace.research : ''")
    out += watch('dyRest', "apRunning && dyPace && dyPace.rest ? dyPace.rest : ''")
    out += watch('dyLive', "!apRunning ? 0 : dyWork == 'prepare' || dyWork == 'battle' ? 3 : "
                 "dyDone < (pvRow1 == 1 ? pvSum1 : pvSum2) ? pvRow1 : dyDone < pvTotal ? 3 - pvRow1 : dyWork == 'wait' ? 3 : 0")
    out += watch('dySkips', 'dyIntact && dyPace && dyPace.skips ? dyPace.skips : null')
    for m in MODES:
        out += watch(f'dyPast{m}', f'dySkips && dySkips.m{m} > 0 ? dySkips.m{m} : 0')
        base = f'(pvRow1 == {m} ? 0 : pvSum{3-m})'
        out += watch(f'dyMode{m}', f'dyDone <= {base} ? 0 : dyDone - {base} > pvSum{m} ? pvSum{m} : dyDone - {base}')
        for i in range(1, VISIBLE+1):
            at, card = f'pvAt{m}_{i}', f'pvCard{m}_{i}'
            ahead = ' + '.join(f'(pvRank{m}{s} > 0 && pvRank{m}{s} < {at} ? pvQty{m}{s} : 0)' for s in SLOTS)
            count = choose(card, {cell_id(m, s): f'pvQty{m}{s}' for s in SLOTS})
            out += watch(f'dyGone{m}_{i}', f'dyMode{m} - ({ahead})')
            out += watch(f'dyOf{m}_{i}', count)
            past = choose(card, {cell_id(m, s): f'dySkips.m{m}s{SHIP_CHOICES.index(p)}' for s, p in SLOTS.items() if p in SHIP_CHOICES})
            out += watch(f'dyPast{m}_{i}', f'dySkips && ({past}) > 0 ? ({past}) : 0')
            out += watch(f'dyAt{m}_{i}', f'dyOver ? dyOf{m}_{i} - dyPast{m}_{i} : dyGone{m}_{i} <= 0 ? 0 : '
                                         f'(dyGone{m}_{i} > dyOf{m}_{i} ? dyOf{m}_{i} : dyGone{m}_{i}) - dyPast{m}_{i}')
    out += watch('dyPlace1', 'pvFirst == 1 ? 1 : 2')+watch('dyPlace2', '3 - dyPlace1')
    for m in MODES:
        out += watch(f'dyPos{m}', f'dyPlace{m} + (rsAt <= dyPlace{m} ? 1 : 0)')
    out += watch('dyPos3', 'rsAt')
    out += watch('dySpan', f'(rvLine > 0 ? {RESEARCH_ROW} : {MODE_ROW}) + 8')
    out += watch('dyEnd', f'36 + {2*MODE_STEP} + dySpan')
    for m in MODES:
        out += watch(f'dyState{m}', f"pvSum{m} == 0 ? '未安排' : dyOver || dyMode{m} >= pvSum{m} ? '已完成' : "
                     f"dyLive == {m} ? (dyRest == 'rest' ? '休息中' : dyRest == 'day' ? '今日已满' : '进行中') : "
                     f"pvLost{m} > 0 ? pvLost{m} + ' 艘不可用' : dyMode{m} > 0 ? '已中断' : '等待'")
    out += watch('dyState3', "rvLine == 0 ? '未设定' : rsRun == null ? '等待' : rsRun.done ? '已完成' : rsRun.lost ? '需重新保存' : "
                 "rsRun.missing.length > 0 ? '未设置完成' : dyPace && dyPace.problem ? dyPace.problem : "
                 "dyLive == 3 ? (dyRest == 'rest' ? '休息中' : dyRest == 'day' ? '今日已满' : '进行中') : "
                 "!apRunning && (rsRun.cycles > 0 || dyPace && dyPace.battles > 0) ? '已中断' : '等待'")
    for k in (1, 2, 3):
        out += watch(f'dyTint{k}', f"dyState{k} == '已完成' || dyState{k} == '进行中' ? '{TEAL}' : "
                     f"dyState{k} == '等待' || dyState{k} == '未安排' || dyState{k} == '未设定' ? '{DIM}' : '{AMBER}'")
    return out


# ---- events ----------------------------------------------------------------------------------
def events():
    out = ''.join(hook(f'apPage{n}', dict(apPage=n, pvDrag=0, dyDrag=0, rsSlot=0, pvEditing='false')) for n in (1, 2, 3, 4))
    out += ''.join(hook(f'rsStep{n}', dict(rsPage=n, rsSlot=0)) for n in range(1, 6))
    out += hook('rsNext', dict(rsPage='rsPage < 5 ? rsPage + 1 : 5', rsSlot=0))
    barred = {k: [i for i in row] for k, row in rules.USELESS_SIGNALS.items()}
    for k in rules.LINES:
        keep = f'rsRun != null && rvLine == {k} && rsRun.line == {k} && !rsRun.done && !rsRun.lost'
        fresh = {'rsLine': k, 'rsStart': f'rsLine == {k} ? rsStart : {keep} ? {start_of(k)} : 0',
                 'rsItem': f'rsLine == {k} ? rsItem : {keep} ? {item_of(k)} : {rules.CHOICES.get(k, (0, (0,)))[1][0]}', 'rsSlot': 0, 'rsBerth': f'rsLine == {k} ? rsBerth : 0', 'rsAll': f'rsLine == {k} && rsAll',
                 'rsRounds': f'rsLine == {k} ? rsRounds : {keep} ? rsRun.rounds : 1',
                 'rsAgree': f'rsLine == {k} ? rsAgree : {keep} && {saved("agree")} == 1',
                 'rsFlags': 'rsFlags'+''.join(f' - (rsF{i} ? {1 << i} : 0)' for i in barred[k])}
        fresh.update({f'rsC{i}': f'rsLine == {k} ? rsC{i} : {keep} ? {man_of(k, i)} : 0' for i in range(1, LONGEST+1)})
        for slot in range(6):
            wrong = [n for n, row in rules.MODS.items() if row[0] == slot and not rules.serves(row, k)]
            if wrong:
                fresh[f'rsM{slot+1}'] = f'{any_of(f"rsM{slot+1} == {n}" for n in wrong)} ? 0 : rsM{slot+1}'
        out += hook(f'rsLine{k}', fresh)
        for i, level in enumerate(rules.LEVELS[k][:-1]):
            out += hook(f'rsStart{k}_{i}', dict(rsStart=level))
    out += hook('rsFewer', dict(rsRounds='rsRounds > rsCycles + 1 ? rsRounds - 1 : rsRounds'))
    out += hook('rsMore', dict(rsRounds='rsRounds < 5 ? rsRounds + 1 : 5'))
    for event, name in (('rsTglAgree', 'rsAgree'), ('rsTglStock', 'rsStock'), ('rsTglFlagbuy', 'rsFlagbuy'), ('rsTglBoostbuy', 'rsBoostbuy')):
        out += hook(event, {name: '!'+name})
    for event, name, values in (('rsMode', 'rsMode', (1, 2)), ('rsSwap', 'rsSwap', (rules.SELL, rules.DISMOUNT)),
                                ('rsRetrain', 'rsRetrain', (rules.FREE, rules.GOLD, rules.ELITE)), ('rsKind', 'rsKind', (1, 2, 3, 4)),
                                ('rsBerth', 'rsBerth', range(1, LONGEST+1))):
        for value in values:
            out += hook(f'{event}{value}', {name: value})
    for slot in range(1, 8):
        out += hook(f'rsSlot{slot}', dict(rsSlot=f'rsSlot == {slot} ? 0 : {slot}'))
    for number in rules.CONSUMABLES:
        out += hook(f'rsItem{number}', dict(rsItem=number, rsSlot=0))
    for number, row in rules.MODS.items():
        out += hook(f'rsMod{number}', {f'rsM{row[0]+1}': number, 'rsSlot': 0})
    out += hook('rsAdvise', {**{f'rsM{i+1}': n for i, n in enumerate(rules.RECOMMENDED)}, 'rsSlot': 0})
    for i in range(len(rules.SIGNALS)):
        useless = any_of(f'rsLine == {k}' for k, row in rules.USELESS_SIGNALS.items() if i in row)
        out += hook(f'rsFlag{i}', dict(rsFlags=f'rsF{i} ? rsFlags - {1 << i} : rsFlagN < 8 && !({useless}) ? rsFlags + {1 << i} : rsFlags',
                                       rsNoflags='false'))
    out += hook('rsNoFlags', dict(rsFlags=0, rsNoflags='!rsNoflags'))+hook('rsDropFlags', dict(rsFlags=0))
    for level in (1, 2, 3, 4, 5, rules.NO_BOOST):
        out += hook(f'rsLevel{level}', {f'rsB{i}': f'rsKind == {i} ? {level} : rsB{i}' for i in range(1, 5)})
    out += hook('rsNoBoost', {f'rsB{i}': f'rsBare ? 0 : {rules.NO_BOOST}' for i in range(1, 5)})
    out += hook('rsDropBoost', {f'rsB{i}': 0 for i in range(1, 5)})
    best = {f'rsB{i}': ''.join(f'apFacts.boost{i}{j} > 0 ? {j} : ' for j in (5, 4, 3, 2, 1))+f'rsB{i}' for i in range(1, 5)}
    out += hook('rsBestBoost', {k: f'apFacts == null ? {k} : {v}' for k, v in best.items()})
    # Consent ends with its plan, also while the window is open.
    out += bind('catch', "'rsSpent' + varChanged; {rsAgree: !rsSpent && rsAgree}")
    # The list reports which commander was clicked. The choice itself belongs to the open berth.
    out += bind('catch', "'rsPick'; null; 'rsAssign'")
    out += hook('rsAssign', {f'rsC{i}': f'rsPicked > 0 && (rsAll ? rsOn{i} : rsSeat == {i}) ? rsPicked : rsC{i}' for i in range(1, LONGEST+1)})
    current = choose('rsSeat', {i: f'rsC{i}' for i in range(1, LONGEST+1)})
    out += hook('rsEveryone', dict({f'rsC{i}': f'!rsAll && rsOn{i} ? {current} : rsC{i}' for i in range(1, LONGEST+1)}, rsAll='!rsAll'))
    return out+save_events()+duty_events()+pace_events()


def save_events():
    """Written only when nothing is missing. The stamp names one plan, and with it one set of rounds."""
    out, gate = '', 'rsReady'
    for key in rules.KEYS:
        value = (f'rsCont ? {saved("stamp")} : apData && apData.minute ? apData.minute : 0' if key == 'stamp'
                 else 'rsAt' if key == 'at' else written(key))
        out += user_write('rsSave', 'gtxap_rs_'+key, value, gate)
    # Taking the part out of the plan keeps the draft, so one click saves it anew.
    return out+user_write('rsRemove', 'gtxap_rs_line', '0')+hook('rsRemove', dict(rsAgree='false'))


def duty_events():
    out = ''
    for m in MODES:
        out += bind('dispatch', f"'dyOpen{m}'; 'pvOpen{m}'; {{}}; {NONE}")+hook(f'dyOpen{m}', dict(apPage=2))
    out += hook('dyOpen3', dict(apPage=3, rsSlot=0))+hook('dyCard', dict(apPage=2))
    for origin in (1, 2, 3):
        out += hook(f'dyLift{origin}', dict(dyDrag=origin))+hook(f'dyEnd{origin}', dict(dyDrag=f'dyDrag == {origin} ? 0 : dyDrag'))
        for target in (1, 2, 3):
            if target == origin:
                continue
            a, b = f'dyPos{origin}', f'dyPos{target}'
            new = {k: b if k == origin else f'({a} < dyPos{k} && dyPos{k} <= {b} ? dyPos{k} - 1 : {b} <= dyPos{k} && dyPos{k} < {a} ? dyPos{k} + 1 : dyPos{k})'
                   for k in (1, 2, 3)}
            event = f'dyMove{origin}To{target}'
            out += hook(event, dict(rsAt=new[3], pvOrder=f'{new[1]} < {new[2]} ? 123 : 213', dyDrag=0))
            out += bind('dispatch', f"'{event}'; 'dyKeep'; {{}}; {NONE}; 0")
    # The order is no draft. Only an older single-ship task has to wait for its first save.
    out += user_write('dyKeep', 'gtxap_plan_order', 'pvOrder')+user_write('dyKeep', 'gtxap_rs_at', 'rsAt')
    out += user_write('dyKeep', 'gtxap_plan_first', 'pvRow1', 'apSection && apSection.gtxap_plan_first != null')
    out += user_write('apRestart', 'gtxap_restart', '(apSection && apSection.gtxap_restart > 0 ? apSection.gtxap_restart : 0) % 1000000 + 1')
    return out+bind('dispatch', f"'apRestart'; 'apStart'; {{}}; {NONE}")


def pace_events():
    out = ''
    for key, (_, _, flag, low, high, by, _) in PACE.items():
        name = 'pa'+key
        value = f'({name} >= {low} ? ({name} <= {high} ? Number({name}) : {high}) : {low})'
        out += hook(f'paLess{key}', {name: f'{value} - {by} > {low} ? {value} - {by} : {low}', 'paEdit'+key: 'false', 'pvJustSaved': 'false'})
        out += hook(f'paMore{key}', {name: f'{value} + {by} < {high} ? {value} + {by} : {high}', 'paEdit'+key: 'false', 'pvJustSaved': 'false'})
        for event in ('apSave', 'apStart'):
            out += user_write(event, 'gtxap_pace_'+key.lower(), value)
            if flag:
                out += user_write(event, 'gtxap_pace_'+flag.lower(), f'pa{flag} ? 1 : 0')
        if flag:
            out += hook('paTgl'+flag, {'pa'+flag: '!pa'+flag, 'pvJustSaved': 'false'})
    return out


# ---- reusable parts --------------------------------------------------------------------------
def small_face():
    """A line ship, drawn from the client's own pictures without needing its entity."""
    w, h = FACE, 60
    body = rect(w, h, 0, 0, '0xFF0B2031')
    body += place(bind('style', "'backgroundImage'; 'url:../nation_flags/small/flag_' + _flag + '.png'"), 0, -5, 112, 69,
                  backgroundSize='fill', alpha='0.86')
    body += rect(w, 28, 0, 32, '0xA6051220')+rect(w, 1, 0, 0, '0x4474ABBB')+rect(38, 25, 0, 3, '0x90061624')
    body += words('_tier', 7, 5, size=17, bold=True)
    body += place(bind('style', "'backgroundImage'; 'url:../ship_bars/' + _hull + '_h.png'"), 46, 7, 83, 16, backgroundSize='fill')
    body += words('_title', 0, 36, size=15, bold=True, right=8)
    body += block(fade('_tick', .16)+art(kit('icons/icon_status_check'), 0, 0, 16, 20), style(position='absolute', right=7, top=4, width=16, height=20,
                                                                                         hitTest='false'))
    body += frame(w, h, '0xE7AFFFE8', '_mark')
    return block(tween('_dim', dict(alpha=1), dict(alpha=.5), .16)+body, style(width=w, height=h, overflow='hidden', hitTest='false'), cls='AutoTaskSmallFace')


def small_props(k, i, **state):
    ship = rules.LINES[k][i]
    return {**dict(_title=quoted(PORT_SHIPS[ship]), _tier=quoted(TIERS[rules.LEVELS[k][i]]), _hull=quoted(code(ship)),
                   _flag=quoted(rules.NATIONS[k]), _dim='false', _tick='false', _mark='false'), **{'_'+a: b for a, b in state.items()}}


def start_frame():
    """The ship every round begins with: a golden frame with a halo and heavy corners, never dimmed with its card."""
    w, h = FACE, 60
    ring = lambda d, n, color: (rect(w+2*d, n, -d, -d, color)+rect(w+2*d, n, -d, h+d-n, color)
                                + rect(n, h+2*(d-n), -d, n-d, color)+rect(n, h+2*(d-n), w+d-n, n-d, color))
    body = ring(5, 1, '0x1EFFC55A')+ring(4, 1, '0x3CFFC55A')+ring(3, 1, '0x66FFC55A')+ring(2, 2, '0xFFFFC55A')
    body += ''.join(rect(w, 4, 0, y, color) for y, color in ((h-4, '0x59FFC55A'), (h-8, '0x38FFC55A'), (h-12, '0x1EFFC55A')))
    for x in (-3, w-13):
        body += rect(16, 3, x, -3, '0xFFFFE3A6')+rect(16, 3, x, h, '0xFFFFE3A6')
    for x in (-3, w):
        body += rect(3, 11, x, 0, '0xFFFFE3A6')+rect(3, 11, x, h-11, '0xFFFFE3A6')
    return block(fade('_active', .16)+body, style(position='absolute', width=w, height=h, hitTest='false'))


def parts():
    """Every class the pages instantiate."""
    out = small_face()+control('AutoTaskStart', FACE, 60, frame(FACE, 60, '0xB0AFFFE8', 'rollOver && !_active')+start_frame())
    out += control('AutoTaskLink', 92, 30, words('_title', 0, 0, 92, 30, color=f"rollOver && !_blocked ? '{WHITE}' : '$FontColorBlueish'", align='center')
                   + bind('alpha', '_blocked ? 0.45 : 1'), hover='0x1F4AB7CC')
    row = interactive(sound='check_box')+shade(WIDTH, 44, '0x201CA8A2', 'rollOver && !_blocked')+bind('alpha', '_blocked ? 0.45 : 1')
    row += place(instance('CheckBox', _isChecked='_on'), 14, 12, 20, 20)
    row += words('_title', 46, 0, h=44, size=17, bold=True)+words('_note', 0, 0, h=44, color=AMBER, right=16)
    out += block(row, style(width=WIDTH, height=44, backgroundColor=BAND), cls='AutoTaskTick')
    switch = words('_title', 0, 0, 86, 30, align='right')+live_art('_coin', 90, 5, 20, 20)
    out += control('AutoTaskSwitch', 152, 30, switch+place(instance('SwitchView', _state='_state'), 114, 5, 36, 20), hover='0x1F4AB7CC', sound='check_box')
    for n, h in ((2, 58), (3, 52)):
        w, x = (WIDTH-10*(n-1))//n, 14 if n == 3 else 18
        body = rect(w, 1, 0, 0, '0x527EAFBD')+shade(w, h, '0xCF1C555B', '_active')+shade(w, 2, ACTIVE, '_active', y=h-2)
        edge = {'left': 12} if n == 3 else {'right': 16}
        for layer, motion in zip(BOX_RADIO, ('', tween('rollOver && !_active', dict(alpha=0), dict(alpha=.7), .18), fade('_active', .10))):
            body += block(motion, style(position='absolute', top=(h-25)//2, width=25, height=25, hitTest='false', backgroundSize='fill',
                                        backgroundImage='url:../'+kit('buttons/radio_button/'+layer), **edge))
        if n == 2:
            body += live_art('_image', 16, (h-40)//2, 40, 40)
        body += words('_title', 68 if n == 2 else 44, 0, h=h, size=17 if n == 2 else 15, bold=True)
        if n == 3:
            body += words('_note', 0, 0, h=h, color=DIM, right=40)+place(bind('style', "'backgroundImage'; _coin ? 'url:../' + _coin : ''"),
                                                                       w-34, (h-22)//2, 22, 22, backgroundSize='fill')
        out += control(f'AutoTaskChoice{n}', w, h, body, background=BAND)
    w, h = 180, 56
    body = rect(w, 1, 0, 0, '0x527EAFBD')+shade(w, h, '0xBD18525B', '_active')+shade(w, 2, ACTIVE, '_active', y=h-2)
    body += words('_number', 12, 9, size=17, bold=True, color=DIM)+words('_title', 30, 9, size=17, bold=True)
    body += words('_note', 30, 33, size=13, color=f"_done ? '{TEAL}' : '{DIM}'")
    body += block(fade('_done', .16)+art(kit('icons/icon_status_check'), 0, 0, 16, 20), style(position='absolute', right=10, top=8, width=16, height=20, hitTest='false'))
    out += control('AutoTaskStep', w, h, body, background='0xDA0D263A')
    w, h = 864, 76
    body = rect(w, 1, 0, 0, '0x527EAFBD')+shade(w, h, '0xCF1C555B', '_active')+rect(3, 42, 8, 17, ACTIVE)
    body += words('_title', 18, 19, size=17, bold=True)+words('_note', 18, 45, color='_tint')+frame(w, h, '0xFF7FD6C9', '_active')
    out += control('AutoTaskLineRow', w, h, body, background='0xDA0D263A')
    return out+upgrade_parts()+signal_parts()+boost_parts()+crew_parts()+duty_parts()


# ---- research: step heads and the line -------------------------------------------------------
LINE_LIST = 2*84-8+2*RAIL_PAD
LINE_FACTS = LINE_LIST+8
LINE_MODES = LINE_FACTS          # without a line the mode follows the list directly
LINE_OPEN = 46+8+44+48           # facts, then the top hull and the rounds
ITEM_ROW = 96
FIT_TOP, FIT_ROW, SWAP_ROW = 210+ITEM_ROW+10, 35, 6+40+58
SIGNAL_WELL, SIGNAL_ROW = 420, 46
SIGNAL_HEIGHT = SIGNAL_WELL+10+44
BOOST_WELL = 446
BOOST_HEIGHT = BOOST_WELL+10+44
MAN_ROW = 90
CREW_LIST = 3*MAN_ROW-6+2*RAIL_PAD
CREW_WELL = 40+CREW_LIST+4
CREW_HEIGHT = CREW_WELL+8+44+36+52


def research_page():
    notes = (f"rsLine == 0 ? '—' : {choose('rsLine', {k: quoted(v) for k, v in LINE_TITLES.items()}, chr(39)*2)} + "
             "(rsMode == 2 ? ' · 联合' : ' · 非对称')",
             "rsModN + ' / 6'", "rsNoflags ? '不携带' : rsFlagN + ' / 8'", "rsBare ? '不携带' : rsBoostN + ' / 4'",
             "rsLine == 0 ? '—' : rsCrewN + ' / ' + rsBerths")
    body = ''
    for i, (title, note) in enumerate(zip(STEPS, notes), 1):
        body += use('AutoTaskStep', (i-1)*186, 0, 180, 56, _title=quoted(title), _number=quoted(i), _note=note, _press=quoted(f'rsStep{i}'),
                    _active=f'rsPage == {i}', _done=f'rsDone{i}')
    for i, draw in enumerate((line_step, upgrade_step, signal_step, boost_step, crew_step), 1):
        when = f'rsPage == {i}' if i == 1 else f'rsPage == {i} && rsLine > 0'
        body += block(bind('style', f"'hitTest'; {when}")+tween(when, dict(alpha=0, left=10), dict(alpha=1, left=0), .15)+draw(),
                      style(position='absolute', top=STEP_TOP, width=WIDTH), visible=when)
    return body+place(words("'请先选择线路'", 0, 0, WIDTH, 170, size=17, color=DIM, align='center'), 0, STEP_TOP, WIDTH, 170,
                      visible='rsLine == 0 && rsPage > 1', backgroundColor=PLATE)


def fact(title, icon, value, visible=None):
    body = words(quoted(title), 14, 0, h=46, color=DIM)+art(kit(COINS[icon]), 88, 12, 22, 22)+words(value, 116, 0, h=46, size=17, bold=True)
    if icon != 'xp':
        body += rect(1, 26, 307, 10, '0x386F98A8')
    return block(body, style(width=308, height=46, hitTest='false'), visible=visible)


def line_step():
    view = ''
    for k, row in rules.LINES.items():
        here = f'rsState{k}'
        tiers = choose(here, {i: quoted('当前 '+TIERS[level]+' 级') for i, level in enumerate(rules.LEVELS[k])}, "''")
        text = f"{here} == -3 ? '需重置' : {here} == -1 ? '未开始' : {tiers}"
        tint = f"{here} == -3 ? '{AMBER}' : {here} == -1 ? '{DIM}' : '{TEAL}'"
        faces = ''
        for i in range(len(row)):
            x = 150+FACE_STEP*i
            state = dict(dim=f'{here} > {i} || rsLine == {k} && {i} < rsFirst', tick=f'{here} > {i}', mark=f'{here} == {i}')
            faces += block(instance('AutoTaskSmallFace', **small_props(k, i, **state)),
                           style(position='absolute', left=x, top=8, width=FACE, height=60, hitTest='false'))
            if i < LAST[k]:
                faces += use('AutoTaskStart', x, 8, FACE, 60, visible=f'rsLine == {k}', _press=quoted(f'rsStart{k}_{i}'),
                             _active=f'rsStart == {rules.LEVELS[k][i]}')
        tile = block(instance('AutoTaskLineRow', _title=quoted(LINE_TITLES[k]), _note=text, _tint=tint, _active=f'rsLine == {k}',
                              _press=quoted(f'rsLine{k}'), _blocked='false'), style(width=864, height=76))
        view += block(tile+faces, style(width=864, height=76, marginBottom=8 if k < len(rules.LINES) else 0))
    many = 'true' if len(rules.LINES) > 2 else 'false'
    area = block('<styleClass value="$DefaultScrollBar"/>'+bind('scrollController', "'rsLines'; 84; 1")+block(view, style(width=864, flow='vertical')),
                 style(position='absolute', left=VIEW_LEFT, top=RAIL_PAD, width=RAIL_CENTRE+THUMB_INSET-VIEW_LEFT, height=LINE_LIST-2*RAIL_PAD,
                       backgroundColor=CLEAR))
    body = place(area+rail('rsLines', RAIL_CENTRE, 0, LINE_LIST, many), 0, 0, WIDTH, LINE_LIST, hit=True, backgroundColor=WELL)
    facts = (fact('直达起点', 'free', 'format(rsDirect, -1)', 'rsStart > 0 && rsDirect > 0')+fact('银币花费', 'credits', "rsStart > 0 ? format(rsPay, -1) : '—'")
             + fact('预计局数', 'xp', "rsStart > 0 ? '约 ' + rsSail : '—'"))
    count = heading('重置次数', 0, 48)
    for name, x, plus, test, event in (('rs_fewer', 780, 'false', 'rsRounds > rsCycles + 1', 'rsFewer'), ('rs_more', 880, 'true', 'rsRounds < 5', 'rsMore')):
        count += block(instance('AutoTaskCountKey', _name=quoted('btn_'+name), _plus=plus, _enabled=test, _stepEvent=quoted(event)),
                       style(position='absolute', left=x-8, top=8, width=32, height=32))
    count += rect(68, 32, 804, 8, '0x8004111B')+rect(68, 1, 804, 8, '0x8AD7E7F1')+rect(68, 1, 804, 39, '0x8AD7E7F1')
    count += words('rsRounds', 804, 8, 68, 32, size=17, align='center')
    fold = tween('rsLine > 0', dict(alpha=0), dict(alpha=1), .18)+bind('style', "'hitTest'; rsLine > 0")
    fold += place(facts, 0, 0, WIDTH, 46, flow='horizontal', backgroundColor=PLATE)
    fold += tick('购买完全体', 'rsTglStock', '!rsStock', 54)+place(count, 0, 98, WIDTH, 48, hit=True, backgroundColor=BAND)
    body += block(fold, style(position='absolute', top=LINE_FACTS, width=WIDTH, height=LINE_OPEN), visible='rsLine > 0')
    body += expand('rsLine > 0 && rsAhead > 0', 44, tick('同意自动重置', 'rsTglAgree', 'rsAgree', 0, note='不可撤销', blocked='rsAhead == 0'), LINE_FACTS+LINE_OPEN)
    modes = heading('选择战斗模式', 0, 40)+choices([(title, f'rsMode{m}', f'rsMode == {m}', kit(f'battle_types/{asset}_big'), None, None)
                                              for m, (title, asset) in MODES.items()], 40)
    return body+place(shift('rsLine > 0', LINE_OPEN, shift('rsLine > 0 && rsAhead > 0', 44, place(modes, 0, 0, WIDTH, 98, hit=True))),
                      0, LINE_MODES, WIDTH, 98, hit=True)


# ---- research: upgrades ----------------------------------------------------------------------
def upgrade_parts():
    """A slot of the client's equipment row, and one entry of its list."""
    field = place(live_art('_image', 2, 2, 60, 60)+art(kit('icons/icon_recommended'), 46, 46, 16, 16, visible='_advised')
                  + frame(64, 64, ACTIVE, '_open'), 38, 0, 64, 64, backgroundSize='fill')
    empty = place('', 38, 0, 64, 64, backgroundSize='fill', backgroundImage='url:../'+kit('frames/64px_empty_field'))
    full = place(fade("_image != ''", .12), 38, 0, 64, 64, backgroundSize='fill', backgroundImage='url:../'+kit('frames/64px_not_empty_field'))
    slot = interactive()+empty+full+field+place(shade(64, 64, '0x294AB7CC', 'rollOver'), 38, 0, 64, 64)
    slot += words('_title', 0, 68, 140, size=13, color='$FontColorBlueish', align='center')
    out = block(slot, style(width=140, height=86, backgroundColor=CLEAR), cls='AutoTaskSlot')
    w, h = 400, 48
    body = rect(w, 1, 0, 0, '0x33A0BEC6')+shade(w, h, '0x8C2C7874', '_active')
    body += live_art('_image', 6, 2, 44, 44)+art(kit('icons/icon_recommended'), 36, 32, 16, 16, visible='_advised')
    body += words('_title', 60, 0, h=h, bold=True)
    body += words('_note', 0, 0, h=h, color='_tint', right=36)
    body += place(bind('style', "'backgroundImage'; _coin ? 'url:../' + _coin : ''"), w-32, (h-20)//2, 20, 20, backgroundSize='fill')
    return out+control('AutoTaskUpgrade', w, h, body+bind('alpha', '_blocked ? 0.42 : 1'))


def short(text):
    for old, new in (('由口径160毫米以上的火炮或由高爆炸弹造成起火的几率', '大口径起火几率'), ('由口径160毫米及以下的火炮或由高爆火箭弹造成起火的几率', '小口径起火几率'),
                     ('“鱼雷与辅助武器协调”消耗品的准备和冷却时间', '协调消耗品冷却时间'), ('战舰消耗品的准备和冷却时间', '消耗品冷却时间'),
                     ('水听器消耗品的冷却时间', '水听器冷却时间'), ('被敌方炮弹攻击的误差', '敌方炮弹误差')):
        text = text.replace(old, new)
    return text


def effect_text(rows, most):
    out = ''
    for name, value, _ in rows:
        piece = f'{short(name)} {value}'
        if out and len(out)+len(piece) > most:
            break
        out += ('，' if out else '')+piece
    return out


def menu(number, x, items, y):
    """The list under an open slot, which stands at x."""
    when = f'rsSlot == {number}'
    return block(bind('style', f"'hitTest'; {when}")+tween(when, dict(alpha=0, top=y-12), dict(alpha=1, top=y), .14)
                 + block(items, style(width=400, flow='vertical', marginLeft=4, marginTop=4, marginBottom=4)),
                 style(position='absolute', left=min(max(0, x+70-204), WIDTH-408), width=408, backgroundColor='0xFA1D3239'), visible=when)


def upgrade_step():
    data, body = catalog(), ''
    body += rect(WIDTH, 104, 0, 0, '0xE63C4348')+rect(WIDTH, 106+ITEM_ROW, 0, 104, '0xA0465056')+rect(WIDTH, 1, 0, 104, '0x80A0ACB2')
    menus = ''
    for k, last in LAST.items():
        ship = rules.LINES[k][last-1]
        body += art(f'ships_silhouettes/{code(ship)}.png', 367, 12, 190, 50, visible=f'rsLine == {k}')
        title = quoted(TIERS[rules.LEVELS[k][last-1]]+' '+PORT_SHIPS[ship])
        body += place(centered(art_inline(class_icon(ship), 27, 22)+label(title, 'TextDefaultBold19NM'), WIDTH, 30),
                      0, 66, WIDTH, 30, visible=f'rsLine == {k}')
        # Every consumable aboard. As in the client, only one that can be changed stands in a frame.
        pack, line = data['packs'][ship], ''
        for i, names in enumerate(pack):
            x = WIDTH//2-70*len(pack)+140*i
            if len(names) > 1:
                line += use('AutoTaskSlot', x, 0, 140, 86, _image='rsItemArt', _title='rsItemName', _advised='false', _open='rsSlot == 7', _press=quoted('rsSlot7'))
                menus += menu(7, x, ''.join(block(instance('AutoTaskUpgrade', _image=quoted(row['image']), _title=quoted(row['title']), _note="''", _coin="''",
                                                           _tint=quoted(WHITE), _advised='false', _active=f'rsItem == {n}', _press=quoted(f'rsItem{n}'), _blocked='false'),
                                                  style(width=400, height=48)) for n in rules.CHOICES[k][1] for row in [item(rules.CONSUMABLES[n])]), 114+ITEM_ROW+66)
            else:
                row = data['items'][names[0]]
                line += place(art(row['image'], 40, 2, 60, 60)+words(quoted(row['title']), 0, 68, 140, size=13, color='$FontColorBlueish', align='center'), x, 0, 140, 86)
        body += place(line, 0, 114+ITEM_ROW, WIDTH, 86, hit=True, visible=f'rsLine == {k}')
    body += frame(WIDTH, 210+ITEM_ROW, '0xB48D989D', 'true', line=1)
    body += use('AutoTaskLink', WIDTH-100, 68, 92, 30, _title=quoted('安装推荐'), _press=quoted('rsAdvise'))
    for slot in range(6):
        key = f'rsM{slot+1}'
        rows = {n: m for n, m in data['mods'].items() if m['slot'] == slot}
        advised = next(n for n, m in rows.items() if m['recommended'])
        body += use('AutoTaskSlot', 42+140*slot, 114, 140, 86, _image=f'rsArt{slot+1}', _title=choose(key, {n: quoted(m['title']) for n, m in rows.items()}, "''"),
                    _advised=f'{key} == {advised}', _open=f'rsSlot == {slot+1}', _press=quoted(f'rsSlot{slot+1}'))
        items = ''
        for n, m in rows.items():
            stock = f'(apFacts ? apFacts.mod{n} : 0)'
            note = f"{stock} > 0 ? '库存 ' + {stock} : "+("'兵工厂'" if m['armory'] else quoted(f"{m['price']:,}".replace(',', ' ')))
            coin = "''" if m['armory'] else f"{stock} > 0 ? '' : '{kit(COINS['credits'])}'"
            items += block(instance('AutoTaskUpgrade', _image=quoted(m['image']), _title=quoted(m['title']),
                                    _note=note, _coin=coin, _tint=f"{stock} > 0 ? '{TEAL}' : '{DIM if m['armory'] else WHITE}'", _advised=str(m['recommended']).lower(),
                                    _active=f'{key} == {n}', _press=quoted(f'rsMod{n}'), _blocked=f'{stock} <= 0' if m['armory'] else 'false'),
                           style(width=400, height=48), visible=any_of(f'rsLine == {k}' for k in m['line']) if m['line'] else None)
        menus += menu(slot+1, 42+140*slot, items, 180)
    rows = ''
    for i in range(1, LONGEST+1):
        for k in rules.LINES:
            if i > LAST[k]:
                continue
            ship, level = rules.LINES[k][i-1], rules.LEVELS[k][i-1]
            row = rect(WIDTH-28, 1, 14, 0, '0x4978AEBD')+art(f'ship_bars/{code(ship)}_h.png', 14, 8, 104, 20)
            row += words(quoted(TIERS[level]), 130, 0, 30, FIT_ROW, size=15, color=DIM)+words(quoted(PORT_SHIPS[ship]), 162, 0, h=FIT_ROW, bold=True)
            for slot, first in enumerate(rules.SLOT_LEVELS):
                if level >= first:
                    row += frame_box(330+50*slot, 2, 31)+live_art(f'rsArt{slot+1}', 330+50*slot, 2, 31, 31)
            if k in rules.CHOICES:
                row += frame_box(654, 2, 31)+live_art('rsItemArt', 654, 2, 31, 31)
            row += words(f'format(rsCost{i}, -1)', 0, 0, h=FIT_ROW, right=42, visible=f'rsCost{i} > 0')
            row += art(kit(COINS['credits']), WIDTH-36, 8, 20, 20, visible=f'rsCost{i} > 0')
            rows += block(row, style(width=WIDTH, height=FIT_ROW, hitTest='false'), visible=f'rsLine == {k} && rsOn{i}')
    body += block(glide('height', f'36 + {FIT_ROW} * rsFits')+heading('配件预设', 0, 36)+place(rows, 0, 36, WIDTH, flow='vertical'),
                  style(position='absolute', top=FIT_TOP, width=WIDTH, height=36+FIT_ROW, backgroundColor=WELL, hitTest='false'))
    swap = heading('中途更换配件', 0, 40)+choices([('使用银币', f'rsSwap{rules.SELL}', f'rsSwap == {rules.SELL}', kit(COINS['credits']), None, None),
                                               ('使用达布隆', f'rsSwap{rules.DISMOUNT}', f'rsSwap == {rules.DISMOUNT}', kit(COINS['gold']), None, None)], 40)
    body += block(glide('top', f'{FIT_TOP+36+6} + {FIT_ROW} * rsFits')+swap, style(position='absolute', width=WIDTH, height=98))
    return body+menus


def art_inline(path, w, h):
    return block('', style(width=w, height=h, marginRight=6, backgroundSize='fill', backgroundImage='url:../'+path, hitTest='false'))


def frame_box(x, y, side):
    return place(rect(side, 1, 0, 0, '0x4D8CAAB4')+rect(side, 1, 0, side-1, '0x4D8CAAB4')+rect(1, side-2, 0, 1, '0x4D8CAAB4')
                 + rect(1, side-2, side-1, 1, '0x4D8CAAB4'), x, y, side, side)


# ---- research: signals -----------------------------------------------------------------------
def signal_parts():
    body = shade(64, 64, '0x1CFFC55A', '_active')+place(bind('alpha', '_barred ? 0.2 : 1')+live_art('_image', 2, 2, 60, 60)
                                                     + rect(34, 18, 28, 44, '0xDB282C30')+words('_count', 28, 44, 32, 18, size=13, bold=True, align='right'), 0, 0, 64, 64)
    body += art(kit('icons/icon_useless_big'), 16, 16, 32, 32, visible='_barred')+frame(64, 64, '0xFFFFC55A', '_active', line=1)
    return control('AutoTaskFlag', 64, 64, body)


def signal_step():
    left = heading('信号旗', 0)+words("rsFlagN + ' / 8'", 84, 0, h=44, size=17)
    left += use('AutoTaskLink', 346, 7, 92, 30, _title=quoted('拆卸全部'), _press=quoted('rsDropFlags'), _blocked='rsFlagN == 0')
    left += use('AutoTaskSwitch', 446, 7, 152, 30, _title=quoted('自动购买'), _press=quoted('rsTglFlagbuy'), _state='rsFlagbuy', _coin="''")
    rows = ''
    for i, flag in enumerate(catalog()['flags']):
        column, line = (i % 6, i//6) if i < 12 else (i-10, 2)
        barred = any_of(f'rsLine == {k}' for k in flag['bars'])
        left += use('AutoTaskFlag', 14+97*column+16, 74+112*line, 64, 64, _image=quoted(flag['image']), _active=f'rsF{i}', _barred=barred, _blocked=barred,
                    _count=f"apFacts ? apFacts.flag{i} : ''", _press=quoted(f'rsFlag{i}'))
        text = tween(f'rsF{i}', dict(alpha=0, left=-6), dict(alpha=1, left=0), .15)+rect(274, 1, 14, 0, '0x4978AEBD')
        effect = effect_text(flag['effects'], 34)
        text += art(flag['image'], 14, 6, 34, 34)+words(quoted(effect), 56, 16 if len(effect) < 18 else 7, 232, size=13, lines=2)
        rows += block(block(text, style(width=302, height=SIGNAL_ROW)), style(width=302, height=SIGNAL_ROW, hitTest='false'), visible=f'rsF{i}')
    body = place(left, 0, 0, 612, SIGNAL_WELL, hit=True, backgroundColor=WELL)
    body += place(heading('已选效果', 0)+place(rows, 0, 44, 302, flow='vertical'), 622, 0, 302, SIGNAL_WELL, backgroundColor=WELL)
    return body+tick('不携带信号旗', 'rsNoFlags', 'rsNoflags', SIGNAL_WELL+10)


# ---- research: economic bonuses --------------------------------------------------------------
def boost_parts():
    out = ''
    for name, w, h, big in (('AutoTaskBonus', 128, 186, True), ('AutoTaskBonusSmall', 88, 128, False)):
        body = place(live_art('_card', 0, 0, w, h)+place(bind('alpha', "_value == '' ? 0.55 : 1"), 0, 0, w, h), 0, 0, w, h)
        body += place(bind('alpha', "_value == '' ? 0.55 : 1")+live_art('_kind', 0, 0, w, h), 0, 0, w, h, visible='_picture')
        body += words('_value', 0, round(h*.675), w, round(h*.13), size=21 if big else 15, bold=True, color=INK, align='center')
        body += words('_count', 0, round(h*.86), w, round(h*.10), size=15 if big else 13, bold=True, color='$FontColorWhite', align='center')
        body += words('_empty', 0, round(h*(.62 if big else .44)), w, size=15 if big else 13, color='$FontColorBlueish', align='center')
        out += control(name, w, h, body+frame(w, h, ACTIVE, '_active'))
    return out


def boost_step():
    from tools.research_catalog import LEVEL_NAMES, RARITY
    data = catalog()['boosts']
    empty = quoted('eco_boosts/cards/empty_slots/slot_empty.png')
    cards = [f'eco_boosts/cards/items/card_boost_{r}.png' for r in RARITY]
    bonus = [[f'+{round((f-1)*100)}%' for f in row['factors']] for row in data]
    stock = lambda i, j: f'(apFacts ? apFacts.boost{i}{j} : 0)'
    lack = []
    for i in range(1, 5):
        lack.append((f'rsB{i} > 0 && rsB{i} < 6 && apFacts && {choose(f"rsB{i}", {j: f"apFacts.boost{i}{j}" for j in range(1, 6)})} < rsSail', data[i-1]['title']))
    short_of = ' + '.join(f"({test} ? ({any_of(t for t, _ in lack[:n])} ? '、' : '') + '{title}' : '')" for n, (test, title) in enumerate(lack))
    body = heading('消耗型加成', 0)+words(f"'库存不足：' + {short_of}", 118, 0, h=44, color=AMBER, visible=any_of(t for t, _ in lack))
    body += use('AutoTaskLink', 560, 7, 92, 30, _title=quoted('安装最佳'), _press=quoted('rsBestBoost'), _blocked='apFacts == null')
    body += use('AutoTaskLink', 656, 7, 92, 30, _title=quoted('全部移除'), _press=quoted('rsDropBoost'), _blocked='rsBoostN == 0')
    body += use('AutoTaskSwitch', 758, 7, 152, 30, _title=quoted('自动购买'), _press=quoted('rsTglBoostbuy'), _state='rsBoostbuy', _coin=quoted(kit(COINS['gold'])))
    left, gap = (WIDTH-4*128-3*36)//2, 128+36
    for i, row in enumerate(data, 1):
        key, held = f'rsB{i}', f'rsB{i} > 0 && rsB{i} < 6'
        body += use('AutoTaskBonus', left+gap*(i-1), 52, 128, 186, _card=f'{held} ? {choose(key, {j+1: quoted(c) for j, c in enumerate(cards)}, empty)} : {empty}',
                    _kind=quoted(row['image']), _picture='true', _value=choose(key, {j+1: quoted(v) for j, v in enumerate(bonus[i-1])}, "''"),
                    _count=f"{held} ? format({choose(key, {j: stock(i, j) for j in range(1, 6)})}, -1) : ''",
                    _empty=f"{held} ? '' : {key} == {rules.NO_BOOST} ? '不使用' : '未选择'", _active=f'rsKind == {i}', _press=quoted(f'rsKind{i}'))
        body += words(quoted(row['title']), left+gap*(i-1), 244, 128, 24, align='center', bold=True)
    body += rect(WIDTH-28, 1, 14, 276, '0x4978AEBD')
    left, gap = (WIDTH-6*88-5*24)//2, 88+24
    now = choose('rsKind', {i: f'rsB{i}' for i in range(1, 5)})
    body += use('AutoTaskBonusSmall', left, 288, 88, 128, _card=empty, _kind="''", _picture='false', _value="''", _count="''", _empty=quoted('不使用'),
                _active=f'({now}) == {rules.NO_BOOST}', _press=quoted(f'rsLevel{rules.NO_BOOST}'))
    for j in range(1, 6):
        x = left+gap*j
        body += use('AutoTaskBonusSmall', x, 288, 88, 128, _card=quoted(cards[j-1]), _kind=choose('rsKind', {i: quoted(r['image']) for i, r in enumerate(data, 1)}, "''"),
                    _picture='true', _value=choose('rsKind', {i: quoted(bonus[i-1][j-1]) for i in range(1, 5)}, "''"), _empty="''",
                    _count=f"format({choose('rsKind', {i: stock(i, j) for i in range(1, 5)})}, -1)", _active=f'({now}) == {j}', _press=quoted(f'rsLevel{j}'))
        body += words(quoted(LEVEL_NAMES[j-1]), x, 418, 88, 22, size=13, color=DIM, align='center')
    return place(body, 0, 0, WIDTH, BOOST_WELL, hit=True, backgroundColor=WELL)+tick('不携带加成', 'rsNoBoost', 'rsBare', BOOST_WELL+10)


# ---- research: commanders --------------------------------------------------------------------
def crew_parts():
    face = ''.join(instance('AutoTaskSmallFace', **{k: k for k in ('_title', '_tier', '_hull', '_flag', '_dim', '_tick')}, _mark='_active'))
    out = control('AutoTaskBerth', 210, 78, place(face, (210-FACE)//2, 0, FACE, 60)+words('_note', 0, 59, 210, 17, size=13, color=f"_empty ? '{DIM}' : '{WHITE}'", align='center'),
                  hover='0x144AB7CC')
    w, h = 612, MAN_ROW-6
    body = bind('controller', quoted('lesta.unbound.controls.UbInteractiveController'))+bind('soundSet', "'button_secondary'")
    body += bind('dispatch', f"'click'; 'rsPick'; {{rsPicked: id}}; {UP}")
    for key, field in (('spec', 'spec'), ('post', 'ship')):
        body += bind('primaryEntityDH', f"'{key}Entity'; CC.ship; {field}; 'evUpdate'")
        body += bind('watchDH', f"'{key}Name'; ['{key}Entity.ship.evUpdate']; {key}Entity ? tr({key}Entity.ship.nameIDS) : ''")
    body += bind('watchDH', "'specClass'; ['specEntity.ship.evUpdate']; specEntity ? 'service_kit/ship_classes/icon_default_' + toLowerCase(specEntity.ship.subtype) + '.png' : ''")
    body += watch('held', '_now != null && _now.id == id')+shade(w, h, '0x4D2C7874', 'held')+shade(w, h, '0x1F4AB7CC', 'rollOver')
    body += place(instance('CrewPortraitWithBGR', _baseUrl='face', _overlayUrl='over', _classificationId='rank', _portraitWidth="'72px'", _portraitHeight="'68px'",
                           _borderSize="'4px'"), 4, 4, 80, 76)
    body += rect(28, 18, 52, 58, '0xD910161A')+words('points', 52, 58, 28, 18, size=13, bold=True, align='center')
    body += words('name', 98, 12, 150, size=17, bold=True)+live_art('specClass', 97, 35, 22, 18)+words('specName', 124, 36)
    body += words("ship > 0 ? '已指派 ' + postName : '预备队'", 98, 59, size=13, color=DIM)
    # What the commander has learned for this kind of ship, in the order of the client's own hint.
    body += watch('skills', "'byCrewAndShip.' + id + '_' + _class + '.sorted'")+bind('collectionDH', "CC.crewSkill; 'learned'; skills")
    body += watch('skillN', 'learned ? learned.length : 0')
    icons = bind('style', f"'top'; skillN > 7 ? '{(h-66)//2}px' : '{(h-30)//2}px'")+bind('collectionRepeatDH', "CC.crewSkill; 'AutoTaskSkill'; skills; {}")
    body += block(icons, style(position='absolute', left=254, top=(h-30)//2, width=7*33, flow='htile', hitTest='false'))
    body += words("'未学习技能'", 254, 0, 7*33, h, size=13, color=DIM, visible='skillN == 0')
    skill = bind('dataRefDH', "'learnedEntity'; '$dataRef.ref'")+bind('entityDH', "'skillEntity'; learnedEntity.crewSkill.skillId")
    skill += bind('watchDH', "'skillName'; ['']; skillEntity.skill.name")
    skill += bind('style', "'backgroundImage'; skillName ? 'url:../crew_commander/skills/' + skillName + '.png' : ''")
    out += block(skill, style(width=30, height=30, marginRight=3, marginBottom=6, backgroundSize='fill', hitTest='false'), cls='AutoTaskSkill')
    train = art('crew_commander/icons/retraining_big.png', 0, 4, 22, 22)+words("'需重新训练'", 28, 0, h=30)
    body += place(train, w-124, (h-30)//2, 116, 30, visible='spec != _ship')+frame(w, h, '0xFF7FD6C9', 'held')
    return out+block(body, style(width=w, height=h, marginBottom=6, backgroundColor='0x3D000000'), cls='AutoTaskMan')


def crew_step():
    left = ''
    for i in range(1, LONGEST+1):
        for k in rules.LINES:
            if i > LAST[k]:
                continue
            note = f"rsMan{i} == null ? '未选择' : rsMan{i}.name + (rsTrain{i} ? ' · 需训练' : '')"
            left += block(instance('AutoTaskBerth', **small_props(k, i-1), _note=note, _empty=f'rsMan{i} == null', _active=f'rsSeat == {i}',
                                   _press=quoted(f'rsBerth{i}'), _blocked='false'), style(width=210, height=78), visible=f'rsLine == {k} && rsOn{i}')
    left = heading('舰船', 0, 40)+place(left, 14, 42, 210, hit=True, flow='vertical')
    body = place(left, 0, 0, 238, CREW_WELL, hit=True, backgroundColor=WELL)
    men = choose('rsLine', {k: f'(apFacts ? apFacts.crew{k} : null)' for k in rules.LINES}, 'null')
    kinds = {k: quoted({'B': 'Battleship', 'C': 'Cruiser'}[code(row[0])[3]]) for k, row in rules.LINES.items()}
    right = watch('rsClass', choose('rsLine', kinds, "''"))+watch('rsMen', men)+watch('rsManN', 'rsMen ? rsMen.length : 0')+heading('选择舰长', 0, 40)
    centre = 676-22
    roll = bind('repeat', "rsMen; 'AutoTaskMan'; {_now: rsSeatMan, _ship: rsSeatShip, _class: rsClass}")
    area = block('<styleClass value="$DefaultScrollBar"/>'+bind('scrollController', f"'rsMen'; {MAN_ROW}; 1")+''.join(
        bind('dispatch', f"'{event}'; 'rsMenScrollToTop'; {{}}; {NONE}; 0") for event in (f'rsLine{k}' for k in rules.LINES))
        + block(roll+picker_height(f'rsManN * {MAN_ROW}'), style(width=612, flow='vertical')),
        style(position='absolute', left=14, top=40+RAIL_PAD, width=centre+THUMB_INSET-14, height=3*MAN_ROW-6, backgroundColor=CLEAR))
    right += area+rail('rsMen', centre, 40, CREW_LIST, 'rsManN > 3')
    right += words("'没有可用的舰长'", 14, 40, 612, CREW_LIST, size=17, color=DIM, align='center', visible='apFacts && rsManN == 0')
    body += place(right, 248, 0, 676, CREW_WELL, hit=True, backgroundColor=WELL)
    y = CREW_WELL+8
    body += tick('将该舰长应用到全部舰船', 'rsEveryone', 'rsAll && rsSeatMan != null', y, blocked='rsSeatMan == null || rsBerths < 2')
    ways = [('免费重新训练', rules.FREE, None, None), ('使用达布隆', rules.GOLD, "apFacts ? format(apFacts.gold, -1) : ''", 'gold'),
            ('使用精英指挥官经验', rules.ELITE, "apFacts ? format(apFacts.eliteXP, -1) : ''", 'elite')]
    return body+place(heading('重新训练方式', 0, 36)+choices([(title, f'rsRetrain{v}', f'rsRetrain == {v}', '', note, kit(COINS[coin]) if coin else None)
                                                        for title, v, note, coin in ways], 36, 52), 0, y+44, WIDTH, 88, hit=True)


# ---- daily plan ------------------------------------------------------------------------------
def grip_dots():
    dots = ''.join(rect(3, 3, x, y, '0xD6B7CED9') for x in (4, 10) for y in (30, 36, 42))
    return place(tween('_sortable', dict(alpha=.42), dict(alpha=1), .12)+dots, 0, 0, 16, MODE_ROW)


def band(height):
    """Common ground of a plan row, with its live marker."""
    return (rect(WIDTH, 1, 0, 0, '0x4978AEBD')+shade(WIDTH, height, '0x66225E70', '_live', duration=.18)+shade(3, height, ACTIVE, '_live', duration=.18)
            + grip_dots())


def duty_face():
    """A stock ship card with the progress of this plan."""
    body = instance('AutoTaskPlanFace', _param='_param', _title='_title', _any='_any', _tier='_tier', _qty=0, _gone='_gone == 1 || _done < _of ? _gone : 0')
    body += words("_done + ' / ' + _of", 10, 34, size=17, bold=True)
    body += place(glide('width', '_of > 0 ? _done * 222 / _of : 0'), 0, 57, 0, 3, backgroundColor='0xFF72EAD8')
    body += block(fade('_of > 0 && _done >= _of', .16)+art(kit('icons/icon_status_check'), 0, 0, 16, 20), style(position='absolute', left=44, top=5, width=16,
                                                                                                          height=20, hitTest='false'))
    body += frame(CARD_WIDTH, CARD_HEIGHT, '0xE7AFFFE8', '_live && _done < _of && _first && _gone != 1')
    return block(tween('_of > 0 && _done >= _of', dict(alpha=1), dict(alpha=.62), .16)+body,
                 style(width=CARD_WIDTH, height=CARD_HEIGHT, hitTest='false'), cls='AutoTaskDutyFace')


def row_state():
    return ''.join(words('_state', 74, y, size=13, color='_tint', visible=f"_amount {test} ''") for y, test in ((53, '!='), (33, '==')))


MODE_KEYS = ('_asset', '_title', '_amount', '_state', '_tint', '_live', '_sortable')
SEAT_KEYS = ('Param', 'Title', 'Any', 'Tier', 'Done', 'Of', 'First', 'Gone')


def duty_parts():
    out = duty_face()
    # Stationary and lifted copies share one drawing, like the queue of the free tasks.
    body = band(MODE_ROW)+emblem('_asset', 52, 16, 12)+words('_title', 74, 11, size=17, bold=True)
    body += words('_amount', 74, 33, size=13, color=DIM)+row_state()
    for i in range(1, VISIBLE+1):
        props = {'_'+k.lower(): f'_{k.lower()}{i}' for k in SEAT_KEYS}
        body += block(instance('AutoTaskDutyFace', _live='_live', **props), style(position='absolute', left=QUEUE_LEFT+(i-1)*STEP, top=8, width=CARD_WIDTH,
                                                                                 height=CARD_HEIGHT, hitTest='false'), visible=f'_of{i} > 0')
    out += block(body, style(width=WIDTH, height=MODE_ROW, backgroundColor=BAND, hitTest='false'), cls='AutoTaskDutyMode')
    body = band(RESEARCH_ROW)+art('paragons/icon_paragon_rules.png', 20, 16, 44, 44)+words("'研发任务'", 74, 11, size=17, bold=True)
    body += words('_amount', 74, 33, size=13, color=DIM)+row_state()
    chain = ''
    for k, row in rules.LINES.items():
        faces = ''
        for i in range(len(row)):
            done = f'{i} >= _first && (_over || _at > {i})'
            faces += block(instance('AutoTaskSmallFace', **small_props(k, i, dim=f'{i} < _first || ({done}) && !(_over && {i} == {LAST[k]})', tick=done,
                                                                       mark=f'!_over && _at == {i}')),
                           style(position='absolute', left=i*(FACE+5), top=0, width=FACE, height=60, hitTest='false'))
        chain += place(faces, QUEUE_LEFT, 8, 712, 60, visible=f'_line == {k}')
    body += chain
    body += words("format(_xp > _need ? _need : _xp, -1) + ' / ' + format(_need, -1)", QUEUE_LEFT, 75, size=13, color=DIM, visible='!_over && _need > 0 && _sailing')
    body += words("_mode + (_rounds > 1 ? ' · 第 ' + _round + ' / ' + _rounds + ' 次' : '') + "
                  "(!_over && _left > 0 ? ' · 剩余约 ' + _left + ' 局' : '')", 0, 75, size=13, color=DIM, right=16)
    body += rect(710, 6, QUEUE_LEFT, 96, '0x73000000')
    body += place(glide('width', '_over ? 710 : !_sailing || _need <= 0 ? 0 : _xp >= _need ? 710 : _xp * 710 / _need'), QUEUE_LEFT, 96, 0, 6, backgroundColor='0xFF72EAD8')
    chips = ''
    for i, name in enumerate(PHASES):
        when = '_fresh' if i < 2 else '!_fresh' if i == 2 else 'true'
        w = 66 if len(name) > 2 else 52
        chip = shade(w, 22, '0xFF72EAD8', f'_step == {i+1}')+words(quoted(name), 0, 0, w, 22, size=13, align='center',
                                                                 color=f"_step == {i+1} ? '{INK}' : _step > {i+1} ? '{TEAL}' : '{DIM}'")
        chips += block(chip, style(width=w, height=22, marginRight=6, backgroundColor='0x8004111B', hitTest='false'), visible=when)
    body += place(chips, QUEUE_LEFT, 112, 710, 22, flow='horizontal')
    out += block(body, style(width=WIDTH, height=RESEARCH_ROW, backgroundColor=BAND, hitTest='false'), cls='AutoTaskDutyResearch')
    # The title is the handle. Its lifted copy is the whole row.
    def grip(name, height, picture, keys):
        still = interactive('_press', 'true')+shade(QUEUE_LEFT-8, height, '0x1F4AB7CC', 'rollOver')
        still = block(still, style(width=QUEUE_LEFT-8, height=height, backgroundColor=CLEAR), cls=name+'Still')
        hand = reorder_bindings('dyLift', 'dyEnd')+interactive("!pvWasDrag && !dragging ? _press : ''", 'true')
        hand += shade(QUEUE_LEFT-8, height, '0x1F4AB7CC', 'rollOver && !dragging')
        hand += block(instance(picture, **{k: k for k in keys}), style(position='absolute', left=0, top=0, width=WIDTH, height=height, hitTest='false', backgroundColor=LIFTED), visible='dragging')
        return still+block(hand, style(width=QUEUE_LEFT-8, height=height, backgroundColor=CLEAR), cls=name)
    out += grip('AutoTaskDutyGrip', MODE_ROW, 'AutoTaskDutyMode', mode_keys())+grip('AutoTaskDutyPlate', RESEARCH_ROW, 'AutoTaskDutyResearch', RESEARCH_KEYS)
    drop = bind('controller', quoted('lesta.unbound.controls.UbInteractiveController'))
    drop += drop_bindings('_key', '_origin != _key', 'dyMove')+bind('style', "'height'; _tall + 'px'")
    drop += place(rect(WIDTH, 2, 0, 0, ACTIVE)+tween("_receiving && (rollOver || dropResult == 'fadeIn')", dict(alpha=0), dict(alpha=1), .11), 0, 0, WIDTH, 2)
    drop += block(tween("_receiving && (rollOver || dropResult == 'fadeIn')", dict(alpha=0), dict(alpha=.18), .11), '<styleClass value="$FullsizeAbsolute"/>'
                  + style(hitTest='false', backgroundColor=ACTIVE))
    out += block(drop, style(width=WIDTH, backgroundColor=CLEAR), cls='AutoTaskDutyDrop')
    seat = interactive()+bind('dispatch', f"'click'; _press != '' ? 'dyCard' : ''; {{}}; {UP}")
    seat += shade(CARD_WIDTH, CARD_HEIGHT, '0x2F54CDD2', 'rollOver')+frame(CARD_WIDTH, CARD_HEIGHT, '0xB0AFFFE8', 'rollOver')
    return out+block(seat, style(width=CARD_WIDTH, height=CARD_HEIGHT, backgroundColor=CLEAR), cls='AutoTaskDutySeat')


def mode_keys():
    return [*MODE_KEYS, *(f'_{k.lower()}{i}' for i in range(1, VISIBLE+1) for k in SEAT_KEYS)]


RESEARCH_KEYS = ('_amount', '_mode', '_first', '_state', '_tint', '_live', '_sortable', '_line', '_at', '_over', '_sailing', '_xp', '_need', '_left', '_fresh', '_step', '_round', '_rounds')


def mode_props(m):
    title, asset = MODES[m]
    props = dict(_asset=quoted(asset), _title=quoted(title), _state=f'dyState{m}', _tint=f'dyTint{m}', _live=f'dyLive == {m}',
                 _amount=f"pvSum{m} > 0 ? ((dyOver ? pvSum{m} : dyMode{m}) - dyPast{m}) + ' / ' + pvSum{m} + ' 局' : ''", _sortable='!apRunning')
    ids = {s: cell_id(m, s) for s in SLOTS}
    faces = {s: face_props(s, 0) for s in SLOTS}
    for i in range(1, VISIBLE+1):
        card = f'pvCard{m}_{i}'
        for key, default in (('Param', f'{SCHLIEFFEN}.0'), ('Title', "''"), ('Any', 'false'), ('Tier', "''")):
            props[f'_{key.lower()}{i}'] = choose(card, {ids[s]: faces[s]['_'+key.lower()] for s in SLOTS}, default)
        props[f'_gone{i}'] = choose(card, {ids[s]: f'pvGone{ids[s]}' for s in SLOTS}, '0')
        props.update({f'_done{i}': f'dyAt{m}_{i}', f'_of{i}': f'dyOf{m}_{i}', f'_first{i}': f'dyGone{m}_{i} >= 0'})
    return props


def research_props():
    line = choose('rvLine', {k: quoted(v) for k, v in LINE_TITLES.items()}, "''")
    step = choose('dyPhase', {quoted(p): PHASES.index(at)+1 for p, at in (*((p, p) for p in PHASES), ('消耗品', '配件'))})
    return dict(_amount=line, _mode=f"{saved('mode', 1)} == 2 ? '联合' : '非对称'", _first='rsRun ? rsRun.first : 0', _state='dyState3', _tint='dyTint3', _live='dyLive == 3', _sortable='!apRunning', _line='rvLine',
                _at='rsRun == null || rsRun.done ? -1 : rsRun.open == 1 && rsRun.at >= 0 ? rsRun.at : rsRun.first', _over='rsRun != null && rsRun.done == true',
                _sailing='rsRun != null && rsRun.open == 1 && rsRun.owned == true', _xp='rsRun ? rsRun.xp : 0', _need='rsRun ? rsRun.need : 0',
                _left='rsRun ? rsRun.left : 0', _fresh="rsRun != null && (rsRun.open == 0 || rsRun.at < 0 || dyPhase == '重置' || dyPhase == '直达')",
                _step=f'dyLive == 3 ? ({step}) : 0', _rounds='rsRun ? rsRun.rounds : 0',
                _round='rsRun == null ? 0 : rsRun.done ? rsRun.rounds : rsRun.cycles + 1')


def row_at(key, body, **css):
    """Seats of the plan rows. Each offset is one tween, so a dropped row slides into place."""
    if key == 3:
        inner = block(tween('rsAt >= 3', dict(top=0), dict(top=MODE_STEP), .20)+body, style(width=WIDTH))
        outer = tween('rsAt >= 2', dict(top=0), dict(top=MODE_STEP), .20)+inner
    else:
        inner = block(tween(f'dyPlace{key} == 2', dict(top=0), dict(top=MODE_STEP), .20)+body, style(width=WIDTH))
        outer = tween(f'rsAt <= dyPlace{key} ? dySpan : 0', dict(top=0), dict(top='dySpan'), .20)+inner
    return place(block(outer, style(width=WIDTH)), 0, 36, WIDTH, hit=True, **css)


def handle(name, height, *, visible=None, **props):
    held = bind('instance', f"{props['_sortable']} ? '{name}' : '{name}Still'; "+expr(dict(props, _blocked='false')))
    return block(held, style(position='absolute', left=0, top=0, width=QUEUE_LEFT-8, height=height), visible=visible)


def plan_page():
    body = watch('dyPhase', "dyWork == 'battle' ? '出航' : rsRun && rsRun.phase ? rsRun.phase : ''")+heading('执行顺序', 0, 36)
    ground = hands = ports = ''
    for m in MODES:
        props = mode_props(m)
        empty = native_button("'添加'", f'dy_add{m}', f'dyOpen{m}', WIDTH-84, y=22, width=68, visible=f'pvSum{m} == 0')
        ground += row_at(m, block(tween(f'dyDrag == {m}', dict(alpha=1), dict(alpha=.24), .10)+instance('AutoTaskDutyMode', **props),
                                  style(width=WIDTH, height=MODE_ROW, hitTest='false')))
        hand = handle('AutoTaskDutyGrip', MODE_ROW, **props, _key=m, _press=quoted(f'dyOpen{m}'))
        for i in range(1, VISIBLE+1):
            hand += use('AutoTaskDutySeat', QUEUE_LEFT+(i-1)*STEP, 8, CARD_WIDTH, CARD_HEIGHT, visible=f'pvCard{m}_{i} > 0 && dyDrag == 0',
                        _press=f"pvCard{m}_{i} > 0 ? 'pvModify' + pvCard{m}_{i} : ''")
        for key, x, glyph, test in (('Left', 177, '‹', f'pvOffset{m} > 0'), ('Right', RAIL_CENTRE-10, '›', f'pvOffset{m} < pvMax{m}')):
            hand += use('AutoTaskDutyTurn', x, 8, 20, CARD_HEIGHT, visible=f'dyDrag == 0 && {test}', _glyph=quoted(glyph), _press=quoted(f'pv{key}{m}'))
        hands += row_at(m, hand+empty)
    props = research_props()
    ground += row_at(3, block(tween('dyDrag == 3', dict(alpha=1), dict(alpha=.24), .10)+instance('AutoTaskDutyResearch', **props),
                              style(width=WIDTH, height=RESEARCH_ROW, hitTest='false'), visible='rvLine > 0')
                     + block(instance('AutoTaskDutyEmpty', _tint='dyTint3', _sortable='!apRunning', _live='false'), style(width=WIDTH, height=MODE_ROW, hitTest='false'), visible='rvLine == 0'))
    hand = handle('AutoTaskDutyPlate', RESEARCH_ROW, **props, _key=3, _press=quoted('dyOpen3'), visible='rvLine > 0')
    hand += native_button("'移除'", 'dy_drop3', 'rsRemove', WIDTH-84, y=108, width=68, visible='rvLine > 0 && dyDrag == 0', enabled='!apRunning')
    hand += native_button("'设定'", 'dy_add3', 'dyOpen3', WIDTH-84, y=22, width=68, visible='rvLine == 0')
    hands += row_at(3, hand)
    for key in (1, 2, 3):
        drop = instance('AutoTaskDutyDrop', _key=key, _origin='dyDrag', _receiving=f'dyDrag > 0 && dyDrag != {key}', _tall=MODE_ROW if key < 3 else 'dySpan - 8')
        ports += row_at(key, block(drop, style(width=WIDTH)), **{})
    clock = lambda v: f"({v} - {v} % 60) / 60 + ':' + ({v} % 60 < 10 ? '0' : '') + {v} % 60"
    limits = (f"dyPace == null ? '' : (dyPace.cap > 0 ? '今日 ' + dyPace.today + ' / ' + dyPace.cap + ' 局' : '') + "
              f"(dyPace.cap > 0 && dyPace.play > 0 ? ' · ' : '') + (dyPace.play > 0 ? '本次 ' + {clock('dyPace.played')} + ' / ' + {clock('dyPace.play')} : '')")
    log = ''.join(words(f"dyPace && dyPace.log && dyPace.log.length > {i} ? dyPace.log[{i}] : ''", 14, 9+23*i, WIDTH-28, 20, color=WHITE if i == 0 else DIM) for i in range(3))
    report = heading('实施情况', 0, 40)+words(limits, 0, 0, h=40, color=DIM, right=14)+place(log, 0, 40, WIDTH, 84, backgroundColor=PLATE)
    # Receivers stay out of the way until something is lifted.
    return body+ground+hands+block(ports, style(position='absolute', top=0, width=WIDTH), visible='dyDrag > 0')+block(
        glide('top', 'dyEnd')+report, style(position='absolute', width=WIDTH, height=124, hitTest='false'))


def duty_extras():
    body = interactive()+centered(label('_glyph', 'TextDefaultBold21NM'), 20, CARD_HEIGHT)+shade(20, CARD_HEIGHT, '0x384AB7CC', 'rollOver')
    out = block(body, style(width=20, height=CARD_HEIGHT, backgroundColor='0x7C226579'), cls='AutoTaskDutyTurn')
    body = band(MODE_ROW)+art('paragons/icon_paragon_rules.png', 20, 16, 44, 44)+words("'研发任务'", 74, 11, size=17, bold=True)
    return out+block(body+words("'未设定'", 74, 33, size=13, color=DIM), style(width=WIDTH, height=MODE_ROW, backgroundColor=BAND, hitTest='false'), cls='AutoTaskDutyEmpty')


# ---- basic settings: pace --------------------------------------------------------------------
def pace_rows(ui):
    out = ''
    for key, (title, unit, flag, low, high, _, _) in PACE.items():
        row = rect(WIDTH, 2, 0, 0, '0x4978AEBD')
        if flag:
            row += place(instance('AutoTaskSettingHit', _toggle=quoted('paTgl'+flag)), 0, 2, WIDTH, PACE_ROW-2, hit=True)
            row += place(instance('CheckBox', _isChecked='pa'+flag), 22, 17, 20, 20)
        row += words(quoted(title), 56, 2, h=PACE_ROW-2, size=17)
        on = 'pa'+flag if flag else 'paTimed'
        count = block(ui.count_control('pa'+key, low, high, f'paLess{key}', f'paMore{key}', 'paEdit'+key), style(width=132, height=32))
        row += block(bind('style', f"'hitTest'; apPage == 4 && {on}")+fade(on, .14)+count, style(position='absolute', right=72, top=11, width=132, height=32), visible=on)
        row += words(quoted(unit), WIDTH-62, 2, h=PACE_ROW-2, color=DIM, visible=on)
        if flag:
            row += words("'不限'", 0, 2, h=PACE_ROW-2, color=DIM, right=22, visible='!'+on)
            out += block(row, style(width=WIDTH, height=PACE_ROW))
        else:
            out += block(bind('style', "'hitTest'; apPage == 4 && paTimed")+tween('paTimed', dict(height=0, alpha=0), dict(height=PACE_ROW, alpha=1), .18)
                         + block(row, style(width=WIDTH, height=PACE_ROW)), style(width=WIDTH, height=0, overflow='hidden'))
    return out


# ---- command bar -----------------------------------------------------------------------------
def commands():
    first, second, third = WIDTH-3*139-32, WIDTH-2*139-16, WIDTH-139
    out = native_button("'从头开始'", 'ap_restart', 'apRestart', first, visible='apPage == 1', enabled='dyMore && apOnline && apCanStart && !apRunning')
    out += native_button("apRunning ? '中断' : dyMore ? '继续' : '开始'", 'ap_start', "(apRunning ? 'apHalt' : apOnline ? 'apStart' : 'apOffline')", second,
                         visible='apPage == 1', enabled='apRunning || apCanStart && apOnline')
    out += native_button("'下一步'", 'rs_next', 'rsNext', first, visible='apPage == 3 && rsPage < 5', enabled='rsLine > 0')
    out += native_button("'保存'", 'rs_save', 'rsSave', second, visible='apPage == 3', enabled='rsReady && !rsSame')
    out += native_button("'保存'", 'ap_save', 'apSave', second, visible='apPage == 2 || apPage == 4', enabled='pvReady')
    out += native_button("'关闭'", 'ap_cancel', 'apCancel', third)
    tip = ("!apOnline ? '请运行游戏目录中 WoWSAutopilot 下的 Start.cmd' : "
           "apPage == 3 ? (rsGaps != '' ? '还未设置：' + rsGaps : rsSame ? '已保存' : rvLine > 0 ? '未保存' : '') : "
           "apPage == 1 ? (apCanStart || apRunning ? '' : '还未安排任务') : pvJustSaved ? '已保存' : !pvReady ? '请输入 1 至 999 局' : ''")
    tint = f"apPage == 3 && apOnline && rsGaps != '' ? '{AMBER}' : '{DIM}'"
    return words(tip, 0, 0, first-16, 36, color=tint, lines=2)+out


__all__ = ['fields', 'events', 'parts', 'plan_page', 'research_page', 'pace_rows', 'commands', 'duty_extras', 'glide']
