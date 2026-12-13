"""Extract local map data with provenance. No game modification or UI input."""
import hashlib
import json
import sys
import zlib
from pathlib import Path
from xml.etree import ElementTree as ET

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT));sys.path.insert(0,'D:/code/wows_battle_intel')
from client_resources import Resources
from wows_autopilot.terrain import decode_terrain

GAME=Path('D:/Games/World_of_Warships');BUILD='13699633'
def inflate(data,limit=256*1024*1024):
    decoder=zlib.decompressobj(-15)
    output=decoder.decompress(data,limit+1)
    if len(output)>limit or not decoder.eof or decoder.unused_data:
        raise ValueError('invalid or oversized compressed resource')
    return output

def main():
    import argparse
    parser=argparse.ArgumentParser()
    parser.add_argument('--packages',nargs='+',default=['spaces_ocean','spaces_fault_line'])
    args=parser.parse_args()
    manifests=[]
    for package in args.packages:
        if not package.startswith('spaces_') or any(c not in 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ_0123456789' for c in package):
            raise ValueError('invalid map package name')
        resources=Resources(GAME,BUILD,package)
        terrain_name=next(n for n in resources.files if n.endswith('/terrain.bin'))
        space=terrain_name.split('/')[1]
        target=ROOT/'assets/maps'/BUILD/space;target.mkdir(parents=True,exist_ok=True)
        manifest={'build':BUILD,'space':space,'package':str(resources.package),'resources':{},
                  'navigation_verified':False,'ballistic_occlusion_verified':False,
                  'height_units_verified':False,'grid_world_transform_verified':False}
        for suffix in ('terrain.bin','space.settings','space.bin','minimap.png','minimap_water.png'):
            name='spaces/'+space+'/'+suffix
            data=inflate(resources.read(name))
            (target/suffix).write_bytes(data)
            manifest['resources'][suffix]={'resource':name,'bytes':len(data),'sha256':hashlib.sha256(data).hexdigest()}
        grid=decode_terrain((target/'terrain.bin').read_bytes())
        # Portable little-endian float32 artifact.
        if sys.byteorder!='little':grid.heights.byteswap()
        (target/'heights.f32').write_bytes(grid.heights.tobytes())
        if sys.byteorder!='little':grid.heights.byteswap()
        manifest['decoded_grid']={'width':grid.width,'height':grid.height,'preamble_values':grid.preamble_values,
                                  'header_low16':grid.header_low16,'header_high16':grid.header_high16,
                                  'height_min_raw':min(grid.heights),'height_max_raw':max(grid.heights)}
        settings=ET.fromstring((target/'space.settings').read_bytes())
        manifest['settings']={section.tag:{'attributes':dict(section.attrib),
                             'text':(section.text or '').strip(),
                             'children':{child.tag:(child.text or '').strip() for child in section}}
                             for section in settings}
        (target/'manifest.json').write_text(json.dumps(manifest,indent=2),encoding='utf-8')
        manifests.append(manifest)
    report=ROOT/'output/arena-assets.json'
    previous=json.loads(report.read_text()) if report.exists() else []
    indexed={item['space']:item for item in previous}
    indexed.update({item['space']:item for item in manifests})
    report.write_text(json.dumps(list(indexed.values()),indent=2),encoding='utf-8')
    for manifest in manifests: print(manifest['space'],manifest['decoded_grid'])

if __name__=='__main__':main()
