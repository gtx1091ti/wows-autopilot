"""Exercise the prepared interface trial with fake APIs in temporary files only."""
import hashlib,json,sys,tempfile
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'tests'))
from test_telemetry_probe import TelemetryProbeTests


class Ship:
    def __init__(self,identity,team):
        self.uiId=identity;self.teamId=team;self.reads=0
        self.engineDir=1;self.enginePower=10;self.ruddersAngle=0.;self.isOnForsage=False
    def isAlive(self):return True
    def getPosition(self):return None
    @property
    def serverSpeedRaw(self):
        self.reads+=1
        return 170


def main():
    fields_path=ROOT/'output/direct-motion-interface-trial-fields.json'
    fields=json.loads(fields_path.read_text())
    limits=fields['capture_limits']
    if (limits['wall_seconds'],limits['samples'],limits['start_when'])!=(30,60,'visible_enemy'):
        raise ValueError('proposal no longer matches the reviewed 30-second/60-frame scope')
    if (fields.get('inspect_ship_motion') is not True or fields.get('enable_fast_projection') is not False or
        fields.get('enable_projection_queries') is not False):raise ValueError('unexpected probe scope')
    source=ROOT/'sandbox/TelemetryProbe/Main.py';results=[]
    for paused in (False,True):
        clock=[0.];own=Ship(1,0);enemy=Ship(2,1)
        battle=NS(isBattleStarted=lambda:True,getSelfPlayerShip=lambda:own,getAllShips=lambda:[own,enemy])
        with tempfile.TemporaryDirectory() as directory,patch('time.monotonic',lambda:clock[0]):
            folder=Path(directory);(folder/'fields.json').write_text(json.dumps(fields))
            if paused:(folder/'pause.json').write_text('{}')
            scope=TelemetryProbeTests().load(directory,battle)
            scope['utils'].getTimeFromGameStart=lambda:100+clock[0]
            for sample in range(1,65):
                clock[0]=sample*.5;scope['tick']()
            status=json.loads((folder/'paused-status.json').read_text())
            expected=0 if paused else 60
            assert scope['CAPTURE_SAMPLES'][0]==expected,(scope['CAPTURE_SAMPLES'][0],status)
            assert not scope['ALIVE'][0]
            assert own.reads==enemy.reads==(0 if paused else 12)
            assert not (folder/'projection-snapshot.json').exists()
            results.append({'started_paused':paused,'frames':expected,'own_scalar_reads':own.reads,
                'enemy_scalar_reads':enemy.reads,'sampling_active_at_end':False,'stop_reason':status.get('reason')})
    report={'passed':True,'source_sha256':hashlib.sha256(source.read_bytes()).hexdigest(),
        'fields_sha256':hashlib.sha256(fields_path.read_bytes()).hexdigest(),'cases':results,
        'fake_api_and_clock_only':True,'installed_client_modified':False,'game_inputs_sent':0}
    (ROOT/'output/direct-motion-interface-trial-validation.json').write_text(json.dumps(report,indent=2))
    print(json.dumps(report,indent=2))


if __name__=='__main__':main()
