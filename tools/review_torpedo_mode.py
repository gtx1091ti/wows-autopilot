"""Summarize continuous observed artillery -> torpedo -> artillery transitions."""
import argparse
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from wows_autopilot.torpedo_hud import torpedo_ui_snapshot


def review(frames):
    last = None
    entered = None
    counts = Counter()
    cycles = []
    interrupted = 0
    observed_context = None
    seen_projectiles = set()
    own_appearances = []
    reload_transitions = []
    for frame in frames:
        sequence = frame['sequence']
        clock = frame['game_clock']
        own = frame.get('own_ship') or {}
        identity = (frame.get('session'), frame.get('battle_serial'), own.get('uiId'))
        snap = torpedo_ui_snapshot(frame, sequence, None)
        weapon = snap['selected_weapon'] or {}
        controller = snap.get('weapon_controller') or {}
        code = controller.get('selectedWeapon')
        mode = {0: 'ARTILLERY', 2: 'TORPEDO'}.get(code) if type(code) is int else None
        fire = own.get('fire_control') or {}
        shell = (fire.get('selected_ammo_ids') or {}).get('main')
        shell_type = ((fire.get('ammo_parameters') or {}).get('main') or {}).get('ammoType')
        if type(shell) is not int or shell <= 0:
            shell = None
        counts[mode or 'unknown'] += 1
        continuous = (last and identity == last['identity'] and sequence == last['sequence'] + 1
                      and 0 < clock - last['clock'] <= 1 and frame.get('battle_started')
                      and own.get('alive'))
        if identity != observed_context:
            seen_projectiles.clear()
            observed_context = identity
        for projectile in frame.get('visible_torpedoes') or ():
            key = (projectile.get('uiId'), projectile.get('shotId'))
            if any(type(value) is not int for value in key) or key in seen_projectiles:
                continue
            seen_projectiles.add(key)
            vehicle = (own.get('status') or {}).get('vehicle_id')
            owner_id = projectile.get('ownerId')
            own_vehicle = (type(vehicle) is int and vehicle > 0 and type(owner_id) is int
                           and owner_id == vehicle and type(own.get('teamId')) is int
                           and projectile.get('ownerTeamId') == own['teamId'])
            if continuous and (own_vehicle or projectile.get('own_player_confirmed') is True):
                own_appearances.append(dict(frame=sequence, context=identity,
                                            ui_id=key[0], shot_id=key[1], mode=mode,
                                            attribution='vehicle_id' if own_vehicle else 'player_object'))
        states = {}
        for tube in snap['launchers']:
            entity = tube['entity_id']
            states[entity] = tube['state_name'] if entity not in states else None
        if continuous:
            for entity, state in states.items():
                if state == 'RELOAD' and last['states'].get(entity) == 'READY':
                    reload_transitions.append(dict(frame=sequence, context=identity,
                                                   entity=entity, mode=mode))
        if not continuous or mode is None:
            interrupted += int(entered is not None)
            entered = None
            last = None
        if continuous and last and last['mode'] == 'ARTILLERY' and mode == 'TORPEDO':
            entered = dict(before=last['sequence'], entered=sequence, slot_before=last['slot'],
                           selected_shell_before=last['shell'], shell_type_before=last['shell_type'])
        if entered and mode == 'ARTILLERY':
            before = entered['selected_shell_before']
            cycles.append(dict(entered, returned=sequence, slot_after=weapon.get('ammo'),
                               selected_shell_after=shell, shell_type_after=shell_type,
                               same_selected_shell=before == shell if before is not None and shell is not None else None))
            entered = None
        if frame.get('battle_started') and own.get('alive'):
            last = dict(identity=identity, sequence=sequence, clock=clock, mode=mode, slot=weapon.get('ammo'),
                        shell=shell, shell_type=shell_type, states=states)
    return dict(frames_by_mode=dict(counts), completed_cycles=cycles,
                interrupted_cycles=interrupted, open_cycle=entered,
                newly_visible_confirmed_own=own_appearances, ready_to_reload=reload_transitions)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('frames', type=Path)
    args = parser.parse_args()
    with args.frames.open('rb') as source:
        print(json.dumps(review(json.loads(line) for line in source if line.strip()), ensure_ascii=False))
