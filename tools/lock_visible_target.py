"""One supervised calibration action using only fresh structured telemetry."""
import json
import sys
import time
from datetime import datetime,timezone
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.windows_input import BoundedInput,Win32Backend,WindowBinding

SOURCE=Path('D:/Games/World_of_Warships/bin/13699633/res_mods/PnFMods/TelemetryProbe/snapshot.json')
def read():
    for attempt in range(4):
        try:
            frame=json.loads(SOURCE.read_text())
            age=(datetime.now(timezone.utc)-datetime.fromisoformat(frame['utc']).replace(tzinfo=timezone.utc)).total_seconds()
            if not 0<=age<2 or not frame.get('battle_started'):
                raise RuntimeError('battle telemetry stale or inactive')
            return frame
        except json.JSONDecodeError:
            time.sleep(.05)
    raise RuntimeError('telemetry snapshot unreadable')

before=read()
own=before['own_ship']
targets=[v for v in before['visible_ships'] if v['teamId']!=own['teamId'] and v['alive']]
if len(targets)!=1:
    raise RuntimeError('single-target training calibration required')
target=targets[0];entity_id=str(target['uiId'])
component=before['components']['visible_entities'][entity_id]
screen=component['screenPosition']
if screen['behindCamera']:
    raise RuntimeError('target behind camera')
stage=before['components']['global']['stage'][0]['data']
binding=WindowBinding(**json.loads((ROOT/'evidence/live-window.json').read_text(encoding='utf-8')))
# Observed ship-marker health bar is 25 logical stage pixels above anchor.
point=(round(screen['position']['x']*binding.width/stage['width']),
       round((screen['position']['y']-25)*binding.height/stage['height']))
io=BoundedInput(Win32Backend(binding))
io.click(point,ctrl=True)
confirmed=False
after=before
for _ in range(15):
    time.sleep(.1)
    after=read()
    if after.get('session')!=before.get('session') or after.get('battle_serial')!=before.get('battle_serial'):
        raise RuntimeError('battle changed during action')
    state=after['components']['visible_entities'].get(entity_id,{}).get('target',{})
    if after['sequence']>before['sequence'] and state.get('atbaPriorityTarget') is True:
        confirmed=True;break
report={'input':'Ctrl-click','point_client_pixels':point,'target_ui_id':target['uiId'],
        'source':'structured visible ship and screenPosition',
        'sequence_before':before['sequence'],'sequence_after':after['sequence'],
        'priority_before':component['target'].get('atbaPriorityTarget'),
        'priority_after':after['components']['visible_entities'].get(entity_id,{}).get('target',{}).get('atbaPriorityTarget'),
        'confirmed':confirmed,'ocr_calls':0,'model_target_selection_calls':0}
(ROOT/'evidence/telemetry/structured-lock-validation.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
print(json.dumps(report,indent=2))
raise SystemExit(0 if confirmed else 1)
