"""Extract only real map image/settings assets; never modifies the client."""
import argparse
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT));sys.path.insert(0, 'D:/code/wows_battle_intel')
from client_resources import Resources
from tools.extract_arena_assets import inflate
from wows_autopilot.map_visualization import map_key, png_size


def unpack(payload):
    return payload if payload.startswith(b'\x89PNG\r\n\x1a\n') or payload.lstrip().startswith((b'<',b'(')) else inflate(payload)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--map', action='append', default=[])
    parser.add_argument('--all', action='store_true')
    parser.add_argument('--build', default='13699633')
    parser.add_argument('--game', type=Path, default=Path('D:/Games/World_of_Warships'))
    args=parser.parse_args()
    catalog=json.loads((ROOT/'output/map-catalog.json').read_text(encoding='utf-8'))
    if args.build!=catalog['build']:raise ValueError('catalog build mismatch')
    wanted=set(catalog['maps']) if args.all else {map_key(name) for name in (args.map or ['IDS_SPACES/00_CO_OCEAN'])}
    gui=Resources(args.game,args.build,'gui');bindings=[]
    ui_resources={
        'gui/unbound2/pc/battle/minimap/minimap.unbound':[
            'minimapEntity.mapBorder.ratio','minimapEntity.mapBorder.relativeMargin.x',
            'minimapEntity.mapBorder.relativeMargin.y','scaleRatio * mapBorderScale',
            'mapBorderMarginX * mapBorderScale','mapBorderMarginY * mapBorderScale'],
        'gui/unbound2/pc/battle/minimap/markers/base_marker.unbound':[
            '_scaleRatio * mapPositionComponent.position.x','_scaleRatio * mapPositionComponent.position.y']}
    for name,required in ui_resources.items():
        payload=unpack(gui.read(name));text=payload.decode('utf-8-sig')
        if any(token not in text for token in required):raise ValueError('unsupported client minimap formula: '+name)
        destination=ROOT/'assets/ui'/args.build/name;destination.parent.mkdir(parents=True,exist_ok=True)
        destination.write_bytes(payload)
        bindings.append({'resource':name,'relative_path':destination.relative_to(ROOT).as_posix(),
            'sha256':hashlib.sha256(payload).hexdigest(),'bytes':len(payload)})
    binding_path=ROOT/'assets/maps'/args.build/'visualization-ui-bindings.json'
    binding_path.parent.mkdir(parents=True,exist_ok=True)
    binding_path.write_text(json.dumps({'build':args.build,'resources':bindings,
        'background':'normalized rect (-margin.x*ratio,-margin.y*ratio,ratio,ratio)',
        'markers':'normalized mapPosition x/y; north-up display',
        'ratio_is_metric_aspect_ratio':False},indent=2),encoding='utf-8')
    completed=[];missing=[];cache={}
    for key in sorted(wanted):
        entry=catalog['maps'].get(key)
        if entry is None:missing.append({'map':key,'reason':'not_in_versioned_catalog'});continue
        package=(entry.get('terrain') or {}).get('package')
        if not package:missing.append({'map':key,'reason':'package_binding_unavailable'});continue
        resources=cache.setdefault(package,Resources(args.game,args.build,package))
        space=entry['resource_space'].split('/')[-1]
        folder=ROOT/'assets/maps'/args.build/space;folder.mkdir(parents=True,exist_ok=True)
        manifest={'schema':1,'build':args.build,'space':space,'package':str(resources.package),
            'index_sha256':hashlib.sha256((args.game/'bin'/args.build/'idx'/(package+'.idx')).read_bytes()).hexdigest(),
            'resources':{},'spawn_points':None,'navigation_verified':False,'grid_world_transform_verified':False,
            'height_units_verified':False,'ballistic_occlusion_verified':False}
        for filename in ('minimap.png','minimap_water.png','space.settings'):
            name=entry['resource_space']+'/'+filename
            if name not in resources.files:missing.append({'map':key,'resource':name,'reason':'resource_not_found'});continue
            payload=unpack(resources.read(name))
            dimensions=png_size(payload) if filename.endswith('.png') else None
            (folder/filename).write_bytes(payload)
            record={'resource':name,'bytes':len(payload),'sha256':hashlib.sha256(payload).hexdigest()}
            if dimensions:record.update(width_px=dimensions[0],height_px=dimensions[1])
            manifest['resources'][filename]=record
        (folder/'visualization-manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8')
        completed.append({'map':key,'manifest':str((folder/'visualization-manifest.json').relative_to(ROOT)),
            'image_available':'minimap.png' in manifest['resources']})
    report={'build':args.build,'requested':len(wanted),'completed':completed,'missing':missing,
            'client_modified':False,'native_inputs':0,'spawn_positions_invented':False}
    (ROOT/'output/map-visualization-extraction.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({'maps':len(completed),'missing':missing,'client_modified':False}))


if __name__=='__main__':main()
