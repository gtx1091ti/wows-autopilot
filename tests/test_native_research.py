"""The research, plan and pace pages of the task window agree with the rules the service runs by."""
import html
import itertools
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT/'sandbox/AutoTask')]
import AutoTaskResearch as rules  # noqa: E402

from wows_autopilot.ship_identity import PORT_SHIPS  # noqa: E402

PANEL = ROOT/'sandbox/AutoTask/gui/unbound/mods/AutoTask/port.xml'


def saved(line, rounds, agree, start=None, **changes):
    row = dict(line=line, start=start or rules.LEVELS[line][0], mode=1, rounds=rounds, agree=agree, stamp=1000, stock=0, swap=rules.SELL, flags=3,
               noflags=0, flagbuy=1, boostbuy=0, all=0, retrain=rules.FREE, at=3, b1=3, b2=3, b3=3, b4=rules.NO_BOOST,
               item=rules.CHOICES.get(line, (0, (0,)))[1][0],
               **{k: 5 if k in rules.CREW[line] else 0 for k in ('c1', 'c2', 'c3', 'c4')})
    row.update({'m%d' % (i+1): n for i, n in enumerate(rules.RECOMMENDED)}, **changes)
    return row


def price(line, first, here, opened, ahead, stock):
    last = len(rules.LINES[line])-1
    hulls, ships = [0 if stock else (rules.HULLS[line][i] or (0, 0, 0))[2] for i in range(last)], [rules.SHIP_COST[line][i][1] for i in range(last)]
    now = 0 if not opened else sum(hulls[here:])+sum(ships[here+1:]) if here >= first else sum(hulls[first:])+sum(ships[first:])
    return now+ahead*(sum(hulls[first:])+sum(ships[first:]))


def cases():
    for line, rounds, agree, stock in itertools.product(rules.LINES, (1, 2, 5), (0, 1), (0, 1)):
        last = len(rules.LINES[line])-1
        places = [(-3, 0), (-1, 0), *((i, 0) for i in range(last)), (last-1, 1)]
        for (here, full), start in itertools.product(places, rules.LEVELS[line][:-1]):
            s, xp = saved(line, rounds, agree, start, stock=stock), 0 if here < 0 else 40000
            first = rules.first(s)
            opened = here >= -1 and not full
            record = dict(stamp=1000, line=line, cycles=0, open=int(opened), lost=0)
            ahead = rules.resets(s, record)
            at = here if opened and here >= first else None
            battles = rules.battles(s, at, xp, ahead+(1 if opened and at is None else 0))
            way = 0 if not opened or here >= first else max(0, rules.reach(line, first)-(rules.reach(line, here)+xp if here >= 0 else 0))
            facts = {'line%d' % line: here, 'full%d' % line: full, 'xp%d' % line: xp, 'men': {'5': dict(id=5, spec=1)}}
            progress = dict(line=line, rounds=rounds, cycles=0, open=int(opened), resets=ahead, done=False, lost=0, missing=[], first=first)
            base = dict(section={'gtxap_rs_'+k: v for k, v in s.items()}, facts=facts, ahead=ahead, battles=battles, free=way+ahead*rules.reach(line, first),
                        crew=last-(first if ahead or at is None else at), pay=price(line, first, here, opened, ahead, stock),
                        consent=bool(ahead and not agree), ready=bool(agree or not ahead), keys=len(rules.KEYS))
            yield dict(base, label=(line, start, rounds, agree, stock, here, full), data=dict(minute=2000, research=progress), stamp=1000)
            # The same settings once their plan is over: a new plan, without the old consent.
            over = dict(progress, done=True, cycles=rounds, open=0)
            yield dict(base, label=('over', line, start, rounds, agree, stock, here, full), data=dict(minute=2000, research=over), stamp=2000,
                       consent=bool(ahead), ready=not ahead)


def moves():
    for order, at, first in itertools.product((123, 213), (1, 2, 3), (1, 2)):
        modes = [m for m in str(order) if m in '12']
        row = modes[:at-1]+['3']+modes[at-1:]
        for a, b in itertools.permutations('123', 2):
            new = [k for k in row if k != a]
            new.insert(row.index(b), a)
            yield order, at, first, int(a), int(b), ''.join(new)


@unittest.skipUnless(shutil.which('node'), 'node is needed to evaluate the generated bindings')
class ResearchPanel(unittest.TestCase):
    def test_pages_agree_with_the_service(self):
        modal = next(b for b in ET.parse(PANEL).findall('block') if b.get('className') == 'AutoTaskWindowContent')
        rows = [[b.get('name'), b.get('value')] for b in modal.findall('bind') if b.get('name') in ('var', 'watch', 'catch', 'action')]
        result = subprocess.run(['node', str(ROOT/'tests/native_research_bindings.cjs')], cwd=ROOT, timeout=60, capture_output=True,
                                input=json.dumps(dict(bindings=rows, cases=list(cases()), moves=list(moves()), old=rules.OLD_START)).encode())
        self.assertEqual(result.returncode, 0, result.stderr.decode('utf8', 'replace')[-1200:])

    def test_expressions_call_only_what_the_client_offers(self):
        # Any other name, floor() for one, is no error there: the text just reads null.
        used = set()
        for bind in ET.parse(PANEL).iter('bind'):
            used |= set(re.findall(r'(?<![\w$])([A-Za-z_][\w.]*)\s*\(', re.sub(r"'[^']*'", "''", bind.get('value') or '')))
        self.assertLessEqual(used, {'Number', 'format', 'tr', 'math.round', 'toLowerCase'})

    def test_a_moving_block_has_no_place_of_its_own(self):
        # The client adds a tweened left or top to the one the style names.
        for block in ET.parse(PANEL).iter('block'):
            moved = {k for bind in block.findall('bind') if bind.get('name') in ('transition', 'appear') for k in re.findall(r'\b(left|top)\b', bind.get('value'))}
            self.assertFalse(moved & {row.tag for row in block.findall('style/*')}, ET.tostring(block)[:300])

    def test_saved_keys_are_the_ones_the_service_reads(self):
        text = ' '.join(b.get('value') for b in ET.parse(PANEL).iter('bind') if b.get('name') == 'action')
        for key in rules.KEYS:
            self.assertIn("'gtxap_rs_%s'" % key, text)
        for key in ('capped', 'cap', 'timed', 'play', 'rest'):
            self.assertIn("'gtxap_pace_%s'" % key, text)
        self.assertIn("'gtxap_restart'", text)
        self.assertIsNotNone(rules.parse(saved(2, 2, 1)))


class ResearchWindow(unittest.TestCase):
    """The window outside the game follows the same rules."""

    @classmethod
    def setUpClass(cls):
        cls.source = (ROOT/'installer/ResearchPage.cs').read_text(encoding='utf8')

    def table(self, name):
        text = re.search(r'\b%s=\{(.*?)\};' % name, self.source, re.S).group(1)
        return text

    def test_tables_are_those_of_the_service(self):
        numbers = [list(map(int, row.split(','))) for row in re.findall(r'\{([0-9,]+)\}', self.table('Mods'))]
        self.assertEqual({n: (slot, tuple(k for k in rules.LINES if lines >> k & 1) or None, bool(armory), bool(best)) for n, slot, lines, armory, best in numbers},
                         {n: (row[0], row[3], not row[4], n in rules.RECOMMENDED) for n, row in rules.MODS.items()})
        self.assertEqual(len(re.findall(r'"[^"]+"', self.table('ModNames'))), len(rules.MODS))
        self.assertEqual(len(re.findall(r'"[^"]+"', self.table('FlagNames'))), len(rules.SIGNALS))
        lists = lambda name: [list(map(int, row.split(','))) for row in re.findall(r'\{([0-9,]+)\}', self.table(name))]
        self.assertEqual(lists('Ships'), [list(row) for row in rules.LINES.values()])
        self.assertEqual(lists('Levels'), [list(row) for row in rules.LEVELS.values()])
        self.assertEqual(lists('Needs'), [[rules.need(k, i) for i in range(len(rules.LINES[k])-1)] for k in rules.LINES])
        self.assertEqual(lists('Useless'), [list(row) for row in rules.USELESS_SIGNALS.values()])
        self.assertEqual(re.findall(r'"([a-z0-9]+)"', self.table('Keys')), list(rules.KEYS))
        self.assertEqual(list(map(int, self.table('OldStart').split(',')))[1:], [rules.OLD_START[k] for k in rules.LINES])
        numbers = lambda text: tuple(map(int, filter(None, text.split(','))))
        self.assertEqual([numbers(row) for row in re.findall(r'new(?: int)?\[(?:0\]|\]\{([0-9,]+)\})', self.table('Items'))],
                         [rules.CHOICES.get(k, (0, ()))[1] for k in rules.LINES])
        panel = html.unescape(PANEL.read_text(encoding='utf8'))
        for name in re.findall(r'"([^"]+)"', self.table('ItemNames')):
            self.assertTrue("'%s'" % name in panel, name)
        names = lambda name: [tuple(re.findall(r'"([^"]+)"', row)) for row in re.findall(r'\{([^{}]+)\}', self.table(name))]
        self.assertEqual(names('Crew'), [rules.CREW[k] for k in rules.LINES])
        self.assertEqual(names('Names'), [tuple(PORT_SHIPS[ship] for ship in rules.LINES[k]) for k in rules.LINES])
        self.assertEqual(re.findall(r'"([^"]*)"', self.table('Lines'))[1:], [PORT_SHIPS[row[-1]] for row in rules.LINES.values()])

    @unittest.skipUnless(sys.platform == 'win32', 'the window is a Windows program')
    def test_window_agrees_with_the_service(self):
        from tests.test_daily_containers import compile_panel
        rows = []
        for c in cases():
            data = c['data']['research']
            men = [dict(id=5, name='A', points=21, spec=1, ship=0), dict(id=6, name='B', points=10, spec=1, ship=0)]
            facts = dict(c['facts'], **{'crew%d' % data['line']: men})
            rows.append(dict(label=c['label'], saved={k.removeprefix('gtxap_rs_'): v for k, v in c['section'].items()}, facts=facts, run=data,
                             **{k: c[k] for k in ('ahead', 'battles', 'consent', 'ready', 'stamp', 'crew')}))
        crew = [dict(id=5, name='A', points=21, spec=rules.LINES[2][0], ship=0), dict(id=6, name='B', points=3, spec=1, ship=0)]
        facts = dict(line1=-3, line2=0, full2=0, xp2=1333, crew1=crew, crew2=crew, mod39=1, flag0=5, boost11=7)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/'cases.json'
            path.write_text(json.dumps(dict(cases=rows, facts=facts)), encoding='utf8')
            image = os.environ.get('PANEL_IMAGE')
            done = subprocess.run([compile_panel(folder, 'ResearchSettings'), Path(folder)/'game', path, *([image] if image else [])],
                                  capture_output=True, timeout=50)
            self.assertEqual(done.returncode, 0, done.stderr.decode('mbcs', 'replace')[:1800])


if __name__ == '__main__':
    unittest.main()
