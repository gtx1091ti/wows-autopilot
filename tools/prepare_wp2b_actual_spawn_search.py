"""Build offline route-search inputs only from a passed island-host training run."""
import argparse,json,math
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
def make(capture):
    folder=ROOT/'evidence/telemetry/trials'/capture
    if json.loads((folder/'summary.json').read_bytes()).get('passed') is not True:
        raise ValueError('successful real host run required before recomputing routes')
    bound=json.loads((folder/'actual-map.json').read_bytes());arena=bound['public_map']
    raw=json.loads((folder/'spawn.json').read_bytes());x,y=raw['map_xy']
    spawn=dict(x=(x-.5)*arena['widthKm'],n=(.5-y)*arena['heightKm'],h=raw['heading'])
    obs=arena['obstacles'];out=[]
    def clearance(p):
        return min(arena['widthKm']/2-abs(p['x']),arena['heightKm']/2-abs(p['n']),
                   *(math.hypot(p['x']-o['x'],p['n']-o['n'])-o['radiusKm'] for o in obs))
    for i,o in enumerate(obs):
        dx=spawn['x']-o['x'];dn=spawn['n']-o['n'];length=math.hypot(dx,dn)
        if not 3<length-o['radiusKm']<8:continue
        bearing=math.degrees(math.atan2(-dx,-dn))
        if abs((bearing-spawn['h']+180)%360-180)>95:continue
        dx/=length;dn/=length
        def pt(front,side):
            return dict(x=o['x']+dx*front+dn*side,n=o['n']+dn*front-dx*side)
        for side in [-1,1]:
            for stand in [1.,1.3,1.6]:
                for offset in [-.55,0,.55]:
                    via=pt(o['radiusKm']+stand,side*offset)
                    end=pt(-1.3,side*(o['radiusKm']+2.2))
                    if min(clearance(via),clearance(end))>=.55:
                        out.append(dict(island=i,via=via,end=end))
    if not out:raise ValueError('no candidate routes from actual spawn')
    dest=ROOT/'output/wp-reports'/('WP2b-'+capture);dest.mkdir(exist_ok=True)
    spec=dict(capture_id=capture,public_map=arena,spawn=spawn,routes=out,output_prefix=str(dest/'case-'))
    (dest/'search.json').write_text(json.dumps(spec,indent=2));return dest,len(out)
if __name__=='__main__':
    ap=argparse.ArgumentParser();ap.add_argument('capture');print(make(ap.parse_args().capture))
