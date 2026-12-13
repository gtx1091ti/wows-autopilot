"""Extract the exact client UI bindings for cumulative daily-container XP."""
import hashlib,json,sys
from pathlib import Path
from xml.etree import ElementTree as ET
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT));sys.path.insert(0,'D:/code/wows_battle_intel')
from client_resources import Resources
from tools.extract_arena_assets import inflate


def main():
    build='13699633';resources=Resources('D:/Games/World_of_Warships',build,'gui');folder=ROOT/'assets/ui'/build
    names=['gui/data/Components.xml','gui/unbound2/pc/port_banners/port_banners_tooltips.unbound',
           'gui/unbound2/pc/port_banners/port_banners_event_hub.unbound']
    texts={};sources=[]
    for name in names:
        data=resources.read(name)
        if not data.lstrip().startswith((b'<?xml',b'(')):data=inflate(data)
        destination=folder/name;destination.parent.mkdir(parents=True,exist_ok=True);destination.write_bytes(data)
        texts[name]=data.decode('utf-8-sig');sources.append({'resource':name,'sha256':hashlib.sha256(data).hexdigest()})
    components={c.attrib['name']:c for c in ET.fromstring(texts[names[0]]).iter('component')}
    expected={'LootboxConfigComponent':['prices','maxBought'],'LootboxStorageComponent':['lootExp','boughtToday','dropAt','inStorage'],
              'AccountSimple':['dbId','isSelfPlayer'],'AccountStatus':['inBattle','online'],'AccountRealm':['realm']}
    for component,fields in expected.items():
        if not set(fields).issubset({p.attrib['name'] for p in components[component].findall('property')}):raise ValueError('missing '+component)
    if 'lootboxExp >= lootboxPrices[2]' not in texts[names[1]]:raise ValueError('daily completion rule changed')
    if 'lootboxStorageComponent.lootExp' not in texts[names[1]]:raise ValueError('daily XP binding changed')
    schema={'build':build,'sources':sources,'components':expected,
            'daily_xp_field':'lootboxStorageComponent.lootExp','thresholds_field':'lootboxConfigComponent.prices',
            'completion_rule':'lootExp >= prices[2]','period_boundary_field':'lootboxStorageComponent.dropAt',
            'period_use':'opaque reset-boundary token until timestamp units are verified; never derive from host date',
            'lootbox_components_share_ui_entity':True,'live_verified':False}
    (folder/'daily-ui-schema.json').write_text(json.dumps(schema,indent=2))
    print(json.dumps(schema,indent=2))


if __name__=='__main__':main()
