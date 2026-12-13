from pathlib import Path
import argparse,base64,hashlib,json,subprocess,sys
from PIL import Image
import numpy as np
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from wows_autopilot.motion_runtime import load_shared_motion
from wows_autopilot.map_visualization import MapVisualizationAssets

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--matrix',action='store_true')
    parser.add_argument('--observed',action='store_true')
    args=parser.parse_args()
    report=ROOT/'output/wp-reports'
    source=json.loads((report/'C1-channel-shards-g4-nominal-necessity.json').read_bytes())
    with (ROOT/'evidence/telemetry/trials/wp6-s4-shards-20261207T074205Z/probe-journal-full.jsonl').open(encoding='utf8') as f:
        vis=MapVisualizationAssets(ROOT).resolve(source['map'],frame=json.loads(next(f)))
    path=Path(vis['asset']['minimap']['path'])
    assert hashlib.sha256(path.read_bytes()).hexdigest()==source['source_sha256']
    with Image.open(path) as im:alpha=(np.asarray(im.getchannel('A'))>0).astype('uint8').tobytes()
    meta=next(e for e in json.loads((report/'C1-field-cache-bindings.json').read_bytes()) if e['map']==source['map'])
    width,height=meta['dimensions_km'];grid=dict(source['grid'],mapWidth=width,mapHeight=height)
    _,bundle=load_shared_motion(ROOT)
    data=dict(bundle=bundle,alpha=base64.b64encode(alpha).decode(),grid=grid,start=source['initial'],control=dict(telegraph=4,rudder=0))
    start=data['start']
    if args.observed:
        context=json.loads((report/'C1-channel-shards-safety-contexts.json').read_bytes())[0]['comparison_context']
        start=dict(context['initial'],x=context['initial']['x']-context['width']/2,
                   north=context['initial']['north']-context['height']/2)
        data['start']=start
    script='check_channel_timing_matrix.cjs' if args.matrix else 'search_exact_channel_escape.cjs'
    result=subprocess.run(['node',str(ROOT/'tools'/script)],cwd=ROOT,input=json.dumps(data),text=True,check=True,capture_output=True)
    record=json.loads(result.stdout)
    record.update(initial=start,grid=grid,map=source['map'],source_image_sha256=source['source_sha256'],
                  model=bundle['identity'],horizon_s=60,initial_pending=None)
    tag='confirmation-matrix' if args.matrix else 'exact-search'
    if args.observed:tag+='-observed'
    (report/('C1-channel-shards-g4-'+tag+'.json')).write_text(json.dumps(record,indent=2))
    print({k:v for k,v in record.items() if k in ('visited','pruned','ambiguous','latest_contact_s','classification')})
if __name__=='__main__':main()
