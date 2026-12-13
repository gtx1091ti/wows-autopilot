"""Reconstruct tip clearances for every archived frame and plot them against speed."""
import argparse,json,sys
from datetime import datetime,timezone
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from wows_autopilot.world_state import WorldBuilder
from wows_autopilot.static_map_dimensions import load_default_static_maps
from wows_autopilot.island_contact import hull_frame

def extract(folder):
    arena=json.loads((folder/'actual-map.json').read_bytes())['public_map']
    builder=WorldBuilder(static_maps=load_default_static_maps())
    rows=[]
    with (folder/'probe-journal-full.jsonl').open(encoding='utf8') as source, (folder/'hull-clearance-all-frames.jsonl').open('w',encoding='utf8') as output:
        for line in source:
            frame=json.loads(line)
            stamp=datetime.fromisoformat(frame['utc']).replace(tzinfo=timezone.utc)
            world=builder.build(frame,stamp)
            row=hull_frame(world,frame,arena);rows.append(row)
            output.write(json.dumps(row)+'\n')
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    fig,(a,b)=plt.subplots(2,1,figsize=(9,5.2),sharex=True,layout='constrained')
    t=[r['game_clock']-rows[0]['game_clock'] for r in rows]
    for series,style in [('review_approx','-'),('route_capsule','--')]:
        for point,color in [('bow','#136c98'),('stern','#b15113')]:
            a.plot(t,[r[series][point]['clearance_km'] for r in rows],style,color=color,
                   label=f"{point}, half length {rows[0][series]['half_length_km']:.3f} km")
    a.plot(t,[r['center']['clearance_km'] for r in rows],color='#565b60',label='center')
    a.axhline(0,color='black',lw=.6);a.set_ylabel('Proxy clearance (km)');a.legend(ncols=2,fontsize=8)
    b.plot(t,[r['speed_knots'] for r in rows],color='#222a39');b.set_ylabel('HUD speed (kn)');b.set_xlabel('Elapsed game time (s)')
    event=folder/'contact-handoff.json'
    if event.exists():
        seq=json.loads(event.read_bytes())['sequence'];marker=next((t[i] for i,r in enumerate(rows) if r['sequence']==seq),None)
        if marker is not None:
            for ax in (a,b):ax.axvline(marker,color='#923852',ls=':')
    fig.savefig(folder/'hull-clearance-speed.png',dpi=150);plt.close(fig)
    return len(rows)
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('folder',type=Path);print(extract(p.parse_args().folder))
