"""No-input regression against raw projections and previously executed shots.

Historical clocks are replayed explicitly. This is not a live freshness test.
"""
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from math import hypot
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from wows_autopilot.aim_feedback import FeedbackConfig, extract_query
from wows_autopilot.coarse_aim_points import ShipDimensions
from wows_autopilot.structured_main_aim import StructuredMainAim, StructuredAimModel
from wows_autopilot.structured_target_motion import StructuredTargetMotion
from wows_autopilot.structured_lead import relative_lead, place_relative_lead
from wows_autopilot.projection_geometry import reconstruct_target, project_native_point
from wows_autopilot.weapon_coordinator import WeaponCoordinator
from wows_autopilot.weapon_orders import Target, Opportunity
from wows_autopilot.main_lock_decoder import load_reviewed_main_lock
from wows_autopilot.ranging_semantics import load_reviewed_ranging
from wows_autopilot.propulsion import PropulsionParameters
from wows_autopilot.world_state import WorldBuilder


def read(path):
    return json.loads(path.read_text(encoding='utf-8'))


def lines(path):
    return [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines()]


def worlds(folder):
    builder = WorldBuilder()
    return {f['sequence']: (f, builder.build(f, datetime.fromisoformat(f['utc']).replace(tzinfo=timezone.utc)))
            for f in lines(folder/'frames.jsonl')}


def model(name):
    ship = read(ROOT/'assets/parameters/13699633'/(name+'.json'))
    raw = ship['raw_ship']
    dims = ShipDimensions(raw['A_Hull']['size'][0], raw['A_Hull']['deckHeight'], parameter_id=ship['parameter_id'])
    speed = PropulsionParameters.from_components(raw['A_Hull'], raw['A_Engine'], {'speedCoef': 1.05}).max_forward
    return StructuredAimModel(dims, speed)


def main():
    capture = 'moving-aim-20261204T090232975272Z'
    folder = ROOT/'evidence/telemetry/trials'/capture
    records = lines(folder/'focal-live-reference.jsonl')
    history = worlds(folder)
    ship = model('PGSB210_Schlieffen')
    core = StructuredMainAim({ship.dimensions.parameter_id: ship})
    baseline = StructuredTargetMotion(ship.max_speed_knots)
    ranging, decoder = load_reviewed_ranging(ROOT), load_reviewed_main_lock(ROOT)
    coordinator = WeaponCoordinator(FeedbackConfig(10, 2, 1, 1, .2), ranging_semantics=ranging, structured_main=core)
    deltas, ready, warming = [], 0, 0
    for sequence, row in enumerate(records):
        frame, world = history[row['frame']]
        projection = row['projection']
        measurement = reconstruct_target(projection)
        target_id = measurement['target_ui_id']
        target = next(s for s in world.ships if s.entity_id == target_id)
        lock = decoder.observe(frame)
        now = measurement['observed_game_clock']+.005
        reply = {'context': (world.source_session, world.battle_serial, target_id),
                 'decision': {'target_id': target_id}, 'projection': projection, 'projection_tick': sequence}
        op = Opportunity('main', target_id, world.sequence, world.source_session+'/'+str(world.battle_serial),
                         now+1, world.game_clock, 'recorded selected target; historical replay')
        result = coordinator.prepare(world, frame, [Target(target_id, target.kind, target.distance_km, target.hp/target.max_hp)],
            [op], main_lock=lock, now_game=now, main_projection_reply=reply, structured_aim_part='upper_belt')
        baseline.update(measurement, projection['target_reference']['map_position']['yaw'],
                        context=(world.source_session, world.battle_serial), sequence=sequence, native_unit_km=world.native_unit_km)
        state = baseline.estimate(now)
        prepared = result['main_preparation']
        if state is None:
            assert prepared['state'] == 'warming_motion_history'
            warming += 1
            continue
        assert prepared['state'] == 'structured_aim_ready', prepared['state']
        query = extract_query(frame, target_id, lock.target_id, ranging_semantics=ranging)['query']
        lead = relative_lead(state, ship.dimensions, query.flight_time_game_s, native_unit_km=world.native_unit_km)
        expected = project_native_point(measurement, place_relative_lead(measurement, lead, now), now)
        deltas.append(hypot(*(expected[i]-prepared['screen_ui_pixels'][i] for i in (0, 1))))
        assert result['world_aim_request']['target_id'] == target_id
        assert coordinator.motion is None
        ready += 1

    # The following values came from actual mouse/fire execution, not a newly
    # generated expected trajectory. Re-use their frozen offsets and state to
    # verify extraction preserved the numerical solution and final-shot lead.
    shot_capture = 'moving-aim-20261204T102810784949Z'
    shot_folder = ROOT/'evidence/telemetry/trials'/shot_capture
    events = lines(shot_folder/'freshness-2-fire.jsonl')
    history = worlds(shot_folder)
    ship = model('PJSB018_Yamato_1944')
    core = StructuredMainAim({ship.dimensions.parameter_id: ship})
    decoder = load_reviewed_main_lock(ROOT, allow_multi_target=True)
    aim_errors, final_errors = [], []
    last_frame = None
    for event in events:
        if event['kind'] == 'aim':
            frame, world = history[event['frame']]
            lock = decoder.observe(frame)
            core.prepare(world, frame, event['motion']['target_id'], None, lock, None, event['at'], aim_part='superstructure')
            prepared = {'context': (world.source_session, world.battle_serial), 'target_id': event['motion']['target_id'],
                'target_parameter_id': ship.dimensions.parameter_id, 'source_frame': world.sequence,
                'measurement': event['measurement'], 'motion': event['motion'], 'native_unit_km': world.native_unit_km}
            solution = core.project_solution(prepared, event['lead'], event['at'])
            aim_errors.append(hypot(*(solution['error_ui_pixels'][i]-event['error_ui_pixels'][i] for i in (0, 1))))
            last_frame = (frame, world)
        elif event['kind'] == 'final_plan':
            # A final_plan is emitted immediately before its same-epoch aim row.
            matching = next(e for e in events if e['kind'] == 'aim' and e['at'] == event['at'])
            frame, world = history[matching['frame']]
            core.prepare(world, frame, event['motion']['target_id'], None, decoder.observe(frame), None, event['at'], aim_part='superstructure')
            prepared = {'context': (world.source_session, world.battle_serial), 'target_id': event['motion']['target_id'],
                'target_parameter_id': ship.dimensions.parameter_id, 'motion': event['motion'], 'native_unit_km': world.native_unit_km}
            lead = core.make_lead(prepared, event['lead']['flight_time_s'], final=True, aim_part=event['lead']['aim_part'])
            final_errors.append(max(abs(lead['offset_native_world'][i]-event['lead']['offset_native_world'][i]) for i in range(3)))
    assert ready > 300 and len(aim_errors) > 300 and len(final_errors) >= 2
    assert max(deltas+aim_errors+final_errors) < 1e-8
    report = {'mode': 'offline_historical_replay', 'game_inputs_sent': 0,
        'raw_projection_capture': capture, 'coordinator_ready_observations': ready, 'warming_observations': warming,
        'max_equation_regression_ui_pixels': max(deltas), 'recorded_shot_capture': shot_capture,
        'recorded_aims_compared': len(aim_errors), 'max_recorded_aim_difference_ui_pixels': max(aim_errors),
        'recorded_final_plans_compared': len(final_errors), 'max_final_lead_difference_native': max(final_errors),
        'shared_core_sha256': hashlib.sha256((ROOT/'wows_autopilot/structured_main_aim.py').read_bytes()).hexdigest(),
        'limitations': ['Historical replay proves numerical equivalence and coordinator routing, not new live inputs.',
                       'Source field server-update epochs remain unknown.',
                       'Global navigation and continuous main-fire execution arbitration still need integration.']}
    (ROOT/'output/structured-coordinator-replay.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
