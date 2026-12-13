"""One supervised X press with fresh training telemetry and before/after evidence."""
import json,sys,time
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.windows_input import BoundedInput,Win32Backend,WindowBinding
from wows_autopilot.world_state import component_rows
from wows_autopilot.weapon_ui import decode_main_ui
SOURCE=Path('D:/Games/World_of_Warships/bin/13699633/res_mods/PnFMods/TelemetryProbe')

def read(path):return json.loads(path.read_text(encoding='utf-8'))

def main():
    plan=read(ROOT/'output/fire-control-live-trial-plan.json');identity=plan['capture_id']
    schema=read(ROOT/'assets/ui/13699633/weapon-ui-schema.json')
    def fresh():
        if (SOURCE/'pause.json').exists():raise ValueError('probe paused')
        path=SOURCE/'snapshot.json'
        if not 0<=time.time()-path.stat().st_mtime<2:raise ValueError('stale snapshot')
        frame=read(path)
        if (frame.get('probe_sampling',{}).get('capture_limits') or {}).get('id')!=identity:raise ValueError('wrong trial')
        info=component_rows(frame,'battleInfo')
        own=frame.get('own_ship') or {}
        if len(info)!=1 or info[0].get('battleType')!='TrainingBattle' or not frame.get('battle_started'):raise ValueError('not training')
        if own.get('parameter_binding',{}).get('parameter_id')!=4074714928:raise ValueError('wrong ship')
        if str(frame.get('game_version','')).split(',')[-1]!='13699633':raise ValueError('wrong build')
        camera=component_rows(frame,'camera');weapon=component_rows(frame,'selfVehicle')
        if len(camera)!=1 or camera[0].get('observing') or camera[0].get('isTactical'):raise ValueError('wrong camera')
        if len(weapon)!=1 or weapon[0].get('selectedWeapon')!=0:raise ValueError('main guns not selected')
        enemies=[s['uiId'] for s in frame['visible_ships'] if s.get('alive') and s.get('teamId')!=own.get('teamId')]
        if len(enemies)!=1:raise ValueError('requires exactly one visible hostile')
        return frame,enemies[0]
    before,target=fresh();before_ids=decode_main_ui(before,schema)['main_lock_candidate_ids']
    if before_ids not in ([],[target]):raise ValueError('ambiguous prior lock')
    action={'kind':'main_lock_toggle','key':'X','modifiers':[],
        'source':'supervised native SendInput; tools/trial_main_lock_once.py',
        'context':before['session']+'/'+str(before['battle_serial']),
        'before_sequence':before['sequence'],'after_sequence':None,
        'expected_after_target_id':None if before_ids else target,'wall_time':time.time(),
        'before_candidate_ids':before_ids}
    directory=ROOT/'evidence/telemetry/trials'/identity
    path=directory/'actions.json';actions=read(path) if path.exists() else []
    try:
        io=BoundedInput(Win32Backend(WindowBinding(**read(ROOT/'evidence/live-window.json'))))
        io.key_pulse('x',.06);action['input_inserted']=True
        deadline=time.monotonic()+3
        while time.monotonic()<deadline:
            time.sleep(.2)
            after,_=fresh()
            if (after['session'],after['battle_serial'])!=(before['session'],before['battle_serial']):raise ValueError('context changed')
            if after['sequence']>=before['sequence']+2:
                action.update(after_sequence=after['sequence'],after_candidate_ids=decode_main_ui(after,schema)['main_lock_candidate_ids'])
                break
    finally:
        actions.append(action);path.write_text(json.dumps(actions,indent=2),encoding='utf-8');print(json.dumps(action))

if __name__=='__main__':main()
