"""Build-pinned own batteries. Ship identity is never inferred from a display name."""
import json
from functools import lru_cache
from pathlib import Path

from .ship_identity import PORT_SHIPS,SCHLIEFFEN,MODULE_FLEET,KNIFE_SHIPS,DUTY_DESTROYERS,GUNBOATS,supported_ship

ROOT=Path(__file__).resolve().parents[1]
BUILD='13699633'


@lru_cache(maxsize=2)
def weapons_catalog(root=ROOT):
    data=json.loads((Path(root)/'assets/fleet/weapons.json').read_bytes())
    if (data.get('schema')!=1 or data.get('build')!=BUILD or
            set(data['ships'])!={str(k) for k in PORT_SHIPS}):
        raise ValueError('unsupported fleet weapons catalogue')
    for parameter,record in data['ships'].items():
        guns=record['shells']
        sap=record['parameter_id'] in GUNBOATS and set(guns)=={'CS','CS_ALT'}
        if (record['parameter_id']!=int(parameter) or not record['main']
                or record['secondary']['parameterId']!=int(parameter)
                or (not sap and set(guns)!={'AP','HE'})
                or len({s['id'] for s in guns.values()})!=len(guns)
                or any(s['ammoType']!=kind.split('_')[0] for kind,s in guns.items())):
            raise ValueError('invalid fleet battery binding')
    return data['ships']


def battery(parameter=SCHLIEFFEN,root=ROOT):
    if not supported_ship(parameter):raise ValueError('unsupported battery identity')
    return weapons_catalog(root)[str(parameter)]


def _installed_battery(parameter,kind,hull,frame):
    record=battery(parameter)
    options=record.get('hulls') or {}
    if not any(kind in item for item in options.values()):
        return record[kind]
    if not hull and frame is not None and own_id(frame)==parameter:
        from .fleet_motion import from_frame
        hull=from_frame(frame,active_boost=False).hull_name
    if hull not in options:
        raise ValueError(kind+' sectors require the installed hull')
    return options[hull].get(kind,record[kind])


def secondary_battery(parameter,*,hull=None,frame=None):
    return _installed_battery(parameter,'secondary',hull,frame)


def torpedo_battery(parameter,*,hull=None,frame=None):
    return _installed_battery(parameter,'torpedo',hull,frame)


def observed_torpedo_battery(frame):
    """Missing or conflicting hull evidence only disarms the launcher observation."""
    parameter=own_id(frame)
    if not supported_ship(parameter):return []
    try:
        return torpedo_battery(parameter,frame=frame)
    except (KeyError,TypeError,ValueError):
        return []


def own_id(frame):
    return ((frame.get('own_ship') or {}).get('parameter_binding') or {}).get('parameter_id')


def shell_type(parameter,ammo_id):
    if not supported_ship(parameter) or type(ammo_id) is not int:return None
    return next((v['ammoType'] for v in battery(parameter)['shells'].values() if v['id']==ammo_id),None)


def arc_file(ammo_id):
    if type(ammo_id) is not int or not any(shell_type(k,ammo_id) for k in PORT_SHIPS):
        raise ValueError('unsupported projectile')
    return 'main-ap-arcs.json' if ammo_id==4171219760 else str(ammo_id)+'.json'


def initial_ammo(frame):
    parameter=own_id(frame)
    control=(frame.get('own_ship') or {}).get('fire_control') or {}
    ammo=(control.get('selected_ammo_ids') or {}).get('main')
    detail=(control.get('ammo_parameters') or {}).get('main') or {}
    if not shell_type(parameter,ammo) or detail.get('id',ammo)!=ammo:
        raise ValueError('initial main ammunition does not belong to own battery')
    return ammo


def gun_count(parameter):
    return len(battery(parameter)['main'])


def fire_preferences(parameter):
    mounts=battery(parameter)['main']
    counts={m['barrels'] for m in mounts}
    if len(counts)!=1:raise ValueError('mixed main barrel counts require a per-turret policy')
    return len(mounts),next(iter(counts))


@lru_cache(maxsize=32)
def reload_validation(parameter,root=ROOT):
    """Timing evidence for scheduling only. It cannot stand in for a READY edge."""
    from .ship_identity import VON_ZUCKERHOFF
    if parameter in (SCHLIEFFEN,VON_ZUCKERHOFF):
        return json.loads((Path(root)/'assets/ui'/BUILD/'schlieffen-reload-seconds.json').read_bytes())
    proof=json.loads((Path(root)/'assets/fleet/reload.json').read_bytes()).get(str(parameter)) or {}
    if not proof and (parameter in MODULE_FLEET or parameter in DUTY_DESTROYERS):
        # The common reload display can use a same-entity progress fraction
        # and the fitted period for view scheduling only. Never claim a
        # verified seconds/unit scale before a real ready edge is measured.
        return dict(build=BUILD,own_parameter_id=parameter,live_verified=False,
                    verified_ready_edges=0,semantics='progress_fraction_for_planning_only')
    if (proof.get('build')!=BUILD or proof.get('own_parameter_id')!=parameter
            or proof.get('verified_ready_edges')!=gun_count(parameter) or proof.get('live_verified') is not True
            or not proof.get('source_prefix_sha256') or max(map(abs,proof.get('ready_edge_error_s',[])),default=1.)>.75):
        raise ValueError('missing own countdown evidence')
    return proof
