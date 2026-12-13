"""Recorded global proposals through the actual preparation/arbitration interfaces.

This process never constructs an OS input backend. Recorded frames are immutable;
their future movement/camera/health cannot acknowledge actions previewed here.
Separate synthetic lanes demonstrate acknowledgment and dispatch mechanics.
"""
from collections import Counter
import copy
from dataclasses import asdict, replace
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sys
from types import SimpleNamespace as NS

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8')

from wows_autopilot.aim_feedback import FeedbackConfig
from wows_autopilot.combat_loop import CombatLoop
from wows_autopilot.control_feedback import ControlFeedback
from wows_autopilot.control_rollout import Controls
from wows_autopilot.foundation_replay_bridge import FoundationReplayBridge
from wows_autopilot.main_lock_decoder import load_reviewed_main_lock
from wows_autopilot.ranging_semantics import load_reviewed_ranging
from wows_autopilot.weapon_coordinator import WeaponCoordinator
from wows_autopilot.weapon_preparation_inputs import observed_preparation_inputs
from wows_autopilot.world_state import component_rows
from wows_autopilot.structured_main_aim import StructuredMainAim, StructuredAimModel
from wows_autopilot.coarse_aim_points import ShipDimensions


CASES = {
    'three-class': 'evidence/telemetry/trials/moving-aim-20261204T122043193916Z/frames.jsonl',
    'moving-multitarget': 'evidence/telemetry/trials/moving-aim-20261204T112732827431Z/frames.jsonl',
}
CONTRACT_SOURCES = (
    'wows_autopilot/combat_loop.py', 'wows_autopilot/recording_execution.py',
    'wows_autopilot/control_feedback.py', 'wows_autopilot/battle_support.py',
    'wows_autopilot/weapon_coordinator.py', 'wows_autopilot/weapon_preparation_inputs.py',
    'wows_autopilot/structured_main_aim.py', 'wows_autopilot/main_weapon_executor.py',
    'wows_autopilot/windows_input.py', 'wows_autopilot/foundation_replay_bridge.py',
    'wows_autopilot/decision_foundation.js', 'wows_autopilot/sustained_tactics.js',
    'tools/replay_execution_contract.py',
)


def source_hashes():
    return {path: hashlib.sha256((ROOT/path).read_bytes()).hexdigest() for path in CONTRACT_SOURCES}


class RecordingIO:
    """In-memory sink. It has no operating-system imports or backend reference."""
    def __init__(self):
        self.events = []

    def record_preview(self, action, sequence, now):
        if action is not None:
            self.events.append({'kind': 'action_preview', 'sequence': sequence, 'at': now,
                                'action': action, 'submitted': False})

    def check(self):
        return None

    def key_pulse(self, key):
        self.events.append({'kind': 'synthetic_key', 'key': key})

    def click(self, position=None, **kwargs):
        before = kwargs.get('before_press')
        if before is not None:
            before()
        self.events.append({'kind': 'synthetic_click', 'position': position,
                            'ctrl': bool(kwargs.get('ctrl'))})

    def aim_step(self, dx, dy):
        self.events.append({'kind': 'synthetic_aim', 'delta': [dx, dy]})


def read_json(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def recorded_lane(name, relative, *, frame_limit=None):
    source = ROOT / relative
    payload = source.read_bytes()
    frames = [json.loads(line) for line in payload.splitlines() if line]
    frames = [frame for frame in frames if frame.get('battle_started')]
    source_frame_count = len(frames)
    if frame_limit is not None:
        frames = frames[:frame_limit]
    schema = read_json(ROOT / 'assets/ui/13699633/weapon-ui-schema.json')
    models = []
    for ship in read_json(ROOT/'output/tactical-ship-catalog.json')['ships'].values():
        parameter = read_json(ROOT/'assets/parameters/13699633'/(ship['name']+'.json'))
        hulls = [value for key, value in parameter['raw_ship'].items()
                 if key.endswith('_Hull') and isinstance(value, dict) and 'size' in value and 'deckHeight' in value]
        if len(hulls) != 1:
            raise ValueError('unambiguous observed ship hull model required')
        dims = ShipDimensions(hulls[0]['size'][0], hulls[0]['deckHeight'], parameter_id=parameter['parameter_id'])
        models.append(StructuredAimModel(dims, max(45., ship['base_speed_knots']*1.2)))
    core = StructuredMainAim({m.dimensions.parameter_id: m for m in models}, max_engagement_range_km=16)
    decoder, ranging = load_reviewed_main_lock(ROOT, allow_multi_target=True), load_reviewed_ranging(ROOT)
    weapons = WeaponCoordinator(FeedbackConfig(10, 2, 1, 1, .2), schema, decoder, ranging,
                               structured_main=core)
    # Retain the real legacy coarse feedback path only as a separate diagnostic.
    # Its 0.05 native-height tolerance is an existing declared replay assumption,
    # not a freshly validated hull/armor tolerance or shooting permission.
    legacy = WeaponCoordinator(FeedbackConfig(20, 3, 2, .5, .1, height_tolerance_native=.05),
                               schema, decoder, ranging)
    info = component_rows(frames[0], 'battleInfo')[0]
    arena = {'map': info['mapName'], 'scenario': info['scenario'], 'build': '13699633',
             'width_km': 36., 'height_km': 36.}
    provider = FoundationReplayBridge(ROOT)
    controller = CombatLoop(read_json(ROOT / 'output/live-motion-profile.json'), arena,
        ROOT / 'assets/parameters/13699633', NS(width=3840, height=2160),
        lambda x, n: not 0 < x < 36 or not 0 < n < 36,
        weapon_coordinator=weapons, decision_provider=provider)
    io = RecordingIO()
    rows, states, missing, actions = [], Counter(), Counter(), Counter()
    legacy_states = Counter()
    failures = []
    try:
        for frame in frames:
            utc = datetime.fromisoformat(frame['utc']).replace(tzinfo=timezone.utc)
            now = frame['game_clock']
            decision = controller.prepare(frame, now, utc, planning_only=True)
            if decision['state'] == 'dead':
                break
            world = decision['world']
            assessment = controller.tactics.assess(world, frame)
            targets, opportunities = observed_preparation_inputs(world, frame, assessment,
                decision['focus_id'], schema)
            prepared = weapons.prepare(world, frame, targets, opportunities, now_game=now,
                secondary_range=controller.support.secondary_range,
                main_target_override=decision['focus_id'])
            orders = {order['weapon']: order for order in prepared['orders']}
            main = prepared['main_preparation']
            coarse = legacy.prepare(world, frame, targets, opportunities, now_game=now,
                secondary_range=controller.support.secondary_range,
                main_target_override=decision['focus_id'])['main_preparation']
            assert orders['main']['target_id'] == decision['focus_id']
            assert main['target_id'] == decision['focus_id']
            assert prepared['input_sent'] is False and prepared['weapon_release_authorized'] is False
            assert all(order['weapon_release_authorized'] is False for order in prepared['orders'])
            # Use the real arbiter's passive interface. Never detach the provider
            # or call execute() to make a historical decision appear executable.
            decision['weapon_preparation'] = prepared
            pending_before = controller.feedback.pending
            consumed_before = controller.executed_frame
            preview = controller.preview_execution(decision, now)
            assert controller.feedback.pending == pending_before
            assert controller.executed_frame == consumed_before
            assert preview['execute'] is False
            action = preview['action']
            io.record_preview(action, world.sequence, now)
            if action:
                actions[action['kind']] += 1
            states[main['state']] += 1
            missing.update(main.get('missing', []))
            missing.update(coarse.get('missing', []))
            legacy_states[coarse['state']] += 1
            lock = weapons.main_lock_decoder.observe(frame)
            rows.append({'sequence': world.sequence, 't': now-frames[0]['game_clock'],
                'global_target': decision['focus_id'], 'main_order_target': orders['main']['target_id'],
                'secondary_target': orders['secondary']['target_id'],
                'recorded_lock_target': lock.target_id if lock else None,
                'main_preparation_state': main['state'], 'missing': main.get('missing', []),
                'projection_requested': prepared.get('projection_decision') is not None,
                'legacy_coarse_state': coarse['state'], 'legacy_missing': coarse.get('missing', []),
                'main_solution_valid': main.get('firing_solution_valid'),
                'observed_ready_guns': prepared.get('observed_main_ui', {}).get('ready_ui_gun_ids', []),
                'preview_action': action, 'recorded_controls': asdict(decision['current']),
                'requested_controls': decision['navigation']['control'],
                'input_sent': False, 'weapon_release_authorized': False})
    except Exception as error:
        failures.append({'type': type(error).__name__, 'error': str(error),
                         'sequence': frame.get('sequence')})
    finally:
        provider.close()
    unchanged = hashlib.sha256(source.read_bytes()).hexdigest() == hashlib.sha256(payload).hexdigest()
    result = {'name': name, 'kind': 'immutable_recorded_observation_preparation_and_preview',
        'source': relative, 'source_sha256': hashlib.sha256(payload).hexdigest(),
        'source_hash_unchanged': unchanged, 'source_frames': source_frame_count,
        'selected_frames': len(frames), 'processed_frames': len(rows),
        'replay_truncated_by_request': len(frames) < source_frame_count,
        'foundation_calls': provider.calls, 'states': dict(states), 'missing_prerequisites': dict(missing),
        'primary_preparation_path': 'actual StructuredMainAim via WeaponCoordinator; no invented projection reply',
        'legacy_coarse_states': dict(legacy_states), 'legacy_height_tolerance_native': .05,
        'legacy_height_tolerance_live_calibrated': False,
        'structured_model_speed_bound': 'max(45 knots, catalog base speed * 1.2); explicit envelope, no motion fitted without projection reply',
        'preview_actions': dict(actions), 'rows': rows, 'recording_io_events': io.events,
        'failure': failures, 'client_inputs': 0, 'native_backend_constructed': False,
        'new_live_shots': 0, 'virtual_fire_inputs': 0,
        'limitations': [
            'The recorded camera and movement do not respond to previewed proposals.',
            'No acknowledgment or outcome is attributed to an unsubmitted preview.',
            'The actual structured preparation path requests a fresh projection when the recorded lock matches the global owner; no new projection response is fabricated.',
            'Legacy coarse feedback is diagnostic only and uses the already declared 0.05 native-height replay tolerance.',
            'UI ready state and geometric convergence do not establish complete aim/clearance or firing authority.',
        ]}
    folder = ROOT/'output/execution-contract'
    folder.mkdir(exist_ok=True)
    (folder/(name+'.json')).write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    return result


def synthetic_control_ack_lane():
    """Actual feedback class, but the environment ACKs below are explicit fixtures."""
    feedback, io = ControlFeedback(), RecordingIO()
    current, desired = Controls(0, 0), Controls(-1, 2)
    rows = []
    for sequence in range(1, 5):
        now = float(sequence-1)
        key = feedback.next_key(current, desired, sequence, now)
        if key is None:
            break
        expected = feedback.pending[0]
        io.key_pulse(key)
        # An unchanged SAME frame cannot stand in for a server acknowledgment.
        assert feedback.next_key(current, desired, sequence, now+.1) is None
        assert feedback.acknowledge(expected, sequence+100, now+.5)
        rows.append({'sequence': sequence, 'key': key, 'before': asdict(current),
                     'expected': asdict(expected), 'synthetic_ack': True})
        current = expected
    assert current == desired
    stalled = ControlFeedback()
    stalled.next_key(Controls(0, 0), Controls(1, 0), 1, 0)
    timed_out = False
    try:
        stalled.acknowledge(Controls(0, 0), 2, 3.1)
    except RuntimeError:
        timed_out = True
    assert timed_out
    return {'kind': 'synthetic_confirmed_control_transitions', 'rows': rows,
            'recording_io_events': io.events, 'unacknowledged_control_rejected': timed_out,
            'client_inputs': 0, 'recorded_physical_response_verified': False}


def synthetic_shared_dispatch_lane():
    """Same CombatLoop dispatcher as native execute, with a sealed memory sink."""
    from tests import test_combat_loop
    from tests.test_foundation_combat_integration import Provider
    from wows_autopilot.recording_execution import RecordingExecutionAdapter
    fixture = test_combat_loop.CombatLoopTests()
    fixture.setUp()
    loop = fixture.c
    loop.decision_provider = Provider()
    loop.weapons = NS(ui_schema=read_json(ROOT/'assets/ui/13699633/weapon-ui-schema.json'))
    adapter = RecordingExecutionAdapter(loop)
    initial = fixture.f['game_clock']
    current = Controls(0, 0)
    rows = []
    first_decision = None
    for index in range(6):
        now = index*.5
        frame = copy.deepcopy(fixture.f)
        frame['sequence'] += index
        frame['game_clock'] = initial+now
        for row in frame['components']['global']['cruise']:
            if row['data']['type'] == 0:
                row['data']['state'] = current.telegraph
            elif row['data']['type'] == 1:
                row['data']['state'] = current.rudder
        decision = loop.prepare(frame, now, fixture.now, planning_only=True)
        if first_decision is None:
            first_decision = decision
        pending = loop.feedback.pending
        preview = adapter.preview(decision, now, allow_auxiliary=False)
        assert loop.feedback.pending == pending
        action = adapter.submit(decision, now, allow_auxiliary=False)
        if action:
            # Only the synthetic environment applies this acknowledgment to
            # the next fresh frame; no recorded movement is credited to it.
            current = loop.feedback.pending[0]
        rows.append({'t': now, 'preview': preview['action'], 'submitted': action,
                     'next_synthetic_observed_controls': asdict(current)})
    assert [a['key'] for a in adapter.actions] == ['w', 'w', 'q']
    assert [r['t'] for r in rows if r['submitted']] == [0, 1., 2.]
    assert current == Controls(2, -1)
    assert loop.feedback.pending is None
    expired = False
    try:
        adapter.preview(first_decision, 3., allow_auxiliary=False)
    except ValueError as error:
        expired = 'expired' in str(error)
    assert expired
    return {'kind': 'synthetic_shared_combat_dispatch_acknowledgments', 'rows': rows,
        'recording_io_events': adapter.actions, 'single_input_per_second_verified': True,
        'expired_proposal_rejected': True, 'foundation_provider_attached_throughout': True,
        'client_inputs': 0, 'native_backend_constructed': False,
        'scope': 'Synthetic control ACKs validate dispatch and cadence; no live steering response is established.'}


def guard_lane():
    from tests import test_combat_loop
    from tests.test_foundation_combat_integration import Provider
    fixture = test_combat_loop.CombatLoopTests()
    fixture.setUp()
    loop = fixture.c
    loop.decision_provider = Provider()
    loop.weapons = NS(ui_schema=read_json(ROOT/'assets/ui/13699633/weapon-ui-schema.json'))
    decision = loop.prepare(fixture.f, 0, fixture.now, planning_only=True)
    io = RecordingIO()
    rejected = []
    calls = {'execute': lambda: loop.execute(decision, io, 0),
             'tick_main': lambda: loop.tick_main(io),
             'commit_main': lambda: loop.commit_main(io, lambda _: None),
             'refresh_main': lambda: loop.refresh_main(decision, None, None, None, 0,
                 anchor_game=0, anchor_monotonic=0),
             'nonplanning_prepare': lambda: loop.prepare(fixture.f, 0, fixture.now)}
    for name, call in calls.items():
        try:
            call()
        except ValueError as error:
            assert 'offline' in str(error) or 'replay' in str(error)
            rejected.append(name)
    assert len(rejected) == len(calls) and not io.events
    return {'kind': 'synthetic_foundation_input_guard_checks', 'rejected_entry_points': rejected,
            'recording_io_events': io.events, 'client_inputs': 0}


def synthetic_support_ack_lane():
    """Real BattleSupport transitions over explicitly fabricated acknowledgments."""
    from tests import test_combat_loop
    from wows_autopilot.battle_support import BattleSupport
    fixture = test_combat_loop.CombatLoopTests()
    fixture.setUp()
    initial = fixture.c.prepare(fixture.f, 0, fixture.now)
    world, frame = initial['world'], copy.deepcopy(fixture.f)
    world = replace(world, ships=tuple(replace(ship, hp=40000.) if ship.own else ship for ship in world.ships),
        consumables=({'icon': 'PCY010_RegenCrewPremium', 'currentState': 0, 'num': 2},))
    frame['own_ship']['status'] = {'burning': 0, 'flooding': 0}
    frame['own_ship']['health'].update(health=40000., regenerationHealth=20000., regenPerUsage=14000.)
    support, io = BattleSupport(), RecordingIO()
    support.update(world, frame, 0)
    action = support.propose(world, frame, {'enemies': []}, fixture.c.binding, 0, None)
    assert action['name'] == 'repair'
    io.key_pulse(action['key'])
    support.submitted(action, world, 0)
    unchanged = support.update(world, frame, .1)
    assert not unchanged and 'repair' in support.pending
    after = replace(world, sequence=world.sequence+1,
        consumables=({'icon': 'PCY010_RegenCrewPremium', 'currentState': 3, 'num': 1},))
    confirmed = support.update(after, frame, .5)
    assert len(confirmed) == 1 and confirmed[0]['confirmed'] is True
    assert 'repair' not in support.pending
    stalled = BattleSupport()
    stalled.update(world, frame, 0)
    stalled.submitted(action, world, 0)
    expired = stalled.update(replace(world, sequence=world.sequence+1), frame, 3.1)
    assert len(expired) == 1 and expired[0]['confirmed'] is False
    assert stalled.suppressed_until['repair'] > 3.1
    return {'kind': 'synthetic_repair_acknowledgment', 'action': action,
        'same_frame_did_not_acknowledge': True, 'observed_charge_or_active_state_confirmed': True,
        'unacknowledged_request_suppressed': True, 'recording_io_events': io.events,
        'healing_effect_verified': False, 'client_inputs': 0}


def synthetic_salvo_lane():
    """Real actor + guarded input wrapper, backed only by in-memory FakeBackend."""
    from tests.test_main_weapon_executor import DecisionStub
    from tests.test_windows_input import Clock, FakeBackend
    from wows_autopilot.windows_input import BoundedInput
    from wows_autopilot.main_weapon_executor import MainWeaponExecutor

    def fixture():
        clock, backend, core = Clock(), FakeBackend(), DecisionStub()
        actor = MainWeaponExecutor(core, max_shots=1, clock=lambda: clock.now)
        io = BoundedInput(backend, lambda: clock.now, clock.sleep)
        for sequence, monotonic in [(1, .2), (2, .4)]:
            clock.now = monotonic
            now = 100+clock.now
            lead = actor.synchronize(('synthetic-execution', 1, 7), now) or {
                'context': ('synthetic-execution', 1), 'target_id': 7, 'observed_at': now,
                'flight_time_s': 5., 'final': False, 'aim_part': 'upper_belt'}
            prepared = {'context': ('synthetic-execution', 1), 'target_id': 7,
                'state': 'structured_aim_ready', 'motion': {'history_span_s': 5., 'observed_at': now},
                'lead': lead, 'flight_time_game_s': 5.,
                'measurement': {'observed_game_clock': now, 'read_started_game_clock': now},
                'error_ui_pixels': (0., 0.)}
            world = NS(source_session='synthetic-execution', battle_serial=1, sequence=sequence,
                game_clock=now, ships=[NS(entity_id=7, hp=10000.)])
            frame = {'session': 'synthetic-execution', 'battle_serial': 1, 'sequence': sequence,
                'ribbon_capture': {'registered': True, 'events': []}}
            ui = {'ready_ui_gun_ids': [0, 1, 2, 3], 'ui_ready_and_aimed_gun_ids': [0, 1, 2, 3]}
            actor.observe(prepared, world, frame, ui, sequence, now,
                anchor_game=now, anchor_monotonic=clock.now, allow_final=True)
        assert actor.candidate is not None
        return actor, io, backend, clock

    actor, io, backend, clock = fixture()
    reservations = []
    shot = actor.commit(io, lambda s: reservations.append(s['number']), fire_mode='salvo')
    downs = [event for event in backend.events if event[0] == 'mouse_down']
    ups = [event for event in backend.events if event[0] == 'mouse_up']
    assert reservations == [1] and len(actor.shots) == 1
    assert len(downs) == len(ups) == 2 and shot['input_sequence_complete'] is True
    deferred_actor, deferred_io, deferred_backend, deferred_clock = fixture()
    deferred_actor.candidate['release_deadline_game_clock'] = 100+deferred_clock.now+.02
    deferred_pending = deferred_actor.pending
    deferred_reservations = []
    deferred = deferred_actor.commit(deferred_io, lambda s: deferred_reservations.append(s['number']), fire_mode='salvo')
    assert deferred is None and not deferred_reservations and not deferred_backend.events
    assert deferred_actor.pending is deferred_pending and not deferred_actor.stopped
    partial_actor, partial_io, partial_backend, partial_clock = fixture()
    partial_candidate = partial_actor.candidate
    def shorten_after_first_press():
        if partial_clock.now >= .45:
            partial_candidate['release_deadline_game_clock'] = 100.46
    partial_clock.callback = shorten_after_first_press
    partial_reservations = []
    partial = partial_actor.commit(partial_io, lambda s: partial_reservations.append(s['number']), fire_mode='salvo')
    expected_error = partial['input_deferral_reason']
    assert expected_error and 'expired' in expected_error
    assert partial_reservations == [1]
    assert len([e for e in partial_backend.events if e[0] == 'mouse_down']) == 1
    assert partial_actor.shots[0]['input_inserted'] and partial_actor.shots[0]['input_partial']
    assert not partial_actor.stopped and not partial_io.cancel.is_set()
    assert partial_actor.active_shot is partial and partial['reservation_consumed'] and not partial['retry_same_sequence_allowed']
    partial_io.key_pulse('s')
    assert partial_backend.events[-2:] == [('key_down', 's'), ('key_up', 's')]
    return {'kind': 'synthetic_complete_candidate_salvo_dispatch',
        'complete': {'reservation_count': len(reservations), 'mouse_downs': len(downs),
                     'mouse_ups': len(ups), 'input_progress': shot['input_progress']},
        'expired_between_clicks': {'expected_error': expected_error, 'reservation_count': len(partial_reservations),
            'input_progress': partial_actor.shots[0]['input_progress'], 'partial_input_preserved': True,
            'actor_stopped': partial_actor.stopped, 'navigation_remained_available': True,
            'injection': 'original sufficient deadline shortened only after the first press'},
        'foreseeable_expiry': {'reservation_count': len(deferred_reservations), 'input_events': len(deferred_backend.events),
                              'frozen_lead_retained': deferred_actor.pending is deferred_pending},
        'source_of_geometry': 'DecisionStub explicitly declares synthetic lock, aim and four-gun readiness',
        'real_projection_or_shot_success_verified': False, 'client_inputs': 0,
        'native_backend_constructed': False}


def referenced_projection_replay_lane():
    """Keep the existing recorded-target projection replay separate from new tactics."""
    path = ROOT/'output/main-execution-replay.json'
    if not path.exists():
        return {'state': 'not_available', 'new_global_target_response_verified': False}
    report = read_json(path)
    source = ROOT/'wows_autopilot/main_weapon_executor.py'
    current = hashlib.sha256(source.read_bytes()).hexdigest() == report.get('executor_source_sha256')
    folder = ROOT/'evidence/telemetry/trials'/report['capture_id']
    hashes = {}
    for name in ('frames.jsonl', 'shared-2-fire.jsonl'):
        p = folder/name
        if p.exists():
            hashes[str(p.relative_to(ROOT))] = hashlib.sha256(p.read_bytes()).hexdigest()
    return {'state': 'current_executor_report' if current else 'stale_executor_report',
        'report': str(path.relative_to(ROOT)), 'capture_id': report['capture_id'],
        'projection_observations': report['projection_observations'],
        'virtual_clicks': report['virtual_clicks'],
        'all_virtual_presses_locally_current': report['all_virtual_presses_locally_current'],
        'current_executor_hash_matches': current, 'source_hashes_observed_now': hashes,
        'client_inputs': report['game_inputs_sent'], 'new_live_shots': report['new_live_shots'],
        'new_global_target_response_verified': False,
        'scope': 'Previously captured projections for the recorded training target schedule; fixed camera observations do not respond to new virtual movement.'}


def main():
    args = sys.argv[1:]
    limit = next((int(a.split('=', 1)[1]) for a in args if a.startswith('--limit=')), None)
    selected = [a for a in args if not a.startswith('--')]
    started = datetime.now(timezone.utc).isoformat()
    sources_before = source_hashes()
    report_path = ROOT/'output/execution-contract-review.json'
    report_path.write_text(json.dumps({'status': 'running', 'passed': False, 'started_at_utc': started,
        'client_inputs': 0, 'source_hashes_at_start': sources_before}, indent=2), encoding='utf-8')
    records = [recorded_lane(name, source, frame_limit=limit) for name, source in CASES.items()
               if not selected or name in selected]
    report = {'schema': 1, 'status': 'completed', 'started_at_utc': started, 'requested_frame_limit': limit,
        'client_inputs': 0, 'native_backend_constructed': False,
        'recorded_lanes': [{k: v for k, v in r.items() if k not in ('rows', 'recording_io_events', 'limitations')} for r in records],
        'synthetic_control_ack': synthetic_control_ack_lane(), 'synthetic_shared_dispatch': synthetic_shared_dispatch_lane(),
        'synthetic_support_ack': synthetic_support_ack_lane(),
        'synthetic_salvo_dispatch': synthetic_salvo_lane(), 'foundation_guards': guard_lane(),
        'referenced_recorded_projection_replay': referenced_projection_replay_lane(),
        'real_firing_acceptance': False, 'real_navigation_acceptance': False,
        'scope': 'Actual preparation and preview interfaces on historical data; synthetic ACK tests are separate.'}
    sources_after = source_hashes()
    report['implementation_hashes'] = sources_before
    report['implementation_unchanged_during_run'] = sources_before == sources_after
    report['passed'] = report['implementation_unchanged_during_run'] and bool(records) and all(not r['failure'] and r['source_hash_unchanged'] and
                                             r['processed_frames'] == r['selected_frames'] for r in records)
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if not report['passed']:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
