"""Estimate temporary-replay data age relative to a same-battle UI pose clock."""
import json,sys,time,struct,hashlib
from pathlib import Path
from datetime import datetime,timezone
import numpy as np
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.live_replay_stream import LiveReplayTail
from wows_autopilot.world_state import WorldBuilder


def main():
    source=ROOT/'evidence/telemetry/trials/motion-interface-20261204T074708564525Z/frames.jsonl'
    payload=source.read_bytes();frames=[json.loads(line) for line in payload.splitlines()]
    arena=Path('D:/Games/World_of_Warships/replays/tempArenaInfo.json');arena_bytes=arena.read_bytes()
    metadata=json.loads(arena_bytes)
    if metadata['clientVersionFromExe']!='15,11,0,13699633':raise ValueError('current schema build required')
    reader=LiveReplayTail(arena.with_name('temp.wowsreplay'));builder=WorldBuilder();observed=[];identity=None
    for f in frames:
        utc=datetime.fromisoformat(f['utc']).replace(tzinfo=timezone.utc)
        world=builder.build(f,utc);enemy,=[s for s in world.ships if not s.own and s.alive]
        entity=f['components']['visible_entities'][str(enemy.entity_id)]['vehicle']['id']
        if identity is not None and identity!=entity:raise ValueError('target identity changed')
        identity=entity
        if enemy.metric_xz_km:observed.append((utc.timestamp(),*(v*1000 for v in enemy.metric_xz_km)))
    positions=[]
    while True:
        batch=reader.poll()
        for p in batch['packets']:
            if p.kind==10 and len(p.payload)==45:
                e,space,x,y,z=struct.unpack_from('<IIfff',p.payload)
                if e==identity:positions.append((p.clock,x*30,z*30))
        if batch['caught_up_to_observed_file']:break
    raw=np.array(positions);ui=np.array(observed);t=ui[:,0]-ui[0,0];split=len(t)//2
    if len(raw)<100 or len(ui)<30:raise ValueError('insufficient matched history')
    def interpolate(query):return np.column_stack((np.interp(query,raw[:,0],raw[:,1]),np.interp(query,raw[:,0],raw[:,2])))
    def loss(offset):
        query=t[:split]+offset
        if query.min()<raw[0,0] or query.max()>raw[-1,0]:return float('inf')
        return float(np.mean(np.sum((ui[:split,1:]-interpolate(query))**2,axis=1)))
    # Arena creation provides a loose same-battle search bound only. The temp
    # replay itself was created at client startup and is NOT a valid epoch.
    approximate=ui[0,0]-arena.stat().st_birthtime
    coarse=min(np.arange(approximate-5,approximate+5,.05),key=loss)
    candidates=np.arange(coarse-.1,coarse+.1,.001);best=float(min(candidates,key=loss));minimum=loss(best)
    if not np.isfinite(minimum):raise ValueError('no same-battle clock alignment')
    near=[float(v) for v in candidates if loss(v)<=minimum+max(1.,minimum*.05)]
    residual=np.linalg.norm(ui[:,1:]-interpolate(t+best),axis=1)
    epoch=ui[0,0]-best;measurements=[];started=time.monotonic();latest_position=raw[-1,0]
    while time.monotonic()-started<20:
        if arena.read_bytes()!=arena_bytes:raise ValueError('arena changed during measurement')
        batch=reader.poll();utc=time.time()
        for p in batch['packets']:
            if p.kind==10 and len(p.payload)==45 and struct.unpack_from('<I',p.payload)[0]==identity:latest_position=p.clock
        measurements.append({'elapsed_wall_s':time.monotonic()-started,'utc_epoch':utc,
            'packet_clock':batch['latest_packet_clock'],'position_clock':latest_position,
            'position_age_relative_to_ui_clock_s':utc-epoch-latest_position,'bytes_read':batch['bytes_read']})
        time.sleep(.05)
    ages=[r['position_age_relative_to_ui_clock_s'] for r in measurements]
    report={'source_sha256':hashlib.sha256(payload).hexdigest(),'arena_sha256':hashlib.sha256(arena_bytes).hexdigest(),
        'ui_to_replay_first_sample_offset_s':best,'effective_replay_epoch_utc':datetime.fromtimestamp(epoch,timezone.utc).isoformat(),
        'alignment_first_half_rmse_game_m':float(np.sqrt(minimum)),
        'alignment_second_half_median_game_m':float(np.median(residual[split:])),
        'alignment_second_half_p95_game_m':float(np.percentile(residual[split:],95)),
        'near_optimal_offset_range_s':[min(near),max(near)],'range_is_statistical_confidence_interval':False,
        'age_relative_to_ui_clock_s':{'minimum':min(ages),'median':float(np.median(ages)),'p90':float(np.percentile(ages,90)),'maximum':max(ages)},
        'measurements':measurements,'absolute_server_state_age_verified':False,
        'scope':'Clock fitted from first half of the earlier same-battle UI positions, checked on second half. UI interpolation/network delay remains confounded with the clock offset.',
        'game_inputs_sent':0,'probe_resumed':False,'weapon_release_authorized':False}
    (ROOT/'output/live-replay-age-review.json').write_text(json.dumps(report,indent=2))
    print(json.dumps({k:v for k,v in report.items() if k!='measurements'},indent=2))


if __name__=='__main__':main()
