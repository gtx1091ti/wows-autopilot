"""Extract the small motion subset for one client build. Never load GameParams in combat."""
from collections import Counter
from pathlib import Path
import sys
import hashlib
import json
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from wows_autopilot.gameparams import decode_parameters, plain, ParameterRecord
from wows_autopilot.ship_motion_inputs import ShipMotionInputs, hull_envelope

BUILD='13699633'
HULL=('size','maxSpeed','enginePower','tonnage','backwardPowerCoef','turningRadius','maxRudderAngle',
      'rudderTime','mass','draft','rudderPower','sideDragCoef','backwardMovementDragCoef')
ENGINE=('speedCoef','forwardEngineUpTime','backwardEngineUpTime','forwardEngineForsag',
        'backwardEngineForsag','forwardEngineForsagMaxSpeed','backwardEngineForsagMaxSpeed',
        'damagedEnginePowerMultiplier','damagedEnginePowerTimeMultiplier','forwardSpeedOnFlood','backwardSpeedOnFlood')
MODS=('SGRudderTime','speedCoef','engineForwardUpTime','engineBackwardUpTime','engineForwardForsagePower',
      'engineBackwardForsagePower','engineForwardForsageMaxSpeed','engineBackwardForsageMaxSpeed','boostCoeffForsage')
FILTERS=('ships','excludes','group','shiplevel','shiptype','nation')
BOOST=('boostCoeff','forwardEngineForsag','backwardEngineForsag','forwardEngineForsagMaxSpeed','backwardEngineForsagMaxSpeed')


def data(x):
    return vars(x) if isinstance(x,ParameterRecord) else x


def take(x, keys):
    d=data(x)
    return {k:plain(d[k]) for k in keys if k in d}


def extract(source):
    raw=(source/'GameParams.pickle').read_bytes()
    params=decode_parameters(raw)
    index=json.loads((source/'ship-index.json').read_bytes())
    return from_parameters(params,index,source.name,hashlib.sha256(raw).hexdigest())


def from_parameters(params,index,build,checksum):
    equipment={}
    for name,entry in sorted(params.items()):
        if not name.startswith(('PCM','PCEF')):continue
        entry=data(entry)
        if data(entry.get('typeinfo',{})).get('type') not in ('Modernization','Exterior'):continue
        effects=take(entry.get('modifiers',{}),MODS)
        record=dict(id=entry['id'],modifiers=effects)
        if name.startswith('PCM'):
            record.update(slot=entry['slot'])
            if effects:record.update(take(entry,FILTERS))
        equipment[name]=record
    ships={};missing=Counter()
    for ship_id,meta in sorted(index.items()):
        if meta['kind'] not in ('Destroyer','Cruiser','Battleship','AirCarrier'):continue
        raw_ship=data(params[meta['parameter_name']])
        if raw_ship['id']!=int(ship_id):raise ValueError('ship catalogue mismatch')
        variants={'hull':{},'engine':{}}
        for unit,upgrade in data(raw_ship['ShipUpgradeInfo']).items():
            upgrade=data(upgrade)
            if not isinstance(upgrade,dict):continue
            options=data(upgrade.get('components',{}))
            for kind,field_names in [('hull',HULL),('engine',ENGINE)]:
                for key in options.get(kind,[]):
                    if key not in raw_ship:continue
                    fields=take(raw_ship[key],field_names)
                    item=variants[kind].setdefault(key,dict(fields=fields,units=[]))
                    if unit in params and upgrade.get('ucType','').lower()=='_'+kind:
                        item['units'].append(data(params[unit])['id'])
        boosts={}
        for ability in data(raw_ship.get('ShipAbilities',{})).values():
            for name,variant in data(ability).get('abils',[]):
                config=data(data(params.get(name,{})).get(variant,{}))
                if config.get('consumableType')=='speedBoosters':
                    effect=take(config.get('logic',{}),BOOST)
                    if effect:boosts[name+'@'+variant]=effect
        try:
            if not all(variants.values()):raise ValueError('missing modules')
            for h in variants['hull'].values():
                hull_envelope(h['fields'],.03)
                for e in variants['engine'].values():
                    ShipMotionInputs.from_components(h['fields'],e['fields'])
        except (KeyError,TypeError,ValueError,ZeroDivisionError) as error:
            missing[str(error)]+=1
            continue
        ships[ship_id]=dict(**meta,**variants,boosts=boosts)
    result=dict(schema=1,build=build,source_sha256=checksum,
                equipment=equipment,ships=ships)
    return result,missing


def save(output,result):
    output.parent.mkdir(exist_ok=True,parents=True)
    output.write_bytes((json.dumps(result,ensure_ascii=False,allow_nan=False,sort_keys=True,
                                   separators=(',',':'))+'\n').encode('utf8'))


if __name__=='__main__':
    result,missing=extract(ROOT/'assets/parameters'/BUILD)
    save(ROOT/'assets/fleet/motion.json',result)
    print('Motion catalogue',Counter(r['kind'] for r in result['ships'].values()),'excluded',missing)
