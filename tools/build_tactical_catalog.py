"""Versioned ship facts for strategic binding; never call nominal alpha damage DPS."""
import hashlib,json,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.ship_components import unique_component


def component_names(raw,kind):
    return sorted({name for row in raw.get('ShipUpgradeInfo',{}).values() if isinstance(row,dict)
                   for name in row.get('components',{}).get(kind,[])})


def battery(raw,ammunition,name):
    component=raw[name];mounts=[]
    for key,m in component.items():
        if not key.startswith('HP_') or not isinstance(m,dict) or not m.get('ammoList'):continue
        ammo=[{'name':a,'type':ammunition[a].get('ammoType'),'alpha':ammunition[a].get('alphaDamage'),
               'caliber_m':ammunition[a].get('bulletDiametr'),'range_raw':ammunition[a].get('maxDist')} for a in m['ammoList']]
        mounts.append({'hardpoint':key,'barrels':m['numBarrels'],'reload_s':m['shotDelay'],'ammo':ammo,
                       'rotation_speed_raw':m.get('rotationSpeed')})
    return {'component':name,'base_range_km':component.get('maxDist',0)/1000 if component.get('maxDist') else None,'mounts':mounts}


def extract(path):
    b=json.loads(path.read_text(encoding='utf-8'));raw=b['raw_ship'];hull=unique_component(raw,'hull')
    batteries={kind:[battery(raw,b['ammunition'],name) for name in component_names(raw,kind)] for kind in ('artillery','atba','torpedoes')}
    main=batteries['artillery']
    capacity=[sum(m['barrels']*max((a['alpha'] or 0 for a in m['ammo']),default=0)/m['reload_s'] for m in c['mounts']) for c in main]
    return {'parameter_id':b['parameter_id'],'name':b['parameter_name'],'kind':raw['typeinfo']['species'],
        'build':str(b['build']),'source_sha256':hashlib.sha256(path.read_bytes()).hexdigest(),
        'base_health':hull['health'],'base_speed_knots':hull['maxSpeed'],'base_turning_radius_m':hull['turningRadius'],
        'base_rudder_time_s':hull['rudderTime'],'batteries':batteries,
        'nominal_alpha_capacity_per_second_interval':[min(capacity),max(capacity)],
        'torpedo_configuration_ambiguous':len(batteries['torpedoes'])>1,
        'effective_loadout_known':False,'expected_damage_modelled':False,
        'limitations':['Nominal alpha capacity ignores accuracy, armor, overpenetration, damage saturation and simultaneous arcs.',
                       'Torpedo range_raw is not converted without a separately validated unit binding.',
                       'Base range, speed and reload do not include unknown enemy skills, upgrades or consumables.']}


def main():
    names=['PGSB210_Schlieffen','PJSB018_Yamato_1944','PASC020_Des_Moines_1948','PJSD012_Shimakaze_1943']
    rows=[extract(ROOT/'assets/parameters/13699633'/f'{n}.json') for n in names]
    report={'schema':1,'build':'13699633','ships':{str(r['parameter_id']):r for r in rows}}
    (ROOT/'output/tactical-ship-catalog.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({'ships':len(rows),'ambiguous_torpedoes':[r['name'] for r in rows if r['torpedo_configuration_ambiguous']]}))


if __name__=='__main__':main()
