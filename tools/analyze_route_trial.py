"""Source-bound plot and metrics from a recorded native navigation trial."""
import argparse,hashlib,json
from pathlib import Path
import sys
import numpy as np
from PIL import Image
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.patches import Polygon

ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('path',type=Path);p.add_argument('--output',type=Path,required=True);args=p.parse_args()
    rows=[json.loads(l) for l in args.path.read_text(encoding='utf8').splitlines()]
    bound=next(r['binding'] for r in rows if r['kind']=='route_bound');samples=[r for r in rows if r['kind']=='sample']
    width,height=bound['width_km'],bound['height_km'];route=np.array(bound['route_centered_km'])
    native=np.array([[r['native_position']['x'],r['native_position']['z']] for r in samples])*.03
    native+=np.array([samples[0]['x_km']-width/2,samples[0]['north_km']-height/2])-native[0]
    summaries=[r for r in rows if r['kind']=='route_completed'];failures=[r for r in rows if r['kind']=='failure']
    status=args.path.with_name(args.path.stem+'-summary.json');summary=json.loads(status.read_text(encoding='utf8')) if status.exists() else None
    reviews=[r['heading_control'] for r in samples if r.get('heading_control') and 'cross_track_km' in r['heading_control']]
    cross=[r['cross_track_km']*1000 for r in reviews];clearance=[r['actual_clearance_km']*1000 for r in reviews if 'actual_clearance_km' in r]
    report={'source':str(args.path),'source_sha256':hashlib.sha256(args.path.read_bytes()).hexdigest(),'map':bound['map'],
        'actual_metric_dimensions_km':[width,height],'draw_rect':bound['draw_rect'],'route_length_km':bound['route_length_km'],
        'completed':bool(summaries),'run_summary':summary,'failure_records':failures,'samples':len(samples),
        'cross_track_p95_m':float(np.percentile(cross,95)) if cross else None,'cross_track_max_m':max(cross,default=None),
        'minimum_proxy_clearance_m':min(clearance,default=None),'final_actual_position_km':native[-1].tolist(),
        'endpoint_error_m':float(np.linalg.norm(native[-1]-route[-1])*1000),
        'navigation_inputs':sum(r['kind']=='input' for r in rows),'engine_collision_mesh_verified':False,
        'limitation':'Raster/capsule clearance includes declared margins; it is not the game collision mesh or submerged terrain.',
        'analysis_game_inputs':0}
    args.output.parent.mkdir(parents=True,exist_ok=True);args.output.with_suffix('.json').write_text(json.dumps(report,indent=2),encoding='utf8')
    visual=bound['visualization'];image=visual['asset']['minimap'];payload=Path(image['path']).read_bytes()
    if hashlib.sha256(payload).hexdigest()!=bound['terrain_sha256']:raise ValueError('bound terrain image changed')
    rgba=np.array(Image.open(image['path']).convert('RGBA')).astype(float)/255;alpha=rgba[:,:,3,None]
    rgb=rgba[:,:,:3]*alpha+np.array([.06,.17,.23])*(1-alpha);rect=bound['draw_rect']
    extent=((rect['x']-.5)*width,(rect['x']+rect['width']-.5)*width,(.5-rect['y']-rect['height'])*height,(.5-rect['y'])*height)
    fig,axes=plt.subplots(1,3,figsize=(17,6),layout='constrained',gridspec_kw={'width_ratios':[1,1.3,1.3]});ax=axes[0]
    ax.imshow(rgb,extent=extent,origin='upper');ax.plot(route[:,0],route[:,1],'--',color='#70d7ff',label='Planned route')
    ax.plot(native[:,0],native[:,1],color='#ff9e45',lw=2,label='Observed native position');ax.scatter(*native[0],marker='o',color='lime');ax.scatter(*native[-1],marker='x',color='red')
    pad=1.5;ax.set_xlim(min(route[:,0].min(),native[:,0].min())-pad,max(route[:,0].max(),native[:,0].max())+pad)
    ax.set_ylim(min(route[:,1].min(),native[:,1].min())-pad,max(route[:,1].max(),native[:,1].max())+pad)
    ax.set_aspect('equal');ax.legend();ax.set_title('Native route following on bound map');ax.set_xlabel('East (km)');ax.set_ylabel('North (km)')
    valid=[i for i,r in enumerate(samples) if r.get('heading_control') and 'actual_clearance_km' in r['heading_control']]
    focus=min(valid,key=lambda i:samples[i]['heading_control']['actual_clearance_km']) if valid else len(samples)-1
    near=axes[1];near.imshow(rgb,extent=extent,origin='upper')
    near.plot(route[:,0],route[:,1],'--',color='#70d7ff',label='Route')
    near.plot(native[:,0],native[:,1],color='#ff9e45',lw=2,label='Observed')
    future=(samples[focus].get('heading_control') or {}).get('predicted_path',[])
    if future:near.plot([p['x'] for p in future],[p['north'] for p in future],':',color='lime',label='Recorded forecast')
    theta=np.radians(samples[focus]['heading_degrees']);forward=np.array([np.sin(theta),np.cos(theta)]);side=np.array([np.cos(theta),-np.sin(theta)])
    half_length=bound['capsule_length_km']/2;half_beam=bound['capsule_beam_km']/2
    corners=[native[focus]+a*half_length*forward+b*half_beam*side for a,b in ((1,1),(1,-1),(-1,-1),(-1,1))]
    near.add_patch(Polygon(corners,closed=True,fill=False,edgecolor='white',linewidth=1.5,label='Hull rectangle'))
    near.set_xlim(native[focus,0]-2,native[focus,0]+2);near.set_ylim(native[focus,1]-2,native[focus,1]+2)
    near.set_aspect('equal');near.set_title(f"Closest proxy clearance at {samples[focus]['elapsed']:.1f}s");near.legend(fontsize=8)
    t=[r['elapsed'] for r in samples];speed_axis=axes[2];rudder_axis=speed_axis.twinx()
    speed_axis.plot(t,[r['speed_knots'] for r in samples],color='#147ab5',label='Speed')
    rudder_axis.step(t,[r['rudder_command']/2 for r in samples],where='post',color='#e77d22',alpha=.8,label='Rudder command')
    rudder_axis.plot(t,[r['rudder_radians']/(np.pi/6) for r in samples],color='#666666',lw=.8,label='Physical rudder')
    speed_axis.set_ylabel('Speed (knots)');rudder_axis.set_ylabel('Normalized rudder');rudder_axis.set_ylim(-1.15,1.15)
    speed_axis.set_xlabel('Elapsed (s)');speed_axis.grid(alpha=.3)
    handles,labels=speed_axis.get_legend_handles_labels();h2,l2=rudder_axis.get_legend_handles_labels();speed_axis.legend(handles+h2,labels+l2,fontsize=8)
    fig.savefig(args.output.with_suffix('.png'),dpi=150);print(json.dumps(report,indent=2))


if __name__=='__main__':main()
