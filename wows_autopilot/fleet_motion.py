"""Motion profiles for an observed hull, engine and loadout in one build.

A catalogue entry permits offline prediction only. It is not authorization
to send inputs, select the ship, or participate in a particular mode.
"""
from dataclasses import asdict, dataclass
from functools import lru_cache
import hashlib
import json
import math
from pathlib import Path
import re

from .ship_motion_inputs import ShipMotionInputs, hull_envelope
from .motion_runtime import resource_motion, load_shared_motion
from .ship_identity import SCHLIEFFEN, VON_ZUCKERHOFF

ROOT=Path(__file__).resolve().parents[1]
BUILD='13699633'
REFERENCE_PATH='output/controlled-motion-candidate-v9.json'
EQUIPMENT_ICON=re.compile(r'(?:url:)?(?:.*/)?icon_modernization_(PCM\w+)\.png')


@lru_cache(maxsize=2)
def catalogue(root=ROOT):
    data=json.loads((Path(root)/'assets/fleet/motion.json').read_bytes())
    if data['schema']!=1 or data['build']!=BUILD:
        raise ValueError('fleet catalogue build mismatch')
    return data


def canonical_hash(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,allow_nan=False,
                                     separators=(',',':')).encode()).hexdigest()


def allowed(row, equipment):
    if 'slot' not in equipment or not equipment['modifiers']:
        return True
    name=row['parameter_name']
    if name in equipment.get('excludes',[]):return False
    if name in equipment.get('ships',[]):return True
    return all(row[key] in equipment.get(rule,[])
               for key,rule in [('level','shiplevel'),('kind','shiptype'),('nation','nation'),('group','group')])


def _component(row, kind, name, units):
    options=row[kind]
    selected={n for n,entry in options.items() if not set(entry['units']).isdisjoint(units)}
    if len(selected)>1 or name is not None and selected and name not in selected:
        raise ValueError('conflicting '+kind+' selections')
    if name is None:
        choices=selected or set(options)
        if len(choices)!=1:raise ValueError('explicit '+kind+' component required')
        name=next(iter(choices))
    if name not in options:raise ValueError('unbound '+kind+' component')
    return name,options[name]['fields']


@dataclass(frozen=True)
class Configuration:
    ship_id: int
    name: str
    kind: str
    hull_name: str
    engine_name: str
    hull: dict
    engine: dict
    equipment: tuple
    modifiers: dict
    boost: dict
    catalogue_digest: str

    def inputs(self):
        return ShipMotionInputs.from_components(self.hull,self.engine,self.modifiers,
                                                 active_boost_logic=self.boost)

    def record(self):
        return dict(parameter_id=self.ship_id, parameter_name=self.name, build=BUILD,
                    raw_ship={self.hull_name:self.hull,self.engine_name:self.engine,
                              'ShipUpgradeInfo':{'observed':{'components':{
                                  'hull':[self.hull_name],'engine':[self.engine_name]}}}})

    def identity(self):
        return dict(ship_parameter_id=self.ship_id,ship_parameter=self.name,build=BUILD,
                    hull=self.hull_name,engine=self.engine_name,equipment=list(self.equipment),
                    modifiers=dict(self.modifiers),boost=dict(self.boost),source_sha256=self.catalogue_digest,
                    configuration_sha256=canonical_hash(asdict(self)))


def resolve(ship_id, equipment=(), *, hull=None, engine=None, units=(), boost=False, root=ROOT):
    records=catalogue(root)
    if type(ship_id) is not int or str(ship_id) not in records['ships']:
        raise ValueError('unknown motion hull')
    row=records['ships'][str(ship_id)]
    if any(type(unit) is not int or unit<=0 for unit in units):raise ValueError('invalid module id')
    name,h=_component(row,'hull',hull,units)
    engine_name,e=_component(row,'engine',engine,units)
    hull_envelope(h,.03)
    names=[];slots=set();modifiers={}
    for item in equipment:
        if not isinstance(item,str) or item not in records['equipment']:
            raise ValueError('unknown equipment in motion profile')
        spec=records['equipment'][item]
        if item in names:raise ValueError('duplicate equipment')
        if 'slot' in spec:
            if spec['slot'] in slots:raise ValueError('upgrades share a slot')
            slots.add(spec['slot'])
        if not allowed(row,spec):
            raise ValueError('incompatible modernization '+item+' on '+row['index'])
        names.append(item)
        for k,v in spec['modifiers'].items():
            if type(v) not in (int,float) or not math.isfinite(v) or v<=0:
                raise ValueError('unsupported equipment effect '+k)
            modifiers[k]=modifiers.get(k,1.)*v
    if boost is True:
        if len(row['boosts'])!=1:raise ValueError('missing or ambiguous engine boost')
        boost=next(iter(row['boosts']))
    if boost is not False and boost not in row['boosts']:raise ValueError('unbound boost')
    return Configuration(ship_id,row['parameter_name'],row['kind'],name,engine_name,h,e,
                         tuple(sorted(names)),modifiers,dict(row['boosts'][boost]) if boost else {},
                         records['source_sha256'])


def from_frame(frame, *, root=ROOT, active_boost=None):
    if str(frame.get('game_version','')).split(',')[-1]!=BUILD:
        raise ValueError('unsupported frame build')
    own=frame.get('own_ship') or {}
    parameter_id=(own.get('parameter_binding') or {}).get('parameter_id')
    loadout=own.get('loadout') or {}
    gear=catalogue(root)['equipment']
    equipped=[]
    for field in ('modernizations','signals'):
        if not isinstance(loadout.get(field),list):
            raise ValueError('missing own '+field+' observations')
        for entry in loadout[field]:
            if entry is None:continue
            if not isinstance(entry,dict) or not isinstance(entry.get('iconPath'),str):
                raise ValueError('unresolved '+field+' observation')
            icon=entry['iconPath']
            if field=='modernizations':
                match=EQUIPMENT_ICON.fullmatch(icon)
                if not match:raise ValueError('unresolved upgrade icon')
                item=match[1]
            else:
                item=icon.rsplit('/',1)[-1].removesuffix('.png')
                if (not item.startswith('PCEF') or not icon.endswith('.png')
                        or type(entry.get('id')) is not int or gear.get(item,{}).get('id')!=entry['id']):
                    raise ValueError('signal id/icon mismatch')
            equipped.append(item)
    if active_boost is None:
        active_boost=boost_active(own)
    result=resolve(parameter_id,equipped,boost=active_boost,root=root)
    if own.get('subtype') and own['subtype']!=result.kind:raise ValueError('own ship class mismatch')
    return result


def boost_active(own):
    return any(isinstance(c,dict) and c.get('icon')=='PCY015_SpeedBoosterPremium' and c.get('currentState')==3
               for c in own.get('consumables') or ())


def prior(config):
    return resource_motion(config.record(),config.hull_name,config.engine_name,
                           modifiers=config.modifiers,boost=config.boost)


def reference_equivalent(config,profile,root=ROOT):
    if config.boost or config.ship_id not in (SCHLIEFFEN,VON_ZUCKERHOFF):return False
    baseline=resolve(SCHLIEFFEN,root=root)
    return (config.hull==baseline.hull and config.engine==baseline.engine
            and config.modifiers==profile['motion_modifiers']
            and asdict(config.inputs().propulsion)==profile['parameters']['propulsion'])


def fleet_model(config,root=ROOT):
    # Preserve the verified response exactly for an identical hull + engine +
    # movement modifiers. Never transfer an absolute speed to a different ship.
    if config.ship_id in (SCHLIEFFEN,VON_ZUCKERHOFF):
        profile=json.loads((Path(root)/'output/live-motion-profile.json').read_bytes())
        if reference_equivalent(config,profile,root):
            model,bundle=load_shared_motion(root,profile,REFERENCE_PATH)
            identity=dict(bundle['identity'],**config.identity(),basis='calibrated_reference_equivalent')
            bundle['identity']=model.identity=identity
            return model,bundle
    from .fleet_response import generalized
    model,bundle=generalized(config)
    model.identity.update(candidate_sha256=canonical_hash(bundle['kinematics']),
                          profile_sha256=config.identity()['configuration_sha256'])
    return model,bundle


def observed_mobility(own):
    """Own native H-panel values. Do not mistake cruise.max (HUD range) for speed."""
    data=own.get('mobility') or {}
    def value(name):
        item=data.get(name) if isinstance(data,dict) else None
        if not isinstance(item,dict) or type(item.get('owner')) is not int or item['owner']!=own.get('uiId'):
            return None
        current=item.get('currentValue')
        if type(current) in (int,float) and math.isfinite(current) and current>0:
            return round(current,3)
        return None
    return (value('maxSpeed'),value('rudderTime'),boost_active(own))


def effective_config(config,observation,root=ROOT):
    """Combine static equipment with current effects exactly once, in display units."""
    from dataclasses import replace
    if not observation:return config
    speed,shift,boost=observation
    if boost!=bool(config.boost):
        config=resolve(config.ship_id,config.equipment,hull=config.hull_name,engine=config.engine_name,
                       boost=boost,root=root)
    source=config.inputs()
    modifiers=dict(config.modifiers)
    if speed is not None:
        base=config.hull['maxSpeed']*(1+config.engine['speedCoef'])
        if not .4*base<=speed<=1.65*base:raise ValueError('out-of-domain own maximum speed')
        if abs(source.propulsion.max_forward-speed)>.003:
            extra=config.boost.get('boostCoeff',0.)
            if extra:extra+=modifiers.get('boostCoeffForsage',0.)
            modifiers['speedCoef']=speed/base-extra
    if shift is not None:
        unmodified=config.hull['rudderTime']/1.305
        if not .25*unmodified<=shift<=2.*unmodified:raise ValueError('out-of-domain own rudder time')
        if abs(source.actuator['full_traverse_seconds']-shift)>.003:
            modifiers['SGRudderTime']=shift/unmodified
    return config if modifiers==config.modifiers else replace(config,modifiers=modifiers)


def bind_motion_profile(frame):
    """Freeze installed modules, not the temporary active effects at the binding instant."""
    config=from_frame(frame,active_boost=False)
    own=frame['own_ship']
    loadout=own['loadout']
    skills=sorted(s['name'] for row in loadout.get('commander_skills') or () if isinstance(row,list)
                  for s in row if isinstance(s,dict) and s.get('isLearned') is True and isinstance(s.get('name'),str))
    proof=config.identity()
    proof.update(learned_skills=skills,initial_mobility=list(observed_mobility(own)))
    return proof


class FleetModels:
    """Immutable bundles cached by transient effect state, shared by both runtime threads."""
    def __init__(self,proof,root=ROOT):
        self.root=Path(root)
        self.base=resolve(proof['ship_parameter_id'],proof['equipment'],hull=proof['hull'],engine=proof['engine'],root=root)
        identity=self.base.identity()
        if any(proof.get(k)!=v for k,v in identity.items()):
            raise ValueError('observed motion profile differs from bound resource')
        self.initial=tuple(proof['initial_mobility'])
        self.proof=proof
        self._resolve=lru_cache(maxsize=12)(self._create)
        self._resolve(self.initial)

    def _create(self,mode):
        c=effective_config(self.base,mode,self.root)
        model,bundle=fleet_model(c,self.root)
        model.identity.update(installed_sha256=self.base.identity()['configuration_sha256'],
                              mobility=list(mode))
        return model,bundle

    def for_world(self,world):
        mode=getattr(world,'mobility',None)
        return self._resolve(tuple(mode) if mode else self.initial)

    def profile(self):
        model,bundle=self._resolve(self.initial)
        gear=catalogue(self.root)['equipment']
        return dict(build=BUILD,ship_parameter_id=self.base.ship_id,ship_parameter=self.base.name,
                    parameters=bundle['parameters'],motion_modifiers=dict(self.base.modifiers),
                    learned_skills=self.proof['learned_skills'],source='bound_current_loadout',
                    resolved_equipment=[dict(name=k,id=gear[k]['id'],kind='modernization' if k.startswith('PCM') else 'signal',
                        source='url:../modernization_icons/icon_modernization_'+k+'.png') for k in self.base.equipment])


# For unknown ships retain the legacy capsule. A contact with multiple possible
# hull modules uses the union bound (longest axis and widest beam).
@lru_cache(maxsize=2048)
def hull_capsule(parameter):
    record=catalogue()['ships'].get(str(parameter)) if type(parameter) is int else None
    if not record:return .28205-.0336,.0336
    sizes=[row['fields']['size'] for row in record['hull'].values()]
    return max(length/1000.-beam/1000. for length,beam,*_ in sizes),max(s[1]/1000. for s in sizes)
