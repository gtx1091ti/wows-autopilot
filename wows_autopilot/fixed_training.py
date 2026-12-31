"""Bind a development battery only to the current private main-battery drill.

Nothing in this module opens a port slot or issues an input. The scope
owner must still validate the original observation, orders and trigger.
"""
from dataclasses import dataclass
from functools import lru_cache

from .fixed_ammo import catalog,fixed_round,observed_round
from .fleet_weapons import BUILD,ROOT,own_id
from .surface_ship_facts import load_surface_catalog
from .training_profile import RAPID,validate_profile_capture
from .weapon_ui import observed_weapon_mode


@lru_cache(maxsize=16)
def geometry(parameter):
    """One uniform battery, not a count inferred from visible HUD rows."""
    records=catalog()['ships'].get(str(parameter),{}).get('rounds',{})
    if not records or not all(item.get('arc_id') for item in records.values()):
        raise ValueError('no verified training arcs')
    data=load_surface_catalog(ROOT)
    if data['expanded_parameter_payload_sha256']!=catalog()['source_sha256']:
        raise ValueError('unmatched training battery source')
    guns,=data['ships'][str(parameter)]['batteries']['artillery']
    mounts=guns['mounts']
    count,={m['barrels']for m in mounts}
    names={catalog()['rounds'][aid]['name'] for aid,row in records.items() if not row['alternate']}
    if (type(count)is not int or count<=0 or not mounts or
            any(not names<={s['name']for s in m['ammo']} for m in mounts)):
        raise ValueError('ambiguous trial battery')
    return len(mounts),count


@dataclass(frozen=True,slots=True)
class TrialBattery:
    parameter_id:int
    ammo_id:int
    capture:str
    session:str
    serial:int
    entity:int
    arena:str

    def matches(self,frame):
        own=frame.get('own_ship') or {}
        limits=((frame.get('probe_sampling') or {}).get('capture_limits') or {})
        rows=((frame.get('components') or {}).get('global') or {}).get('battleInfo') or []
        if (not isinstance(rows,list) or len(rows)!=1 or not isinstance(rows[0],dict)
                or (own_id(frame),limits.get('id'),frame.get('session'),frame.get('battle_serial'),
                    own.get('uiId'))!=(self.parameter_id,self.capture,self.session,self.serial,self.entity)
                or str(frame.get('game_version','')).split(',')[-1]!=BUILD
                or frame.get('battle_started') is not True or own.get('alive')!=1
                or observed_weapon_mode(frame)!=0):
            return False
        info=rows[0].get('data') or {}
        if (info.get('battleType')!='TrainingBattle' or info.get('isReplayPlaying') is not False
                or info.get('scenario')!='ST_Test' or info.get('mapName')!=self.arena):
            return False
        try:
            validate_profile_capture(RAPID,limits)
        except ValueError:
            return False
        fc=own.get('fire_control') or {}
        shot=fixed_round(self.parameter_id,(fc.get('selected_ammo_ids') or {}).get('main'))
        original=fixed_round(self.parameter_id,self.ammo_id)
        return bool(shot and original and shot.arc_id and shot.arc_id==original.arc_id
                    and shot.matches((fc.get('ammo_parameters') or {}).get('main')))


def bind(scope,frame):
    capture,session,serial,build,parameter,entity,arena=scope.rapid_binding
    shot=observed_round(frame)
    if not shot or shot.ship!=parameter or not shot.arc_id or build!=BUILD:
        raise ValueError('verified fixed-penetration training battery required')
    bound=TrialBattery(parameter,shot.ammo,capture,session,serial,entity,arena)
    if not bound.matches(frame):raise ValueError('wrong battle or battery')
    geometry(parameter)
    return bound,shot


def frame_binding(schema,frame):
    ui=(schema or {}).get('fixed_trial')
    if isinstance(ui,TrialBattery) and ui.matches(frame):
        return ui
    return None
