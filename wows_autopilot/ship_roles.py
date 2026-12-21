"""A role selects the shared solver. The actual hull supplies each optional capability."""
from dataclasses import asdict, dataclass
from functools import lru_cache
import json

from .fleet_weapons import BUILD, ROOT, battery
from .ship_identity import PORT_SHIPS, supported_ship, KNIFE_SHIPS


@dataclass(frozen=True)
class ShipRole:
    role: str
    label: str
    ship_class: str
    solver: str
    main_ammunition: str


@lru_cache(maxsize=1)
def _by_ship():
    db=json.loads((ROOT/'assets/fleet/roles.json').read_bytes())
    if db.get('schema')!=1 or db.get('build')!=BUILD:
        raise ValueError('incompatible ship role catalogue')
    result={}
    for name,row in db['roles'].items():
        if (set(row)!={'label','ship_class','solver','ships','main_ammunition'} or not row['ships'] or
                row['main_ammunition'] not in ('keep_selected','HE','torpedo_only')):
            raise ValueError('invalid ship role definition')
        role=ShipRole(name,row['label'],row['ship_class'],row['solver'],row['main_ammunition'])
        for ship in row['ships']:
            if ship in result or not supported_ship(ship):
                raise ValueError('duplicate or unapproved combat role member')
            knife=ship in KNIFE_SHIPS
            if (knife != (role.solver=='knife_destroyer') or knife != (role.main_ammunition=='torpedo_only')
                    or knife != (role.ship_class=='Destroyer') or knife != (name=='knife_destroyer')):
                raise ValueError('ship or weapon policy outside role')
            result[ship]=role
    if set(result)!=set(PORT_SHIPS):
        raise ValueError('missing combat role')
    return result


def role_for(parameter):
    if not supported_ship(parameter):
        raise ValueError('unsupported duty ship')
    return _by_ship()[parameter]


def combat_profile(parameter):
    role=role_for(parameter)
    weapons=battery(parameter)
    instruction=weapons.get('instruction') or {}
    return dict(asdict(role),ship_parameter_id=parameter,
                torpedo_launchers=len(weapons['torpedo']),
                instruction=instruction.get('rageModeName'))


def validate_combat_profile(parameter,profile):
    if profile!=combat_profile(parameter):
        raise ValueError('ship, role, solver or individual weapon capabilities changed')
    return role_for(parameter)
