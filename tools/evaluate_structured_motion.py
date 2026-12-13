"""Compare causal endpoint motion on independent recorded target encounters."""
import json,struct,sys,hashlib
from pathlib import Path
import numpy as np
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.structured_target_motion import StructuredTargetMotion,displacement
from wows_autopilot.projection_geometry import reconstruct_target
from wows_autopilot.live_replay_stream import RawPacketDecoder
from wows_autopilot.propulsion import PropulsionParameters


def main():
    ship=json.loads((ROOT/'assets/parameters/13699633/PGSB210_Schlieffen.json').read_text())['raw_ship']
    parameters=PropulsionParameters.from_components(ship['A_Hull'],ship['A_Engine'],{'speedCoef':1.05})
    encounters=[]
    for capture,run in [('moving-aim-20261204T084729801635Z','sync-fixed-reference'),
                        ('moving-aim-20261204T090232975272Z','focal-live-reference'),
                        ('moving-aim-20261204T090928755631Z','geometry-parts-reference')]:
        folder=ROOT/'evidence/telemetry/trials'/capture
        review=json.loads((folder/'synchronized-projection-review.json').read_text());alignment=review['clock_alignment'];offset=alignment['offset_s']
        rows=[json.loads(s) for s in (folder/(run+'.jsonl')).read_text().splitlines()]
        raw=[];identities=set()
        for packet in RawPacketDecoder().feed((folder/'temp.wowsreplay').read_bytes()):
            if packet.kind==10 and len(packet.payload)==45:
                ident,_,x,y,z=struct.unpack_from('<IIfff',packet.payload);raw.append([packet.clock,x*.03,z*.03]);identities.add(ident)
        if len(identities)!=1:raise ValueError('single-enemy reference required')
        raw=np.array(raw);track=StructuredTargetMotion(parameters.max_forward);next_at=alignment['held_out_start_game_clock'];forecasts=[]
        for seq,row in enumerate(rows):
            q=row['projection'];measurement=reconstruct_target(q);t=measurement['observed_game_clock']
            track.update(measurement,q['target_reference']['map_position']['yaw'],context=(capture,1),sequence=seq,native_unit_km=.03)
            state=track.estimate(t)
            if state is None or t<next_at:continue
            for horizon in (.8,6.):
                when=t+horizon+offset
                if not raw[0,0]<=when<=raw[-1,0]:raise ValueError('reference track too short')
                truth=np.array([np.interp(when,raw[:,0],raw[:,a]) for a in (1,2)])
                for final in (False,True):
                    predicted=np.array(state['position_km'])+displacement(state,horizon,final=final)
                    forecasts.append({'clock':t,'horizon':horizon,'final':final,'error_game_m':float(np.linalg.norm(predicted-truth)*1000),
                        'acceleration_supported':state['acceleration_evidence'].get('acceleration_supported'),
                        'speed_knots':float(np.linalg.norm(state['velocity_km_s'])/.0026854)})
            next_at=t+.8
        metrics={}
        for h in (.8,6.):
            for final in (False,True):
                values=[r['error_game_m'] for r in forecasts if r['horizon']==h and r['final']==final]
                metrics[f'{h}s_'+('final_net_relaxation' if final else 'endpoint_constant_turn')]={'samples':len(values),
                    'median':float(np.median(values)),'p95':float(np.percentile(values,95)),'max':max(values)}
        encounters.append({'capture':capture,'metrics':metrics,'predictions':forecasts})
    report={'speed_cap_knots':parameters.max_forward,'model_source_sha256':hashlib.sha256((ROOT/'wows_autopilot/structured_target_motion.py').read_bytes()).hexdigest(),
        'encounters':encounters,'limitations':['three Schlieffen encounters only','overlapping forecast labels are not independent trials',
            'net acceleration relaxation is a nominal approximation, not recovered engine/rudder controls','common clock fits do not prove absolute latency'],
        'game_inputs_sent':0,'weapon_release_authorized':False}
    (ROOT/'output/structured-motion-review.json').write_text(json.dumps(report,indent=2))
    print(json.dumps({'speed_cap_knots':report['speed_cap_knots'],'encounters':[{k:v for k,v in e.items() if k!='predictions'} for e in encounters]},indent=2))


if __name__=='__main__':main()
