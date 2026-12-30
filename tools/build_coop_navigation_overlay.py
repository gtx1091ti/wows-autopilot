"""Build a separate, version-bound Co-op navigation supplement for knife trials.

Local build tool only. No game input, client installation, or changes to the
event map list. A space having resources is not proof that it can be queued.
The normal binding still verifies the actual battle type, map, HUD and crop.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from wows_autopilot.map_catalog import canonical_space,parse_terrain_bounds
from wows_autopilot.map_visualization import png_size
from wows_autopilot.static_map_dimensions import nominal_dimensions_from_settings
from wows_autopilot.runtime_paths import BUILD

CATALOG='output/map-catalog.json'
FIELDS='output/wp-reports/C1-field-cache-bindings.json'
ASSETS='assets/maps/'+BUILD+'/'
DIMS=ASSETS+'static-map-dimensions.json'
PARTS=('minimap.png','minimap_water.png','space.settings')


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read(path):
    return json.loads(path.read_bytes())


def write(path,item):
    path.parent.mkdir(parents=True,exist_ok=True)
    with path.open('x',encoding='utf8') as f:
        json.dump(item,f,ensure_ascii=False,indent=2)
        f.write('\n')


def discover(files,known):
    # Conventional numbered spaces only. Scenario-specific operation
    # packages, docks and user-entered file names must not add a map.
    out={}
    for file in files:
        if not re.fullmatch(r'spaces/[0-9]{2}_[A-Za-z0-9_]+/space[.]settings',file):
            continue
        name=file.rsplit('/',1)[0]
        key=canonical_space(name)
        if key in known or any(name+'/'+base not in files for base in PARTS):
            continue
        if key in out and name!=out[key]:
            raise ValueError('ambiguous map assets: '+name)
        out[key]=name
    return out


def bind_one(out,source,index,name):
    import numpy as np
    from PIL import Image
    from tools.extract_map_visualizations import unpack
    from tools.wp14_build_all_fields import live_rect
    from wows_autopilot.land_distance import LandDistance,cache_field,field_cache_path
    key=canonical_space(name)
    label=name.split('/')[1]
    folder=out/ASSETS/label
    folder.mkdir(parents=True,exist_ok=False)
    images={}
    for base in PARTS:
        ref=name+'/'+base
        data=unpack(source.read(ref))
        dest=folder/base
        dest.write_bytes(data)
        item=dict(resource=ref,bytes=len(data),sha256=digest(dest))
        if base.endswith('.png'):
            w,h=png_size(data)
            item.update(width_px=w,height_px=h)
        images[base]=item
    visual=dict(schema=1,build=BUILD,space=label,package=str(source.package),index_sha256=digest(index),
        resources=images,spawn_points=None,navigation_verified=False,grid_world_transform_verified=False,
        height_units_verified=False,ballistic_occlusion_verified=False)
    write(folder/'visualization-manifest.json',visual)
    settings=folder/'space.settings'
    raw=settings.read_bytes()
    meta=images['space.settings']
    bounds=dict(parse_terrain_bounds(raw),resource=meta['resource'],package=index.stem,sha256=meta['sha256'])
    entry=dict(resource_space=name,variants=[],reference_metrics=[],terrain=bounds)
    dimensions=dict(nominal_dimensions_from_settings(raw),space=key,resource_space=name,variants=[],
        settings=dict(relative_path=settings.relative_to(out).as_posix(),sha256=meta['sha256'],resource=meta['resource']))
    w,h=dimensions['width_km'],dimensions['height_km']
    png=folder/'minimap.png'
    with Image.open(png) as image:
        mask=np.asarray(image.getchannel('A'))>0
    if not mask.any() or mask.all():
        raise ValueError('no usable shoreline: '+name)
    # Build the regular full-image case. Other live crops must obtain
    # their own verified field and cannot reuse this cache key.
    rect=live_rect()
    field=LandDistance(mask,rect,w,h)
    desc=dict(asset=dict(minimap=images['minimap.png']),drawRect=rect)
    path=field_cache_path(out,desc,w,h)
    if not path or path.exists() or not np.isfinite(field.field).all():
        raise ValueError('invalid or duplicate field: '+name)
    path.parent.mkdir(parents=True,exist_ok=True)
    cache_field(path,field)
    row=dict(map='IDS_'+key.upper(),source_frame='archived_live_mapBorder_ratio1_margin0',
             source_image_sha256=digest(png),field=path.relative_to(out).as_posix(),sha256=digest(path),
             dimensions_km=[w,h],spacing_km=[field.dx,field.dn])
    return entry,dimensions,row


def build(root,out,game,resources):
    root=Path(root).resolve()
    game=Path(game).resolve()
    out=Path(out).resolve()
    if out==root or out.is_relative_to(game) or out.exists():
        raise ValueError('use a new staging directory outside the client')
    cat=read(root/CATALOG)
    dims=read(root/DIMS)
    fields=read(root/FIELDS)
    if (cat['build']!=BUILD or dims['build']!=BUILD or dims['maps'].keys()!=cat['maps'].keys()
            or digest(root/'assets/parameters'/BUILD/'GameParams.pickle')!=cat['gameparams_sha256']):
        raise ValueError('incompatible map, build or parameter files')
    indexes=sorted((game/'bin'/BUILD/'idx').glob('spaces_*.idx'))
    if not indexes:
        raise ValueError('no same-build map indexes')
    out.mkdir(parents=True)
    additions={}
    for index in indexes:
        if index.stem.lower().startswith('spaces_dock'):
            continue
        source=resources(game,BUILD,index.stem)
        for key,name in discover(source.files,cat['maps']).items():
            if key in additions:
                raise ValueError('multiple packages for '+key)
            additions[key]=bind_one(out,source,index,name)
    for key,(item,dimension,field) in sorted(additions.items()):
        cat['maps'][key]=item
        dims['maps'][key]=dimension
        fields.append(field)
    write(out/CATALOG,cat)
    write(out/DIMS,dims)
    write(out/FIELDS,fields)
    return dict(build=BUILD,added=sorted(additions),maps=len(cat['maps']),fields=len(fields),game_inputs=0)


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('output',type=Path)
    cli.add_argument('--game',type=Path,default=Path('D:/Games/World_of_Warships'))
    cli.add_argument('--root',type=Path,default=ROOT)
    args=cli.parse_args()
    sys.path.insert(0,str(ROOT.parent/'wows_battle_intel'))
    from client_resources import Resources
    print(json.dumps(build(args.root,args.output,args.game,Resources),ensure_ascii=False))
