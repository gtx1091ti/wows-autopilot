"""Supervised bounded quarter-speed rudder step test in inspected North spawn water."""
import json,sys,time
from pathlib import Path
from datetime import datetime,timezone
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.windows_input import BoundedInput,Win32Backend,WindowBinding
SOURCE=Path('D:/Games/World_of_Warships/bin/13699633/res_mods/PnFMods/TelemetryProbe/snapshot.json')
def read():
    for attempt in range(5):
        try:d=json.loads(SOURCE.read_text());break
        except json.JSONDecodeError:time.sleep(.05)
    age=(datetime.now(timezone.utc)-datetime.fromisoformat(d['utc']).replace(tzinfo=timezone.utc)).total_seconds()
    if not 0<=age<2 or not d['battle_started']:raise RuntimeError('inactive or stale telemetry')
    own=d['own_ship'];entity=d['components']['visible_entities'][str(own['uiId'])]
    cruise={v['data']['type']:v['data'] for v in d['components']['global']['cruise']}
    info=d['components']['global']['battleInfo'][0]['data']
    return dict(session=d['session'],battle=d['battle_serial'],sequence=d['sequence'],utc=d['utc'],
                game_clock=d['game_clock'],map=info['mapName'],mode=info['battleType'],
                position=own['position'],map_xy=entity['mapPosition']['position'],yaw=entity['mapPosition']['yaw'],
                speed=cruise[0]['value'],telegraph=cruise[0]['state'],rudder=cruise[1]['value'],rudder_command=cruise[1]['state'])
initial=read()
if initial['map']!='IDS_SPACES/15_NE_NORTH' or initial['mode']!='TrainingBattle' or initial['telegraph']!=0 or initial['speed']>.05 or initial['rudder_command']!=0:
    raise RuntimeError('requires stopped neutral-rudder North training ship')
if not .49<initial['map_xy']['x']<.51 or not .18<initial['map_xy']['y']<.24:
    raise RuntimeError('not in inspected calibration water')
backend=Win32Backend(WindowBinding(**json.loads((ROOT/'evidence/live-window.json').read_text())))
io=BoundedInput(backend);samples=[];actions=[]
def action(key):
    io.key_pulse(key);actions.append({'key':key,'time_utc':datetime.now(timezone.utc).isoformat()})
try:
    action('w');start=time.monotonic();turned=centered=stopped=False
    while time.monotonic()-start<48:
        io.check();s=read();elapsed=time.monotonic()-start
        if (s['session'],s['battle'])!=(initial['session'],initial['battle']):raise RuntimeError('context changed')
        if not .46<s['map_xy']['x']<.56 or not .18<s['map_xy']['y']<.26:raise RuntimeError('leaving inspected water')
        if not samples or s['sequence']!=samples[-1]['sequence']:samples.append(s)
        if elapsed>=10 and not turned:action('e');turned=True
        if elapsed>=25 and not centered:action('q');centered=True
        if elapsed>=36 and not stopped:action('s');stopped=True
        time.sleep(.25)
finally:
    latest=read()
    if latest['telegraph']==1:action('s')
    if latest['rudder_command']==1:action('q')
    if latest['rudder_command']==-1:action('e')
    (ROOT/'evidence/telemetry/north-turn-step.json').write_text(json.dumps({'initial':initial,'actions':actions,'samples':samples},indent=2))
print(json.dumps({'samples':len(samples),'actions':actions,'last':samples[-1]},indent=2))
