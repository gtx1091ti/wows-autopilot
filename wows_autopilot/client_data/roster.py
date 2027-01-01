"""Immutable match snapshot. Only already-observed public battle fields are accepted."""
from dataclasses import dataclass, replace
from math import isfinite

from wows_autopilot.duty_plan import ASYM, COOP, MODE_IDS, MODE_TYPES, allowed_ship
from wows_autopilot.fixed_ammo import fixed_round, observed_round, sap_pair
from wows_autopilot.fleet_weapons import battery
from wows_autopilot.training_scope import _ASYMMETRIC_MODES


def duty_mode(info):
    """Only verified cooperative/asymmetric bindings confer evidence.

    EventBattle by itself is insufficient. Group names do not prove normal
    matchmaking eligibility. A rejected sample never adds a ship to duty.
    """
    if not isinstance(info,dict) or info.get('isReplayPlaying') is not False:
        raise ValueError('a recorded live roster is required')
    number=info.get('battleTypeGameParamsId')
    scenario=info.get('scenario')
    if (type(number) is int and isinstance(scenario,str) and 0<len(scenario)<=128 and
            scenario.strip()==scenario):
        if (number in _ASYMMETRIC_MODES and scenario in ('asymm_2point_coop','asymm_3point_coop')
                and info.get('battleType') in (MODE_TYPES[ASYM],_ASYMMETRIC_MODES[number][1])):
            return ASYM
        if (number==MODE_IDS[COOP] and info.get('battleType')==MODE_TYPES[COOP] and
                not scenario.lower().startswith(('asymm','st_test','training','event','operation'))):
            return COOP
    raise ValueError('unrecognized match type or event-only roster')


@dataclass(frozen=True)
class Match:
    build: str
    session: str
    serial: int
    mode: int
    own: int
    enemies: tuple[int,...]

    @classmethod
    def from_record(cls,frame):
        build=frame['game_version'].split(',')[-1].strip()
        session,number=frame['session'],frame['battle_serial']
        if not isinstance(session,str) or not session or type(number) is not int or number<1:
            raise ValueError('missing match identity')
        own=frame['own_ship']
        info,=frame['components']['global']['battleInfo']
        mode=duty_mode(info['data'])
        roster=frame['roster_parameters']
        if (not isinstance(roster,list) or not 2<=len(roster)<=64 or
                type(own['teamId']) is not int or type(own['uiId']) is not int):
            raise ValueError('incomplete roster')
        enemies=[]
        seen=set()
        teams=set()
        owner=None
        for row in roster:
            entity=row['ui_id']
            binding=row['binding']
            pid=binding['parameter_id']
            team=row['team_id']
            if (type(team) is not int or type(pid) is not int or pid<=0 or
                    type(entity) is not int or entity in seen or binding.get('ui_id')!=entity
                    or binding.get('source')!='avatar.ship.ref.ship.id'):
                raise ValueError('ambiguous roster entry')
            teams.add(team)
            seen.add(entity)
            if entity==own['uiId']:
                if team!=own['teamId']:
                    raise ValueError('own team changed')
                owner=pid
            if team!=own['teamId']:
                enemies.append(pid)
        if len(teams)!=2 or not enemies or owner!=own['parameter_binding']['parameter_id']:
            raise ValueError('mismatched roster')
        return cls(build,session,number,mode,owner,tuple(enemies))


def fitted_rounds(frame, plan):
    """Use only an already validated plan and its corresponding live observation.

    Prepare the selectable HE even on an AP start, and both confirmed SAP
    patterns. No ready/reload/lock state is copied into the cache.
    """
    match=Match.from_record(frame)
    own=frame['own_ship']
    identity=plan['battle_identity']
    binding=plan['battle_binding']
    if (not allowed_ship(match.own,match.mode) or
            (match.session,match.serial,match.own,own['uiId'],frame['sequence'])!=(
                identity['session'],identity['battle_serial'],identity['own_parameter_id'],
                identity['own_entity_id'],identity['source_sequence']) or
            binding.get('build')!=match.build or duty_mode(binding)!=match.mode or
            any(binding[k]!=frame['components']['global']['battleInfo'][0]['data'][k]
                for k in ('scenario','mapName','battleType','battleTypeGameParamsId'))):
        raise ValueError('preheat identity differs from battle binding')
    observation=plan['initial_weapon_range_observation']
    reach=observation['main_range_km']
    checked=observation['ranges']['main']
    if (type(reach) not in (int,float) or not isfinite(reach) or not 0<reach<60 or
            checked.get('state')!='verified' or checked.get('range_km')!=reach or
            checked.get('units_verified_by_same_frame_crosscheck') is not True):
        raise ValueError('unverified main battery reach')
    installed=plan['motion_loadout']['armament']
    if installed.get('ship')!=match.own:
        raise ValueError('preheat owner mismatch')
    pid=match.own
    shells=battery(pid)['shells']
    primary=observed_round(frame,installed,range_km=reach)
    if primary is None:
        fc=own['fire_control']
        seen=fc['selected_ammo_ids']['main']
        detail=fc['ammo_parameters']['main']
        if ('HE' not in shells or seen!=(shells.get('AP') or {}).get('id') or
                detail.get('id')!=seen or detail.get('ammoType')!='AP'):
            raise ValueError('ambiguous initial ammunition')
        primary=fixed_round(pid,shells['HE']['id']).fitted(installed,range_km=reach)
    if primary.ship!=pid or primary.range_km!=reach:
        raise ValueError('unbound fitted shell')
    if primary.kind=='HE':
        return match,(primary,)
    pair=sap_pair(primary.ship)
    if not pair:
        raise ValueError('unpaired alternate ammunition')
    fit=primary.spread/pair[int(primary.alternate)].spread
    return match,tuple(replace(shell,range_km=reach,spread=shell.spread*fit) for shell in pair)
