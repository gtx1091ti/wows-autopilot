"""Build a passive field cache from an archived UI transform and verified map PNG."""
import argparse
import hashlib
import json
import sys
from pathlib import Path
import numpy as np
from PIL import Image

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from wows_autopilot.map_visualization import MapVisualizationAssets
from wows_autopilot.land_distance import LandDistance,cache_field,field_cache_path


def build(folder):
    public=folder/'director-public-map.json'
    actual=folder/'actual-map.json'
    if public.exists() or actual.exists():
        source=json.loads((public if public.exists() else actual).read_bytes())
        arena=source.get('public_map',source)
        name=arena['mapName'];width,height=arena['widthKm'],arena['heightKm']
    else:
        design=json.loads((folder/'validation-design.json').read_bytes());name='IDS_SPACES/'+design['map'].upper()
        logs=list(folder.glob('*-v8.jsonl'))
        if len(logs)!=1:raise ValueError('unique route experiment required')
        with logs[0].open(encoding='utf8') as stream:
            start=next(r for r in map(json.loads,stream) if r['kind']=='started')
        if start['context'][3]!=name:raise ValueError('route map differs from design')
        width,height=start['map_dimensions']
    path=folder/'probe-journal-full.jsonl'
    with (path if path.exists() else folder/'director-frames.jsonl').open(encoding='utf8') as fp:f=json.loads(next(fp))
    visual=MapVisualizationAssets(ROOT).resolve(name,frame=f)
    img=visual['asset']['minimap'];dest=field_cache_path(ROOT,visual,width,height)
    if not dest or hashlib.sha256(Path(img['path']).read_bytes()).hexdigest()!=img['sha256']:raise ValueError('map image binding unavailable')
    with Image.open(img['path']) as png:mask=np.array(png.getchannel('A'))>0
    field=LandDistance(mask,visual['drawRect'],width,height)
    cache_field(dest,field)
    return dict(map=name,source_frame=f['sequence'],source_image_sha256=img['sha256'],field=dest.relative_to(ROOT).as_posix(),
                sha256=hashlib.sha256(dest.read_bytes()).hexdigest(),dimensions_km=[width,height],
                spacing_km=[field.dx,field.dn])


if __name__=='__main__':
    ap=argparse.ArgumentParser();ap.add_argument('folders',nargs='+',type=Path)
    ap.add_argument('--output',type=Path,required=True);args=ap.parse_args()
    entries=[build(p) for p in args.folders]
    args.output.write_text(json.dumps(entries,indent=2))
    print([(e['map'],e['spacing_km']) for e in entries])
