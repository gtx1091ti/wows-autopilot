"""A role selects the shared solver. The actual hull supplies each optional capability."""
from dataclasses import asdict, dataclass
from functools import lru_cache
import json

from .fleet_weapons import BUILD, ROOT, battery
from .ship_identity import PORT_SHIPS, supported_ship, KNIFE_SHIPS, GUNBOATS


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
    shared={}
    for name,row in db['roles'].items():
        if (set(row)!={'label','ship_class','solver','ships','main_ammunition'} or not row['ships'] or
                row['main_ammunition'] not in ('keep_selected','HE','fixed_penetration')):
            raise ValueError('invalid ship role definition')
        for ship in row['ships']:
            if ship in result or not supported_ship(ship):
                raise ValueError('duplicate or unapproved combat role member')
            knife,gunboat=ship in KNIFE_SHIPS,ship in GUNBOATS
            ammo=row['main_ammunition']
            if (ammo=='fixed_penetration')!=gunboat:raise ValueError('inconsistent main battery role')
            if gunboat:
                shells=battery(ship)['shells']
                ammo='CS' if 'CS' in shells else 'HE'
            key=(name,ammo)
            if key not in shared:shared[key]=ShipRole(name,row['label'],row['ship_class'],row['solver'],ammo)
            role=shared[key]
            if (knife != (role.solver=='knife_destroyer') or (knife and ammo!='HE')
                    or (knife or gunboat)!=(role.ship_class=='Destroyer') or knife != (name=='knife_destroyer')
                    or gunboat != (role.solver=='open_water_gunnery') or gunboat != (name=='open_water_destroyer')):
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


def main_target_permitted(parameter,kind,distance_km,*,reach=None):
    """The planner ranks contacts. The fire gate checks actual weapon reach."""
    if parameter not in GUNBOATS:return True
    if kind not in ('Destroyer','Battleship','Cruiser','AirCarrier','AircraftCarrier'):return False
    if type(distance_km) not in (int,float) or not 0<distance_km<float('inf'):return False
    return reach is None or type(reach) in (int,float) and distance_km<=reach<float('inf')


def validate_combat_profile(parameter,profile):
    if profile!=combat_profile(parameter):
        raise ValueError('ship, role, solver or individual weapon capabilities changed')
    return role_for(parameter)
