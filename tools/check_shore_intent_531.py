"""Recompute the counterfactual release at the first blocked 123500 navigation frame."""
import json
from replay_shore_guard import (ROOT,WorldBuilder,component_rows,load_default_static_maps,load_shared_motion,
                               datetime,timezone,MotionObserver,simulated_release,Controls)


def main():
    folder=ROOT/'evidence/telemetry/trials/asymmetric-battle-20261206T123500505983Z'
    arena=json.loads((folder/'director-public-map.json').read_bytes())
    width,height=arena['widthKm'],arena['heightKm']
    model,_=load_shared_motion(ROOT)
    observer=MotionObserver(model.parameters,width,height,allow_moving_start=True,dynamics=model)
    builder=None
    with (folder/'director-frames.jsonl').open(encoding='utf8') as fp:
        for frame in map(json.loads,fp):
            if builder is None:
                builder=WorldBuilder(map_dimensions=dict(build='13699633',map=arena['mapName'],width_km=width,
                    height_km=height,scenario=component_rows(frame,'battleInfo')[0]['scenario'],
                    source='caller_supplied_arena_dimensions'),static_maps=load_default_static_maps())
            world=builder.build(frame,datetime.fromisoformat(frame['utc']).replace(tzinfo=timezone.utc))
            motion,ctrl=observer.update(world)
            if frame['sequence']==531:
                out=simulated_release(world,frame,motion,ctrl,Controls(-1,ctrl.rudder),arena,model,use_selector=True)
                (ROOT/'output/wp-reports/WP6-531-stepwise-intent.json').write_text(json.dumps(out,indent=2))
                print(out['status'],out.get('seconds'),len(out['pulses']))
                return
    raise ValueError('frame 531 missing')

if __name__=='__main__':main()
