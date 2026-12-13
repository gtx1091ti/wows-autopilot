"""Compact versioned surface-ship facts from local parameters, with variant uncertainty."""
import hashlib
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from wows_autopilot.gameparams import decode_parameters,plain,ParameterRecord
from tools.build_tactical_catalog import component_names,battery
from tools.extract_ship_catalog import ammo_references


def extract(name,raw,params,source_hash):
    hulls=[(n,raw[n]) for n in component_names(raw,'hull') if isinstance(raw.get(n),dict)]
    if not hulls:raise ValueError('missing hull variants')
    ammo={n:plain(params[n]) for n in ammo_references(raw)}
    batteries={k:[battery(raw,ammo,n) for n in component_names(raw,k)] for k in ('artillery','atba','torpedoes')}
    variants=[]
    for n,h in hulls:
        size=h.get('size')
        variants.append({'component':n,'health':h.get('health'),'max_speed_knots':h.get('maxSpeed'),
            'turning_radius_m':h.get('turningRadius'),'rudder_time_s':h.get('rudderTime'),
            'length_m':size[0] if isinstance(size,list) and size else None,'deck_height_m':h.get('deckHeight')})
    def upper(key):
        values=[v[key] for v in variants if type(v[key]) in (int,float) and v[key]>0]
        if not values:raise ValueError('missing '+key)
        return max(values)
    capacity=[sum(m['barrels']*max((a['alpha'] or 0 for a in m['ammo']),default=0)/m['reload_s']
        for m in b['mounts'] if m['reload_s']>0) for b in batteries['artillery']]
    return {'parameter_id':raw['id'],'name':name,'kind':raw['typeinfo']['species'],'build':'13699633',
        'source_sha256':source_hash,'source_kind':'local_GameParams_payload','hull_variants':variants,
        'base_health':upper('health'),'base_speed_knots':upper('max_speed_knots'),
        'base_turning_radius_m':upper('turning_radius_m'),'base_rudder_time_s':upper('rudder_time_s'),
        'batteries':batteries,'nominal_alpha_capacity_per_second_interval':[min(capacity,default=0),max(capacity,default=0)],
        'torpedo_configuration_ambiguous':len(batteries['torpedoes'])>1,'effective_loadout_known':False,
        'expected_damage_modelled':False,'hull_configuration_ambiguous':len(variants)>1,
        'variant_policy':'upper bounds retained for threat assessment; does not identify equipped hull',
        'limitations':['Enemy skills, upgrades, consumables and equipped hull are not inferred.',
            'No armor mesh or ballistic collision verification is supplied by this catalog.']}


def main():
    path=ROOT/'assets/parameters/13699633/GameParams.pickle';raw=path.read_bytes()
    digest=hashlib.sha256(raw).hexdigest();params=decode_parameters(raw);ships={};errors=[]
    for name,record in params.items():
        data=vars(record) if isinstance(record,ParameterRecord) else record
        if not isinstance(data,dict):continue
        info=data.get('typeinfo');info=vars(info) if isinstance(info,ParameterRecord) else info
        if not isinstance(info,dict) or info.get('type')!='Ship' or info.get('species') not in ('Battleship','Cruiser','Destroyer','AirCarrier'):continue
        try:ships[str(data['id'])]=extract(name,plain(record),params,digest)
        except (KeyError,ValueError,TypeError,ZeroDivisionError) as error:errors.append({'name':name,'reason':str(error)})
    report={'schema':1,'build':'13699633','ships':ships,'extraction_errors':errors,
        'runtime_connected':False,'client_inputs':0,'source_sha256':digest}
    (ROOT/'output/live-expanded-ship-catalog.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
    print(json.dumps({'ships':len(ships),'errors':errors,'runtime_connected':False}))

if __name__=='__main__':main()
