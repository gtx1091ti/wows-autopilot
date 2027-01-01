"""Bind local maps to exact mode evidence, shoreline, terrain and projection inputs."""
from __future__ import annotations

from collections import defaultdict
import json
from pathlib import Path
import re
import shutil
import subprocess

import numpy as np
from PIL import Image

from .catalogue import digest
from .client_resources import Resources,inflate
from .profile import SCHEMA_BUILD, ROOT, atomic, checksum
from ..key_settings import resources
from ..land_distance import LandDistance, cache_field, field_cache_path, read_cached_field
from ..map_catalog import canonical_space, parse_terrain_bounds
from ..map_visualization import png_size
from ..static_map_dimensions import (nominal_dimensions_from_settings,StaticMapDimensions,
                                     build_static_map_dimensions)
from ..training_scope import _ASYMMETRIC_MODES
from ..gameparams import plain


FIELDS='output/wp-reports/C1-field-cache-bindings.json'
CATALOG='output/map-catalog.json'
PARTS=('minimap.png','minimap_water.png','space.settings','terrain.bin')
OCEAN='spaces/00_co_ocean'


def _read(path):
    return json.loads(path.read_bytes())


def _variant_key(row):
    return (row['mode_parameter_id'],row['mode_parameter_name'],row['scenario'])


def modes_from(params):
    """Event-like names and other providers never confer authorization."""
    variants=defaultdict(list)
    definitions=[]
    for identity,(name,provider) in _ASYMMETRIC_MODES.items():
        if name not in params:
            continue
        record=plain(params[name])
        claims=record.get('scenariosByMap')
        if (record.get('id')!=identity or record.get('battleProvider')!=provider or
                not isinstance(claims,dict) or len(claims)>256):
            raise ValueError('incompatible asymmetric mode '+name)
        if not claims:
            continue
        definitions.append(dict(parameter_id=identity,parameter_name=name,maps_count=len(claims)))
        for space,scenarios in claims.items():
            key=canonical_space(space)
            if (not isinstance(scenarios,list) or not scenarios or len(scenarios)>32 or
                    len(set(scenarios))!=len(scenarios)):
                raise ValueError('malformed local variants '+key)
            for scenario in scenarios:
                if scenario not in ('asymm_2point_coop','asymm_3point_coop'):
                    raise ValueError('unreviewed asymmetric scenario '+str(scenario)[:80])
                variants[key].append(dict(scenario=scenario,mode_parameter_id=identity,mode_parameter_name=name))
    if not definitions:
        raise ValueError('no recognized asymmetric provider')
    return definitions,dict(variants)


def discover(client, claims):
    """A numbered space with complete resources is only a Co-op candidate."""
    spaces={}
    skipped=[]
    for index in sorted(client.index.glob('spaces_*.idx')):
        pack=Resources(client.game,client.build,index.stem)
        for item in pack.files:
            if not item.startswith('spaces/') or not item.endswith('/space.settings'):
                continue
            ref=item.rsplit('/',1)[0]
            if not re.fullmatch(r'spaces/[A-Za-z0-9_]+',ref):
                continue
            key=canonical_space(ref)
            if key not in claims and not re.fullmatch(r'spaces/[0-9]{2}_[A-Za-z0-9_]+',ref):
                continue
            if key in spaces:
                raise ValueError('duplicate surface space '+key)
            if not all(ref+'/'+part in pack.files for part in PARTS):
                skipped.append(key)
                continue
            spaces[key]=(ref,index,pack)
    if set(claims)-spaces.keys():
        raise ValueError('missing asymmetric terrain '+str(sorted(set(claims)-spaces.keys())[:5]))
    if not spaces:
        raise ValueError('no surface spaces')
    return spaces,skipped


def _unpack(pack,name):
    body=pack.read(name)
    if body.startswith((b'\x89PNG\r\n\x1a\n',b'trb\0')) or body.lstrip().startswith(b'<'):
        return body
    return inflate(body)


def _verified_ui(root,client,dest):
    src=root/'assets/maps'/SCHEMA_BUILD/'visualization-ui-bindings.json'
    proof=_read(src)
    ui=resources(client.directory,'gui',{r['resource'] for r in proof['resources']})
    for row in proof['resources']:
        blob=ui[row['resource']]
        if digest(blob)!=row['sha256']:
            raise ValueError('unverified map coordinate interface '+row['resource'])
        if dest is not None:
            path=dest/row['relative_path']
            if not path.resolve().is_relative_to(dest):
                raise ValueError('invalid calibration source')
            path.parent.mkdir(parents=True,exist_ok=True)
            path.write_bytes(blob)
    if dest is not None:
        atomic(dest/'assets/maps'/client.build/src.name,dict(proof,build=client.build))


def _field(out,key,folder,dims,resource):
    from tools.wp14_build_all_fields import live_rect
    with Image.open(folder/'minimap.png') as image:
        mask=np.asarray(image.getchannel('A'))>0
    if not mask.any() and key==OCEAN:
        return None
    if not mask.any() or mask.all():
        raise ValueError('invalid land mask '+key)
    w,h=dims['width_km'],dims['height_km']
    rect=live_rect()
    shore=LandDistance(mask,rect,w,h)
    field=field_cache_path(out,dict(asset=dict(minimap=resource),drawRect=rect),w,h)
    if field is None or field.exists() or not np.isfinite(shore.field).all():
        raise ValueError('ambiguous local shoreline '+key)
    cache_field(field,shore)
    verified=read_cached_field(field)
    if not np.array_equal(verified.field,shore.field):
        raise ValueError('invalid shoreline cache '+key)
    return dict(map='IDS_'+key.upper(),source_frame='archived_live_mapBorder_ratio1_margin0',
                source_image_sha256=resource['sha256'],field=field.relative_to(out).as_posix(),
                sha256=checksum(field),dimensions_km=[w,h],spacing_km=[shore.dx,shore.dn])


def _can_reuse(root, old_build, label, evidence):
    folder=root/'assets/maps'/old_build/label
    if not (folder/'terrain-columns.json').is_file():
        return False
    return (_read(folder/'terrain-columns.json')['sourceSha256']==evidence['terrain.bin']['sha256']
            and all(checksum(folder/n)==evidence[n]['sha256'] for n in PARTS[:-1]))


def _reuse(root,old_build,out,build,label,field):
    src=root/'assets/maps'/old_build/label
    dst=out/'assets/maps'/build/label
    for name in ('manifest.json','terrain-columns.json'):
        atomic(dst/name,dict(_read(src/name),build=build))
    coast=root/'assets/ballistics'/old_build/'coasts'/(label+'.json')
    if coast.is_file():
        atomic(out/'assets/ballistics'/build/'coasts'/coast.name,dict(_read(coast),build=build))
    if field:
        path=(root/field['field']).resolve()
        if (not path.is_relative_to(root/'output/map-distance-fields') or checksum(path)!=field['sha256']):
            raise ValueError('unverified field reuse')
        target=out/field['field']
        target.parent.mkdir(exist_ok=True,parents=True)
        shutil.copyfile(path,target)


def _build_heights(root,out,build,labels):
    if not labels:
        return
    # Only this isolated process needs the existing OpenCV environment.
    subprocess.run([str(root/'.venv/Scripts/python.exe'),'-B','-m','wows_autopilot.client_data.height_worker',
                    str(out),build,*labels],cwd=root,check=True,timeout=120+90*len(labels),
                   creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))


def assemble(client,source,modes,dest=None,*,root=ROOT,previous=None):
    """Build into an inactive data directory. dest=None verifies the bundled baseline only."""
    root=Path(root).resolve()
    out=Path(dest).resolve() if dest is not None else None
    build=client.build
    if out is None and build!=SCHEMA_BUILD:
        raise ValueError('non-reference navigation requires a separate data revision')
    old,old_build=previous or (root,SCHEMA_BUILD)
    prior=_read(old/CATALOG)['maps']
    old_fields={canonical_space(row['map']):row for row in _read(old/FIELDS)}
    definitions,variants=modes
    spaces,skipped=discover(client,variants)
    _verified_ui(root,client,out)
    catalogue={}
    fields=[]
    rebuild=[]
    reused=[]
    for key,(space,index,pack) in sorted(spaces.items()):
        label=space.split('/')[1]
        evidence={}
        payload={}
        for part in PARTS:
            name=space+'/'+part
            body=_unpack(pack,name)
            if len(body)>(64*1024*1024 if part=='terrain.bin' else 16*1024*1024):
                raise ValueError('oversize terrain input '+key)
            row=dict(resource=name,bytes=len(body),sha256=digest(body))
            if part.endswith('.png'):
                w,h=png_size(body)
                if not 64<=w<=4096 or w!=h:
                    raise ValueError('unsupported minimap size '+key)
                row.update(width_px=w,height_px=h)
            payload[part]=body
            evidence[part]=row
        meta=evidence['space.settings']
        raw=payload['space.settings']
        terrain=dict(parse_terrain_bounds(raw),resource=meta['resource'],sha256=meta['sha256'],package=index.stem)
        dims=nominal_dimensions_from_settings(raw)
        if (dims['chunk_count_x']!=dims['chunk_count_y'] or dims['chunk_size_native']!=100. or
                max(abs(t) for t in terrain['raw_chunk_bounds'].values())>100):
            raise ValueError('unsupported terrain units '+key)
        variant=variants.get(key,[])
        catalogue[key]=dict(resource_space=space,variants=variant,reference_metrics=[],terrain=terrain,
                            coop_requires_live_binding=True)
        relative='assets/maps/'+build+'/'+label
        cached=key in prior and prior[key]['resource_space']==space and _can_reuse(old,old_build,label,evidence)
        if cached:
            reused.append(label)
        if out is None:
            if not cached or (key!=OCEAN and key not in old_fields):
                raise ValueError('bundled navigation differs from client '+key)
            known=[row for row in prior[key]['variants'] if row.get('mode_parameter_id') in _ASYMMETRIC_MODES]
            if sorted(known,key=_variant_key)!=sorted(variant,key=_variant_key):
                raise ValueError('bundled mode variants differ '+key)
            continue
        folder=out/relative
        folder.mkdir(parents=True,exist_ok=False)
        for part in PARTS[:-1]:
            (folder/part).write_bytes(payload[part])
        visual=dict(schema=1,build=build,space=label,package=pack.package.name,index_sha256=checksum(index),
            resources={n:evidence[n] for n in PARTS[:-1]},spawn_points=None,navigation_verified=False,
            grid_world_transform_verified=False,height_units_verified=False,ballistic_occlusion_verified=False)
        atomic(folder/'visualization-manifest.json',visual)
        if cached:
            field=old_fields.get(key)
            _reuse(old,old_build,out,build,label,field)
        else:
            atomic(folder/'manifest.json',dict(visual,resources=evidence))
            (folder/'terrain.bin').write_bytes(payload['terrain.bin'])
            rebuild.append(label)
            field=_field(out,key,folder,dims,evidence['minimap.png'])
        if field:
            if (field['source_image_sha256']!=evidence['minimap.png']['sha256'] or
                    field['dimensions_km']!=[dims['width_km'],dims['height_km']]):
                raise ValueError('incompatible shore registration '+key)
            fields.append(field)
        elif key!=OCEAN:
            raise ValueError('missing verified shoreline '+key)
    if out is None:
        if prior.keys()!=spaces.keys():
            raise ValueError('inconsistent installed map set')
    else:
        _build_heights(root,out,build,rebuild)
        atomic(out/CATALOG,dict(build=build,parameter_namespace='local_GameParams',gameparams_sha256=source,
                local_mode_definitions=definitions,maps=catalogue,active_matchmaking_pool_verified=False,
                extraction_errors=[]))
        atomic(out/'assets/maps'/build/'static-map-dimensions.json',build_static_map_dimensions(out,build))
        atomic(out/FIELDS,fields)
        validate(out,build)
    return dict(spaces=len(spaces),reused=len(reused),rebuilt=rebuild,asymmetric=len(variants),
        added=sorted(spaces.keys()-prior.keys()),removed=sorted(prior.keys()-spaces.keys()),skipped=skipped,
        fields=len(fields) if out else len(old_fields))


def validate(out,build):
    """Production readers must agree with the recorded extent, waterline and coast."""
    from types import SimpleNamespace
    from ..game_visibility import TerrainColumns
    dims=StaticMapDimensions(out,build)
    columns=TerrainColumns(out,build)
    for key in dims.data['maps']:
        spec=dims.resolve(key)
        visual=dims.visualization.resolve(key)
        if not spec or not visual['asset'].get('minimap') or not visual['asset'].get('water'):
            raise ValueError('missing map calibration '+key)
        columns.bind(SimpleNamespace(map_name=key,map_width_km=spec['width_km'],map_height_km=spec['height_km']))
        if columns.grid is None:
            raise ValueError('unvalidated terrain columns '+key)
