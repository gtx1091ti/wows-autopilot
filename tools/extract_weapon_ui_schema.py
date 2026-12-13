"""Read versioned local UI resources; never load/modify the game client."""
import hashlib,json,re,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT));sys.path.insert(0,'D:/code/wows_battle_intel')
from client_resources import Resources
from tools.extract_arena_assets import inflate


def main():
    build='13699633';resources=Resources(Path('D:/Games/World_of_Warships'),build,'gui')
    paths=['gui/data/Components.xml','gui/unbound2/pc/shared_constants/shared_constants.unbound',
           'gui/unbound2/pc/shared/constants.unbound','gui/unbound2/pc/battle/compass.unbound',
           'gui/unbound2/pc/battle/minimap/markers/ship_marker.unbound',
           'gui/unbound2/pc/crosshair/crosshair_gun_markers.unbound',
           'gui/unbound2/pc/battle/weapons_panel/slots/slot_renderer.unbound']
    folder=ROOT/'assets/ui'/build;folder.mkdir(parents=True,exist_ok=True);texts={};sources=[]
    previous_root=Path('D:/code/wows_stream_guard/research/resources')
    for name in paths:
        payload=resources.read(name)
        stored=payload.lstrip().startswith((b'<?xml',b'('))
        data=payload if stored else inflate(payload)
        texts[name]=data.decode('utf-8-sig')
        destination=folder/name;destination.parent.mkdir(parents=True,exist_ok=True);destination.write_bytes(data)
        previous=previous_root/name
        sources.append({'resource':name,'sha256':hashlib.sha256(data).hexdigest(),'bytes':len(data),
                        'storage':'plain_text' if stored else 'raw_deflate',
                        'matches_previous_research_copy':previous.is_file() and previous.read_bytes()==data})
    constants=texts[paths[1]]
    def numeric_block(name):
        match=re.search(r'\b'+re.escape(name)+r':\s*\{([^}]+)\}',constants)
        if not match:raise ValueError('missing constant block '+name)
        return {k:int(v) for k,v in re.findall(r'\b([A-Z][A-Z_0-9]*)\s*:\s*(-?\d+)\s*,?',match[1])}
    states=numeric_block('GUN_STATE');weapon_types=numeric_block('SHIP_WEAPON_TYPES')
    mask_match=re.search(r'\(def constant LOCKABLE_WEAPONS\s*"([^"]+)"\s*\)',texts[paths[2]])
    if not mask_match:raise ValueError('missing lockable weapon expression')
    schema={'build':build,'gun_states':states,'weapon_types':weapon_types,
            'lockable_weapons_expression':mask_match[1],'sources':sources,
            'main_lock_bit_candidate':1<<weapon_types['ARTILLERY'],
            'main_lock_bit_semantics':'inference from weapon-indexed mask; live target-switch verification pending',
            'live_lock_semantics_verified':False,'live_shot_event_verified':False,
            'readiness_semantics':'gun.state == SC.Weapons.GUN_STATE.READY; separate from gunTarget.rotated/invalid',
            'gun_identity_semantics':'Components.xml: low 8 bits weapon type, remaining bits gun id; UI entity joins components',
            'shot_count_policy':'weaponSlot.shotCount is displayed as a count; not accepted as cumulative main shots',
            'scope':'own observed UI battery; not static model mount binding or a complete firing solution'}
    (folder/'weapon-ui-schema.json').write_text(json.dumps(schema,indent=2))
    print(json.dumps({'build':build,'gun_states':states,'main_weapon_type':weapon_types['ARTILLERY'],
                      'sources_match_research':all(s['matches_previous_research_copy'] for s in sources)},indent=2))


if __name__=='__main__':main()
