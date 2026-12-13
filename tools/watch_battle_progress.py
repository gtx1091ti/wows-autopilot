"""Read-only bounded status/event observer. Never owns or restarts game input."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import time

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('capture')
    parser.add_argument('--seconds', type=int, default=1800)
    args = parser.parse_args()
    folder = (ROOT/'evidence/telemetry/trials'/args.capture).resolve()
    if folder.parent != (ROOT/'evidence/telemetry/trials').resolve():
        raise ValueError('capture must be one local battle folder')
    offset = 0; shots = 0; release = None; last_shot = None
    deadline = time.monotonic()+min(2100, max(1, args.seconds))
    while time.monotonic() < deadline:
        events = folder/'director-training.jsonl'
        if events.is_file():
            with events.open('rb') as stream:
                stream.seek(offset)
                while raw := stream.readline():
                    if not raw.endswith(b'\n'): break
                    offset = stream.tell()
                    event = json.loads(raw)
                    if event.get('kind') == 'shot_input':
                        shots += 1; last_shot = event.get('input_game_clock')
                    if event.get('kind') == 'release_check':
                        release = {k:event.get(k) for k in ('at','conditions','weapon_release_authorized')}
        status = json.loads((ROOT/'output/live-battle-status.json').read_text(encoding='utf8'))
        if status.get('capture_id') == args.capture:
            observed = status.get('observed') or {}; line = status.get('engagement_line') or {}
            current_time = datetime.now(timezone.utc)
            row = {'frame':status.get('source_frame'), 'clock':status.get('game_clock'),
                'state':status.get('state'), 'age_s':round((current_time-datetime.fromisoformat(status['updated_utc'])).total_seconds(),1),
                'hp':status.get('own_hp'), 'speed':round(observed.get('speed_knots') or 0,1),
                'heading':round(observed.get('heading_deg') or 0,1), 'gear':observed.get('gear'),
                'desired_gear':(status.get('tactic') or {}).get('desired_gear'),
                'goal':line.get('goal'), 'mode':status.get('strategy'),
                'target':status.get('target_name'), 'range':status.get('target_range_km'),
                'shots':shots, 'last_shot':last_shot,
                'last_release_check':release, 'handoff':status.get('input_handoff'),
                'progress':line.get('progress'), 'completion':status.get('completion')}
            print(json.dumps(row, ensure_ascii=True), flush=True)
            if status.get('state') == 'ended': break
        time.sleep(15)


if __name__ == '__main__':
    main()
