"""Estimate approach incidence against the filtered shoreline normal at a game test site."""
import json
import math
from pathlib import Path
import sys
import numpy as np
from PIL import Image
from scipy.ndimage import gaussian_filter,map_coordinates

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from tools.select_reversible_shore_approach import screen


def main():
    reports=ROOT/'output/wp-reports'
    previous=json.loads((reports/'WP6-reversible-shore.json').read_bytes())['selected']['nominal_xy']
    alpha=np.asarray(Image.open(ROOT/'assets/maps/13699633/22_tierra_del_fuego/minimap.png').convert('RGBA'))[:,:,3]
    rect=next(row['draw_rect'] for row in json.loads((reports/'C1-land-distance.json').read_bytes()) if row['map'].endswith('22_TIERRA_DEL_FUEGO'))
    height,width=alpha.shape
    dx=48*rect['width']/width
    dn=48*rect['height']/height
    gradients=[np.gradient(gaussian_filter((alpha>127).astype(float),sigma),dn,dx) for sigma in (1,2,3)]
    def angles(arrival):
        x,n,heading,_=arrival
        pixel=[[(.5-n/48-rect['y'])*48/dn-.5],[(.5+x/48-rect['x'])*48/dx-.5]]
        result=[]
        for vertical,horizontal in gradients:
            gx=float(map_coordinates(horizontal,pixel,order=1)[0]);gn=-float(map_coordinates(vertical,pixel,order=1)[0])
            normal=math.degrees(math.atan2(gx,gn))
            result.append(abs((heading-normal+180)%360-180))
        return result
    options,_=screen()
    for p in options:
        p['incidence_deg']=angles(p['arrivals'][13])
        p['offset_from_first_km']=math.dist(previous,p['nominal_xy'])
        p['incidence_all_origins']=[angles(v) for v in p['arrivals']]
    candidates=[p for p in options if all(30<=a<=45 for a in p['incidence_deg'])]
    candidates.sort(key=lambda p:-p['offset_from_first_km'])
    result=dict(geometric_candidates=len(options),nominal_oblique=len(candidates),selected=candidates[0] if candidates else None,
                summaries=[{k:v for k,v in p.items() if k in ('incidence_deg','nominal_xy','offset_from_first_km','hold_s','rudder')} for p in options])
    (reports/'WP6-S2-oblique-screen.json').write_text(json.dumps(result,indent=2))
    print(len(options),len(candidates),[(p['offset_from_first_km'],p['incidence_deg']) for p in candidates[:2]])
if __name__=='__main__':main()
