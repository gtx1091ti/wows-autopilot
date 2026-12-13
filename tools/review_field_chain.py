"""Re-evaluate an archived approach with the candidate decision worker and Python execution check."""
from datetime import datetime,timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import json,sys
ROOT=Path(__file__).resolve().parents[1]
STAGE=ROOT/'output/wp-plans/C1-field-candidate'
sys.path.insert(0,str(STAGE))
from tools.run_shore_measurement import ShoreMeasurement
from tools.rehearse_formal_shore import SimulatedInput
from wows_autopilot.static_map_dimensions import load_default_static_maps
from wows_autopilot.world_state import WorldBuilder
from wows_autopilot.control_rollout import Controls

def run(cap):
    folder=ROOT/'evidence/telemetry/trials'/cap;plan=json.loads((folder/'plan.json').read_bytes())
    summary=json.loads((folder/'shore_contact-summary.json').read_bytes());confirm=summary['contact']['sequence']
    plan['offline_field_candidate']=True
    builder=WorldBuilder(static_maps=load_default_static_maps());io=SimulatedInput()
    pilot=None;rows=[]
    with TemporaryDirectory() as scratch:
        try:
            with (folder/'probe-journal-full.jsonl').open(encoding='utf8') as fp:
                for f in map(json.loads,fp):
                    utc=datetime.fromisoformat(f['utc']).replace(tzinfo=timezone.utc);w=builder.build(f,utc)
                    io.now=w.game_clock
                    if pilot is None:
                        subject=ShoreMeasurement(plan,Path(scratch),w,f,SimpleNamespace(width=1920,height=1080),io,clock=lambda:io.now)
                        pilot=subject.pilot
                    state=pilot.observe(w)
                    if 2<w.sequence<confirm-6:continue
                    provider=pilot.provider
                    provider.shore_contact_observation=(w.source_session,w.battle_serial,w.sequence) if w.sequence==confirm else None
                    decision=pilot.loop.prepare(f,io.now,utc,planning_only=True,motion_sample=pilot.sample)
                    nav=decision['navigation'];d=decision['foundation']['proposal'];receipt=d['strategy'].get('terrainModel')
                    guard=d['strategy'].get('navigationGuard') or {}
                    proof=pilot.loop.navigation_validator(w,f,state,Controls(**nav['control']),[],w.game_clock,
                                                         confirmed_contact=bool(nav.get('shore_release')))
                    rows.append(dict(seq=w.sequence,source=receipt,guard=guard.get('reason'),
                        allowed=proof['allowed'],hazards=sorted({z['kind'] for z in proof['hazards']}),desired=nav['control'],
                        branches=[b.get('terrain_sources') for b in proof.get('trajectories',())],
                        occupied=len(guard.get('inheritedShoreEdges',[])),fallback_reason=provider.field_binding.reason))
        finally:
            if pilot:pilot.close()
    return rows
if __name__=='__main__':
    out=run('wp6-s4-shards-20261207T074205Z')
    print([(x['seq'],x['source']['source'],x['guard'],x['allowed'],x['fallback_reason']) for x in out if x['seq'] in (1,840,841,942)])
    (ROOT/'output/wp-reports/C1-field-S4-dual-review.json').write_text(json.dumps(out,indent=2))
