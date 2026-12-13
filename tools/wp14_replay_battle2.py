"""WP14 acceptance replay of live battle 2 (2026-12-09 local) with the current source.

Open loop: every recorded frame goes through the current CombatLoop + DirectorTrainingBridge with
the exact shoreline field bound exactly as the formal runner now binds it, and the current
navigation validator with the field. The recorded world is NOT changed by the new decisions, so
this shows what the stack would request at each recorded state (heading stability, transit
decision, route, validator verdict), not a new trajectory.
"""
import json, math, sys
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from wows_autopilot.combat_loop import CombatLoop
from wows_autopilot.control_rollout import Controls
from wows_autopilot.director_training_bridge import DirectorTrainingBridge
from wows_autopilot.motion_runtime import load_shared_motion
from wows_autopilot.navigation_validation import validate_navigation

CAP = 'asymmetric-battle-20261208T161633795796Z'


def main():
    folder = ROOT / 'evidence/telemetry/trials' / CAP
    read = lambda p: json.loads(p.read_bytes())
    public = read(folder / 'director-public-map.json'); report = read(folder / 'public-map-evidence.json')
    profile = read(ROOT / 'output/live-motion-profile.json'); schema = read(ROOT / 'assets/ui/13699633/weapon-ui-schema.json')
    model, bundle = load_shared_motion(ROOT, profile)
    provider = DirectorTrainingBridge(ROOT, public, interval=1., use_live_weapon_ranges=True, motion_bundle=bundle,
                                      offline_terrain_report=report)
    arena = dict(build='13699633', map=public['mapName'], scenario='asymm_3point_coop', width_km=public['widthKm'], height_km=public['heightKm'])
    w, h = arena['width_km'], arena['height_km']
    blocked = lambda x, n: not (.5 < x < w - .5 and .5 < n < h - .5)
    controller = CombatLoop(profile, arena, ROOT / 'assets/parameters/13699633', SimpleNamespace(width=1920, height=1080), blocked,
                            verify_loadout=False, weapon_coordinator=SimpleNamespace(ui_schema=schema), decision_provider=provider,
                            allowed_auxiliary_kinds=set(), use_live_weapon_ranges=True, motion_model=model)
    rows = []
    try:
        for line in (folder / 'director-frames.jsonl').open(encoding='utf8'):
            frame = json.loads(line)
            d = controller.prepare(frame, frame['game_clock'], datetime.fromisoformat(frame['utc']).replace(tzinfo=timezone.utc), planning_only=True)
            world, motion, nav = d['world'], d['motion'], d['navigation']
            desired = Controls(**nav['control'])
            verdict = validate_navigation(world, frame, motion, desired, model.parameters, public, d['torpedoes'], world.game_clock,
                                          dynamics=model, terrain_binding=getattr(provider, 'field_binding', None))
            prop = d['foundation']['proposal']; strat = prop['strategy']; route = (strat.get('navigation') or {}).get('route') or []
            own = (motion.x - w / 2, motion.north - h / 2)
            length, p = 0., own
            for q in route:
                length += math.hypot(q['x'] - p[0], q['n'] - p[1]); p = (q['x'], q['n'])
            rows.append(dict(t=round(world.game_clock, 1), x=round(own[0], 2), n=round(own[1], 2), heading=round(motion.heading_deg, 1),
                             speed=round(motion.speed_knots, 1), applied=dict(telegraph=world.telegraph, rudder=world.rudder_command),
                             desired=nav['control'], desired_heading=(prop.get('combo') or {}).get('heading') if isinstance(prop.get('combo'), dict) else None,
                             mode=strat.get('mode'), phase=strat.get('phase'), goal=strat.get('goal'), gate=strat.get('transitGate'),
                             guard=(strat.get('navigationGuard') or {}).get('reason'), terrain=provider.field_binding.source,
                             terrain_reason=provider.field_binding.reason, route_km=round(length, 2), route_points=len(route),
                             destination=(strat.get('navigation') or {}).get('destination'),
                             allowed=verdict['allowed'], hazards=sorted({x['kind'] for x in verdict['hazards']}),
                             waived=[x['kind'] for x in verdict.get('waived_hazards', [])],
                             ship_hazards=[{k: x.get(k) for k in ('id', 'trajectory', 'seconds', 'clearance_km', 'team_relation')}
                                           for x in verdict['hazards'] if x['kind'] == 'visible_ship_path'],
                             hold_baseline=verdict.get('ship_path_hold_baseline_km'),
                             others=[dict(id=sh.entity_id, team=sh.team_id, x=round(sh.map_xy[0]*w-w/2, 3), n=round((1-sh.map_xy[1])*h-h/2, 3),
                                          h=sh.heading_degrees) for sh in world.ships if not sh.own and sh.alive and sh.map_xy]))
    finally:
        provider.close()
    out = ROOT / 'output/wp-reports/WP14-replay-battle2.json'
    out.write_text(json.dumps(rows, indent=1), encoding='utf8')
    print(len(rows), 'terrain', rows[-1]['terrain'], rows[-1]['terrain_reason'])


if __name__ == '__main__':
    main()
