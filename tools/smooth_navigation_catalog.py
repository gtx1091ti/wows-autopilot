"""Build curvature/clearance-checked reference curves from versioned route drafts."""
import argparse,hashlib,json
from pathlib import Path
import sys
import numpy as np
from PIL import Image
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.smooth_route import smooth_checked
from wows_autopilot.hull_clearance import RasterHullClearance


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--catalog',type=Path,default=ROOT/'output/navigation-route-catalog-hull')
    p.add_argument('--output',type=Path,default=ROOT/'output/navigation-route-catalog-smooth')
    p.add_argument('--radius',type=float,default=1.15);p.add_argument('--ramp',type=float,default=.45);args=p.parse_args()
    args.output.mkdir(parents=True,exist_ok=True);reports=[]
    fig,axes=plt.subplots(1,3,figsize=(16,6),layout='constrained')
    for ax,name in zip(axes,('20_NE_two_brothers','08_NE_passage','23_Shards')):
        source=args.catalog/(name+'.json');catalog=json.loads(source.read_text(encoding='utf8'))
        image=ROOT/'assets/maps/13699633'/name/'minimap.png';pixels=np.array(Image.open(image).convert('RGBA'))
        if hashlib.sha256(image.read_bytes()).hexdigest()!=catalog['source_image_sha256']:raise ValueError('map draft/image mismatch')
        width,height=catalog['width_km_nominal'],catalog['height_km_nominal'];mask=pixels[:,:,3]>0
        clearance=RasterHullClearance(mask,width,height,length_km=.5641,beam_km=.0672)
        ax.imshow(mask,extent=(-width/2,width/2,-height/2,height/2),origin='upper',cmap='Greys');out=[]
        for row in catalog['routes']:
            if row.get('available') is False:out.append(row);continue
            points=np.array([[p['x'],p['n']] for p in row['points_centered_km']]);result=smooth_checked(points,clearance,radius=args.radius,ramp_length=args.ramp)
            ax.plot(points[:,0],points[:,1],color='gray',alpha=.4,lw=.7)
            if result['available']:
                path=result.pop('points');updated={**row,'points_centered_km':[{'x':float(x),'n':float(n)} for x,n in path],
                    'length_km':float(np.linalg.norm(np.diff(path,axis=0),axis=1).sum()),'curve_validation':result,
                    'heading_and_curvature_validated':True,'swept_hull_clearance_validated':'raster_proxy_only',
                    'live_crop_rebinding_required':True,'execute':False}
                ax.plot(path[:,0],path[:,1],lw=1.6,label=row['id'])
            else:updated={**row,'available':False,'curve_validation':result,'execute':False}
            out.append(updated)
        output={**catalog,'routes':out,'curve_source_sha256':hashlib.sha256(source.read_bytes()).hexdigest(),
                'validation_scope':'nominal frame, constant-speed curvature/slew envelope and conservative capsule/raster only'}
        (args.output/(name+'.json')).write_text(json.dumps(output,indent=2),encoding='utf8')
        reports.append({'map':name,'routes':[{'id':r['id'],'available':r.get('available',True),
            'curve_validation':r.get('curve_validation'),'reason':r.get('reason')} for r in out]})
        ax.set_aspect('equal');ax.set_title(name)
        if ax.get_legend_handles_labels()[0]:ax.legend(fontsize=7)
    fig.suptitle('Curvature ramps and hull-clearance checks — offline reference curves')
    fig.savefig(args.output/'curved-routes.png',dpi=150)
    report={'maps':reports,'radius_km':args.radius,'ramp_length_km':args.ramp,'native_inputs':0,'live_verified':False}
    (args.output/'index.json').write_text(json.dumps(report,indent=2),encoding='utf8');print(json.dumps(report,indent=2))


if __name__=='__main__':main()
