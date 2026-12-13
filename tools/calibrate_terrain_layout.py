"""Compare terrain packing hypotheses against the independent minimap alpha layer.

This validates a resource-to-resource alignment, not navigability or shell collision.
"""
import json
import sys
from pathlib import Path
import cv2
import numpy as np
from PIL import Image

ROOT=Path(__file__).resolve().parents[1]
space=sys.argv[1] if len(sys.argv)>1 else '17_NA_fault_line'
if '/' in space or '\\' in space or space in ('.','..'):raise ValueError('invalid map name')
folder=ROOT/'assets/maps/13699633'/space
meta=json.loads((folder/'manifest.json').read_text())['decoded_grid']
raw=np.fromfile(folder/'heights.f32',dtype='<f4')
n,t=meta['header_low16'],meta['header_high16']
plain=raw.reshape(meta['height'],meta['width'])
layouts={'row_major':plain,'tile_major':raw.reshape(n,n,t,t).transpose(0,2,1,3).reshape(n*t,n*t)}
for name,grid in list(layouts.items()):
    # Test plausible overlapping-tile border conventions; never assume one silently.
    for start in (0,1,2,3):
        layouts[name+'_128_start'+str(start)]=grid.reshape(n,t,n,t)[:,start:start+128,:,start:start+128].reshape(n*128,n*128)
truth=np.asarray(Image.open(folder/'minimap.png'))[:,:,3]>128
small=cv2.resize(truth.astype('uint8'),(190,190),interpolation=cv2.INTER_NEAREST).astype(bool)
rank=[]
for name,grid in layouts.items():
    for rotation in range(4):
        for flip in (False,True):
            oriented=np.rot90(grid,rotation)
            if flip:oriented=np.fliplr(oriented)
            for fraction in np.linspace(.5,1,41):
                size=round(oriented.shape[0]*fraction);offset=(oriented.shape[0]-size)//2
                crop=oriented[offset:offset+size,offset:offset+size]>0
                mask=cv2.resize(crop.astype('uint8'),(190,190),interpolation=cv2.INTER_NEAREST).astype(bool)
                union=np.logical_or(mask,small).sum()
                score=float(np.logical_and(mask,small).sum()/union) if union else 0
                rank.append({'layout':name,'rotation_quarter_turns_ccw':rotation,'flip_horizontal':flip,
                             'crop_fraction':float(fraction),'crop_offset':offset,'crop_size':size,'iou':score})
rank.sort(key=lambda row:-row['iou'])
best=rank[0];grid=np.rot90(layouts[best['layout']],best['rotation_quarter_turns_ccw'])
if best['flip_horizontal']:grid=np.fliplr(grid)
offset,size=best['crop_offset'],best['crop_size']
height=cv2.resize(grid[offset:offset+size,offset:offset+size],(760,760),interpolation=cv2.INTER_LINEAR)
overlay=np.zeros((760,760,3),dtype='uint8')
land=height>0
overlay[truth & land]=(90,210,150)
overlay[truth & ~land]=(240,160,60)
overlay[~truth & land]=(220,70,110)
Image.fromarray(overlay).save(ROOT/('output/terrain-alignment-'+space+'.png'))
report={'source_map':space,'comparison':'terrain height>0 versus minimap alpha>128',
        'top_candidates':rank[:12],'live_world_transform_verified':False,'height_units_verified':False,
        'navigation_verified':False,'shell_obstruction_verified':False}
(ROOT/('output/terrain-layout-'+space+'.json')).write_text(json.dumps(report,indent=2))
print(json.dumps(report,indent=2))
