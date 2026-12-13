import json
import sys
import time
from datetime import datetime,timezone
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.ship_catalog import ShipCatalog
source=Path('D:/Games/World_of_Warships/bin/13699633/res_mods/PnFMods/TelemetryProbe/snapshot.json')
for attempt in range(5):
    try:
        frame=json.loads(source.read_text())
        break
    except json.JSONDecodeError:
        if attempt==4:raise
        time.sleep(.05)
age=(datetime.now(timezone.utc)-datetime.fromisoformat(frame['utc']).replace(tzinfo=timezone.utc)).total_seconds()
if not 0<=age<2 or not frame.get('battle_started'):raise RuntimeError('fresh active battle required')
catalog=ShipCatalog(ROOT/'assets/parameters/13699633')
visible=catalog.attach(frame);roster=catalog.roster(frame)
report={'source_session':frame['session'],'sequence':frame['sequence'],'utc':frame['utc'],
        'visible_entity_bindings':visible,'public_roster':roster,
        'own_binding_verified':any(v['ui_id']==frame['own_ship']['uiId'] and v['static'] for v in visible),
        'roster_binding_verified':bool(roster) and len(roster)==len(frame.get('roster_parameters',[])),
        'roster_contains_positions':False,'tactical_integration_complete':False}
(ROOT/'evidence/telemetry/live-catalog-validation.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps(report,ensure_ascii=False,indent=2))
