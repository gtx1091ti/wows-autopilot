"""Motion profiles for an observed hull, engine and loadout in one build.

A catalogue entry permits offline prediction only. It is not authorization
to send inputs, select the ship, or participate in a particular mode.
"""
from .client_data import profile as client_profile
from dataclasses import asdict, dataclass
from functools import lru_cache
import hashlib
import json
import math
from pathlib import Path
import re

from .ship_motion_inputs import ShipMotionInputs, hull_envelope
from .motion_runtime import resource_motion, load_shared_motion
from .ship_identity import SCHLIEFFEN, VON_ZUCKERHOFF, MODULE_FLEET, supported_ship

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
    if str(frame.get('game_version','')).split(',')[-1]!=client_profile.build():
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
        active_boost=active_boost_selection(own,root)
    hull,units=None,()
    if parameter_id in MODULE_FLEET:
        from .fleet_loadout import select_hull
        hull,units=select_hull(own,parameter_id,catalogue(root)['ships'][str(parameter_id)],equipped,root)
    result=resolve(parameter_id,equipped,hull=hull,units=units,boost=active_boost,root=root)
    if own.get('subtype') and own['subtype']!=result.kind:raise ValueError('own ship class mismatch')
    return result


@lru_cache(maxsize=256)
def _booster_keys(parameter_id, root):
    row=catalogue(root)['ships'].get(str(parameter_id),{})
    return tuple((k.split('@')[0],k) for k in row.get('boosts',{}))


def active_boost_selection(own,root=ROOT):
    """Prefer an exact on-ship ability. Do not infer boost from a changed max speed."""
    active=[c.get('icon') for c in own.get('consumables') or ()
            if isinstance(c,dict) and c.get('currentState')==3 and isinstance(c.get('icon'),str)]
    if not active:return False
    parameter=(own.get('parameter_binding') or {}).get('parameter_id')
    if type(parameter) is not int:
        # Older isolated samples have no ship binding.
        return active.count('PCY015_SpeedBoosterPremium')==1
    options=_booster_keys(parameter,root)
    selected=[key for icon,key in options for current in active if icon==current]
    if len(selected)!=1:return False
    # Retain the v1 three-field mobility record for single-ability hulls.
    return True if len(options)==1 else selected[0]


def boost_active(own):
    return bool(active_boost_selection(own))


def boost_remaining(consumables, clock, icon='PCY015_SpeedBoosterPremium'):
    """Use just a currently running booster with its own client game clock."""
    if type(clock) not in (float,int) or not math.isfinite(clock):
        return None
    active=[c for c in consumables or () if isinstance(c,dict) and c.get('currentState')==3
            and isinstance(icon,str) and c.get('icon')==icon]
    if len(active)!=1:
        return None
    end=active[0].get('endTime')
    if type(end) in (float,int) and math.isfinite(end) and end>clock:
        return end-clock
    return None


def prior(config):
    return resource_motion(config.record(),config.hull_name,config.engine_name,
                           modifiers=config.modifiers,boost=config.boost)


def reference_equivalent(config,profile,root=ROOT):
    if config.boost or config.ship_id not in (SCHLIEFFEN,VON_ZUCKERHOFF):return False
    baseline=resolve(SCHLIEFFEN,root=root)
    return (config.hull==baseline.hull and config.engine==baseline.engine
            and config.modifiers==profile['motion_modifiers']
            and asdict(config.inputs().propulsion)==profile['parameters']['propulsion'])


def fleet_model(config,root=ROOT,*,legacy_turn_loss=False):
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
    model,bundle=generalized(config,legacy_turn_loss=legacy_turn_loss)
    if config.boost:
        # effective_config removed only the additive active boost. Keep
        # the active skill, equipment and signal multipliers at this anchor.
        from dataclasses import replace
        normal,post=fleet_model(replace(config,boost={}),root,legacy_turn_loss=legacy_turn_loss)
        model.after_boost=normal
        bundle['after_boost']=post
    model.identity.update(candidate_sha256=canonical_hash(bundle['kinematics']),
                          profile_sha256=config.identity()['configuration_sha256'])
    return model,bundle


FLOOD=1
ENGINE_JAM=2
RUDDER_JAM=4


def observed_mobility(own,jammed_axes=()):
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
    regular=(value('maxSpeed'),value('rudderTime'),active_boost_selection(own))
    flooding=(own.get('status') or {}).get('flooding')
    flags=(FLOOD if flooding is True or type(flooding) is int and flooding>0 else 0)
    if 'telegraph' in jammed_axes:flags|=ENGINE_JAM
    if 'rudder' in jammed_axes:flags|=RUDDER_JAM
    # Keep the historical three fields on an intact ship.
    return regular+(flags,) if flags else regular


def _motion_channels(config,observation):
    """Reject only the offending live panel channel, never loosen the healthy checks."""
    speed,shift,boost=observation[:3]
    flags=observation[3] if len(observation)==4 else 0
    if len(observation) not in (3,4) or type(flags) is not int or not 0<=flags<=7:
        raise ValueError('invalid movement effect flags')
    issues=[]
    if speed is not None:
        base=config.hull['maxSpeed']*(1+config.engine['speedCoef'])
        # Validate the implied undamaged value against the same envelope.
        # The observed cap already includes these signed losses. Never
        # apply them again to the model. The panel can lag a status edge.
        loss=0.
        if flags&ENGINE_JAM:loss+=config.engine.get('damagedEnginePowerMultiplier',0.)
        if flags&FLOOD:loss+=config.engine.get('forwardSpeedOnFlood',0.)
        valid=type(speed) in (int,float) and math.isfinite(speed) and speed>0 and (
            .4<=speed/base<=1.65 or loss<0 and .4<=speed/base-loss<=1.65)
        if not valid:
            issues.append('out-of-domain own maximum speed')
            speed=None
    if shift is not None:
        normal=config.hull['rudderTime']/1.305
        # Live channels are quantized to milliseconds by observed_mobility.
        # E.g. 2 * (6.26 / 1.305) is displayed as 9.594 s on a damaged helm.
        # Accept its exact rounded representation, not arbitrary extra time.
        upper=2.*normal
        rounded_limit=bool(flags&RUDDER_JAM) and shift==round(upper,3)
        if type(shift) not in (int,float) or not (.25*normal<=shift<=upper or rounded_limit):
            issues.append('out-of-domain own rudder time')
            shift=None
    return (speed,shift,boost)+((flags,) if flags else ()),tuple(issues)


def effective_config(config,observation,root=ROOT):
    """Combine static equipment with current effects exactly once, in display units."""
    from dataclasses import replace
    if not observation:return config
    valid,issues=_motion_channels(config,observation)
    if issues:raise ValueError(issues[0])
    speed,shift,boost=valid[:3]
    if boost!=bool(config.boost):
        config=resolve(config.ship_id,config.equipment,hull=config.hull_name,engine=config.engine_name,
                       boost=boost,root=root)
    source=config.inputs()
    modifiers=dict(config.modifiers)
    if speed is not None:
        base=config.hull['maxSpeed']*(1+config.engine['speedCoef'])
        if abs(source.propulsion.max_forward-speed)>.003:
            extra=config.boost.get('boostCoeff',0.)
            if extra:extra+=modifiers.get('boostCoeffForsage',0.)
            modifiers['speedCoef']=speed/base-extra
    if shift is not None:
        unmodified=config.hull['rudderTime']/1.305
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
    if supported_ship(config.ship_id):
        from .fleet_loadout import bind_effects
        proof['armament']=bind_effects(config,own)
    from .world_state import jammed_controls
    proof.update(learned_skills=skills,initial_mobility=list(observed_mobility(own,jammed_controls(frame))))
    return proof


class FleetModels:
    """Immutable bundles cached by transient effect state, shared by both runtime threads."""
    def __init__(self,proof,root=ROOT):
        self.root=Path(root)
        self.base=resolve(proof['ship_parameter_id'],proof['equipment'],hull=proof['hull'],engine=proof['engine'],root=root)
        identity=self.base.identity()
        if any(proof.get(k)!=v for k,v in identity.items()):
            raise ValueError('observed motion profile differs from bound resource')
        if 'armament' in proof or self.base.ship_id in MODULE_FLEET:
            from .fleet_loadout import verify_effects
            verify_effects(self.base,proof.get('armament'),root)
        self.initial=tuple(proof['initial_mobility'])
        self.proof=proof
        self._resolve=lru_cache(maxsize=12)(self._create)
        self._resolve(self.initial)

    def _create(self,mode):
        mode,issues=_motion_channels(self.base,mode)
        c=effective_config(self.base,mode,self.root)
        model,bundle=fleet_model(c,self.root)
        model.rejected_channels=issues
        if c.boost:
            selector=mode[2]
            ids=_booster_keys(c.ship_id,self.root)
            model.active_booster_icon=next((name for name,key in ids if selector==key or
                                             selector is True and len(ids)==1),None)
        model.identity.update(installed_sha256=self.base.identity()['configuration_sha256'],
                              mobility=list(mode))
        # Build once per distinct effect state. The compressed sandbox records
        # this small recipe in the pre-action seed, never a full model per tick.
        model.replay_recipe={k:model.identity[k] for k in (
            'build','ship_parameter_id','hull','engine','equipment','mobility',
            'source_sha256','configuration_sha256','candidate_sha256')}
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


class KnifeModels(FleetModels):
    """Opt-in, motion-only DD family. Do not change the reference fleet or old replay recipes."""
    def _create(self,mode):
        from .knife_motion import HelmResponse
        base,bundle=super()._create(mode)
        model=HelmResponse(base)
        model.rejected_channels=base.rejected_channels
        model.active_booster_icon=getattr(base,'active_booster_icon',None)
        model.replay_recipe=dict(base.replay_recipe,solver='knife_destroyer',
                                 candidate_sha256=model.identity['candidate_sha256'])
        return model,dict(bundle,identity=model.identity,knife_response=model.bundle()['response'])


def replay_motion_model(recipe,root=ROOT):
    """Bind a replay to the original configuration; never guess gear on old records."""
    if not isinstance(recipe,dict) or recipe.get('build')!=BUILD:
        raise ValueError('missing or incompatible motion recipe')
    if not isinstance(recipe.get('equipment'),list) or not isinstance(recipe.get('mobility'),list):
        raise ValueError('unbound replay equipment or mobility')
    base=resolve(recipe.get('ship_parameter_id'),recipe['equipment'],hull=recipe.get('hull'),
                 engine=recipe.get('engine'),root=root)
    if base.catalogue_digest!=recipe.get('source_sha256'):
        raise ValueError('motion catalogue changed')
    config=effective_config(base,recipe['mobility'],root)
    if recipe.get('solver')=='knife_destroyer':
        # Reconstruct the installed hull as well as the active booster state.
        proof=dict(base.identity(),learned_skills=[],initial_mobility=recipe['mobility'])
        model=KnifeModels(proof,root).for_world(None)[0]
        if model.replay_recipe==recipe:
            return model
        raise ValueError('knife motion identity changed')
    if 'solver' in recipe:
        raise ValueError('unknown replay motion solver')
    # Old archives must use the exact model under which they were issued.
    # Neither a legacy flag nor a version string can waive a hash mismatch.
    for legacy in (False,True):
        m,_=fleet_model(config,root,legacy_turn_loss=legacy)
        if all(m.identity.get(k)==recipe.get(k) for k in ('configuration_sha256','candidate_sha256')):
            return m
    raise ValueError('replay motion profile differs from the available solver')


@lru_cache(maxsize=1)
def live_catalogue():
    if client_profile.build()==BUILD:return catalogue()
    data=json.loads(client_profile.fleet_asset('motion.json').read_bytes())
    if (data.get('schema')!=1 or data.get('build')!=client_profile.build() or
            data.get('source_sha256')!=client_profile.active()['source']):
        raise ValueError('unverified live motion data')
    return data


@lru_cache(maxsize=1)
def _submarine_hulls():
    """Geometry only. Submarines are absent from the surface propulsion catalogue."""
    data=json.loads(client_profile.fleet_asset('submarine-hulls.json').read_bytes())
    if (data['schema']!=1 or data['build']!=client_profile.build() or
            data['source_sha256']!=live_catalogue()['source_sha256']):
        raise ValueError('submarine hull geometry build mismatch')
    return data['hulls_m']


# For unknown ships retain the legacy capsule. A contact with multiple possible
# hull modules uses the union bound (longest axis and widest beam).
@lru_cache(maxsize=2048)
def hull_capsule(parameter):
    record=live_catalogue()['ships'].get(str(parameter)) if type(parameter) is int else None
    sizes=([row['fields']['size'] for row in record['hull'].values()] if record else
           _submarine_hulls().get(str(parameter)) if type(parameter) is int and parameter>0 else None)
    if not sizes:return .28205-.0336,.0336
    return max(length/1000.-beam/1000. for length,beam,*_ in sizes),max(s[1]/1000. for s in sizes)
