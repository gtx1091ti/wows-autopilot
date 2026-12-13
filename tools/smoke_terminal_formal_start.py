"""Submit an explicit parking destination to the real decision bridge using a simulated input sink."""
import json
import sys
from datetime import datetime,timezone
from pathlib import Path
from types import SimpleNamespace
from tempfile import TemporaryDirectory
ROOT=Path(__file__).resolve().parents[1]
STAGE=ROOT/'output/wp-plans/WP3-terminal-implementation'
sys.path.insert(0,str(STAGE))
from tools.run_shore_measurement import ShoreMeasurement
from tools.rehearse_formal_shore import SimulatedInput
from wows_autopilot.static_map_dimensions import load_default_static_maps
from wows_autopilot.world_state import WorldBuilder

def main():
    cap=ROOT/'evidence/telemetry/trials/wp6-s2-shards-20261207T064810Z'
    plan=json.loads((cap/'plan.json').read_bytes())
    builder=WorldBuilder(static_maps=load_default_static_maps());io=SimulatedInput();trial=None;out=[]
    with TemporaryDirectory() as tmp:
        try:
            with (cap/'probe-journal-full.jsonl').open(encoding='utf8') as fp:
                for f in map(json.loads,fp):
                    if f['sequence']>10:break
                    utc=datetime.fromisoformat(f['utc']).replace(tzinfo=timezone.utc);world=builder.build(f,utc)
                    io.now=f['game_clock']
                    if trial is None:
                        trial=ShoreMeasurement(plan,Path(tmp),world,f,SimpleNamespace(width=1920,height=1080),io,clock=lambda:io.now)
                        trial.pilot.provider.set_terminal_destination(dict(x=-3,n=-5,arrival='stop'))
                    pilot=trial.pilot;pilot.observe(world)
                    pilot.gate.observe(world,f,world.game_clock,io.now)
                    d=pilot.loop.prepare(f,io.now,utc,planning_only=True,motion_sample=pilot.sample)
                    prop=d['foundation']['proposal'];s=prop['strategy']
                    out.append(dict(seq=f['sequence'],destination=s['destination'],arrival=s.get('terminalArrival'),
                                    controls=d['navigation']['control'],guard=(s.get('navigationGuard') or {}).get('reason')))
        finally:
            if trial:trial.pilot.close()
    print(out[:2],out[-1])
    (ROOT/'output/wp-reports/WP3-terminal-formal-start.json').write_text(json.dumps(out,indent=2))
if __name__=='__main__':main()
