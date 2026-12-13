"""Pair client-area screenshots with a bounded training capture for HUD inspection."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools.queue_asymmetric_port import read_client
from wows_autopilot.torpedo_hud import torpedo_ui_snapshot
from wows_autopilot.windows_input import Win32Backend, WindowBinding
from wows_autopilot.world_state import component_rows


def read_snapshot(path):
    """The game can be between writes; the next observation tick can retry."""
    try:
        return json.loads(path.read_bytes())
    except (FileNotFoundError, json.JSONDecodeError, UnicodeDecodeError):
        return None


def observation(frame, capture_id, now):
    info = component_rows(frame, 'battleInfo')
    sampling = frame.get('probe_sampling') or {}
    limits = sampling.get('capture_limits') or {}
    if (limits.get('id') != capture_id or not frame.get('battle_started') or len(info) != 1
            or info[0].get('battleType') != 'TrainingBattle' or info[0].get('isReplayPlaying') is not False):
        return None
    stamp = datetime.fromisoformat(frame['utc'])
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    if not -.1 <= (now-stamp).total_seconds() <= 1:
        return None
    own = frame.get('own_ship') or {}
    own_ui = own.get('uiId')
    vehicle_id = (own.get('status') or {}).get('vehicle_id')
    cameras = component_rows(frame, 'camera')
    vehicles = ((frame.get('components') or {}).get('global') or {}).get('selfVehicle') or []
    if (str(frame.get('game_version', '')).split(',')[-1] != '13699633'
            or (own.get('parameter_binding') or {}).get('parameter_id') != 4074714928
            or not own.get('alive') or type(own_ui) is not int or type(vehicle_id) is not int
            or len(vehicles) != 1 or vehicles[0].get('entity_id') != own_ui
            or len(cameras) != 1 or cameras[0].get('observedShipId') != vehicle_id
            or cameras[0].get('observing') is not False):
        return None
    snapshot = torpedo_ui_snapshot(frame, frame['sequence'], None)
    selected = snapshot['selected_weapon']
    visible = (frame.get('components') or {}).get('visible_entities') or {}
    targets = {uid: {key: fields[key] for key in ('target', 'mapPosition', 'distance') if key in fields}
               for uid, fields in visible.items() if isinstance(fields, dict) and fields.get('target')}
    enemies = []
    for ship in frame.get('visible_ships') or []:
        uid = ship.get('uiId')
        if (type(uid) is not int or type(own.get('teamId')) is not int
                or type(ship.get('teamId')) is not int or ship['teamId'] == own['teamId']
                or not ship.get('alive')):
            continue
        binding = ship.get('parameter_binding') or {}
        distance = (visible.get(str(uid), {}).get('distance') or {}).get('distanceToShip')
        enemies.append(dict(ui_id=uid, parameter_id=binding.get('parameter_id'), distance_km=distance))
    return dict(map_name=info[0].get('mapName'), scenario=info[0].get('scenario'), enemies=enemies,
                session=frame['session'], battle_serial=frame['battle_serial'], sequence=frame['sequence'],
                game_clock=frame['game_clock'], utc=frame['utc'], weapon=selected, weapon_controller=snapshot['weapon_controller'],
                launchers=snapshot['launchers'], camera=cameras,
                aim_lock=component_rows(frame,'aimLock'), targets=targets,
                target_reference=(frame.get('point_projection') or {}).get('target_reference'),
                visible_torpedoes=frame.get('visible_torpedoes', []),
                own_shell=(frame['own_ship'].get('fire_control') or {}).get('selected_ammo_ids'))


def paired_image(read, grab, check, previous):
    before = read()
    if not before:
        return None
    identity = tuple(before[k] for k in ('session','battle_serial','sequence'))
    if identity == previous:
        return None
    check()
    start = datetime.now(timezone.utc)
    image = grab()
    end = datetime.now(timezone.utc)
    check()
    after = read()
    if not after or before != after:
        return None
    before.update(grab_start_utc=start.isoformat(), grab_end_utc=end.isoformat())
    return identity, before, image


def schlieffen_active_slot(image):
    """Observed 1080p HUD anchors. Match the long green top edge only."""
    if image.size != (1920, 1080):
        return None
    pixels = image.convert('RGB').load()
    matches = []
    for slot, left in ((2, 769), (3, 875)):
        hits = 0
        for x in range(left, left + 62):
            red, green, blue = pixels[x, 991]
            hits += green > 175 and red < 85 and 70 < blue < green
        if hits >= 54:
            matches.append(slot)
    return matches[0] if len(matches) == 1 else None


class ModeCapture:
    """Keep the latest artillery frame, 94 torpedo frames, and the first return."""
    def __init__(self, target_parameter_id=None):
        self.target_parameter_id = target_parameter_id
        self.before = None
        self.entered = False
        self.returned = False
        self.torpedo_count = 0

    def accept(self, sample):
        _, row, _ = sample
        if self.returned:
            return []
        slot = schlieffen_active_slot(sample[2])
        row['highlighted_slot'] = slot
        controller = row.get('weapon_controller')
        code = controller.get('selectedWeapon') if isinstance(controller, dict) else None
        expected = {2: 0, 3: 2}.get(slot)
        row['controller_matches_highlight'] = (code == expected
            if type(code) is int and expected is not None else None)
        if slot == 2:
            if self.entered:
                self.returned = True
                return [sample]
            self.before = sample
            return []
        if slot != 3:
            return []
        if self.target_parameter_id is not None and not self.entered:
            if not any(e['parameter_id'] == self.target_parameter_id for e in row['enemies']):
                return []
        selected = []
        if not self.entered and self.before is not None:
            selected.append(self.before)
        self.before = None
        self.entered = True
        if self.torpedo_count < 94:
            self.torpedo_count += 1
            selected.append(sample)
        return selected


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('snapshot',type=Path)
    parser.add_argument('capture_id')
    parser.add_argument('output',type=Path)
    parser.add_argument('--seconds',type=float,default=60)
    parser.add_argument('--target-parameter-id',type=int,
                        help='start the torpedo image series when this enemy ship model is visible')
    args = parser.parse_args()
    if not 0 < args.seconds <= 120:
        parser.error('duration must be within 120 seconds')
    binding = WindowBinding(**json.loads((ROOT/'evidence/live-window.json').read_bytes()))
    backend = Win32Backend(binding, stop_on_escape=True)
    backend.assert_target()
    args.output.mkdir(parents=True,exist_ok=False)

    def read():
        frame = read_snapshot(args.snapshot)
        if frame is None:
            return None
        return observation(frame, args.capture_id, datetime.now(timezone.utc))

    previous = None
    capture = ModeCapture(args.target_parameter_id)
    count = 0
    deadline = time.monotonic()+args.seconds
    with (args.output/'pairs.jsonl').open('x',encoding='utf8') as log:
        while not capture.returned and time.monotonic() < deadline:
            result = paired_image(read,lambda: read_client(backend),backend.assert_target,previous)
            if result:
                identity,row,image = result
                if previous and identity[:2] != previous[:2]:
                    break
                previous = identity
                for _, row, image in capture.accept(result):
                    file = args.output/('frame-%06d.png' % row['sequence'])
                    image.save(file)
                    row['image'] = file.name
                    print(json.dumps(row,ensure_ascii=False),file=log,flush=True)
                    count += 1
            time.sleep(.05)
    print(json.dumps(dict(pairs=count,torpedo_frames=capture.torpedo_count,returned_to_artillery=capture.returned,inputs=0)))
    return 0 if count else 1


if __name__ == '__main__':
    sys.exit(main())
