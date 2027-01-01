"""Explainable threat assessment on structured battlefield state.

Produces assessments, not keyboard actions. Raw equipment alternatives and unknown
modifiers are retained; base range is never treated as a guaranteed safe boundary.
"""
from .client_data import profile as client_profile
import json
from math import atan2,degrees,hypot


def relative_angle(bearing,heading):
    return (bearing-heading+180)%360-180


def select_engagement_target(world,assessment,confirmed_target=None,lock_since=0,now=0,dwell=12,secondary_range=12.5):
    """Global target identity selection. No camera/screen coordinates are read."""
    own=next(s for s in world.ships if s.own)
    enemies=[s for s in world.ships if s.alive and s.team_id!=own.team_id and s.distance_km is not None]
    threats={s['entity_id']:s for s in assessment.get('enemies',[])}
    def emergency(s):
        return s.kind in ('Destroyer','Cruiser','Submarine') and s.distance_km<=6 and threats.get(s.entity_id,{}).get('torpedo_threat')!='not_in_catalog_configuration'
    rank=lambda s:(not emergency(s),{'Destroyer':0,'Submarine':1,'Cruiser':2,'Battleship':3,'AirCarrier':4}.get(s.kind,5),
                   s.hp/s.max_hp if s.hp is not None and s.max_hp else 1,s.distance_km,s.entity_id)
    eligible=[s for s in enemies if s.distance_km<=secondary_range]
    target=min(eligible or enemies,key=rank) if enemies else None
    current=next((s for s in eligible if s.entity_id==confirmed_target),None)
    if target and current and now-lock_since<dwell and not emergency(target):target=current
    return target.entity_id if target else None


def combat_profile(bundle):
    ship=bundle['raw_ship']
    linked={kind:{name for row in ship.get('ShipUpgradeInfo',{}).values() if isinstance(row,dict)
                  for name in row.get('components',{}).get(kind,[])} for kind in ('artillery','atba','torpedoes')}
    batteries=[];hulls=[];has_torpedoes=False
    for name,component in ship.items():
        if not isinstance(component,dict):continue
        if name.endswith('_Hull'):
            hulls.append({'component':name,**{key:component.get(key) for key in
                          ('health','maxSpeed','turningRadius','rudderTime')}})
        if name in linked['artillery']|linked['atba'] or name.endswith(('_Artillery','_ATBA')):
            mounts=[value for key,value in component.items() if key.startswith('HP_') and
                    isinstance(value,dict) and value.get('ammoList')]
            batteries.append({'component':name,'role':'secondary' if name in linked['atba'] or name.endswith('_ATBA') else 'main',
                              'base_range_km':component.get('maxDist',0)/1000,
                              'barrels':sum(v.get('numBarrels',0) for v in mounts),
                              'calibers_m':sorted(set(v['barrelDiameter'] for v in mounts if 'barrelDiameter' in v)),
                              'base_reload_seconds':sorted(set(v['shotDelay'] for v in mounts if 'shotDelay' in v)),
                              'mount_firing_arcs':[{k:v.get(k) for k in ('name','horizSector','vertSector','deadZone','pitchDeadZones')} for v in mounts]})
        if name in linked['torpedoes'] or name.endswith('_Torpedoes'):
            has_torpedoes |= any(key.startswith('HP_') and isinstance(v,dict) and v.get('ammoList')
                                for key,v in component.items())
    return {'parameter_id':bundle['parameter_id'],'parameter_name':bundle['parameter_name'],
            'kind':ship['typeinfo']['species'],'hull_alternatives':hulls,'battery_alternatives':batteries,
            'has_torpedoes':bool(has_torpedoes),'modifiers_applied':False,
            'armor_effectiveness_verified':False,'ballistic_occlusion_verified':False}


class TacticalEvaluator:
    def __init__(self,catalog_directory):
        from .ship_catalog import ShipCatalog
        self.catalog=ShipCatalog(catalog_directory)
        self.profiles={}
        self._expanded_facts=None
        root=client_profile.data_root()
        if (self.catalog.directory.resolve()==root/'assets/parameters'/self.catalog.build and
                (root/'output/live-expanded-ship-catalog.json').is_file()):
            from .surface_ship_facts import load_surface_catalog
            # Warm static data before the first timed observation, not when a
            # new enemy appears in the middle of a battle.
            self._expanded_facts=load_surface_catalog(root,build=self.catalog.build)['ships']

    def profile(self,parameter_id):
        if parameter_id in self.profiles:return self.profiles[parameter_id]
        item=self.catalog.index.get(str(parameter_id))
        if item is None:return None
        file=self.catalog.directory/(item['parameter_name']+'.json')
        if client_profile.data_root()!=client_profile.ROOT and self.catalog.directory==client_profile.index_path().parent:
            # Four complete calibrated bundles remain immutable. Migration
            # separately verified every contributing hull and projectile.
            from .client_data.compatibility import DETAILED
            if parameter_id in DETAILED:
                file=client_profile.ROOT/'assets/parameters'/client_profile.SCHEMA_BUILD/(item['parameter_name']+'.json')
        if not file.is_file():
            root=client_profile.data_root()
            if self.catalog.directory.resolve()!=root/'assets/parameters'/self.catalog.build:return None
            if self._expanded_facts is None:return None
            fact=self._expanded_facts.get(str(parameter_id))
            if fact is None or fact.get('kind')!=item['kind']:return None
            alternatives=[]
            for kind,role in (('artillery','main'),('atba','secondary')):
                for battery in fact['batteries'].get(kind,[]):
                    mounts=battery.get('mounts',[])
                    alternatives.append({'component':battery['component'],'role':role,
                        'base_range_km':battery.get('base_range_km'),
                        'barrels':sum(m['barrels'] for m in mounts),
                        'calibers_m':sorted({a['caliber_m'] for m in mounts for a in m.get('ammo',[]) if a.get('caliber_m')}),
                        'base_reload_seconds':sorted({m['reload_s'] for m in mounts if m.get('reload_s')}),
                        'mount_firing_arcs':[], 'mount_firing_arcs_known':False})
            profile={'parameter_id':parameter_id,'parameter_name':fact['name'],'kind':fact['kind'],
                'hull_alternatives':fact.get('hull_variants',[]),'battery_alternatives':alternatives,
                'has_torpedoes':any(b.get('mounts') for b in fact['batteries'].get('torpedoes',[])),
                'modifiers_applied':False,'armor_effectiveness_verified':False,'ballistic_occlusion_verified':False,
                'source':'versioned_expanded_surface_facts','source_sha256':fact['source_sha256'],
                'effective_loadout_known':False}
        else:profile=combat_profile(json.loads(file.read_text(encoding='utf-8')))
        self.profiles[parameter_id]=profile
        return profile

    def assess(self,world,frame):
        own=next((ship for ship in world.ships if ship.own),None)
        if own is None or own.map_xy is None or own.heading_degrees is None:
            return {'state':'insufficient_data','enemies':[],'actions_authorized':False}
        bindings={row['ui_id']:dict(row,combat_profile=self.profile(row['parameter_id']))
                  for row in self.catalog.roster(frame)}
        enemies=[]
        for enemy in world.ships:
            if enemy.team_id==own.team_id or not enemy.alive:continue
            identity=bindings.get(enemy.entity_id,{}).get('parameter_id')
            profile=self.profile(identity)
            row={'entity_id':enemy.entity_id,'parameter_id':identity,'distance_km':enemy.distance_km,
                 'relative_bearing_deg':None,'broadside_risk':None,'closing_km_s':None,
                 'torpedo_threat':'unknown','priority':0,'reasons':[],
                 'static_profile_available':profile is not None}
            if enemy.map_xy and world.map_width_km and world.map_height_km:
                dx=(enemy.map_xy[0]-own.map_xy[0])*world.map_width_km
                north=(own.map_xy[1]-enemy.map_xy[1])*world.map_height_km
                bearing=degrees(atan2(dx,north))%360
                relative=relative_angle(bearing,own.heading_degrees)
                row['relative_bearing_deg']=relative
                off_bow_or_stern=min(abs(relative),180-abs(relative))
                if enemy.distance_km is not None and enemy.kind=='Battleship':
                    row['broadside_risk']=enemy.distance_km<=12 and off_bow_or_stern>=55
                    if row['broadside_risk']:
                        row['priority']+=80;row['reasons'].append('close battleship on exposed side')
                if own.metric_xz_km and enemy.metric_xz_km and own.metric_velocity_xz_km_s and enemy.metric_velocity_xz_km_s:
                    rx=enemy.metric_xz_km[0]-own.metric_xz_km[0];rz=enemy.metric_xz_km[1]-own.metric_xz_km[1]
                    distance=hypot(rx,rz)
                    vx=enemy.metric_velocity_xz_km_s[0]-own.metric_velocity_xz_km_s[0]
                    vz=enemy.metric_velocity_xz_km_s[1]-own.metric_velocity_xz_km_s[1]
                    if distance>0:row['closing_km_s']=-(rx*vx+rz*vz)/distance
            if profile:
                row['static']=profile
                row['torpedo_threat']='equipped' if profile['has_torpedoes'] else 'not_in_catalog_configuration'
            small=enemy.kind in ('Destroyer','Cruiser','Submarine')
            if small and row['torpedo_threat']!='not_in_catalog_configuration' and enemy.distance_km is not None and enemy.distance_km<=6:
                row['priority']+=100;row['reasons'].append('close small ship with confirmed or unresolved torpedo capability')
            if enemy.hp is not None and enemy.max_hp:
                row['hp_fraction']=enemy.hp/enemy.max_hp
            enemies.append(row)
        enemies.sort(key=lambda row:(-row['priority'],row['distance_km'] if row['distance_km'] is not None else float('inf')))
        return {'state':'assessed','enemies':enemies,'public_roster':list(bindings.values()),
                'suggested_focus':enemies[0]['entity_id'] if enemies else None,
                'navigation_constraint':'evaluate entire turning path, preserve angle to nearby battleships',
                'unknowns':['terrain transform and height units','ballistic obstruction','effective enemy loadouts',
                            'per-mount firing arcs in ship coordinates'],
                'actions_authorized':False}
