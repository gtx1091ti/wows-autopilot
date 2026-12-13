"""Supervised short quarter-speed calibration in the observed North spawn water."""
import json,sys,time
from datetime import datetime,timezone
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.windows_input import BoundedInput,Win32Backend,WindowBinding
from wows_autopilot.map_scale import MapScaleEstimator
SOURCE=Path('D:/Games/World_of_Warships/bin/13699633/res_mods/PnFMods/TelemetryProbe/snapshot.json')
def read():
    for i in range(5):
        try:d=json.loads(SOURCE.read_text());break
        except json.JSONDecodeError:
            if i==4:raise
            time.sleep(.05)
    age=(datetime.now(timezone.utc)-datetime.fromisoformat(d['utc']).replace(tzinfo=timezone.utc)).total_seconds()
    if not 0<=age<2 or not d['battle_started']:raise RuntimeError('stale or inactive battle')
    return d
def sample(d):
    own=d['own_ship'];entity=d['components']['visible_entities'][str(own['uiId'])]
    info=d['components']['global']['battleInfo'][0]['data']
    cruise=next(v['data'] for v in d['components']['global']['cruise'] if v['data']['type']==0)
    return dict(session=d['session'],battle=d['battle_serial'],sequence=d['sequence'],utc=d['utc'],
                map=info['mapName'],mode=info['battleType'],scenario=info['scenario'],position=own['position'],
                map_position=entity['mapPosition']['position'],unit_m=d['world_units'].get('native_unit_meters'),
                telegraph=cruise['state'],speed_knots=cruise['value'])
initial=sample(read())
if initial['map']!='IDS_SPACES/15_NE_NORTH' or initial['mode']!='TrainingBattle' or initial['telegraph']!=0:
    raise RuntimeError('requires stopped North training spawn')
if abs(initial['position']['x'])>10 or not 480<initial['position']['z']<520:
    raise RuntimeError('not the visually inspected open-water spawn')
io=BoundedInput(Win32Backend(WindowBinding(**json.loads((ROOT/'evidence/live-window.json').read_text()))))
samples=[initial]
try:
    io.key_pulse('w')
    until=time.monotonic()+40
    while time.monotonic()<until:
        io.check()
        current=sample(read())
        if (current['session'],current['battle'],current['map'])!=(initial['session'],initial['battle'],initial['map']):
            raise RuntimeError('battle context changed')
        if current['telegraph'] not in (0,1):raise RuntimeError('unexpected throttle change')
        if current['sequence']!=samples[-1]['sequence']:samples.append(current)
        time.sleep(.5)
finally:
    latest=sample(read())
    if latest['telegraph']==1:io.key_pulse('s')
    (ROOT/'evidence/telemetry/north-motion-samples.json').write_text(json.dumps(samples,indent=2))
estimator=MapScaleEstimator()
for s in samples:
    dx=s['map_position']['x']-initial['map_position']['x'];dy=s['map_position']['y']-initial['map_position']['y']
    x=s['position']['x']-initial['position']['x'];z=s['position']['z']-initial['position']['z']
    if s['unit_m'] is None:continue
    distance=(x*x+z*z)**.5*s['unit_m']/1000
    estimator.add((s['map'],s['scenario']),s['sequence'],dx,dy,distance)
result=estimator.solve(confirmed_square=True)
report={'source':'live own-motion and native distance API','calibration':result,'sample_count':len(samples),
        'square_assumption':'runtime mapBorder ratio=1; independent width still pending',
        'height_units_verified':False,'terrain_collision_verified':False}
(ROOT/'output/north-live-map-scale.json').write_text(json.dumps(report,indent=2))
print(json.dumps(report,indent=2))
