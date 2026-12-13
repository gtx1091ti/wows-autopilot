"""Derive passive Director packets from immutable175037 observations; no IO."""
import copy
from datetime import datetime,timezone
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.world_state import WorldBuilder
from wows_autopilot.static_map_dimensions import load_default_static_maps
from wows_autopilot.control_rollout import MotionParameters
from wows_autopilot.motion_observer import MotionObserver
from wows_autopilot.foundation_replay_bridge import FoundationReplayBridge

CAPTURE='director-training-20261205T175037Z'


def derive(frames,public_map):
    packets=[]
    class Recorder:
        def request(self,packet):
            frozen=copy.deepcopy(packet);frozen['publicMap']=copy.deepcopy(public_map)
            frozen['map']['calibrationId']=public_map['calibrationId'];packets.append(frozen)
            # This inert placeholder preserves recorded controls. It does not
            # acknowledge any hypothetical navigation key or simulate motion.
            tactical=packet['commitment'] or {'target':None,'side':1,'mode':'heading','heading':packet['own']['h'],'gear':packet['own']['gear']}
            return {'status':'planning_proposal','tactical':tactical,
                'execution':{'fireTarget':tactical['target'],'steeringProposal':{'gear':packet['own']['gear'],'rudder':packet['applied']['rudder']}}}
        def close(self):pass
    bridge=FoundationReplayBridge(ROOT,interval=1.)
    bridge.worker.close();bridge.worker=Recorder()
    builder=WorldBuilder(static_maps=load_default_static_maps())
    parameters=MotionParameters(**json.loads((ROOT/'output/live-motion-profile.json').read_text())['parameters'])
    observer=MotionObserver(parameters,public_map['widthKm'],public_map['heightKm'])
    for frame in frames:
        world=builder.build(frame,datetime.fromisoformat(frame['utc']).replace(tzinfo=timezone.utc))
        motion,current=observer.update(world)
        bridge.observe(world,frame,motion,current,{},(18,18),None)
    bridge.close();return packets


def main():
    folder=ROOT/'evidence/telemetry/trials'/CAPTURE
    frames=[json.loads(line) for line in (folder/'probe-journal-full.jsonl').read_text(encoding='utf8').splitlines()]
    public_map=json.loads((folder/'director-ocean-public-map.json').read_text())
    result={'capture':CAPTURE,'native_inputs':0,'source_positions_and_controls_remain_recorded':True,
        'from_battle_start':derive(frames,public_map),'from_actual_handoff':derive([f for f in frames if f['sequence']>=42],public_map)}
    output=ROOT/'output/opening-departure';output.mkdir(exist_ok=True)
    (output/'recorded-packets.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf8')
    print(json.dumps({'packets_from_start':len(result['from_battle_start']),'packets_from_handoff':len(result['from_actual_handoff']),'native_inputs':0}))


if __name__=='__main__':main()
