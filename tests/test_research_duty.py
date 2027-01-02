"""No client. A small model of the port answers the commands the research duty sends."""
from pathlib import Path
import sys
from types import SimpleNamespace as NS
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'sandbox/AutoTask'))
import AutoTaskResearch as R

ALL = [s for line in R.LINES.values() for s in line]


class CC:
    def __getattr__(self, name):
        return name


class Entity(dict):
    def __init__(self, ident=None, **parts):
        super().__init__(parts)
        self.id = ident


class Port:
    """Commands act only where the real client accepts them: page, window and price included."""
    def __init__(self, explored=(), owned=(), xp=None, free=3000000, credits=10**9):
        self.explored, self.owned = set(explored), dict((s, dict(hull='stock', mods={}, crew=0)) for s in owned)
        self.hulls = {}                       # researched, then bought
        self.xp = dict(xp or {})
        self.account = NS(gold=24269, credits=credits, freeXP=free, eliteXP=9000000, slotsNum=5, operationsLocked=False)
        self.selected, self.route, self.window, self.target = None, 'main', R.DOCK, None
        self.signals = {i: [False, 50] for i in R.SIGNALS}
        self.boost = {i: [False, 50] for row in R.BOOSTS for i in row}
        self.stock = {}
        self.people = {7: [0, R.LINES[2][2]], 8: [0, R.LINES[1][0]]}
        self.sent, self.spent, self.resets, self.refills = [], [], 0, {}
        self.freed = []                       # free experience each research took
        self.carried = {}                     # the consumable of every ship that has a choice, else the first
        self.broken = set()
        self.picked, self.offer = 0, None     # the ship picked in the tech tree and the price worked out then
        self.closed, self.season, self.gold_ok = 0, True, False
        self.short = 0                        # free experience the client would add to a research
        self.loading = False                  # the account has not arrived yet

    def line(self, ship):
        return next(k for k, v in R.LINES.items() if ship in v)

    def unlocked(self, ship):
        # The client opens the next ship with the ship before it, also while its top hull is missing.
        line = self.line(ship)
        at = R.LINES[line].index(ship)
        return at > 0 and R.LINES[line][at-1] in self.explored

    def missing(self, ship):
        line = self.line(ship)
        at = R.LINES[line].index(ship)
        hull = R.HULLS[line][at-1] if at else None
        return hull if hull and hull[0] not in self.hulls else None

    def total(self, ship):
        return self.cost(ship)[0]+(self.missing(ship) or (0, 0))[1]

    def best(self, ship):
        line = R.LINES[self.line(ship)]
        return max([i for i in range(line.index(ship)) if line[i] in self.explored] or [-1])

    def way(self, ship):
        """Every ship and hull still missing on the way to this one."""
        line, at, here = self.line(ship), R.LINES[self.line(ship)].index(ship), self.best(ship)
        return sum(self.total(s) for s in R.LINES[line][here+1:at+1]) if here >= 0 else R.reach(line, at)

    def aboard(self, ship):
        return self.xp.get(R.LINES[self.line(ship)][self.best(ship)], 0) if self.best(ship) >= 0 else 0

    def free_part(self, ship):
        # The ship before pays what it can, all of it once its own experience covers the next one.
        return self.short+max(0, self.way(ship)-self.aboard(ship))

    def cost(self, ship):
        line = self.line(ship)
        return R.SHIP_COST[line][R.LINES[line].index(ship)]

    def getEntityCollections(self, name):
        return getattr(self, 'c_'+name, list)()

    def c_accountResource(self): return [Entity(accountResource=self.account)]
    def c_windowManager(self):
        # The chat strip is reported above the full-screen windows of a reset.
        queue = ['Dock']+([R.W_DROP] if self.window in (R.W_DROP, R.W_CONFIRM) else [])+[w for w in (self.window,) if w != R.W_DROP]
        full = self.window in (R.W_DROP, R.W_CONFIRM)
        return [Entity(windowManager=NS(currentTopWindow=R.DOCK if full else self.window, windowQueue=tuple(queue+[R.DOCK]*full)))]
    def c_shipSelection(self): return [Entity(shipSelection=NS(currentShipId=self.selected, currentShipIdForResearch=self.picked))]
    def c_crewData(self): return [Entity(crewData=NS(canDisassignCrew=True))]
    def c_route(self): return [Entity(route=NS(name=n, isActive=True)) for n in ('port', self.route)]
    def c_paragonInfo(self):
        ships = R.LINES[self.line(self.target)] if self.window in (R.W_DROP, R.W_CONFIRM) else ()
        return [Entity(paragonInfo=NS(denyReasons=0, shipsToReset=[{'id': s} for s in ships]))]

    def c_upgradableShipInfo(self):
        if self.loading:
            return [Entity(upgradableShipInfo=NS(id=s, isExplored=False, dependencyResearched=False, totalCostXP=0, expDeficit=0), shipCrossResearchInfo=None) for s in ALL]
        return [Entity(upgradableShipInfo=NS(id=s, isExplored=s in self.explored, dependencyResearched=self.unlocked(s),
                                             totalCostXP=self.total(s), expDeficit=max(0, self.total(s)-self.aboard(s)-self.account.freeXP)),
                       shipCrossResearchInfo=NS(shipsCrossResearchCostXP=self.offer, researchPriceFreeExp=self.picked and self.free_part(s))
                       if s == self.picked else None)
                for s in ALL]

    def c_ownShip(self):
        if self.loading:
            return []
        return [Entity(ship=NS(id=s), ownShip=NS(exp=self.xp.get(s, 0), isLocked=False, isInFormation=False, crewId=v['crew'],
                       autopurchaseSignals=self.refills.get((s, 'f'), False), autopurchaseCamoboosts=self.refills.get((s, 'b'), False)))
                for s, v in self.owned.items()]

    def c_module(self):
        for line, ships in R.LINES.items():
            if self.selected in ships[:-1] and R.HULLS[line][ships.index(self.selected)]:
                ident = R.HULLS[line][ships.index(self.selected)][0]
                return [Entity(module=NS(id=ident, isExplored=ident in self.hulls, isPurchased=self.hulls.get(ident) == 'bought',
                                         isInstalled=self.owned[self.selected]['hull'] == ident))]
        return []

    def c_modernization(self):
        return [Entity(n, modernization=NS(modId=row[1], numInStorage=self.stock.get(n, 0), isRecommended=n in R.RECOMMENDED))
                for n, row in R.MODS.items()]

    def c_modernizationSlot(self):
        line = self.line(self.selected)
        level, here = R.LEVELS[line][R.LINES[line].index(self.selected)], self.route == 'management'
        return [Entity(modernizationSlot=NS(slotId=i, allowedItemsIds=[1] if here else []),
                       equipmentSlot=NS(installedEntityId=self.owned[self.selected]['mods'].get(i) if here else None))
                for i in R.slots(level)]

    def c_ability(self):
        line = self.line(self.selected)
        if line not in R.CHOICES:
            return []
        slot, fit = R.CHOICES[line]
        return ([Entity(ability=NS(slotId=0, abilId=4284653488, isInstalled=True))]
                + [Entity(ability=NS(slotId=slot, abilId=R.CONSUMABLES[n], isInstalled=self.carried.get(self.selected, fit[0]) == n)) for n in fit])

    def c_itemPrice(self):
        rows = [(s, self.cost(s)[1]) for s in ALL]+[(h[0], h[2]) for hs in R.HULLS.values() for h in hs if h]
        rows += [(row[1], 1000000) for row in R.MODS.values() if row[4]]
        rows += [(i, 120000) for i in self.signals]
        return ([Entity(itemPrice=NS(id='%d.x' % i, currency='credits', finalPrice=c)) for i, c in rows]
                +[Entity(itemPrice=NS(id='%d_1.x' % i, currency='gold', finalPrice=40)) for i in self.boost])

    def counted(self, kind, rows):
        return [Entity(**{kind: NS(id=i, isInstalled=v[0], canBuy=True), 'countComponent': NS(value=v[1])}) for i, v in rows.items()]

    def c_signal(self): return self.counted('signal', self.signals)
    def c_ecoBoost(self): return self.counted('ecoBoost', self.boost)
    def c_crew(self):
        return [Entity(crew=NS(id=i, timeRent=0, isInBattle=False, shipID=v[0], specializationID=v[1], dismissDelay=0,
                               nation=R.NATIONS[self.line(v[1])], fullName='A', level=11, allSkillPoints=10, baseUrl='a', overlayUrl='', classificationId=0)) for i, v in self.people.items()]

    def c_retrainingOption(self):
        prices = {2: ('gold', 500), 3: ('elite', 200000)}
        return [Entity(retrainingOption=NS(type=k, blockReason=0), itemPrice=NS(currency=prices[k][0], finalPrice=prices[k][1]) if k > 1 else None)
                for k in (1, 2, 3)] if self.window == R.W_CREW else []

    def c_paragonSeason(self): return [Entity(paragonSeason=NS(enabled=self.season))]

    def pay(self, what, price):
        assert self.account.credits >= price
        self.account.credits -= price
        self.spent.append((what, price))

    def run(self, host, kind, name, args):
        self.sent.append((name, args))
        if name in self.broken:
            return
        ship, modal = int(args.get('shipId', 0)), self.window != R.DOCK
        assert host == (R.PREVIEW if self.window == R.W_DROP else R.WINDOW if modal else R.BAR), (name, self.window)
        if name == 'closeWindow':
            self.window = R.W_DROP if self.window == R.W_CONFIRM else R.DOCK
            self.closed += 1
        elif name == 'navigateTo': self.route = args['route']
        elif name == 'selectShip':
            assert ship in self.owned
            self.selected = ship
        elif name == 'selectShipForResearch':
            if ship != self.picked:           # picking the same ship again works nothing out
                self.picked = ship
                # A ship next in the tree is priced by itself only.
                self.offer = None if not ship else 0 if ship in self.explored or self.unlocked(ship) and not self.missing(ship) else self.way(ship)
        elif name in ('researchShip', 'purchaseShip'):
            self.window, self.target = (R.W_SHIP if name == 'researchShip' else R.W_BUY_SHIP), ship
        elif name == 'doResearchShip':
            assert self.window == R.W_SHIP and self.target == ship and ship not in self.explored
            line, price, free, here = R.LINES[self.line(ship)], self.way(ship), self.free_part(ship), self.best(ship)
            at = line.index(ship)
            assert self.unlocked(ship) and not self.missing(ship) and not free or self.picked == ship, 'the window showed no price'
            self.account.freeXP -= free
            assert self.account.freeXP >= 0
            if here >= 0:
                self.xp[line[here]] = self.aboard(ship)-(price-free)
            self.freed.append((ship, free))
            self.offer = 0
            for s in line[max(here, 0):at+1]:
                if self.missing(s):
                    self.hulls[self.missing(s)[0]] = 'known'
            self.explored.update(line[:at+1])
            # The client offers the purchase at once, unless it cannot be paid.
            self.window = R.W_BUY_SHIP if self.account.credits >= self.cost(ship)[1] else R.DOCK
        elif name == 'buyShip':
            assert self.window == R.W_BUY_SHIP and ship in self.explored and ship not in self.owned
            self.pay(ship, self.cost(ship)[1])
            self.owned[ship] = dict(hull='stock', mods={}, crew=0)
            self.window, self.selected, self.route = R.DOCK, ship, 'default_ship_preview'
        elif name in ('openResearchModuleWindow', 'openPurchaseAndInstallModuleWindow'):
            self.window = R.W_MODULE if 'Research' in name else R.W_BUY_MODULE
        elif name == 'researchModule':
            self.xp[ship] -= 52000 if self.line(ship) == 2 and ship == R.LINES[2][0] else R.HULLS[self.line(ship)][R.LINES[self.line(ship)].index(ship)][1]
            assert self.xp[ship] >= 0
            self.hulls[int(args['moduleId'])] = 'known'
            self.window = R.W_BUY_MODULE      # the client opens the purchase by itself
        elif name == 'purchaseAndInstallModule':
            self.pay(args['moduleId'], 1)
            self.hulls[int(args['moduleId'])] = 'bought'
            self.owned[ship]['hull'] = int(args['moduleId'])
            self.window = R.DOCK
        elif name == 'installModule': self.owned[ship]['hull'] = int(args['moduleId'])
        elif name == 'showModernizationsPurchaseAndInstallWindow': self.window = R.W_MOD
        elif name == 'setModernizations':
            n = next(k for k, row in R.MODS.items() if row[1] == args['modAdd'])
            old = self.owned[ship]['mods'].get(args['slotId'])
            assert bool(old) == bool(args['unmountFlag']) and (args['unmountFlag'] != 2 or self.gold_ok)
            if self.stock.get(n): self.stock[n] -= 1
            else:
                assert R.MODS[n][4], 'an Armory upgrade cannot be bought here'
                self.pay(n, 1000000)
            self.owned[ship]['mods'][args['slotId']] = str(n)
            self.window = R.DOCK
        elif name == 'consumableClicked':
            assert self.route == 'management' and args['slotId'] == R.CHOICES[self.line(self.selected)][0]
            self.carried[self.selected] = next(n for n, i in R.CONSUMABLES.items() if i == args['abilityId'])
        elif name in ('installSignal', 'uninstallSignal'):
            assert name[0] == 'u' or self.signals[int(args['exteriorId'])][1], 'mounts nothing when out of stock'
            self.signals[int(args['exteriorId'])][0] = name[0] == 'i'
        elif name in ('buySignalModal', 'buyAndInstallSignalModal', 'buyAndInstallEcoBoostModal'):
            self.window = R.W_FLAG if 'Signal' in name else R.W_BOOST
            self.target = int(args.get('_id') or args['_ecoBoostId'])
        elif name in ('buySignal', 'buyAndInstallSignal'):
            assert self.target == int(args['exteriorId']) and self.signals[self.target][0] == (name == 'buySignal')
            self.pay(self.target, 120000)
            self.signals[self.target] = [True, 1]
            self.window = R.DOCK
        elif name == 'buyAndInstallEcoBoost':
            assert self.target == int(args['boostId']) and self.gold_ok
            self.account.gold -= 40
            self.boost[self.target][1] = 1
            self.window = R.DOCK
            for row in R.BOOSTS:
                if self.target in row:
                    for i in row: self.boost[i][0] = i == self.target
        elif name == 'installEcoBoost':
            assert self.boost[int(args['boostId'])][1], 'mounts nothing when out of stock'
            for row in R.BOOSTS:
                if int(args['boostId']) in row:
                    for i in row: self.boost[i][0] = i == int(args['boostId'])
        elif name == 'uninstallEcoBoost': self.boost[int(args['boostId'])][0] = False
        elif name == 'autopurchaseSignals': self.refills[self.selected, 'f'] = args['isAutoBuy']
        elif name == 'autoPurchaseEcoBoost': self.refills[self.selected, 'b'] = args['enabled']
        elif name == 'disassignCrew':
            man = self.people[int(args['crewId'])]
            self.owned[man[0]]['crew'] = man[0] = 0
        elif name == 'assignCrewToShip':
            man = self.people[int(args['crewId'])]
            assert man == [0, ship] and not self.owned[ship]['crew']
            man[0], self.owned[ship]['crew'] = ship, int(args['crewId'])
        elif name == 'openRetrainCrewWindow': self.window = R.W_CREW
        elif name == 'assignAndRetrainCrew':
            ship = int(args['specialization'])  # the window carries no separate ship
            self.people[int(args['crewId'])] = [ship, ship]
            self.owned[ship]['crew'] = int(args['crewId'])
            self.window = R.DOCK
        elif name in ('showModalParagonsDropBranch', 'showModalParagonsDropBranchConfirmation'):
            self.window, self.target = (R.W_CONFIRM if name.endswith('mation') else R.W_DROP), ship
        elif name == 'dropShipsBranch':
            assert self.window == R.W_CONFIRM
            ships = R.LINES[self.line(int(args['shipID']))]
            for s in ships:
                self.explored.discard(s); self.owned.pop(s, None); self.xp.pop(s, None)
            for man in self.people.values():
                if man[0] in ships: man[0] = 0    # sold ships send their commanders to the reserve
            for h in R.HULLS[self.line(ships[0])]:
                if h: self.hulls.pop(h[0], None)
            self.resets += 1
            self.window = R.W_DROP   # the view below may stay open
        else:
            raise AssertionError(name)


def settings(line, **more):
    raw = dict(line=line, start=R.LEVELS[line][0], mode=1, rounds=1, agree=0, stamp=5, swap=8, flags=0b1011, noflags=0, flagbuy=1, boostbuy=0, retrain=3,
               at=3, m1=30, m2=20, m3=12, m4=23, m5=27, m6=74, b1=2, b2=3, b3=2, b4=9, c1=7, c2=7, c3=7, c4=7)
    raw.update(more)
    return R.parse(raw)


class ResearchDuty(unittest.TestCase):
    def duty(self, port, record=None, **more):
        self.saved = []
        duty = R.Research(port, CC(), record, self.saved.append)
        duty.settings = settings(**more)
        self.now = 0.
        return duty

    def prepare(self, port, duty, limit=400):
        """Until the ship may sail, the rounds are complete, or a condition needs the player."""
        duty.restart()
        for _ in range(limit*5):
            self.now += .2
            command = duty.step(self.now)
            if command:
                port.run(*command)
            if duty.ready:
                return 'ready'
            if duty.problem:
                return duty.problem
            if duty.progress()['done'] and duty.clear:
                self.assertEqual(port.window, R.DOCK)
                return 'done'
        self.fail('no decision: %s %s %s' % (duty.phase, port.window, port.sent[-4:]))

    def play(self, port, duty, gain=60000, most=200):
        sailed = []
        for _ in range(most):
            found = self.prepare(port, duty)
            if found != 'ready':
                return found, sailed
            self.assertEqual((port.window, port.route), (R.DOCK, 'main'))
            sailed.append(port.selected)
            port.xp[port.selected] = port.xp.get(port.selected, 0)+gain
        self.fail('never finished')

    def test_one_round_from_the_middle_needs_no_reset_and_never_buys_tier_ten(self):
        first, second, last = R.LINES[2]
        port = Port(explored={first}, owned=[first], xp={first: 1333})
        duty = self.duty(port, line=2)
        self.assertEqual(self.play(port, duty)[0], 'done')
        self.assertIn(last, port.explored)
        self.assertNotIn(last, port.owned)
        self.assertEqual(duty.progress()['target'], last)
        self.assertEqual((port.resets, port.account.freeXP), (0, 3000000))
        self.assertEqual(port.owned[second]['mods'], {0: '30', 1: '20', 2: '12', 3: '23', 4: '27', 5: '74'})
        self.assertEqual(len(port.owned[first]['mods']), 5)  # the ship left behind keeps everything
        self.assertEqual(port.people[7], [second, second])
        self.assertEqual(self.saved[-1], {'stamp': 5, 'line': 2, 'cycles': 1, 'open': 0, 'lost': 0})

    def test_a_missing_top_hull_is_not_counted_as_gathered(self):
        """Los Andes of 2027-01-02 after its 30,037 experience: shown as 84,037, its hull still to research."""
        for line, ships in R.LINES.items():
            at = len(ships)-2
            hull, need = R.HULLS[line][at], R.need(line, at)
            port = Port(explored=ships[:-1], owned=[ships[at]], xp={ships[at]: 30037})
            found = self.duty(port, line=line, agree=1).progress()
            self.assertEqual((found['xp'], found['need'], found['resets']), (30037, need, 0))
            port.hulls[hull[0]] = 'bought'
            self.assertEqual(self.duty(port, line=line, agree=1).progress()['xp'], 30037+hull[1])
            # Short of the whole price by one the round is still on. With it the next step is a reset.
            port.hulls.clear()
            for xp, ahead in ((need-1, 0), (need, 1)):
                port.xp[ships[at]] = xp
                self.assertEqual(self.duty(port, line=line, agree=1).progress()['resets'], ahead)

    def test_without_the_top_hull_the_line_costs_the_same_experience_and_fewer_credits(self):
        for line, ships in R.LINES.items():
            with self.subTest(line=line):
                paid = {}
                for stock in (0, 1):
                    port = Port()
                    done, sailed = self.play(port, self.duty(port, line=line, stock=stock))
                    self.assertEqual((done, port.resets, port.account.freeXP), ('done', 0, 3000000-R.DIRECT[line]))
                    hulls = {h[0] for h in R.HULLS[line] if h}
                    self.assertEqual(hulls & {what for what, _ in port.spent}, set() if stock else hulls)
                    self.assertEqual([port.owned[s]['hull'] == 'stock' for s in ships[:-1]], [bool(stock) or not h for h in R.HULLS[line][:-1]])
                    self.assertEqual(set(port.hulls), hulls, 'researched either way')
                    paid[stock] = (len(sailed), {s: port.xp[s] for s in ships[:-1]})
                self.assertEqual(paid[0], paid[1])

    def test_the_top_hull_follows_its_setting_during_a_ship(self):
        first, second, _ = R.LINES[2]
        hull = R.HULLS[2][0][0]
        port = Port(explored={first}, owned=[first], xp={first: 60000})
        duty = self.duty(port, line=2, stock=1)
        self.assertEqual(self.prepare(port, duty), 'ready')
        self.assertEqual((port.owned[first]['hull'], port.hulls, port.xp[first]), ('stock', {}, 60000))
        port.xp[first] = 51999
        duty.settings = settings(line=2, stock=0)        # wanted now, but not yet earned
        self.assertEqual(self.prepare(port, duty), 'ready')
        self.assertEqual((port.owned[first]['hull'], port.hulls), ('stock', {}))
        port.xp[first] = 52000
        self.assertEqual(self.prepare(port, duty), 'ready')
        self.assertEqual((port.owned[first]['hull'], port.hulls, port.xp[first]), (hull, {hull: 'bought'}, 0))
        duty.settings = settings(line=2, stock=1)        # one already aboard stays
        self.assertEqual(self.prepare(port, duty), 'ready')
        self.assertEqual(port.owned[first]['hull'], hull)
        # Researched but not bought: left alone without the setting, bought with it. No experience is asked for again.
        port.hulls[hull], port.owned[first]['hull'] = 'known', 'stock'
        self.assertEqual(self.prepare(port, duty), 'ready')
        self.assertEqual(port.hulls[hull], 'known')
        duty.settings = settings(line=2, stock=0)
        self.assertEqual(self.prepare(port, duty), 'ready')
        self.assertEqual((port.owned[first]['hull'], port.hulls[hull]), (hull, 'bought'))
        # Not enough credits for it stops the ship and names the reason, as before.
        port.hulls[hull], port.owned[first]['hull'], port.account.credits = 'known', 'stock', 10
        self.assertEqual(self.prepare(port, duty), u'银币不足')

    def test_free_experience_never_pays_for_the_hull_on_the_way(self):
        first, second, _ = R.LINES[2]
        port = Port(explored={first}, owned=[first], xp={first: 232000})
        port.short = 1
        self.assertEqual(self.prepare(port, self.duty(port, line=2, stock=1)), u'价格与预期不符')
        self.assertNotIn(second, port.explored)

    def test_the_large_cruisers_from_the_top_of_the_tree(self):
        line = R.LINES[3]
        port = Port()
        duty = self.duty(port, line=3, m2=41, m4=24, m5=35, m6=14)
        port.stock = {41: 1}
        self.assertEqual(self.play(port, duty)[0], 'done')
        self.assertEqual((port.resets, port.account.freeXP), (0, 3000000-R.DIRECT[3]))
        self.assertTrue(set(line) <= port.explored)
        self.assertEqual([s for s, _ in port.spent if s in ALL], list(line[:4]))
        self.assertEqual([port.owned[s]['mods'] for s in line[:4]],
                         [{0: '30', 1: '41', 2: '12', 3: '24'}, {0: '30', 1: '20', 2: '12', 3: '24'}, {0: '30', 1: '20', 2: '12', 3: '24', 4: '35'},
                          {0: '30', 1: '20', 2: '12', 3: '24', 4: '35', 5: '14'}])

    def test_two_rounds_reset_once_and_only_with_consent(self):
        first, second, last = R.LINES[2]
        port = Port(explored={first, second}, owned=[first, second])
        duty = self.duty(port, line=2, rounds=2)
        self.assertEqual(duty.progress()['missing'], ['line'])
        self.assertEqual(len(self.saved), 2)
        duty.settings = settings(2, rounds=2, agree=1)
        self.assertEqual(duty.progress()['missing'], [])
        found, sailed = self.play(port, duty)
        self.assertEqual((found, port.resets), ('done', 1))
        self.assertEqual(sailed[0], second)
        self.assertIn(first, sailed)
        self.assertEqual(port.account.freeXP, 3000000-R.DIRECT[2])
        self.assertEqual(self.prepare(port, duty), 'done')
        self.assertEqual(port.resets, 1)

    def test_every_way_from_the_top_is_priced_before_its_window_opens(self):
        """2027-01-02: after the first real reset the window of Ipiranga showed no price and nothing was sent."""
        for line, ships in R.LINES.items():
            port = Port(explored=ships[:-1], owned=[ships[-2]])
            duty = self.duty(port, line=line, rounds=3, agree=1)
            self.assertEqual(self.play(port, duty)[0], 'done')
            self.assertEqual((port.resets, port.account.freeXP), (2, 3000000-2*R.DIRECT[line]))
            # The second time the ship is still picked with its old price, so it is let go first.
            picks = [args['shipId'] for name, args in port.sent if name == 'selectShipForResearch']
            self.assertEqual(picks, [ships[0], 0, ships[0]])
        first = R.LINES[2][0]
        for free, broken, reason in ((284199, (), '全局经验不足'), (3000000, {'selectShipForResearch'}, '直达未生效')):
            port = Port(free=free)
            port.broken = set(broken)
            self.assertEqual(self.prepare(port, self.duty(port, line=2)), reason)
            self.assertEqual({n for n, _ in port.sent}, {'selectShipForResearch'})
            self.assertEqual((port.window, port.account.freeXP), (R.DOCK, free))

    def test_a_line_starts_at_the_chosen_level_and_returns_to_it_after_a_reset(self):
        for line, ships in R.LINES.items():
            for at, level in enumerate(R.LEVELS[line][:-1]):
                with self.subTest(line=line, level=level):
                    port = Port(explored=ships, owned=[ships[-2]])
                    duty = self.duty(port, line=line, start=level, agree=1, rounds=2)
                    self.assertEqual(duty.progress()['left'], 2*R.battles(dict(duty.settings), None, 0, 1))
                    found, sailed = self.play(port, duty)
                    self.assertEqual((found, port.resets, port.account.freeXP), ('done', 2, 3000000-2*R.reach(line, at)))
                    self.assertEqual([s for s, _ in port.spent if s in ALL], list(ships[at:-1])*2)
                    self.assertEqual(sorted(set(sailed), key=ships.index), list(ships[at:-1]))
                    self.assertEqual(port.freed[0], (ships[at], R.reach(line, at)))

    def test_a_ship_below_the_start_is_passed_and_one_above_it_goes_on_first(self):
        six, seven, eight, nine, ten = R.LINES[1]
        # Below: the rest of the way is paid, the experience aboard first. Nothing skipped is bought or sailed.
        port = Port(explored=[six], owned=[six], xp={six: 50000})
        duty = self.duty(port, line=1, start=8, agree=1, rounds=2, c4=0, c1=0)
        found = duty.progress()
        self.assertEqual((found['at'], found['first'], found['ship'], found['xp'], found['missing']), (-1, 2, eight, 0, []))
        found, sailed = self.play(port, duty)
        self.assertEqual((found, port.resets), ('done', 1))
        self.assertEqual(port.freed[0], (eight, R.reach(1, 2)-R.reach(1, 0)-50000))
        self.assertEqual([s for s in port.freed if s[1]], [port.freed[0], (eight, R.reach(1, 2))])
        self.assertEqual(set(sailed), {eight, nine})
        # Above: the best ship goes on. Only the next round begins at the chosen level.
        port = Port(explored=[six, seven, eight, nine], owned=[nine])
        duty = self.duty(port, line=1, start=7, agree=1, rounds=2, c4=0)
        self.assertEqual((duty.progress()['ship'], duty.progress()['missing']), (nine, []))
        found, sailed = self.play(port, duty)
        self.assertEqual([s for i, s in enumerate(sailed) if not i or sailed[i-1] != s], [nine, seven, eight, nine])
        self.assertEqual(port.account.freeXP, 3000000-R.reach(1, 1))

    def test_the_chosen_consumable_is_fitted_to_every_ship_and_checked_before_every_battle(self):
        port = Port()
        duty = self.duty(port, line=3, item=87)
        self.assertEqual(self.play(port, duty)[0], 'done')
        self.assertEqual(port.carried, dict.fromkeys(R.LINES[3][:-1], 87))
        sent = lambda port: [args for name, args in port.sent if name == 'consumableClicked']
        self.assertEqual(len(sent(port)), 4, 'once a ship')
        ship = R.LINES[3][0]
        port = Port(explored=[ship], owned=[ship])
        duty = self.duty(port, line=3)
        self.assertEqual((self.prepare(port, duty), sent(port)), ('ready', []), 'what the client starts with')
        port.carried[ship] = 87                                            # changed by hand between two battles
        self.assertEqual((self.prepare(port, duty), port.carried[ship], len(sent(port))), ('ready', 16, 1))
        port.broken, port.carried[ship] = {'consumableClicked'}, 87
        self.assertEqual(self.prepare(port, duty), '消耗品未生效')
        self.assertEqual([settings(k, item=n)['item'] for k, n in ((1, 87), (2, 16), (3, 0), (3, 87), (3, 9))], [0, 0, 16, 87, 16])

    def test_the_very_next_ship_is_reached_by_its_own_price(self):
        six, seven = R.LINES[1][:2]        # no hull between them, so the client works out no way across
        for free, aboard, reason in ((80000, 0, 'ready'), (79999, 0, '全局经验不足'), (30000, 50000, 'ready'), (29999, 50000, '全局经验不足')):
            port = Port(explored=[six], owned=[six], xp={six: aboard}, free=free)
            self.assertEqual(self.prepare(port, self.duty(port, line=1, start=7)), reason)
            if reason == 'ready':
                self.assertEqual((port.selected, port.freed), (seven, [(seven, 80000-aboard)]))
            else:
                self.assertEqual((port.freed, port.window), ([], R.DOCK))

    def test_an_older_plan_keeps_its_first_ship_and_its_commanders(self):
        for line, level in ((1, 7), (2, 8), (3, 7)):
            old = {k: v for k, v in settings(line, c1=11, c2=12, c3=13).items() if k not in ('start', 'c4')}
            s = R.parse(old)
            self.assertEqual((s['start'], s['c4']), (level, 0))
            at = R.first(s)
            self.assertEqual([s[k] for k in R.CREW[line][at:]], [11, 12, 13][:len(R.CREW[line])-at])
            self.assertEqual(R.gaps(s, None, 0, True), [])
            self.assertEqual(R.parse(dict(old, start=10))['start'], level)

    def test_without_consent_everything_before_the_reset_runs_and_the_reset_never_does(self):
        first, second, last = R.LINES[2]
        port = Port(explored={first, second}, owned=[second])
        duty = self.duty(port, line=2, rounds=5)
        found, sailed = self.play(port, duty)
        self.assertEqual(found, '未同意自动重置')
        self.assertTrue(sailed and last in port.explored and not port.resets)
        self.assertFalse([n for n, _ in port.sent if 'Drop' in n or 'drop' in n])

    def test_finished_and_affordable_lines_both_need_a_reset_for_one_round(self):
        line = R.LINES[1]
        for explored, xp in ((line, {}), (line[:-1], {line[-2]: 60000+255000})):
            port = Port(explored=explored, owned=[line[-2]], xp=xp)
            duty = self.duty(port, line=1)
            self.assertEqual((duty.progress()['resets'], duty.progress()['missing']), (1, ['line']))
            duty.settings = settings(1, agree=1)
            found, sailed = self.play(port, duty)
            self.assertEqual((found, port.resets), ('done', 1))
            self.assertEqual(sailed[0], line[0])  # the affordable tier X is researched before the reset

    def test_a_client_that_is_still_loading_counts_no_round(self):
        # What the client reported while it started, 2027-01-03: every ship listed, none researched, all prices zero.
        line = R.LINES[2]
        port = Port(explored=line, owned=line)
        duty = self.duty(port, line=2, rounds=2, agree=1)
        self.assertEqual(duty.progress()['cycles'], 0)
        for _ in range(2):
            duty, port.loading = R.Research(port, CC(), dict(duty.record), self.saved.append), True
            duty.settings = settings(2, rounds=2, agree=1)
            self.assertIsNone(duty.progress())
            self.assertIsNone(duty.step(self.now))
            self.assertEqual(duty.stores()['line2'], -2)
            port.loading = False
            self.assertEqual((duty.progress()['cycles'], duty.progress()['resets'], duty.progress()['done']), (0, 2, False))

    def test_interruptions_resume_without_repeating_a_purchase_or_a_reset(self):
        line = R.LINES[2]
        for every in (4, 5, 7):
            port, sent = Port(explored=line, owned=[]), 0
            duty = self.duty(port, line=2, agree=1)
            for _ in range(6000):
                self.now += .2
                command = duty.step(self.now)
                if command:
                    port.run(*command)
                    sent += 1
                    if sent % every == 0:
                        record = dict(duty.record)
                        duty = R.Research(port, CC(), record, self.saved.append)
                        duty.settings = settings(2, agree=1)
                if duty.ready:
                    port.xp[port.selected] = port.xp.get(port.selected, 0)+90000
                if duty.progress()['done']:
                    break
            self.assertTrue(duty.progress()['done'])
            self.assertEqual(port.resets, 1)
            self.assertEqual([what for what, _ in port.spent if what in ALL], list(line[:2]))

    def test_flags_and_boosts_out_of_stock_are_bought_in_their_windows(self):
        ship = R.LINES[2][0]
        for boostbuy in (0, 1):
            port = Port(explored=[ship], owned=[ship])
            port.gold_ok = bool(boostbuy)
            port.signals[R.SIGNALS[0]] = [False, 0]
            port.signals[R.SIGNALS[1]] = [True, 0]            # mounted, and used up
            port.boost[R.BOOSTS[1][2]] = [False, 0]
            self.assertEqual(self.prepare(port, self.duty(port, line=2, boostbuy=boostbuy)), 'ready')
            self.assertEqual([port.signals[R.SIGNALS[i]] for i in (0, 1, 3)], [[True, 1], [True, 1], [True, 50]])
            self.assertEqual(port.boost[R.BOOSTS[1][2]], [bool(boostbuy), boostbuy])
            self.assertEqual(port.account.gold, 24269-40*boostbuy)
            self.assertEqual(port.window, R.DOCK)
        port = Port(explored=[ship], owned=[ship], credits=119999)  # cannot be paid: it sails without them
        port.signals[R.SIGNALS[0]] = [False, 0]
        port.hulls = {R.HULLS[2][0][0]: 'bought'}
        port.owned[ship].update(hull=R.HULLS[2][0][0], mods={0: '30', 1: '20', 2: '12', 3: '23', 4: '27'})
        self.assertEqual(self.prepare(port, self.duty(port, line=2)), 'ready')
        self.assertEqual(port.signals[R.SIGNALS[0]], [False, 0])
        self.assertFalse(port.spent)

    def test_elite_experience_is_never_topped_up_with_free_experience(self):
        ship = R.LINES[2][0]
        port = Port(explored=[ship], owned=[ship])
        port.account.eliteXP = 199999
        self.assertEqual(self.prepare(port, self.duty(port, line=2)), '精英指挥官经验不足')
        self.assertEqual(port.owned[ship]['crew'], 0)

    def test_a_reset_needs_the_open_season_and_its_own_view(self):
        port = Port(explored=R.LINES[2])
        port.season = False
        self.assertEqual(self.prepare(port, self.duty(port, line=2, agree=1)), '当前无法重置线路')
        self.assertFalse(port.sent)
        for left in (R.W_DROP, R.W_CONFIRM):                    # open since an interrupted start
            port = Port(explored=R.LINES[2])
            port.window, port.target = left, R.LINES[2][-1]
            duty = self.duty(port, line=2, agree=1)
            self.assertEqual(self.prepare(port, duty), 'ready')
            self.assertEqual([n for n, _ in port.sent if 'rop' in n],
                             ['showModalParagonsDropBranch', 'showModalParagonsDropBranchConfirmation', 'dropShipsBranch'])

    def test_armory_upgrade_uses_stock_then_the_recommended_one(self):
        line = R.LINES[1]
        port = Port(explored=line[:1], owned=[line[0]])
        port.stock = {39: 1}
        duty = self.duty(port, line=1, m1=39)
        self.assertEqual(self.play(port, duty)[0], 'done')
        self.assertEqual([port.owned[s]['mods'][0] for s in line[:-1]], ['39', '30', '30', '30'])

    def test_replacing_an_upgrade_uses_only_the_chosen_way(self):
        ship = R.LINES[2][1]
        for swap in (8, 2):
            port = Port(explored=R.LINES[2][:2], owned=[ship])
            port.gold_ok = swap == 2
            port.owned[ship]['mods'] = {0: '31'}
            self.assertEqual(self.prepare(port, self.duty(port, line=2, swap=swap)), 'ready')
            sent = [a for n, a in port.sent if n == 'setModernizations']
            self.assertEqual([a['unmountFlag'] for a in sent], [swap, 0, 0, 0, 0, 0])

    def test_blocked_conditions_name_the_reason_and_send_nothing(self):
        ship = R.LINES[2][0]
        cases = [(dict(credits=5), {}, '银币不足'), ({}, dict(c1=99), '指定的舰长不可用'), ({}, dict(m3=0), '研发设置不完整')]
        for port_args, more, reason in cases:
            port = Port(explored=[ship], owned=[ship] if more else [], **port_args)
            self.assertEqual(self.prepare(port, self.duty(port, line=2, **more)), reason)
            self.assertFalse(port.spent)

    def test_a_question_the_client_opens_by_itself_is_cancelled_and_the_work_goes_on(self):
        for window in ('ModalWindowCrewInfo', 'ModalWindowHireCrew', 'ModalWindowExpandBarracks'):
            port = Port(explored=R.LINES[2][:1], owned=R.LINES[2][:1])
            duty = self.duty(port, line=2)
            port.window = window
            sent = [duty.step(t*.2) for t in range(25)]
            sent = [s for s in sent if s]
            self.assertEqual({s[:3] for s in sent}, {(R.WINDOW, R.REQUEST, 'closeWindow')})
            self.assertEqual((duty.ready, duty.problem), (False, None))
            port.window = R.DOCK
            self.assertEqual(self.prepare(port, duty), 'ready')
        for window in R.COVERS:                                            # the service leaves these itself
            port = Port(explored=R.LINES[2][:1], owned=R.LINES[2][:1])
            duty = self.duty(port, line=2)
            port.window = window
            self.assertEqual([s for s in (duty.step(t*.2) for t in range(25)) if s and s[2] == 'closeWindow'], [])
            self.assertTrue(duty.covered)
        port.window = 'ModalWindowBattlePassLevelUp'                       # full screen, and it stays
        for t in range(200): duty.step(10+t*.2)
        self.assertEqual(duty.problem, '客户端窗口未关闭')

    def test_a_dead_command_is_reported_instead_of_repeated(self):
        ship = R.LINES[2][0]
        port = Port(explored=[ship])
        port.broken = {'buyShip'}
        self.assertEqual(self.prepare(port, self.duty(port, line=2)), '购买未生效')
        self.assertEqual(sum(n == 'buyShip' for n, _ in port.sent), 2)
        done = Port(explored=R.LINES[2])
        done.broken = {'dropShipsBranch'}
        self.assertEqual(self.prepare(done, self.duty(done, line=2, agree=1)), '重置未生效')
        self.assertEqual(sum(n == 'dropShipsBranch' for n, _ in done.sent), 1)

    def test_consent_without_its_round_record_has_to_be_given_again(self):
        port = Port(explored=R.LINES[2])
        for age, reason in ((60, None), (61, '未同意自动重置')):
            duty = R.Research(port, CC(), None, lambda record: None, lambda: 5+age)
            duty.settings, self.now = settings(2, agree=1), 0.
            self.assertEqual(duty.progress()['missing'], ['line'] if reason else [])
            duty.step(1.)
            self.assertEqual(duty.problem, reason)

    def test_battle_estimate_covers_every_round(self):
        ships = R.LINES[2]
        per = 12350*9.55/9.55
        course = sum(int(-(-R.need(2, i)//per)) for i in range(2))
        for explored, rounds, expected in ((ships[:1], 1, course), (ships[:1], 2, 2*course), (ships, 1, course), (ships, 3, 3*course)):
            duty = self.duty(Port(explored=explored, owned=ships[:1]), line=2, rounds=rounds, b2=3, agree=1)
            self.assertEqual(duty.progress()['left'], expected, (len(explored), rounds))

    def test_settings_are_bounded(self):
        self.assertIsNone(R.parse({}))
        self.assertIsNone(R.parse({'line': 4}))
        s = settings(1, rounds=9, m1=20, m2=41, flags=2**14-1, swap=5)
        self.assertEqual((s['rounds'], s['m1'], s['m2'], s['swap']), (1, 0, 41, 8))
        self.assertEqual(R.chosen(s['flags']), [i for i in range(14) if i != 12])
        self.assertEqual(settings(2, m2=41)['m2'], 0)
        self.assertEqual((settings(2)['stock'], settings(2, stock=1)['stock']), (0, 1))  # an older plan names none


if __name__ == '__main__':
    unittest.main()
