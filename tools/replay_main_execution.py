"""Exercise CombatLoop's fast main path using recorded input observations.

Mouse events are collected in memory. Recorded camera/hit data do NOT respond
to these virtual events, so this is integration replay, not a new hit-rate test.
"""
import hashlib
import json
import sys
from pathlib import Path
from types import SimpleNamespace as NS
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools.replay_structured_coordinator import read, lines, worlds, model
from wows_autopilot.armor_aim_selection import ArmorAimSelector
from wows_autopilot.structured_main_aim import StructuredMainAim, StructuredAimModel
from wows_autopilot.main_weapon_executor import MainWeaponExecutor
from wows_autopilot.weapon_coordinator import WeaponCoordinator
from wows_autopilot.weapon_orders import Target, Opportunity
from wows_autopilot.main_lock_decoder import load_reviewed_main_lock
from wows_autopilot.ranging_semantics import load_reviewed_ranging
from wows_autopilot.aim_feedback import FeedbackConfig
from wows_autopilot.combat_loop import CombatLoop


class RecordingInput:
    def __init__(self, clock):
        self.clock, self.events = clock, []

    def aim_step(self, dx, dy):
        assert all(type(v) is int and abs(v) <= 80 for v in (dx, dy))
        self.events.append({'kind': 'mouse', 'at': self.clock.now, 'delta': [dx, dy]})

    def click(self, *, before_press):
        before_press()
        self.events.append({'kind': 'virtual_click', 'at': self.clock.now})


def main():
    capture = 'moving-aim-20261204T104441916439Z'
    folder = ROOT/'evidence/telemetry/trials'/capture
    records = [r for r in lines(folder/'shared-2-fire.jsonl') if r['kind'] == 'projection']
    history = worlds(folder)
    target_id = read(folder/'shared-summary.json')['selected'][1]['target_id']
    base = model('PJSB018_Yamato_1944')
    own = read(ROOT/'assets/parameters/13699633/PGSB210_Schlieffen.json')
    ammo = next(v for v in own['ammunition'].values() if v['id'] == 4171219760)
    selector = ArmorAimSelector(read(ROOT/'assets/armor/13699633/yamato-hull-armor.json'), base.dimensions, ammo)
    core = StructuredMainAim({base.dimensions.parameter_id: StructuredAimModel(base.dimensions, base.max_speed_knots, selector)})
    schema = read(ROOT/'assets/ui/13699633/weapon-ui-schema.json')
    weapons = WeaponCoordinator(FeedbackConfig(10, 2, 1, 1, .2), schema,
        load_reviewed_main_lock(ROOT, allow_multi_target=True), load_reviewed_ranging(ROOT), structured_main=core)
    clock = NS(now=records[0]['at'])
    actor = MainWeaponExecutor(core, max_shots=2, minimum_shot_gap=30, clock=lambda: clock.now)
    # Only refresh/tick/commit are under test. Global navigation rollout is not
    # fabricated or counted as covered by this minimal owner fixture.
    loop = object.__new__(CombatLoop)
    loop.weapons, loop.main_executor = weapons, actor
    io, reservations, events = RecordingInput(clock), [], []
    global_decision, previous_frame = None, None
    states = {}
    for row in records:
        while clock.now+.01 < row['at']:
            clock.now += .01
            loop.tick_main(io, clock.now)
        clock.now = row['at']
        loop.tick_main(io, clock.now)
        frame, world = history[row['frame']]
        target = next(s for s in world.ships if s.entity_id == target_id)
        if previous_frame != world.sequence:
            # Recreate the explicitly selected training target's global order
            # at each recorded full frame; camera data do not pick the target.
            op = Opportunity('main', target_id, world.sequence, world.source_session+'/'+str(world.battle_serial),
                world.game_clock+1.5, world.game_clock, 'recorded training target schedule',
                ammo_id=4171219760)
            allocation = weapons.prepare(world, frame, [Target(target_id, target.kind, target.distance_km, target.hp/target.max_hp)],
                [op], now_game=clock.now)
            global_decision = {'state': 'engage', 'world': world, 'weapon_preparation': allocation}
            previous_frame = world.sequence
        result = loop.refresh_main(global_decision, world, frame, row['reply'], clock.now,
            anchor_game=clock.now, anchor_monotonic=clock.now, allow_final=len(actor.shots)<2)
        state = result.get('main_preparation', result)['state']
        states[state] = states.get(state, 0)+1
        if actor.candidate is not None and len(actor.shots)<2:
            loop.commit_main(io, lambda shot: reservations.append(shot['number']))
        events.extend(actor.drain_events())
    actor.stop()
    assert len(reservations) == 2 and all(s['input_inserted'] for s in actor.shots)
    assert len([e for e in io.events if e['kind'] == 'mouse']) > 100
    report = {'capture_id': capture, 'mode': 'offline_recorded_observation_integration',
        'game_inputs_sent': 0, 'new_live_shots': 0, 'projection_observations': len(records),
        'states': states, 'virtual_mouse_packets': actor.packets, 'virtual_clicks': len(reservations),
        'virtual_press_times': [s['input_game_clock'] for s in actor.shots],
        'all_virtual_presses_locally_current': all(s['input_freshness']['locally_current'] for s in actor.shots),
        'actual_server_update_times_verified': False,
        'executor_source_sha256': hashlib.sha256((ROOT/'wows_autopilot/main_weapon_executor.py').read_bytes()).hexdigest(),
        'limitations': ['Recorded camera poses are fixed and do not respond to virtual mouse events.',
                       'No new hit or damage claim follows from this replay.',
                       'Global target selection is the recorded training schedule; navigation rollout is outside this test.',
                       'The combined live host still needs independent scheduling for slow tactics and fast observation/input.']}
    (ROOT/'output/main-execution-replay.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
