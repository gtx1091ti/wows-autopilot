"""Verify command names and surface duty slot counts. Do not bake in keys."""
from hashlib import sha256
import json
from pathlib import Path
import sys
from xml.etree import ElementTree as ET
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from wows_autopilot.fleet_weapons import BUILD
from wows_autopilot.gameparams import decode_parameters
from wows_autopilot.key_settings import resources,SCHEME
from wows_autopilot.runtime_paths import build_directory
from wows_autopilot.ship_identity import PORT_SHIPS

ACTIONS={
    'increase_speed':('CRUISE_SPEED_UP','watercraft','加速'),
    'decrease_speed':('CRUISE_SPEED_DOWN','watercraft','减速'),
    'rudder_port':('CRUISE_ANGLE_LEFT','watercraft','向左定舵'),
    'rudder_starboard':('CRUISE_ANGLE_RIGHT','watercraft','向右定舵'),
    'scope':('CMD_ART_CAMERA','alive','开关望远镜'),
    'lock':('CMD_FIXING_TARGET_POSITION','ship','锁定目标'),
    'zoom_in':('CMD_ZOOM_IN','default','放大视野'),
    'zoom_out':('CMD_ZOOM_OUT','default','缩小视野'),
    'shoot':('CMD_SHOOT','ship','射击'),
    'salvo':('CMD_SHOOT_SALVO','ship','齐射'),
    'cursor':('CMD_FREE_CURSOR','cursor','显示光标'),
    'select_marker':('CMD_ALIVE_POINTER_ACTION_CLICK_1','alive_mouse','点选目标'),
    'secondary':('CMD_SWITCH_ATBA_AIRDEFENSE','ship','副炮和防空开关'),
    'ammo_1':('CMD_AMMO_SLOT_1','ship','主炮弹种槽位 1'),
    'ammo_2':('CMD_AMMO_SLOT_2','ship','主炮弹种槽位 2'),
    'launcher':('CMD_AMMO_SLOT_3','ship','鱼雷槽位'),
    'ammo_4':('CMD_AMMO_SLOT_4','ship','武器槽位 4'),
    'instruction':('CMD_ACTIVATE_RAGE_MODE','rageMode','战术指令'),
    'switch_fire':('CMD_TOGGLE_FIRE_MODE','switchFireMode','切换射击模式'),
    'depth':('CMD_AMMO_SLOT_G','ship','深水炸弹'),
    'consumable_0':('CMD_CONSUMABLE_0','watercraft','消耗品 1'),
    'consumable_1':('CMD_CONSUMABLE_1','watercraft','消耗品 2'),
    'consumable_2':('CMD_CONSUMABLE_2','watercraft','消耗品 3'),
    'consumable_3':('CMD_CONSUMABLE_3','watercraft','消耗品 4'),
    'consumable_4':('CMD_CONSUMABLE_4','watercraft','消耗品 5'),
    'consumable_5':('CMD_CONSUMABLE_5','watercraft','消耗品 6'),
}


def build():
    raw=resources(build_directory(),'system_data',{SCHEME})[SCHEME]
    root=ET.fromstring(raw)
    for key,ctx,_ in ACTIONS.values():
        entries=[e for e in root.iter(key) if e.get('context')==ctx]
        if len(entries)!=1:raise ValueError('unverified client command '+key)
    shipdata=(ROOT/'assets/parameters'/BUILD/'GameParams.pickle').read_bytes()
    fleet=json.loads((ROOT/'assets/fleet/weapons.json').read_bytes())
    if sha256(shipdata).hexdigest()!=fleet['source_sha256']:raise ValueError('unknown client parameters')
    db=decode_parameters(shipdata)
    slots={}
    for pid in sorted(PORT_SHIPS):
        ship=db[fleet['ships'][str(pid)]['name']]
        if ship.id!=pid:raise ValueError('ship identity mismatch')
        slots[str(pid)]=sorted(v.slot for v in vars(ship.ShipAbilities).values() if v.abils)
    result=dict(schema=1,build=BUILD,commands_sha256=sha256(raw).hexdigest(),
                source_sha256=fleet['source_sha256'],actions=ACTIONS,slots=slots)
    (ROOT/'assets/fleet/duty-controls.json').write_bytes((json.dumps(result,ensure_ascii=False,
        indent=2)+'\n').encode('utf8'))
    print(len(ACTIONS),'action contexts verified,',len(slots),'duty ships, no player bindings')


if __name__=='__main__':build()
