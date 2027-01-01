"""Small reference fingerprints for *existing* permissions and measurements."""
from __future__ import annotations

import json
import re
from .catalogue import digest,encoded
from .profile import ROOT,SCHEMA_BUILD
from ..gameparams import plain
from ..ship_identity import PORT_SHIPS

REFERENCE='assets/fleet/client-reference.json'
DETAILED=(4074714928,4276041424,4273911792,4282267344)


def _read(path):
    return json.loads(path.read_bytes())


def index_ships(params):
    ships={}
    for name,record in params.items():
        info=getattr(record,'typeinfo',None)
        if getattr(info,'type',None)!='Ship':
            continue
        key=record.id
        if type(key) is not int or key<=0 or str(key) in ships:
            raise ValueError('ambiguous ship parameter id '+str(key))
        ships[str(key)]=dict(parameter_name=name,index=record.index,level=record.level,
                             kind=info.species,nation=info.nation,group=record.group)
    return ships


def _battery_layout(ship):
    """Only a matching physical mount layout may inherit reviewed bearings."""
    from tools.build_tactical_catalog import component_names
    units=plain(ship.ShipUpgradeInfo)
    result=[ship.id,ship.typeinfo.species]
    for role in ('hull','artillery'):
        for name in component_names({'ShipUpgradeInfo':units},role):
            obj=getattr(ship,name,None)
            if obj is None:
                continue
            if role=='hull':
                result.append([name,getattr(obj,'model',None),getattr(obj,'size',None),
                               sorted((getattr(obj,'armor',None) or {}).items())])
                continue
            for slot,mount in sorted(vars(obj).items()):
                if not slot.startswith('HP_') or not getattr(mount,'ammoList',None):
                    continue
                result.append([name,slot,mount.numBarrels,mount.horizSector,mount.deadZone,
                               getattr(mount,'model',None),mount.rotationSpeed])
    return digest(encoded(result))


def _combat(params, record):
    """Hash functional modules, the two F rounds, live consumable definitions and hull roles."""
    from tools.extract_ship_catalog import ammo_references
    raw=plain(record)
    parts={k:raw.get(k) for k in ('id','index','level','group','typeinfo','steerAngle','steerDist',
           'Cameras','ShipAbilities','Specials','apDamageLimitCoeff','battleSignalsModifiersOrder')}
    upgrades={}
    for name,entry in raw['ShipUpgradeInfo'].items():
        if not isinstance(entry,dict) or 'components' not in entry:
            continue
        upgrades[name]=[getattr(params.get(name),'id',None),entry['components'],
                        entry.get('ucType'),entry.get('disabledAbilities')]
        for kind,components in entry['components'].items():
            if kind not in ('hull','engine','artillery','atba','torpedoes','fireControl','directors','depthCharges'):
                continue
            for component in components:
                parts[component]=raw.get(component)
    parts['upgrades']=upgrades
    ammo=ammo_references(parts)
    for value in list(parts.values()):
        if isinstance(value,dict):
            alternate=value.get('SwitchableModeArtilleryModule') or {}
            ammo.update(alternate.get('secondaryAmmoList',[]))
    parts['projectiles']={name:plain(params[name]) for name in ammo}
    for ability in raw.get('ShipAbilities',{}).values():
        for name,mode in ability.get('abils',[]):
            parts[name+'@'+mode]=plain(getattr(params[name],mode))
    return digest(encoded(parts))


def reference(params,source):
    index=index_ships(params)
    def ship(k):
        return params[index[str(k)]['parameter_name']]
    return dict(schema=1,build=SCHEMA_BUILD,source=source,
        reviewed={str(k):_combat(params,ship(k)) for k in sorted(set(PORT_SHIPS)|set(DETAILED))},
        layouts={k:_battery_layout(ship(k)) for k,m in index.items()
                 if m['kind'] in ('Destroyer','Cruiser','Battleship','AirCarrier')})


def check_parameters(params,source,client,root=ROOT):
    from tools.build_loadout_effects import from_parameters
    from ..fleet_motion import catalogue
    from .navigation import modes_from
    expected=_read(root/REFERENCE)
    if (expected['schema']!=1 or expected['build']!=SCHEMA_BUILD or
            catalogue(root)['source_sha256']!=expected['source'] or
            client.build==SCHEMA_BUILD and source!=expected['source']):
        raise ValueError('版本或舰船数据源不匹配')
    index=index_ships(params)
    for key in set(PORT_SHIPS)|set(DETAILED):
        entry=index.get(str(key))
        if (not entry or _combat(params,params[entry['parameter_name']])!=expected['reviewed'].get(str(key))):
            raise ValueError('已校准舰船的火炮、弹药、操控或装甲数据有变化，需重新验证 '+str(key))
    effects=from_parameters(params,expected['source'])
    if effects!=_read(root/'assets/fleet/loadout-effects.json'):
        raise ValueError('技能或配装参数发生变化，不能沿用原校准')
    return index,modes_from(params)


def _fields(raw, observed):
    from xml.etree import ElementTree as ET
    groups={}
    for entry in ET.fromstring(raw):
        name=entry.get('name')
        if name in observed:
            if name in groups:
                raise ValueError('duplicate UI component '+name)
            properties={}
            for prop in entry.iter('property'):
                field=prop.get('name')
                if field in observed[name]:
                    if field in properties:raise ValueError('duplicate UI field '+field)
                    properties[field]=dict(prop.attrib)
            if properties.keys()!=set(observed[name]):
                raise ValueError('缺少遥测字段 '+name)
            groups[name]=properties
    if groups.keys()!=observed.keys():
        raise ValueError('客户端战斗界面组件不完整')
    return groups


def _constants(blob,name):
    text=blob.decode('utf-8-sig')
    matches=re.findall(r'\b'+re.escape(name)+r':\s*\{([^}]+)\}',text)
    if len(matches)!=1:
        raise ValueError('missing or ambiguous client enum '+name)
    pairs=re.findall(r'\b([A-Z][A-Z_0-9]*)\s*:\s*(-?\d+)\s*,?',matches[0])
    if not pairs or len(pairs)!=len(dict(pairs)):
        raise ValueError('invalid client constants '+name)
    return {k:int(v) for k,v in pairs}


def _weapon_contract(ui, scheme, root):
    from xml.etree import ElementTree as ET
    folder=root/'assets/ui'/SCHEMA_BUILD
    schema=_read(folder/'weapon-ui-schema.json')
    source=_read(root/'sandbox/TelemetryProbe/fields.json')
    observed={name[:1].upper()+name[1:]:fields for group in ('global','entity')
              for name,fields in source[group].items()}
    for item in schema['sources']:
        name=item['resource']
        if digest(ui[name])==item['sha256']:
            continue
        if name=='gui/data/Components.xml':
            if _fields(ui[name],observed)==_fields((folder/name).read_bytes(),observed):
                continue
        if name.endswith('/shared_constants.unbound'):
            review=(folder/name).read_bytes()
            if (_constants(ui[name],'GUN_STATE')==schema['gun_states'] and
                    _constants(ui[name],'SHIP_WEAPON_TYPES')==schema['weapon_types'] and
                    _constants(ui[name],'COLLISION_DANGER_STATE')==_constants(review,'COLLISION_DANGER_STATE')):
                continue
        raise ValueError('战斗界面定义发生变化，需重新验证 '+name)
    controls=_read(root/'assets/fleet/duty-controls.json')
    commands=ET.fromstring(scheme)
    for key,ctx,_ in controls['actions'].values():
        if len([c for c in commands.iter(key) if c.get('context')==ctx])!=1:
            raise ValueError('控制命令不兼容 '+key)


def check_controls(client,root=ROOT):
    """Run the same read-only parsers used by setup. Never write a mod in this check."""
    from .. import key_settings as keys
    from ..native_carousel import CAROUSEL,extend_carousel
    schema=_read(root/'assets/ui'/SCHEMA_BUILD/'weapon-ui-schema.json')
    required={item['resource'] for item in schema['sources']}
    ui=keys.resources(client.directory,'gui',required|{keys.MODAL,keys.ROWS,CAROUSEL})
    scheme=keys.resources(client.directory,'system_data',{keys.SCHEME})[keys.SCHEME]
    keys.catalogue(scheme,keys.patch_modal(ui[keys.MODAL],ui[keys.ROWS]))
    extend_carousel(ui[CAROUSEL])
    _weapon_contract(ui,scheme,root)
    return digest(encoded({k:digest(v) for k,v in {**ui,keys.SCHEME:scheme}.items()}))
