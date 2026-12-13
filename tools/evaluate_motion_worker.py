"""Recorded-motion CPU worker plus a real-time, input-free camera pump."""
import hashlib,json,sys,time,statistics
from pathlib import Path
from types import SimpleNamespace as NS
from math import radians,pi,sin,cos,hypot
from bisect import bisect_right
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.control_rollout import MotionParameters
from wows_autopilot.enemy_motion_inference import MotionProfileHypothesis
from wows_autopilot.coarse_aim_points import ShipDimensions
from wows_autopilot.motion_inference_worker import MotionInferenceWorker
from wows_autopilot.forecast_revalidation import revalidate_forecast
from wows_autopilot.camera_trajectory import CameraTrajectory
from wows_autopilot.target_motion import slope


def main():
    folder=ROOT/'evidence/telemetry/trials/moving-aim-20261204T035530323569Z'
    payload=(folder/'propulsion-turn.jsonl').read_bytes();rows=[json.loads(line) for line in payload.splitlines()]
    full={r['sequence']:r for r in (json.loads(line) for line in (folder/'frames.jsonl').read_bytes().splitlines())}
    profile=json.loads((ROOT/'output/live-motion-profile.json').read_text());parameters=MotionParameters(**profile['parameters'])
    ship_id=profile['ship_parameter_id'];context='recording-pseudo-enemy/1';target_id=2
    profile_hypothesis=MotionProfileHypothesis('recorded_loadout',ship_id,parameters,'recorded own Schlieffen profile; pseudo-enemy replay only')
    ship=json.loads((ROOT/'assets/parameters/13699633/PGSB210_Schlieffen.json').read_text())
    dims=ShipDimensions(ship['raw_ship']['A_Hull']['size'][0],ship['raw_ship']['A_Hull']['deckHeight'],parameter_id=ship_id)
    times=[r['game_clock'] for r in rows]
    observations=[]
    for index,row in enumerate(rows):
        scale=full[row['sequence']]['world_units']['native_unit_meters']/1000
        position=tuple(row['position'][axis]*scale for axis in ('x','z'));heading=radians(row['heading_degrees'])
        if index:
            a=rows[index-1];dt=row['game_clock']-a['game_clock']
            dx=(row['position']['x']-a['position']['x'])*scale;dz=(row['position']['z']-a['position']['z'])*scale
            sign=1 if dx*sin(heading)+dz*cos(heading)>=0 else -1
            speed=sign*hypot(dx,dz)/dt/parameters.km_per_second_per_knot
        else:speed=0.
        observations.append(dict(sequence=row['sequence'],game_clock=row['game_clock'],position_km=position,
            heading_radians=heading,speed_knots=speed))

    def world_at(index):
        row=observations[index]
        return NS(source_session='recording-pseudo-enemy',battle_serial=1,sequence=row['sequence'],game_clock=row['game_clock'],
            native_unit_km=full[row['sequence']]['world_units']['native_unit_meters']/1000,
            ships=(NS(entity_id=1,own=True,alive=True,team_id=0),NS(entity_id=target_id,own=False,alive=True,team_id=1,
                parameter_id=ship_id,metric_xz_km=row['position_km'])))

    reviews=[]
    with MotionInferenceWorker() as worker:
        limit=time.monotonic()+10
        while worker.poll() is None:
            if time.monotonic()>limit:raise RuntimeError('worker warmup timeout')
            time.sleep(.004)
        for job_id,index in enumerate((24,124,224,304),1):
            end=index+16;history=observations[index:end+1];yaw=[]
            for row in observations[index-4:index+1]:
                angle=row['heading_radians']
                if yaw:angle=yaw[-1][1]+(angle-yaw[-1][1]+pi)%(2*pi)-pi
                yaw.append((row['game_clock'],angle))
            left,right=yaw[:3],yaw[-3:];gap=sum(t for t,a in right)/3-sum(t for t,a in left)/3
            job=dict(job_id=job_id,world=world_at(end),dimensions=dims,aim_part='upper_belt',horizon_s=20,
                inference=dict(observations=history,profiles=(profile_hypothesis,),context=context,target_id=target_id,
                    ship_parameter_id=ship_id,initial_turn_rate_rad_s=slope(yaw,1),
                    initial_turn_acceleration_rad_s2=(slope(right,1)-slope(left,1))/gap,speed_source='position_difference'))
            started=time.monotonic();stamps=[];poll_times=[];packets=0;camera=CameraTrajectory()
            camera.observe(('replay',job_id),0,(500,200),started,started,calibrate=False)
            if not worker.offer(job):raise RuntimeError('worker unexpectedly busy')
            fresh=end;result=None
            while result is None:
                now=time.monotonic();stamps.append(now)
                index_now=min(len(rows)-1,bisect_right(times,times[end]+now-started)-1)
                if index_now>fresh:
                    fresh=index_now;camera.observe(('replay',job_id),fresh,(0,0),now,now,calibrate=False)
                delta=camera.step(now)
                if delta:camera.committed(delta,now);packets+=1
                poll_start=time.perf_counter();result=worker.poll();poll_times.append(time.perf_counter()-poll_start)
                if now-started>8:raise RuntimeError('bounded replay job timed out')
                time.sleep(.004)
            received=time.monotonic();new_index=min(len(rows)-1,bisect_right(times,times[end]+received-started)-1)
            before=time.perf_counter()
            checked=revalidate_forecast(world_at(new_index),result,observations[end:new_index+1],speed_source='position_difference')
            revalidation=time.perf_counter()-before
            stamps.append(time.monotonic())
            gaps=[b-a for a,b in zip(stamps,stamps[1:])]
            reviews.append(dict(job_id=job_id,source_frame=history[-1]['sequence'],current_frame=rows[new_index]['sequence'],
                wall_seconds=received-started,worker_seconds=result['worker_seconds'],worker_pid=result['worker_pid'],
                candidate_count=result['inference']['candidate_count'],compatible_count=len(result['inference']['compatible_hypotheses']),
                revalidation_state=checked['state'],retained_count=len(checked['predictions']),revalidation_seconds=revalidation,
                maximum_poll_seconds=max(poll_times),maximum_pump_gap_seconds=max(gaps),median_pump_gap_seconds=statistics.median(gaps),
                camera_packets_simulated=packets,original_forecast_source_frame=checked['inference_source_frame'],
                current_source_frame=checked['source_frame']))
            print(json.dumps(reviews[-1]),flush=True)
    report={'source_capture':folder.name,'motion_source_sha256':hashlib.sha256(payload).hexdigest(),
        'jobs':reviews,'input_sent':False,'probe_resumed':False,'live_enemy_validation':False,
        'scope':'Real Windows spawned process and timed camera simulation, using one recorded own Schlieffen as a pseudo-enemy.',
        'maximum_pump_gap_seconds':max(r['maximum_pump_gap_seconds'] for r in reviews),
        'limitations':['No game input timing measured.','Only this ship/loadout recording was used.','Candidate compatibility does not establish true hidden controls.']}
    (ROOT/'output/motion-worker-replay-review.json').write_text(json.dumps(report,indent=2))


if __name__=='__main__':main()
