"""Build the enemy observation tables together, from a single parameter revision."""
from __future__ import annotations

import json
from .profile import atomic, checksum, ROOT
from .compatibility import REFERENCE, _battery_layout
from .catalogue import catalogue_group
from ..ship_identity import PORT_SHIPS


def _load(path):
    return json.loads(path.read_bytes())


def _same_row(a,b,calibrated):
    def stripped(item):
        if isinstance(item,list):
            return [stripped(t) for t in item]
        if isinstance(item,dict):
            return {k:stripped(v) for k,v in item.items() if k not in calibrated}
        return item
    def unique(group):
        rows=[]
        for item in stripped(group):
            if item not in rows:rows.append(item)
        return rows
    return unique(a)==unique(b)


def _mounts(current,old,compatible,*,grouped):
    # Neither the order of variants nor a display name establishes a sector.
    # Preserve reviewed arcs only when the pose, hull, mounts and load match.
    for pid in compatible:
        if pid not in current or pid not in old:
            continue
        updated=current[pid]['groups'] if grouped else current[pid]
        known=old[pid]['groups'] if grouped else old[pid]
        if _same_row(updated,known,{'arcs','base','sector'}):
            if grouped:current[pid]['groups']=known
            else:current[pid]=known


def export(client,gp,source,index,rows,out,*,root=ROOT):
    from tools import (build_fire_profiles,build_gunnery_profiles,build_incoming_arcs,
                       build_impact_index,build_fleet_catalog,build_fire_sections,
                       build_knife_targets,build_knife_depth)
    from ..surface_ship_facts import merge_surface_catalogs
    build=client.build
    old=root/'assets/fleet'
    def shipped(key):
        return _load(old/(key+'.json'))
    def put(key,data):
        path=out/'assets/fleet'/(key+'.json')
        atomic(path,data)
        return checksum(path)
    verified={str(pid) for pid in PORT_SHIPS}
    # A previously reviewed duty variant can retain its physical profile.
    # No new identifier, including a promotion, gains an input permission.
    selected={str(pid):row for pid,row in rows.items() if row.get('fact') and (
        row['status'] in ('candidate','requires_roster') or str(pid) in verified)}
    missing=verified-selected.keys()
    if missing:
        from tools.build_live_ship_facts import extract
        from ..gameparams import plain
        for pid in missing:
            name=index[pid]['parameter_name']
            selected[pid]=dict(name=name,fact=extract(name,plain(gp[name]),gp,source))
    legal={pid:meta for pid,meta in index.items() if pid in selected or (
        meta['kind']=='Submarine' and catalogue_group(meta['group'])!='excluded'
        and type(meta['level']) is int and 1<=meta['level']<=11)}
    atomic(out/'assets/parameters'/build/'ship-index.json',legal)
    expanded=dict(schema=1,build=build,source_sha256=source,
        ships={pid:dict(row['fact'],build=build,source_sha256=source) for pid,row in selected.items()},
        active_matchmaking_pool_verified=False)
    detailed=_load(root/'output/tactical-ship-catalog.json')
    if not detailed['ships'].keys()<=selected.keys():
        raise ValueError('reviewed hull missing from new client')
    detailed=dict(detailed,build=build,ships={pid:dict(row,build=build)
                                              for pid,row in detailed['ships'].items()})
    merge_surface_catalogs(detailed,expanded)
    atomic(out/'output/tactical-ship-catalog.json',detailed)
    atomic(out/'output/live-expanded-ship-catalog.json',expanded)
    motion,missing=build_fleet_catalog.from_parameters(gp,legal,build,source)
    authority=shipped('motion')
    for key in verified:
        if motion['ships'].get(key)!=authority['ships'][key]:
            raise ValueError('changed duty propulsion '+key)
    if any(motion['equipment'].get(k,{}).get('modifiers')!=item['modifiers'] or
           motion['equipment'].get(k,{}).get('id')!=item['id']
           for k,item in authority['equipment'].items()):
        raise ValueError('changed reviewed propulsion equipment')
    put('motion',motion)
    subs=build_knife_depth.submarine_hulls(gp,build,source)
    subs['hulls_m']={pid:size for pid,size in subs['hulls_m'].items() if pid in legal}
    put('submarine-hulls',subs)
    layout=_load(root/REFERENCE)['layouts']
    unchanged={pid for pid,row in selected.items() if
               layout.get(pid)==_battery_layout(gp[row['name']])}
    sections0=shipped('fire-sections')
    sections=build_fire_sections.from_parameters(gp,expanded,client,existing=sections0,compatible=unchanged)
    aligned={p for p in unchanged if sections['ships'].get(p) and
             sections['ships'][p]==sections0['ships'].get(p)}
    if not verified<=aligned:
        raise ValueError('changed duty geometry '+str(sorted(verified-aligned)))
    # A ship with more than one model can have a verified battery layout
    # without a unique collision section. Keep these two proofs separate.
    mounts=aligned|{p for p in unchanged if p in sections['unavailable']
        and sections['unavailable'][p]==sections0['unavailable'].get(p)}
    section_hash=put('fire-sections',sections)
    cards=build_knife_targets.from_parameters(gp,motion,sections,section_hash)
    put('knife-targets',cards)
    # This screen covers our reviewed secondary ships only.
    screen=shipped('armor-exposure')
    if not screen['ships'].keys()<=aligned:
        raise ValueError('untested protective geometry')
    put('armor-exposure',dict(screen,build=build,source_sha256=source))
    guns0=shipped('fire-profiles')
    guns=build_fire_profiles.from_parameters(gp,expanded,{},guns0['reference_sha256'])
    guns=json.loads(json.dumps(guns,allow_nan=False))
    _mounts(guns['ships'],guns0['ships'],mounts,grouped=True)
    put('fire-profiles',guns)
    from tools.build_gunboat_flight import from_profiles
    put('gunboat-flight',from_profiles(guns,reference=guns0,profiles=shipped('gunboat-flight')))
    put('impact-index',build_impact_index.from_parameters(gp,guns))
    previous=shipped('incoming-arcs')
    incoming=build_incoming_arcs.from_parameters(gp,expanded,known=previous['curves'])
    put('incoming-arcs',incoming)
    old_profiles=shipped('gunnery')
    profiles=build_gunnery_profiles.from_parameters(gp,expanded,{},old_profiles['sector_reference'],
                                                     existing=old_profiles)
    profiles=json.loads(json.dumps(profiles,allow_nan=False))
    _mounts(profiles['ships'],old_profiles['ships'],mounts,grouped=False)
    # The definition of a unit of pressure is frozen across the migration.
    profiles['pressure_reference']=[p for p in old_profiles['pressure_reference']
                                    if str(p) in profiles['ships']]
    if not profiles['pressure_reference']:
        raise ValueError('no verified pressure calibration')
    put('gunnery',profiles)
    return dict(surface=len(expanded['ships']),motion=len(motion['ships']),
                normal_candidates=sum(row['status']=='candidate' for row in rows.values()),
                requires_roster=sum(row['status']=='requires_roster' for row in rows.values()),
                fire_profiles=len(guns['ships']),collision_sections=len(sections['ships']),
                incoming=len(incoming['ships']),matched_layouts=len(mounts),
                unverified_geometry=len(sections['unavailable']),torpedo=len(cards['ships']),
                submarines=len(subs['hulls_m']),verified_own=len(verified))
