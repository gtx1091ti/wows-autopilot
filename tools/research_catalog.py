"""Names, prices, effects and pictures of the research lines, read from the installed client."""
from __future__ import annotations

from pathlib import Path
import struct
import sys
import zlib

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT/'sandbox/AutoTask')]
import AutoTaskResearch as rules  # noqa: E402
from wows_autopilot.gameparams import decode_parameters, plain  # noqa: E402
from wows_autopilot.runtime_paths import BUILD, game_root  # noqa: E402

KINDS = (('creditsFactor', '银币'), ('expFactor', '战舰经验'), ('crewExpFactor', '指挥官经验'), ('freeExpFactor', '全局经验'))
RARITY = ('Common', 'Uncommon', 'Rare', 'Epic', 'Legendary')
LEVEL_NAMES = ('普通', '罕见', '稀有', '史诗', '传奇')
ABSOLUTE = {'AAExtraBubbles': '+{:.0f}', 'visionXRayTorpedoDist': '{:.0f} 米'}
CHANCE = ('burnChanceFactorBig','burnChanceFactorSmall')


class Client:
    def __init__(self):
        base = game_root()
        self.package = base/'res_packages/gui_0001.pkg'
        data = (base/'bin'/BUILD/'idx/gui.idx').read_bytes()
        nodes, records = struct.unpack_from('<II', data, 16)
        pos, parts, self.files = 56+32*nodes, {}, {}
        for i in range(nodes):
            key, parent = struct.unpack_from('<QQ', data, 72+i*32)
            end = data.index(b'\0', pos)
            parts[key] = parent, data[pos:end].decode('utf8')
            pos = end+1
        for i in range(records):
            key, offset, size = struct.unpack_from('<Q8xI12xI', data, pos+i*48)
            names = []
            while key in parts:
                key, leaf = parts[key]
                names.append(leaf)
            self.files['/'.join(reversed(names))] = offset, size
        self.text = self.catalogue(base/'bin'/BUILD/'res/texts/zh_sg/LC_MESSAGES/global.mo')
        raw = decode_parameters((ROOT/'assets/parameters'/BUILD/'GameParams.pickle').read_bytes())
        raw = raw[0] if isinstance(raw, (list,tuple)) else raw
        self.params = raw.get('', raw)
        self.names = {str(k): k for k in self.params}

    @staticmethod
    def catalogue(path):
        d = path.read_bytes()
        count, keys, values = struct.unpack_from('<III', d, 8)
        out = {}
        for i in range(count):
            (a,b), (m,n) = struct.unpack_from('<II', d, keys+8*i), struct.unpack_from('<II', d, values+8*i)
            out[d[b:b+a].decode('utf8')] = d[n:n+m].decode('utf8')
        return out

    def read(self, name):
        offset, size = self.files['gui/'+name]
        with self.package.open('rb') as stream:
            stream.seek(offset)
            data = stream.read(size)
        if name.endswith('.png') and not data.startswith(b'\x89PNG'):
            data = zlib.decompress(data, -15)
        return data

    def param(self, prefix):
        found = [k for k in self.names if k.startswith(prefix)]
        if len(found) != 1:
            raise ValueError(f'{prefix}: {len(found)} parameters')
        value = self.params[self.names[found[0]]]
        return found[0], value if isinstance(value, dict) else plain(value)


def fits(mod, name, ship):
    if name in (mod.get('ships') or []):
        return True
    return (name not in (mod.get('excludes') or []) and ship['level'] in (mod.get('shiplevel') or [])
            and ship['typeinfo']['species'] in (mod.get('shiptype') or [])
            and ship['typeinfo']['nation'] in (mod.get('nation') or [])
            and ship['group'] in (mod.get('group') or []))


def effects(client, modifiers):
    out = []
    for key, value in modifiers.items():
        value = value.get('Battleship') if isinstance(value, dict) else value
        name = client.text.get('IDS_PARAMS_MODIFIER_'+key.upper()) or client.text.get(f'IDS_PARAMS_MODIFIER_{key.upper()}_BATTLESHIP')
        if not name or value in (None, 1) and key != 'AAExtraBubbles' or 'plane' in key.lower() or 'submarine' in key.lower():
            continue
        if key in ABSOLUTE:
            amount = ABSOLUTE[key].format(value)
        else:
            amount = f'{value*100 if key in CHANCE else (value-1)*100:+.1f}'.replace('.0','')+'%'
        worse = 'CritProb' in key and value > 1 or 'RotationSpeed' in key and value < 1
        out.append([name.replace('\xa0',' '), amount.replace('-','−'), 0 if worse else 1])
    return out


def value_of(client, name):
    value = client.params[client.names[name]]
    return value if isinstance(value, dict) else plain(value)


def plain_dict(value):
    return value if isinstance(value, dict) else plain(value)


def catalog():
    """Everything the two settings pages draw, keyed like the saved settings."""
    client = Client()
    index = {}
    for name in client.names:
        if name[:1] == 'P' and name[2:3] == 'S' or name.startswith(('PCM', 'PCEF', 'PCEA')):
            index[value_of(client, name)['id']] = name
    text = lambda name: client.text['IDS_TITLE_'+name.upper()].replace('\xa0', ' ')
    ships = {ident: index[ident] for line in rules.LINES.values() for ident in line}
    mods = {}
    for number, (slot, parameter, level, line, sold) in rules.MODS.items():
        name, mod = index[parameter], value_of(client, index[parameter])
        if mod['slot'] != slot or not name.startswith('PCM%03d_' % number):
            raise ValueError('upgrade %d differs from the client' % number)
        fit = [k for k, row in rules.LINES.items() if any(fits(mod, ships[s], value_of(client, ships[s])) for s in row)]
        if fit != list(line or rules.LINES):
            raise ValueError('upgrade %d fits other lines' % number)
        mods[number] = dict(title=text(name), slot=slot, line=line, price=mod['costCR'] if sold else 0, armory=not sold,
                            recommended=number in rules.RECOMMENDED, image=f'modernization_icons/icon_modernization_{name}.png',
                            effects=effects(client, mod['modifiers']))
    items, packs = {}, {}
    for line, row in rules.LINES.items():
        for ident in row:
            abilities = value_of(client, ships[ident])['ShipAbilities']
            pack = {slot['slot']: [name for name, _ in slot['abils']] for slot in map(plain_dict, plain_dict(abilities).values()) if slot['abils']}
            packs[ident] = [pack[slot] for slot in sorted(pack)]
            choice = {slot: tuple(value_of(client, n)['id'] for n in names) for slot, names in pack.items() if len(names) > 1}
            known = rules.CHOICES.get(line)
            if choice != ({known[0]: tuple(rules.CONSUMABLES[n] for n in known[1])} if known else {}):
                raise ValueError('consumables of %s differ from the client' % ships[ident])
            for name in sum(packs[ident], []):
                items[name] = dict(id=value_of(client, name)['id'], title=client.text['IDS_DOCK_CONSUME_TITLE_'+name.upper()].replace('\xa0', ' '), image=f'consumables/consumable_{name}.png')
    flags = []
    for i, parameter in enumerate(rules.SIGNALS):
        name = index[parameter]
        flags.append(dict(title=client.text['IDS_'+name.upper()].replace('\xa0', ' '), image=f'signal_flags/{name}.png', effects=effects(client, value_of(client, name)['modifiers']),
                          bars=[k for k, row in rules.USELESS_SIGNALS.items() if i in row]))
    boosts = []
    for (kind, title), row in zip(KINDS, rules.BOOSTS):
        factors = []
        for parameter in row:
            factor = value_of(client, index[parameter])['modifiers'][kind]
            factors.append(factor['Battleship'] if isinstance(factor, dict) else factor)
        boosts.append(dict(title=title, factors=factors, image=f'eco_boosts/cards/types/{kind}.png'))
    data = dict(ships=ships, mods=mods, items=items, packs=packs, flags=flags, boosts=boosts)
    for row in (*mods.values(), *items.values(), *flags, *boosts):
        if not client.read(row['image']).startswith(b'\x89PNG'):
            raise ValueError('missing client texture: '+row['image'])
    return data


if __name__ == '__main__':
    import json
    print(json.dumps(catalog(), ensure_ascii=False, indent=1))
