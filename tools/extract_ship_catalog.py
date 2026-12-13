"""Build static ship identity catalog and selected combat bundles from local data."""
import hashlib
import json
import sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.gameparams import decode_parameters,plain,ParameterRecord

SELECTED=('PGSB210_Schlieffen','PVSB010_Libertad','PJSB018_Yamato_1944',
          'PASC020_Des_Moines_1948','PJSD012_Shimakaze_1943')

def ammo_references(value):
    found=set()
    if isinstance(value,dict):
        for key,item in value.items():
            if key=='ammoList' and isinstance(item,list):found.update(v for v in item if isinstance(v,str))
            found.update(ammo_references(item))
    elif isinstance(value,list):
        for item in value:found.update(ammo_references(item))
    return found

def main():
    source=ROOT/'assets/parameters/13699633/GameParams.pickle'
    payload=source.read_bytes();params=decode_parameters(payload)
    catalog={}
    for name,record in params.items():
        data=vars(record) if isinstance(record,ParameterRecord) else record
        if not isinstance(data,dict):continue
        info=data.get('typeinfo');info=vars(info) if isinstance(info,ParameterRecord) else info
        if not isinstance(info,dict) or info.get('type')!='Ship':continue
        catalog[str(data['id'])]={'parameter_name':name,'index':data.get('index'),'level':data.get('level'),
                                 'kind':info.get('species'),'nation':info.get('nation'),'group':data.get('group')}
    destination=source.parent
    (destination/'ship-index.json').write_text(json.dumps(catalog,ensure_ascii=False,indent=2),encoding='utf-8')
    bundles=[]
    for name in SELECTED:
        ship=plain(params[name])
        if ship['typeinfo']['type']!='Ship':raise ValueError('not a ship')
        ammunition={key:plain(params[key]) for key in sorted(ammo_references(ship))}
        mounts=[]
        for component,block in ship.items():
            if not isinstance(block,dict):continue
            for location,mount in block.items():
                if not location.startswith('HP_') or not isinstance(mount,dict) or not mount.get('ammoList'):continue
                fields=('id','name','numBarrels','shotDelay','barrelDiameter','horizSector','vertSector','deadZone',
                        'pitchDeadZones','rotationSpeed','ammoList','model')
                mounts.append(dict(component=component,hardpoint=location,**{key:mount[key] for key in fields if key in mount}))
        bundle={'build':'13699633','parameter_name':name,'parameter_id':ship['id'],
                'raw_ship':ship,'weapon_mounts':mounts,'ammunition':ammunition,
                'effective_build_modifiers_applied':False,'armor_mesh_geometry_resolved':False,
                'ballistic_model_validated':False}
        path=destination/(name+'.json');path.write_text(json.dumps(bundle,ensure_ascii=False,indent=2),encoding='utf-8')
        bundles.append({'ship':name,'id':ship['id'],'mounts':len(mounts),'ammunition_entries':len(ammunition),
                        'sha256':hashlib.sha256(path.read_bytes()).hexdigest(),'file':str(path)})
    report={'source':'local GameParams from system_data.idx','build':'13699633',
            'decoded_payload_sha256':hashlib.sha256(payload).hexdigest(),
            'parameter_count':len(params),'ship_count':len(catalog),'bundles':bundles,
            'runtime_entity_to_parameter_link_verified':False,'tactical_integration_complete':False}
    (ROOT/'output/ship-catalog.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps(report,indent=2))

if __name__=='__main__':main()
