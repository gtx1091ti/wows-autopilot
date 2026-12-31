"""Build-bound duty fittings. Static coefficients are never re-applied to live HUD values."""
from functools import lru_cache
import json
from math import isfinite, isclose
from pathlib import Path

from .fleet_weapons import ROOT, BUILD, battery, own_id, torpedo_battery
from .ship_identity import supported_ship


def valid(x):
    return type(x) in (int,float) and isfinite(x)


@lru_cache(maxsize=2)
def effects(root=ROOT):
    from .fleet_motion import catalogue
    doc=json.loads((Path(root)/'assets/fleet/loadout-effects.json').read_bytes())
    if (doc['schema']!=1 or doc['build']!=BUILD or
            doc['source_sha256']!=catalogue(root)['source_sha256']):
        raise ValueError('unbound fleet effect catalogue')
    return doc


def learned(loadout):
    result={}
    for row in loadout.get('commander_skills') or ():
        if not isinstance(row,list):continue
        for cell in row:
            if not isinstance(cell,dict) or cell.get('isLearned') is not True:continue
            name=cell.get('name')
            if not isinstance(name,str) or not name:continue
            code=name.replace('_','').lower()
            value=cell.get('isEpic') is True
            if code in result and value!=result[code]:
                raise ValueError('inconsistent learned skill level')
            result[code]=value
    return tuple(sorted(result.items()))


def panel(own,name,field='currentValue'):
    data=(own.get('mobility') or {}).get(name)
    if (isinstance(data,dict) and type(data.get('owner')) is int
            and data['owner']==own.get('uiId') and valid(data.get(field)) and data[field]>0):
        return data[field]


def combine(rows,kind):
    out={}
    for row in rows:
        for key,value in row.items():
            if isinstance(value,dict):
                value=value.get(kind)
            if type(value) is bool or value is None:continue
            if not valid(value) or value<0:
                raise ValueError('invalid fitted weapon effect')
            if key in ('GMRotationSpeedBonus','healthPerLevel','lastChanceReloadCoefficient'):
                out[key]=out.get(key,0.)+value
            else:
                out[key]=out.get(key,1.)*value
    return out


@lru_cache(maxsize=128)
def static_effects(kind,equipment,skills,root=ROOT):
    db=effects(root)
    rows=[db['equipment'].get(k,{}) for k in equipment]
    conditional={}
    for name,epic in skills:
        variants=db['skills'].get(name)
        if not variants:continue
        skill=variants.get('enhanced') if epic else None
        skill=skill or variants['ordinary']
        rows.append(skill['base'])
        if skill['conditional']:
            conditional[name]=skill['trigger']
    return combine(rows,kind),conditional


def installed_units(own,parameter):
    data=own['loadout'].get('installed_modules')
    if data is None:return ()
    if (not isinstance(data,dict) or data.get('ship_id')!=parameter or
            type(data.get('owner')) is not int or data['owner']!=own.get('uiId') or
            not isinstance(data.get('ids'),list) or len(data['ids'])>32 or
            any(type(i) is not int or i<=0 for i in data['ids'])):
        raise ValueError('installed hull modules do not match own ship')
    return tuple(data['ids'])


def select_hull(own,parameter,row,equipment,root=ROOT):
    """Never infer ship identity from HP. Resolve upgrades on an already bound ship.

    ModuleLayout is not always populated during battle. The displayed
    full-traverse time includes installed steering gears. Maximum health
    includes the actual learned commander HP bonus, not lost HP.
    """
    units=installed_units(own,parameter)
    if len(row['hull'])==1:return None,units
    mods,_=static_effects(row['kind'],tuple(equipment),learned(own['loadout']),root)
    hulls=battery(parameter,root)['hulls']
    if set(row['hull'])!=set(hulls):
        raise ValueError('weapon and movement hull sets disagree')
    selected={k for k,h in row['hull'].items() if set(h['units']).intersection(units)}
    if len(selected)>1:raise ValueError('conflicting hull modules')
    shift=panel(own,'rudderTime','baseValue')
    hp=(own.get('health') or {}).get('maxHealth')
    by_shift=set()
    by_health=set()
    for key,item in row['hull'].items():
        traversal=item['fields']['rudderTime']*mods.get('SGRudderTime',1.)/1.305
        max_hp=hulls[key]['health']*mods.get('healthHullCoeff',1.)+row['level']*mods.get('healthPerLevel',0.)
        if shift and isclose(shift,traversal,abs_tol=.06):by_shift.add(key)
        if valid(hp) and abs(hp-max_hp)<1.:by_health.add(key)
    signals=[s for s in (selected,by_shift,by_health) if s]
    if not signals or len(set.intersection(*signals))!=1:
        raise ValueError('missing or conflicting fitted hull evidence')
    return next(iter(set.intersection(*signals))),units


def bind_effects(config,own,root=ROOT):
    """Freeze only installed inputs. Cooldowns, fire, boost and spotting can change."""
    skills=learned(own['loadout'])
    mods,conditional=static_effects(config.kind,config.equipment,skills,root)
    result=dict(ship=config.ship_id,hull=config.hull_name,skills=[list(s) for s in skills],
                effects=dict(mods),conditional=conditional)
    options=effects(root)['fire_controls'].get(str(config.ship_id))
    if options:
        active={i for i in installed_units(own,config.ship_id) if str(i) in options}
        if len(active)>1:raise ValueError('conflicting fire control modules')
        if active:result['fire_control_unit']=active.pop()
    return result


def _fire_control_range(installation,root=ROOT):
    unit=installation.get('fire_control_unit')
    if unit is None:return 1.
    options=effects(root)['fire_controls'].get(str(installation['ship']),{})
    if type(unit) is not int or str(unit) not in options:
        raise ValueError('fire control module does not match own ship')
    return options[str(unit)]


def verify_effects(config,installation,root=ROOT):
    if not isinstance(installation,dict):raise ValueError('missing fitted battery proof')
    _fire_control_range(installation,root)
    skills=tuple(tuple(s) for s in installation['skills'])
    if (tuple(sorted(set(skills)))!=skills or
            any(not isinstance(k,str) or type(v) is not bool for k,v in skills)):
        raise ValueError('invalid skill proof')
    mods,conditional=static_effects(config.kind,config.equipment,skills,root)
    if (installation.get('ship')!=config.ship_id or installation.get('hull')!=config.hull_name
            or installation.get('effects')!=mods or installation.get('conditional')!=conditional):
        raise ValueError('fitted battery differs from vessel or equipment')


def _live(own,name,fallback,low=.45,high=1.55):
    current=panel(own,name)
    if current is not None and low*fallback<=current<=high*fallback:
        return current
    return fallback


def he_profile(installed,frame):
    """A measured penetration coefficient replaces the skill estimate, never stacks with it."""
    if not installed:return 'standard'
    if own_id(frame)!=installed['ship']:return 'unbound'
    mods=installed['effects']
    fire=(frame['own_ship'].get('fire_control') or {}).get('ammo_modifiers') or {}
    coeff=fire.get('GMPenetrationCoeffHE')
    if not valid(coeff) or coeff<=0:coeff=mods.get('GMPenetrationCoeffHE',1.)
    spread=mods.get('GMIdealRadius',1.)
    for key,accuracy,pen in (('standard',1.,1.),('aim',.93,1.),('ifhe',1.,1.25),('aim_ifhe',.93,1.25)):
        if isclose(coeff,pen,abs_tol=1.e-5) and isclose(spread,accuracy,abs_tol=1.e-5):
            return key
    return 'unbound'


def fire_profile(proof,frame):
    """One immutable installation, one current self observation. Values used by both planners."""
    bound=proof.get('armament') if proof else None
    if not bound:return None
    parameter=own_id(frame)
    own=frame['own_ship']
    if (not supported_ship(parameter) or parameter!=bound['ship'] or
            proof.get('ship_parameter_id')!=parameter or proof.get('hull')!=bound['hull']):
        raise ValueError('effective battery lacks matching own hull')
    arm=battery(parameter)
    data=bound['effects']
    hp=own.get('health') or {}
    current,full=hp.get('health'),hp.get('maxHealth')
    lost=1.-current/full if valid(current) and valid(full) and 0<current<=full else 0.
    ar=1.-lost*data.get('lastChanceReloadCoefficient',0.)
    # Apply reload & range buffs once. Active F effects are already handled
    # by the director against the effective observed range; never bake into
    # nominal damage here. Use the game parameter for conditional effects
    # whose triggers cannot be directly confirmed on this observation.
    boost=any(isinstance(v,dict) and v.get('icon')=='PCY087_AuxiliaryTorpedoArmamentBooster'
              and v.get('currentState')==3 for v in own.get('consumables') or ())
    aux=effects()['auxiliary'] if boost else {}
    delay=arm['main'][0]['reload']
    if 'CS' in arm['shells']:
        from .fixed_ammo import observed_round
        # A mode change can separate the selected identifier and the
        # physical record by a frame. Keep the fitted propulsion and
        # traverse model. Stock reload is advisory until the new receipt.
        try:current=observed_round(frame,bound)
        except (ValueError,KeyError,TypeError):current=None
        if current is not None:delay=current.reload_s
    period=_live(own,'artilleryReloadTime',delay*data.get('GMShotDelay',1.)*ar)
    angle=data.get('GMRotationSpeed',1.)
    shell=arm['shells']
    damage=data.get('GMDamageCoeff',1.)
    def main_damage(kind):
        raw=shell[kind];caliber=raw['bulletDiametr']
        multiplier=data.get('GMAPDamageCoeff',1.) if kind=='AP' else 1.
        if kind=='AP' and caliber>=.19:multiplier*=data.get('GMHeavyCruiserCaliberDamageCoeff',1.)
        if kind=='HE' and caliber>=.149:multiplier*=data.get('GMHECSDamageCoeff',1.)
        nominal=raw['alphaDamage']
        return _live(own,'damage'+kind,nominal*multiplier*damage)/nominal
    secondary_delay=data.get('GSShotDelay',1.)*ar*aux.get('GSShotDelay',1.)
    result=dict(parameterId=parameter,hull=bound['hull'],rotationScale=angle,
                rotationBonus=data.get('GMRotationSpeedBonus',0.),mainPeriod=period,
                mainDamage={k:main_damage(k) for k in shell if k!='CS_ALT'},
                secondaryDamage=aux.get('GSAlphaFactor',1.)*data.get('GSAlphaFactor',1.)/secondary_delay,
                secondaryRangeScale=data.get('GSMaxDist',1.),secondaryPeriodScale=secondary_delay,
                secondaryDispersion=data.get('GSIdealRadius',1.),mainDispersion=data.get('GMIdealRadius',1.),
                secondaryPenetration=data.get('GSPenetrationCoeffHE',1.),
                mainRangeScale=data.get('GMMaxDist',1.)*_fire_control_range(bound),
                auxiliaryActive=boost,torpedo=None)
    if 'CS' in shell:result['modeConfirmed']=current is not None
    tubes=torpedo_battery(parameter,hull=bound['hull'])
    if tubes:
        item=tubes[0]
        ammo=item['projectile']
        normal=ammo['alphaDamage']/3.+ammo['damage']
        result['torpedo']=dict(id=ammo['id'],
            speed=_live(own,'torpedoSpeed',ammo['speed']*data.get('torpedoSpeedMultiplier',1.)),
            rangeKm=ammo['maxDist']*.03*data.get('torpedoRangeCoefficient',1.),
            damage=_live(own,'torpedoDamage',normal*data.get('torpedoDamageCoeff',1.)),
            reload=_live(own,'torpedoReloadTime',item['reload']*data.get('GTShotDelay',1.)*ar*aux.get('GTShotDelay',1.)),
            rotationScale=data.get('GTRotationSpeed',1.))
    return result
