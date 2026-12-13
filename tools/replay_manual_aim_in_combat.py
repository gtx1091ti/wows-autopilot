"""Recorded human trial through the composed combat core. No game IO imports."""
import json,sys,hashlib,time
from pathlib import Path
from datetime import datetime,timezone
from types import SimpleNamespace
from collections import Counter
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.combat_loop import CombatLoop
from wows_autopilot.weapon_coordinator import WeaponCoordinator
from wows_autopilot.aim_feedback import FeedbackConfig
from wows_autopilot.main_lock_decoder import load_reviewed_main_lock
from wows_autopilot.ranging_semantics import load_reviewed_ranging


def main():
    source=ROOT/'evidence/telemetry/trials/fire-control-20261203T183929895819Z/frames.jsonl'
    payload=source.read_bytes();frames=[json.loads(line) for line in payload.splitlines() if line]
    schema=json.loads((ROOT/'assets/ui/13699633/weapon-ui-schema.json').read_text())
    weapons=WeaponCoordinator(FeedbackConfig(20,3,2,.5,.1,height_tolerance_native=.05),schema,load_reviewed_main_lock(ROOT),load_reviewed_ranging(ROOT))
    arena={'map':'IDS_SPACES/00_CO_OCEAN','scenario':'ST_Test','build':'13699633','width_km':36.,'height_km':36.}
    controller=CombatLoop(json.loads((ROOT/'output/live-motion-profile.json').read_text()),arena,
        ROOT/'assets/parameters/13699633',SimpleNamespace(width=3840,height=2160),lambda x,n:not 0<x<36 or not 0<n<36,
        weapon_coordinator=weapons)
    rows=[];started=time.monotonic()
    for frame in frames:
        decision=controller.prepare(frame,frame['game_clock'],datetime.fromisoformat(frame['utc']).replace(tzinfo=timezone.utc))
        report=decision['weapon_preparation'];main=report['main_preparation']
        row={'sequence':frame['sequence'],'focus_id':decision['focus_id'],'navigation':decision['navigation']['control'],
             'view_status':decision['view_status'],'view_action':decision['view_action'],
             'weapon_orders':report['orders'],'main_preparation':main,
             'world_aim_request':report['world_aim_request'],'camera_reservation':report['camera_reservation']}
        if report['camera_reservation'] and decision['view_action'] is not None:raise AssertionError('generic view overrides main aim')
        if report['weapon_release_authorized'] or main['weapon_release_authorized']:raise AssertionError('preparation grants firing authority')
        rows.append(row)
    output=ROOT/'output/manual-aim-combat-replay-frames.jsonl'
    output.write_text(''.join(json.dumps(row)+'\n' for row in rows),encoding='utf-8')
    report={'frames':len(rows),'source':str(source),'source_sha256':hashlib.sha256(payload).hexdigest(),
        'source_is_human_operated_training':True,'main_states':dict(Counter(r['main_preparation']['state'] for r in rows)),
        'camera_states':dict(Counter(r['view_status'] for r in rows)),
        'world_aim_requests':sum(r['world_aim_request'] is not None for r in rows),
        'main_camera_reservations':sum(r['camera_reservation'] is not None for r in rows),
        'three_dimensional_preparations':sum(r['main_preparation'].get('geometry_dimensions')==3 for r in rows),
        'horizontal_met_but_height_not_met':sum(r['main_preparation'].get('horizontal_tolerance_met') is True and r['main_preparation'].get('height_tolerance_met') is False for r in rows),
        'height_tolerance_native':.05,'height_tolerance_live_calibrated':False,
        'locked_range_difference_frames_prepared':sum(r['sequence'] in set(range(72,96))|set(range(108,135)) and not r['main_preparation']['missing'] for r in rows),
        'game_inputs_sent':0,'elapsed_seconds':time.monotonic()-started,'records':str(output),
        'actual_shots_verified':False,'unattended_battle_verified':False,
        'limitations':['Navigation outputs were not executed; this is replay, not closed-loop live validation.',
                       'Main aim point requests have no live camera actuator connected.',
                       'Target height/part, obstruction and actual damage remain unverified.']}
    (ROOT/'output/manual-aim-combat-replay.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps(report),flush=True)

if __name__=='__main__':main()
