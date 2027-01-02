# -*- coding: utf-8 -*-
# Research duty: walk one tech line from the chosen first ship to a researched tier X, as many
# rounds as were ordered. No step is remembered. Every pass compares the saved settings with what
# the client reports now and returns the one command still missing, so any interruption can resume.
# Only the number of finished rounds is kept, in a record the caller stores before acting on it.
# Runs in the client's Python 2 and, for the tests and the service, in Python 3.

LINES = {1: (4078909232, 4077860656, 4076812080, 4075763504, 4074714928),
         2: (4276041040, 4274992464, 4284429648),
         3: (4278105904, 4277057328, 4276008752, 4274960176, 4284397360)}
LEVELS = {1: (6, 7, 8, 9, 10), 2: (8, 9, 10), 3: (6, 7, 8, 9, 10)}
# Experience and credits for each ship, then its top hull, which unlocks the next ship. None without one.
SHIP_COST = {1: ((40000, 3500000), (80000, 6500000), (140000, 10500000), (180000, 15000000), (255000, 21000000)),
             2: ((135000, 11000000), (180000, 15900000), (255000, 20600000)),
             3: ((34000, 3040000), (70500, 5650000), (114000, 9000000), (168000, 13700000), (238000, 19600000))}
HULLS = {1: (None, (3649842992, 27000, 1800000), (3532402480, 45000, 3300000), (3439079216, 60000, 5100000), None),
         2: ((3541839184, 52000, 3900000), (3644599632, 54000, 5100000), None),
         3: ((3961270064, 9000, 700000), (3646697264, 21500, 1800000), (3522965296, 26000, 2000000), (3430690608, 45000, 3400000), None)}
DIRECT = {1: 71560, 2: 284300, 3: 60310}  # free experience from the top of the tree to the lowest ship
OLD_START = {1: 7, 2: 8, 3: 7}            # where a plan saved before `start` existed begins
CREW = {1: ('c4', 'c1', 'c2', 'c3'), 2: ('c1', 'c2'), 3: ('c4', 'c1', 'c2', 'c3')}  # the key of each ship's commander
SLOT_LEVELS = (1, 1, 1, 1, 8, 9)
GERMAN = (1, 3)
# PCM number: (slot, parameter, first level, the lines it fits or None for all, sold for credits)
MODS = {30: (0, 4262645680, 1, None, 1), 31: (0, 4261597104, 1, None, 1), 39: (0, 4253208496, 1, None, 0),
        20: (1, 4273131440, 1, None, 1), 69: (1, 4221751216, 1, None, 1), 41: (1, 4251111344, 1, GERMAN, 0),
        12: (2, 4281520048, 1, None, 1), 6: (2, 4287811504, 1, None, 1), 33: (2, 4259499952, 1, None, 1),
        18: (2, 4275228592, 1, None, 1), 70: (2, 4220702640, 1, GERMAN, 1),
        23: (3, 4269985712, 1, None, 1), 24: (3, 4268937136, 1, GERMAN, 1), 25: (3, 4267888560, 1, None, 1),
        87: (3, 4202876848, 1, None, 1),
        27: (4, 4265791408, 8, None, 1), 26: (4, 4266839984, 8, None, 1), 72: (4, 4218605488, 8, None, 1),
        74: (5, 4216508336, 9, None, 1), 13: (5, 4280471472, 9, None, 1), 15: (5, 4278374320, 9, None, 1),
        14: (5, 4279422896, 9, GERMAN, 1), 35: (4, 4257402800, 8, (3,), 1)}
RECOMMENDED = (30, 20, 12, 23, 27, 74)
# PCY number: parameter. Where a line may choose: its slot, and what fits there, the client's own first.
CONSUMABLES = {16: 4277313456, 87: 4202864560}
CHOICES = {3: (2, (16, 87))}
SIGNALS = (4263342000, 4286410672, 4285362096, 4288507824, 4276973488, 4275924912, 4274876336,
           4282216368, 4278022064, 4289556400, 4280119216, 4287459248, 4265439152, 4264390576)
USELESS_SIGNALS = {1: (12,), 2: (6, 12, 13), 3: (12,)}
BOOSTS = ((4283428784, 4282380208, 4281331632, 4280283056, 4279234480),
          (4272943024, 4271894448, 4270845872, 4269797296, 4268748720),
          (4262457264, 4261408688, 4260360112, 4259311536, 4258262960),
          (4251971504, 4250922928, 4249874352, 4248825776, 4247777200))
NO_BOOST = 9
FACTORS = (2., 3., 9., 17., 25.)  # ship experience bonus by level
FREE, GOLD, ELITE = 1, 2, 3  # the client's own retraining types
SELL, DISMOUNT = 8, 2        # replacing an upgrade: resell for credits, or keep it for doubloons
NATIONS = {1: 'Germany', 2: 'Pan_America', 3: 'Germany'}
# `start` is the level a line is reached at with free experience, `stock` keeps every ship on its
# first hull. Plans saved before it existed go on buying the top one.
KEYS = ('line', 'start', 'mode', 'rounds', 'agree', 'stamp', 'stock', 'swap', 'flags', 'noflags', 'flagbuy', 'boostbuy', 'all', 'retrain', 'at',
        'm1', 'm2', 'm3', 'm4', 'm5', 'm6', 'item', 'b1', 'b2', 'b3', 'b4', 'c1', 'c2', 'c3', 'c4')

BAR, WINDOW, PREVIEW = 1, 2, 3   # the port bar, a confirmation window, the full-screen view of a reset
ACTION, REQUEST, MODERNIZATION = 1, 2, 3
W_MODULE, W_BUY_MODULE = 'ModalWindowResearchModule', 'ModalWindowPurchaseAndInstallModule'
W_MOD, W_REMOVE = 'ModalWindowModernizations', 'ModalWindowModernizationsManagement'
W_SHIP, W_BUY_SHIP = 'ModalWindowResearchShip', 'ModalWindowPurchaseShip'
W_CREW = 'ModalWindowRetrainCrew'
W_FLAG, W_BOOST = 'ModalWindowBuySignal', 'ModalWindowBuyEcoBoost'
W_DROP, W_CONFIRM = 'ModalWindowParagonsDropBranch', 'ModalWindowParagonsDropBranchConfirmation'
WINDOWS = (W_MODULE, W_BUY_MODULE, W_MOD, W_REMOVE, W_SHIP, W_BUY_SHIP, W_FLAG, W_BOOST, W_CREW, W_DROP, W_CONFIRM)
DOCK = 'ChatNotificationsPanel'
# These cover the port. The service leaves them with the return to port it makes before any battle.
COVERS = ('ModalWindowDailyRewardsSplashScreen', 'ModalWindowAlmanacs', 'ResultsScreen', 'InGameSurveyWindow')
# Asked after the battle button: no commander aboard, or one whose skill points are unspent.
ASKS = {'ModalWindowStartBattleWithoutCommander': 'commander', 'ModalWindowStartBattleWithoutSkills': 'skills'}
# Submitting commands. One is repeated only after its window was opened and checked again.
ONCE = ('doResearchShip', 'buyShip', 'researchModule', 'purchaseAndInstallModule', 'setModernizations',
        'buySignal', 'buyAndInstallSignal', 'buyAndInstallEcoBoost', 'assignAndRetrainCrew', 'dropShipsBranch')
PHASES = ('research', 'buy', 'mods', 'flags', 'boosts', 'crew', 'sail')
LABELS = {'reset': u'重置', 'direct': u'直达', 'research': u'研发', 'buy': u'购买', 'mods': u'配件', 'item': u'消耗品',
          'flags': u'信号旗', 'boosts': u'加成', 'crew': u'舰长', 'sail': u'出航'}


class Blocked(Exception):
    """A condition only the player can change, in words for the plan page."""


class Wait(Exception):
    """The client is still loading what the next decision needs."""


def whole(value, low, high):
    return type(value).__name__ in ('int', 'long', 'float') and value == int(value) and low <= value <= high


def parse(raw):
    """Settings from either entry as plain integers, or None when no line was ever saved."""
    if not isinstance(raw, dict) or not whole(raw.get('line'), 1, len(LINES)):
        return None
    out = {}
    for key in KEYS:
        value = raw.get(key, 0)
        out[key] = int(value) if whole(value, 0, 4294967295) else 0
    line = out['line']
    if out['start'] not in LEVELS[line][:-1]:
        out['start'] = OLD_START[line]
    for i in range(6):
        mod = MODS.get(out['m%d' % (i+1)])
        if mod is None or mod[0] != i or not serves(mod, line):
            out['m%d' % (i+1)] = 0
    fit = CHOICES.get(line, (0, (0,)))[1]
    if out['item'] not in fit:
        out['item'] = fit[0]
    out['flags'] = sum(1 << i for i in chosen(out['flags']) if i not in USELESS_SIGNALS[line])
    for key, allowed in (('mode', (1, 2)), ('swap', (SELL, DISMOUNT)), ('at', (3, 1, 2)), ('rounds', (1, 2, 3, 4, 5))):
        if out[key] not in allowed:
            out[key] = allowed[0]
    return out


def serves(mod, line):
    return mod[3] is None or line in mod[3]


def first(s):
    """Index of the ship every round begins with. Lower ones are passed with free experience."""
    return LEVELS[s['line']].index(s['start'])


def reach(line, at):
    """Free experience from the top of the tree to this ship."""
    return DIRECT[line]+sum(need(line, i) for i in range(at))


def chosen(mask):
    return [i for i in range(len(SIGNALS)) if int(mask) >> i & 1]


def position(line, tree):
    """(finished, index of the ship in hand or None) from the client's own research flags.

    None while they are unknown: after a start the tree stands there unresearched and without a
    price for some twenty seconds. Taken for a reset line it would count one round too many."""
    ships = LINES[line]
    if any(ship not in tree for ship in ships) or not any(tree[ship]['cost'] for ship in ships):
        return None
    if tree[ships[-1]]['explored']:
        return True, None
    for i in range(len(ships)-2, -1, -1):
        if tree[ships[i]]['explored']:
            return False, i
    return False, None


def fresh_record(s, minute):
    """Rounds finished under one saved plan. `open` means the current round needs no reset.

    A plan is recorded as soon as it is saved. An old plan without its record has an unknown
    number of finished rounds, so its consent no longer counts and it has to be saved again.
    """
    lost = 0 if -5 <= minute-s['stamp'] <= 60 else 1
    return {'stamp': s['stamp'], 'line': s['line'], 'cycles': 0, 'open': 0, 'lost': lost}


def resets(s, record):
    """Resets still ahead. A line that is already finished needs one before its first round."""
    left = max(0, s['rounds']-record['cycles'])
    return left-1 if left and record['open'] else left


def gaps(s, at, ahead, agreed):
    """Names of the settings still missing. Ships that will not be played again are not asked about."""
    out, keys = [], CREW[s['line']]
    if ahead and not agreed:
        out.append('line')
    if not all(s['m%d' % i] for i in range(1, 7)):
        out.append('mods')
    if not s['flags'] and not s['noflags'] or len(chosen(s['flags'])) > 8:
        out.append('flags')
    if not all(1 <= s['b%d' % i] <= 5 or s['b%d' % i] == NO_BOOST for i in range(1, 5)):
        out.append('boosts')
    if not all(s[key] for key in keys[first(s) if ahead or at is None else at:]):
        out.append('crew')
    return out


def slots(level):
    return [i for i, first in enumerate(SLOT_LEVELS) if level >= first]


def fitting(number, slot, level, line):
    mod = MODS.get(number)
    return mod is not None and mod[0] == slot and level >= mod[2] and serves(mod, line)


class Research(object):
    def __init__(self, hub, cc, record=None, store=None, clock=None):
        self.hub, self.cc = hub, cc
        self.clock = clock or (lambda: 0)  # minutes, the unit of a plan's stamp
        self.settings = None
        self.record = record
        self.store = store or (lambda value: None)
        self.restart()

    def restart(self):
        """A new preparation. Commands sent for an earlier one no longer count."""
        self.phase = self.target = self.problem = None
        self.ready = False
        self.tries = {}
        self.hold = 0.
        self.fitted = None    # the slots are readable on the management page only, so check once
        self.supplied = None  # the same for the consumable
        self.opened = None    # (window, target) that this task itself asked for
        self.strange = None   # (window, since, closings sent) of one that came up by itself
        self.covered = False
        self.clear = False    # the rounds are complete and no window of this task is left open

    def save(self, **changes):
        record = dict(self.record, **changes)
        self.store(record)    # raises before anything relies on the new value
        self.record = record

    def account(self, tree):
        """Keep the round counter in step with the tree. Returns (finished, index of the best ship).

        A ship below the chosen start does not count: the line is still to be reached."""
        s = self.settings
        place = position(s['line'], tree)
        if place is None:
            return None
        done, at = place = place[0], place[1] if (place[1] or 0) >= first(s) else None
        if (self.record is None or self.record.get('stamp') != s['stamp'] or self.record.get('line') != s['line']):
            record = fresh_record(s, self.clock())
            self.store(record)
            self.record = record
        if not self.record['open'] and not done and not self.earned(s['line'], tree, at):
            self.save(open=1)
        elif self.record['open'] and done:
            self.save(open=0, cycles=self.record['cycles']+1)
        return place

    def agreed(self):
        return bool(self.settings['agree'] and not self.record['lost'])

    def earned(self, line, tree, at):
        """The last unresearched ship is paid for already, so this is the end of an old round."""
        if at != len(LINES[line])-2:
            return False
        own = self.own().get(LINES[line][at])
        return own is not None and self.gathered(line, tree, at, own) >= need(line, at)

    def gathered(self, line, tree, at, own):
        # The client's price of the next ship holds every module still missing on the way to it, the
        # top hull here. What it no longer asks for is paid.
        cost = tree[LINES[line][at+1]]['cost']
        return int(own.exp or 0)+(max(0, need(line, at)-cost) if cost else 0)

    # ---- what the client shows now ------------------------------------------------------
    def rows(self, name):
        return self.hub.getEntityCollections(name) or []

    def one(self, name):
        rows = self.rows(name)
        if len(rows) == 1:
            return rows[0][getattr(self.cc, name)]

    def tree(self):
        cc, wanted, out = self.cc, [s for ships in LINES.values() for s in ships], {}
        for e in self.rows('upgradableShipInfo'):
            info = e[cc.upgradableShipInfo]
            if info.id in wanted:
                # `expDeficit` is what the experience aboard and the free one together still lack.
                out[int(info.id)] = {'explored': info.isExplored is True, 'open': info.dependencyResearched is True,
                                     'cost': int(info.totalCostXP or 0), 'short': int(getattr(info, 'expDeficit', 0) or 0)}
        return out

    def own(self):
        cc, wanted, out = self.cc, [s for ships in LINES.values() for s in ships], {}
        for e in self.rows('ownShip'):
            ident = e[cc.ship].id
            if ident in wanted:
                out[int(ident)] = e[cc.ownShip]
        return out

    def routes(self):
        return [r[self.cc.route].name for r in self.rows('route') if r[self.cc.route].isActive is True]

    def top(self):
        windows = self.one('windowManager')
        if windows.currentTopWindow == DOCK:
            # The chat strip stays above the full-screen view of a reset and above its question.
            for name in windows.windowQueue or ():
                if name in (W_DROP, W_CONFIRM):
                    return W_CONFIRM if W_CONFIRM in list(windows.windowQueue) else W_DROP
        return windows.currentTopWindow

    def prices(self, key):
        cc, found = self.cc, set()
        for e in self.rows('itemPrice'):
            price = e[cc.itemPrice]
            if str(price.id).split('.')[0].split('_')[0] == '%d' % key and price.currency not in ('exp', 'value'):
                found.add((str(price.currency), int(price.finalPrice)))
        return found

    def credits_for(self, key, limit):
        """A purchase has exactly one offer, in credits, no dearer than the list price."""
        found = self.prices(key)
        if len(found) != 1 or list(found)[0][0] != 'credits' or not 0 <= list(found)[0][1] <= limit:
            raise Blocked(u'价格与预期不符')
        if list(found)[0][1] > self.one('accountResource').credits:
            raise Blocked(u'银币不足')

    # ---- progress for the plan page -----------------------------------------------------
    def progress(self):
        s = self.settings
        if s is None:
            return None
        tree = self.tree()
        place = self.account(tree)
        if place is None:
            return None
        done, at = place
        line, ships, ahead = s['line'], LINES[s['line']], resets(s, self.record)
        index = len(ships)-1 if done else first(s) if at is None else at
        own = self.own().get(ships[index])
        finished = self.record['cycles'] >= s['rounds']
        xp = self.gathered(line, tree, index, own) if own is not None and not done else 0
        return {'line': line, 'mode': s['mode'], 'position': s['at'], 'rounds': s['rounds'],
                'cycles': self.record['cycles'], 'open': self.record['open'], 'resets': ahead, 'missing': gaps(s, at, ahead, self.agreed()),
                'done': finished, 'at': -1 if at is None and not done else index, 'first': first(s), 'ship': ships[index],
                'owned': own is not None, 'need': need(line, index),
                'xp': xp, 'left': 0 if finished else battles(s, index if self.record['open'] else None, xp, ahead), 'lost': self.record['lost'],
                'phase': LABELS.get(self.phase), 'target': self.target, 'ready': self.ready, 'problem': self.problem, 'covered': self.covered, 'clear': self.clear}

    # ---- one command at a time ----------------------------------------------------------
    def step(self, now):
        """Return (host, kind, name, arguments) to send, or None while waiting or finished."""
        self.ready = self.clear = False
        try:
            if self.one('windowManager') is not None:
                closing = self.stray(now)
                if closing or self.strange:
                    return closing
            found = self.decide()
            self.problem = None
        except Wait:
            return
        except Blocked as exc:
            self.problem = exc.args[0]
            return
        if found is None:
            # The client follows a research with its own purchase window. It is closed before this counts as complete.
            self.clear = now >= self.hold and self.complete() and self.top() not in WINDOWS
            return
        if now < self.hold:
            return
        key = (found[2], tuple(sorted(found[3].items())) or self.top())
        count, last = self.tries.get(key, (0, 0.))
        if now-last < 2.5 and count:
            return
        if count >= (1 if found[2] == 'dropShipsBranch' else 2 if found[2] in ONCE else 6):
            if now-last > 12:
                self.problem = u'%s未生效' % LABELS[self.phase]
            return
        self.tries[key] = (count+1, now)
        # The client updates its data after a submission. Judge nothing before that.
        self.hold = now+(4. if found[2] in ONCE else .8)
        return found

    def look(self):
        top = self.one('windowManager') and self.top() or ''
        self.covered = top in COVERS
        return top

    def complete(self):
        return self.settings is not None and self.record is not None and self.record['cycles'] >= self.settings['rounds']

    def close(self):
        return PREVIEW if self.top() == W_DROP else WINDOW, REQUEST, 'closeWindow', {}

    def stray(self, now):
        """Cancel a question that the client put over the port by itself. Nothing is ever accepted here."""
        top = self.look()
        if not top.startswith('ModalWindow') or top in WINDOWS:
            self.strange = None
        elif self.strange is None or self.strange[0] != top:
            self.strange = (top, now, 0)
        elif now-self.strange[1] > 2. and not self.covered:
            if self.strange[2] >= 6:
                self.problem = u'客户端窗口未关闭'
                return
            self.strange = (top, now, self.strange[2]+1)
            return WINDOW, REQUEST, 'closeWindow', {}

    def window(self, name, target, opener, submit):
        """Open a confirmation window for one target, then submit inside that window only."""
        top = self.top()
        if top == name and self.opened == (name, target):
            return submit() if callable(submit) else submit
        if top in WINDOWS:
            self.opened = None
            return self.close()
        if top != DOCK:
            raise Wait()
        self.opened = (name, target)
        return opener

    def decide(self):
        s = self.settings
        resource = self.one('accountResource')
        if s is None or resource is None or self.one('windowManager') is None:
            return
        if resource.operationsLocked is not False:
            return
        tree = self.tree()
        place = self.account(tree)
        if place is None:
            return
        if self.complete():
            return self.close() if self.top() in WINDOWS else None
        done, at = place
        ahead = resets(s, self.record)
        # Without consent everything before the next reset still runs. The reset itself never does.
        if gaps(s, at, ahead if self.agreed() else 0, self.agreed()):
            raise Blocked(u'研发设置不完整')
        line, ships = s['line'], LINES[s['line']]
        if not done or self.agreed():
            self.captain(first(s) if at is None else at)  # known to be there before anything is spent
        if done:
            self.phase = 'reset'
            return self.reset(line, ships)
        own = self.own()
        if at is None:
            self.phase = 'direct'
            ship = ships[first(s)]
            return self.direct(ship, reach(line, first(s)), tree[ship])
        ship = ships[at]
        if ship not in own:
            self.phase = 'buy'
            return self.buy(ship, SHIP_COST[line][at][1])
        mine, target, hull = own[ship], ships[at+1], HULLS[line][at]
        if mine.isLocked is not False or mine.isInFormation is not False:
            raise Wait()
        # Only this ship's own experience pays. Free experience is never touched here.
        if tree[target]['open'] and 0 < tree[target]['cost'] <= mine.exp:
            self.phase, self.target = 'research', target
            return self.research(target, tree[target]['cost'] > SHIP_COST[line][at+1][0])
        top, routes = self.top(), self.routes()
        if top not in WINDOWS and 'main' not in routes and 'management' not in routes:
            self.phase = self.phase or 'mods'
            return BAR, ACTION, 'navigateTo', {'route': 'main'}
        if self.one('shipSelection').currentShipId != ship:
            self.phase = 'mods'
            if top in WINDOWS:
                return self.close()
            return BAR, ACTION, 'selectShip', {'shipId': float(ship)}
        return ((self.hull(ship, mine, hull) if hull and not s['stock'] else None) or self.upgrades(ship, LEVELS[line][at])
                or self.consumable(ship) or self.flags() or self.boosts() or self.crew(ship, at, own) or self.sail())

    def direct(self, ship, limit, row):
        """Reach the first ship of the plan with free experience, from wherever the line stands."""
        args = {'shipId': float(ship)}
        offers = [e[self.cc.shipCrossResearchInfo] for e in self.rows('upgradableShipInfo') if e[self.cc.upgradableShipInfo].id == ship]
        total = getattr(offers[0], 'shipsCrossResearchCostXP', None) if offers else None
        picked = self.one('shipSelection').currentShipIdForResearch == ship
        if not total and row['open'] and picked:
            total = row['cost']  # the next ship in the tree has its own price, and its own shortfall
        if not total:
            # The client works this price out when the ship is picked in the tech tree, and for that ship only.
            # Without it the window asks for nothing. A ship still picked from an earlier round is picked anew.
            if self.top() in WINDOWS:
                return self.close()
            return BAR, ACTION, 'selectShipForResearch', {'shipId': 0. if picked else float(ship)}
        if total > limit*1.05:
            raise Blocked(u'价格与预期不符')
        free = getattr(offers[0], 'researchPriceFreeExp', None) or 0
        if free > self.one('accountResource').freeXP or row['open'] and row['short'] > 0:
            raise Blocked(u'全局经验不足')
        return self.window(W_SHIP, ship, (BAR, ACTION, 'researchShip', args), (WINDOW, REQUEST, 'doResearchShip', args))

    def research(self, ship, hull):
        args = {'shipId': float(ship)}
        if hull:
            # The hull still missing is researched along with the ship and never bought. As in `direct`,
            # the client works that out for the ship picked in the tech tree only.
            if self.one('shipSelection').currentShipIdForResearch != ship:
                return self.close() if self.top() in WINDOWS else (BAR, ACTION, 'selectShipForResearch', args)
            if any(getattr(e[self.cc.shipCrossResearchInfo], 'researchPriceFreeExp', None) for e in self.rows('upgradableShipInfo')
                   if e[self.cc.upgradableShipInfo].id == ship):
                raise Blocked(u'价格与预期不符')
        return self.window(W_SHIP, ship, (BAR, ACTION, 'researchShip', args), (WINDOW, REQUEST, 'doResearchShip', args))

    def buy(self, ship, limit):
        args = {'shipId': float(ship)}
        self.credits_for(ship, limit)
        if not self.one('accountResource').slotsNum > 0:
            raise Blocked(u'没有空余船位')
        return self.window(W_BUY_SHIP, ship, (BAR, ACTION, 'purchaseShip', args),
                           (WINDOW, REQUEST, 'buyShip', dict(args, hireCrew=False, trainingType=0, buySlot=False)))

    def reset(self, line, ships):
        # Irreversible. Consent belongs to this saved plan and covers only its ordered rounds.
        if not self.agreed():
            raise Blocked(u'未同意自动重置')
        if self.one('accountResource').freeXP < reach(line, first(self.settings)):
            raise Blocked(u'全局经验不足')
        if self.one('paragonSeason').enabled is not True:
            raise Blocked(u'当前无法重置线路')
        args = {'shipId': float(ships[-1])}
        top, info = self.top(), self.one('paragonInfo')
        if top == W_CONFIRM and self.opened == (W_CONFIRM, ships[-1]):
            listed = [int(x['id'] if isinstance(x, dict) else x.id) for x in info.shipsToReset]
            if info.denyReasons or any(ship not in listed for ship in ships):
                raise Blocked(u'当前无法重置线路')
            return WINDOW, REQUEST, 'dropShipsBranch', {'shipID': float(ships[-1])}
        if top == W_DROP and self.opened in ((W_DROP, ships[-1]), (W_CONFIRM, ships[-1])):
            self.opened = (W_CONFIRM, ships[-1])
            return PREVIEW, REQUEST, 'showModalParagonsDropBranchConfirmation', args
        return self.window(W_DROP, ships[-1], (BAR, REQUEST, 'showModalParagonsDropBranch', args), None)

    def hull(self, ship, mine, hull):
        self.phase = 'mods'
        rows = [e[self.cc.module] for e in self.rows('module') if e[self.cc.module].id == hull[0]]
        if len(rows) != 1:
            return BAR, ACTION, 'navigateTo', {'route': 'management'}
        row, ids = rows[0], {'shipId': float(ship), 'moduleId': float(hull[0])}
        if row.isInstalled is True:
            return
        if row.isExplored is not True:
            if mine.exp < hull[1]:
                return
            return self.window(W_MODULE, hull[0], (BAR, REQUEST, 'openResearchModuleWindow', {'modulePK': float(hull[0])}),
                               (WINDOW, REQUEST, 'researchModule', ids))
        if row.isPurchased is True:
            return BAR, ACTION, 'installModule', ids
        self.credits_for(hull[0], hull[2])
        if self.top() == W_BUY_MODULE and self.opened == (W_MODULE, hull[0]):
            self.opened = (W_BUY_MODULE, hull[0])  # the client follows its own research window with this one
        return self.window(W_BUY_MODULE, hull[0],
                           (BAR, REQUEST, 'openPurchaseAndInstallModuleWindow', {'modulePK': float(hull[0])}),
                           (WINDOW, REQUEST, 'purchaseAndInstallModule', ids))

    def upgrades(self, ship, level):
        if self.fitted == ship:
            return
        self.phase = 'mods'
        cc, s = self.cc, self.settings
        entities = {}
        for e in self.rows('modernization'):
            entities[str(e.id)] = e[cc.modernization]
        fields = {}
        for e in self.rows('modernizationSlot'):
            fields[int(e[cc.modernizationSlot].slotId)] = e
        # An unloaded slot looks empty. The client fills them in on the management page only.
        loaded = all(i in fields and len(fields[i][cc.modernizationSlot].allowedItemsIds or []) for i in slots(level))
        found = self.pending_upgrade(fields, entities, level) if loaded else None
        if loaded and found is None:
            self.fitted = ship
            return
        if 'management' not in self.routes():
            return BAR, ACTION, 'navigateTo', {'route': 'management'}
        if not loaded:
            raise Wait()
        slot, number, filled = found
        mod, stock = MODS[number][1], self.stock(entities, number)
        if not stock:
            self.credits_for(mod, 5000000)
        args = {'shipId': float(ship), 'slotId': slot, 'modAdd': float(mod),
                'mountFlag': 1 if stock and not filled else 0, 'unmountFlag': s['swap'] if filled else 0}
        return self.window(W_MOD, (slot, mod),
                           (BAR, REQUEST, 'showModernizationsPurchaseAndInstallWindow', {'slotId': slot, 'modId': float(mod)}),
                           (WINDOW, MODERNIZATION, 'setModernizations', args))

    def stock(self, entities, number):
        return max([0]+[int(m.numInStorage or 0) for m in entities.values() if m.modId == MODS[number][1]])

    def pending_upgrade(self, fields, entities, level):
        for slot in slots(level):
            installed = str(getattr(fields[slot][self.cc.equipmentSlot], 'installedEntityId', None))
            now = entities[installed].modId if installed in entities else 0
            number = self.choice(slot, level, entities, now)
            if MODS[number][1] != now:
                return slot, number, bool(now)

    def choice(self, slot, level, entities, now):
        """The preset, or this slot's recommended upgrade when an Armory item has run out."""
        line, number = self.settings['line'], self.settings['m%d' % (slot+1)]
        if fitting(number, slot, level, line) and (MODS[number][4] or MODS[number][1] == now or self.stock(entities, number)):
            return number
        marked = [k for k in sorted(MODS) if fitting(k, slot, level, line) and MODS[k][4]
                  and any(m.modId == MODS[k][1] and m.isRecommended is True for m in entities.values())]
        return marked[0] if marked else RECOMMENDED[slot]

    def consumable(self, ship):
        """The chosen one where a slot takes more than one. Changing it is free and the ship keeps it."""
        line, cc = self.settings['line'], self.cc
        if line not in CHOICES or self.supplied == ship:
            return
        self.phase = 'item'
        slot, wanted = CHOICES[line][0], CONSUMABLES[self.settings['item']]
        fit = [e[cc.ability] for e in self.rows('ability')]
        fit = [a for a in fit if a.slotId == slot and a.abilId == wanted]
        if fit and fit[0].isInstalled is True:
            self.supplied = ship
            return
        if 'management' not in self.routes():
            return BAR, ACTION, 'navigateTo', {'route': 'management'}
        if not fit:
            raise Wait()
        return BAR, REQUEST, 'consumableClicked', {'abilityId': float(wanted), 'slotId': slot}

    def counted(self, kind):
        out = {}
        for e in self.rows(kind):
            item = e[getattr(self.cc, kind)]
            out[int(item.id)] = (item.isInstalled is True, int(getattr(e[self.cc.countComponent], 'value', 0) or 0), item.canBuy is True)
        return out

    def payable(self, ident, gold=False):
        """One offer that the account can pay, in doubloons only where the player allowed them."""
        found = list(self.prices(ident))
        if len(found) != 1 or found[0][0] not in (('credits', 'gold') if gold else ('credits',)):
            return False
        return 0 <= found[0][1] <= getattr(self.one('accountResource'), found[0][0])

    def flags(self):
        self.phase = 'flags'
        s, have = self.settings, self.counted('signal')
        wanted = [SIGNALS[i] for i in chosen(s['flags'])]
        for ident in have:
            if have[ident][0] and ident not in wanted:
                return BAR, ACTION, 'uninstallSignal', {'exteriorId': float(ident)}
        for ident in wanted:
            installed, count, buyable = have.get(ident, (False, 0, False))
            if count:
                if not installed:
                    return BAR, ACTION, 'installSignal', {'exteriorId': float(ident)}
            elif s['flagbuy'] and buyable and self.payable(ident):
                # Out of stock: it has to be bought first, in the client's own purchase window.
                return self.window(W_FLAG, ident,
                                   (BAR, REQUEST, 'buySignalModal' if installed else 'buyAndInstallSignalModal', {'_id': float(ident), '_isSignalInstalled': installed}),
                                   (WINDOW, REQUEST, 'buySignal' if installed else 'buyAndInstallSignal', {'exteriorId': float(ident)}))
        return self.repeat('autopurchaseSignals', 'isAutoBuy', bool(s['flagbuy'] and wanted))

    def boosts(self):
        self.phase = 'boosts'
        s, have, wanted = self.settings, self.counted('ecoBoost'), []
        for i, levels in enumerate(BOOSTS):
            level = s['b%d' % (i+1)]
            target = levels[level-1] if level != NO_BOOST else None
            installed, count, buyable = have.get(target, (False, 0, False))
            buy = not count and s['boostbuy'] and buyable and self.payable(target, gold=True)
            if target is not None and (installed or count or buy):
                wanted.append(target)
                if buy:
                    return self.window(W_BOOST, target,
                                       (BAR, REQUEST, 'buyAndInstallEcoBoostModal', {'_ecoBoostId': float(target), '_isCommonBoost': True}),
                                       (WINDOW, REQUEST, 'buyAndInstallEcoBoost', {'boostId': float(target)}))
                if not installed:
                    return BAR, ACTION, 'installEcoBoost', {'boostId': float(target)}
            else:
                for ident in levels:
                    if have.get(ident, (False,))[0]:
                        return BAR, ACTION, 'uninstallEcoBoost', {'boostId': float(ident)}
        buying = s['boostbuy'] and any(have[i][2] for i in wanted)
        return self.repeat('autoPurchaseEcoBoost', 'enabled', bool(buying))

    def repeat(self, command, argument, wanted):
        """The client's own refill switch for this ship."""
        ship = self.one('shipSelection').currentShipId
        field = 'autopurchaseSignals' if command == 'autopurchaseSignals' else 'autopurchaseCamoboosts'
        now = getattr(self.own()[int(ship)], field, None)
        if type(now) is bool and now != wanted:
            return BAR, ACTION, command, {argument: wanted}

    def captain(self, at):
        wanted = self.settings[CREW[self.settings['line']][at]]
        rows = self.rows('crew')
        if not len(rows):
            raise Wait()
        for e in rows:
            man = e[self.cc.crew]
            if man.id == wanted and not man.timeRent and man.isInBattle is not True:
                return wanted, man
        raise Blocked(u'指定的舰长不可用')

    def crew(self, ship, at, own):
        self.phase = 'crew'
        s, cc = self.settings, self.cc
        wanted, man = self.captain(at)
        aboard = int(own[ship].crewId or 0)
        if aboard == wanted:
            return
        for ident in (aboard, wanted if man.shipID else 0):
            if ident:
                if self.one('crewData').canDisassignCrew is not True:
                    raise Blocked(u'预备队已满')
                return BAR, ACTION, 'disassignCrew', {'crewId': float(ident)}
        ids = {'crewId': float(wanted), 'shipId': float(ship)}
        if man.specializationID == ship:
            return BAR, ACTION, 'assignCrewToShip', ids
        if s['retrain'] not in (FREE, GOLD, ELITE):
            raise Blocked(u'未设置重新训练方式')

        def submit():
            kinds = [e for e in self.rows('retrainingOption') if e[cc.retrainingOption].type == s['retrain']]
            if len(kinds) != 1:
                raise Wait()
            # The free way has no price. Missing elite experience would quietly be filled with free experience.
            short = s['retrain'] != FREE and (kinds[0][cc.itemPrice].finalPrice >
                                              getattr(self.one('accountResource'), 'gold' if s['retrain'] == GOLD else 'eliteXP'))
            if kinds[0][cc.retrainingOption].blockReason or short:
                raise Blocked(u'达布隆不足' if s['retrain'] == GOLD else u'精英指挥官经验不足')
            return (WINDOW, REQUEST, 'assignAndRetrainCrew',
                    {'crewId': float(wanted), 'specialization': float(ship), 'retrainingType': s['retrain']})
        return self.window(W_CREW, (wanted, ship), (BAR, REQUEST, 'openRetrainCrewWindow', ids), submit)

    def sail(self):
        self.phase = 'sail'
        if self.top() in WINDOWS:
            return self.close()
        routes = self.routes()
        if 'main' not in routes or 'management' in routes:
            return BAR, ACTION, 'navigateTo', {'route': 'main'}
        if self.top() == DOCK:
            self.ready, self.problem = True, None

    # ---- data for the settings pages ----------------------------------------------------
    def stores(self):
        """Account facts the settings pages draw. Read only while a page is open."""
        cc, out = self.cc, {}
        tree = self.tree()
        resource = self.one('accountResource')
        for name in ('gold', 'credits', 'freeXP', 'eliteXP'):
            out[name] = int(getattr(resource, name, 0) or 0)
        for line in LINES:
            place = position(line, tree)
            out['line%d' % line] = -2 if place is None else -3 if place[0] else -1 if place[1] is None else place[1]
            out['full%d' % line] = int(bool(place) and not place[0] and self.earned(line, tree, place[1]))
            own = self.own().get(LINES[line][place[1]]) if place and place[1] is not None else None
            out['xp%d' % line] = self.gathered(line, tree, place[1], own) if own is not None else 0
        for e in self.rows('modernization'):
            mod = e[cc.modernization]
            for number, row in MODS.items():
                if row[1] == mod.modId:
                    out['mod%d' % number] = int(mod.numInStorage or 0)
        flags, cards = self.counted('signal'), self.counted('ecoBoost')
        for i, ident in enumerate(SIGNALS):
            out['flag%d' % i] = flags.get(ident, (0, 0))[1]
        for i, levels in enumerate(BOOSTS):
            for j, ident in enumerate(levels):
                out['boost%d%d' % (i+1, j+1)] = cards.get(ident, (0, 0))[1]
        return out

    def people(self, line):
        """Commanders who may serve on this line, those already on it first."""
        cc, ships, out = self.cc, LINES[line], []
        for e in self.rows('crew'):
            man = e[cc.crew]
            if man.timeRent or not man.specializationID or man.dismissDelay:
                continue
            if man.nation != NATIONS[line] and man.specializationID not in ships:
                continue
            out.append({'id': int(man.id), 'name': man.fullName, 'points': int(man.allSkillPoints or 0), 'spec': int(man.specializationID),
                        'ship': int(man.shipID or 0), 'face': str(man.baseUrl), 'over': str(man.overlayUrl or ''),
                        'rank': int(man.classificationId or 0)})
        out.sort(key=lambda c: (c['ship'] not in ships, c['spec'] not in ships, -c['points'], c['id']))
        return out[:60]


def battles(s, at, xp, ahead):
    """Estimate from the measured average of the rare ship experience bonus, scaled by the chosen one."""
    per = 12350*(.55+(FACTORS[s['b2']-1] if 1 <= s['b2'] <= 5 else 1))/9.55
    line, last = s['line'], len(LINES[s['line']])-1   # `at` is None when a reset comes first
    now = [max(0, need(line, i)-(xp if i == at else 0)) for i in range(last if at is None else at, last)]
    again = [need(line, i) for i in range(first(s), last)]*ahead
    return sum(int(-(-n//per)) for n in now+again)


def need(line, at):
    if at >= len(LINES[line])-1:
        return 0
    return (HULLS[line][at] or (0, 0))[1]+SHIP_COST[line][at+1][0]
