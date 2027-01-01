"""Extract installed equipment and learned skill effects from the same game as the fleet."""
import hashlib
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from wows_autopilot.fleet_motion import BUILD, catalogue
from wows_autopilot.gameparams import decode_parameters, plain
from wows_autopilot.ship_identity import MODULE_FLEET

# Conditional triggers are recorded separately. They must never be multiplied
# into the base profile merely because the commander learned a skill.
FIELDS=frozenset((
    'GMRotationSpeed','GMRotationSpeedBonus','GMShotDelay','GMMaxDist','GMIdealRadius',
    'GMDamageCoeff','GMAPDamageCoeff','GMHECSDamageCoeff','GMHeavyCruiserCaliberDamageCoeff',
    'GMPenetrationCoeffHE','GSMaxDist','GSShotDelay','GSIdealRadius','GSAlphaFactor',
    'GSPenetrationCoeffHE','GTRotationSpeed','GTShotDelay','torpedoSpeedMultiplier',
    'torpedoDamageCoeff','torpedoRangeCoefficient','healthPerLevel','healthHullCoeff',
    'lastChanceReloadCoefficient','switchAmmoReloadCoef','speedCoef','SGRudderTime',
    'damagedEngineCoeff','SGCritRudderTime','softCriticalEnabled'))
KINDS=('Battleship','Cruiser','Destroyer')


def selected(raw):
    output={}
    for name,value in plain(raw).items():
        if name not in FIELDS:continue
        if isinstance(value,dict):
            value={kind:value[kind] for kind in KINDS if kind in value}
            if not value:continue
        output[name]=value
    return output


def build():
    binary=(ROOT/'assets/parameters'/BUILD/'GameParams.pickle').read_bytes()
    checksum=hashlib.sha256(binary).hexdigest()
    if checksum!=catalogue()['source_sha256']:
        raise ValueError('loadout and motion sources differ')
    return from_parameters(decode_parameters(binary),checksum)


def from_parameters(gp,checksum):
    equipment={}
    for name,row in catalogue()['equipment'].items():
        obj=gp[name]
        if obj.id!=row['id']:raise ValueError('inconsistent equipment identifier '+name)
        values=selected(getattr(obj,'modifiers',{}))
        if values:equipment[name]=values
    def extract(skill):
        trigger=skill.LogicTrigger
        base=selected(skill.modifiers)
        active=selected(trigger.modifiers)
        return dict(base=base,conditional=active,trigger=trigger.triggerType) if base or active else None
    skills={}
    for name,skill in vars(gp['PCW001_CrewCommon'].Skills).items():
        if (effects:=extract(skill)):
            skills[name.lower()]={'ordinary':effects}
    for captain in gp.values():
        if getattr(getattr(captain,'typeinfo',None),'type',None)!='Crew':continue
        for name,skill in vars(captain.Skills).items():
            if not skill.isEpic or name.lower() not in skills:continue
            item=skills[name.lower()]
            effects=extract(skill)
            if effects and effects!=item.setdefault('enhanced',effects):
                raise ValueError('different enhanced values need a commander identity: '+name)
    fire_controls={}
    for parameter in MODULE_FLEET:
        ship=plain(gp[catalogue()['ships'][str(parameter)]['parameter_name']])
        options={}
        for unit,entry in ship['ShipUpgradeInfo'].items():
            if not isinstance(entry,dict) or entry.get('ucType')!='_Suo':continue
            component,=entry['components']['fireControl']
            options[str(gp[unit].id)]=ship[component]['maxDistCoef']
        if len(options)>1:fire_controls[str(parameter)]=options
    bonus=selected(gp['PCOM915_AuxiliaryTorpedoArmamentBooster'].modifier)
    return dict(schema=1,build=BUILD,source_sha256=checksum,equipment=equipment,skills=skills,
                fire_controls=fire_controls,
                auxiliary={k:v for k,v in bonus.items() if k in ('GTShotDelay','GSAlphaFactor','GSShotDelay')})


if __name__=='__main__':
    output=build()
    (ROOT/'assets/fleet/loadout-effects.json').write_bytes(
        (json.dumps(output,sort_keys=True,allow_nan=False,separators=(',',':'))+'\n').encode('ascii'))
    print(len(output['equipment']),'items',len(output['skills']),'skill families')
