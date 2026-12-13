import argparse
import json
from pathlib import Path

SOURCE = Path('D:/Games/World_of_Warships/bin/13699633/res_mods/PnFMods/TelemetryProbe/snapshot.json')


def compact(value):
    if isinstance(value,dict):
        return {key:compact(item) for key,item in value.items() if key not in ('public_fields','public_member_names','component_shapes')}
    if isinstance(value,list):
        return [compact(item) for item in value]
    return value


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--save',type=Path)
    args=parser.parse_args()
    data=compact(json.loads(SOURCE.read_text()))
    if args.save:
        args.save.parent.mkdir(parents=True,exist_ok=True)
        args.save.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf-8')
    glob=data.get('components',{}).get('global',{})
    summary={'schema':data['schema'],'sequence':data['sequence'],'utc':data['utc'],
             'battle_started':data['battle_started'],
             'own':{k:v for k,v in (data['own_ship'] or {}).items() if k not in ('artillery_modules','torpedo_modules')},
             'visible_ships':data['visible_ships'],
             'battleInfo':glob.get('battleInfo'), 'cruise':glob.get('cruise'),
             'entities':data.get('components',{}).get('visible_entities',{})}
    print(json.dumps(summary,ensure_ascii=False,indent=2))
