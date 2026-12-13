"""Offline or staged island navigation map data. Requires current frame binding."""
from .navigation_map_binding import validate_navigation_map_binding
from .static_navigation_map import build_public_navigation_map
from dataclasses import dataclass
import re


@dataclass(frozen=True,init=False)
class VerifiedShoreMap:
    name: str
    identity: str
    report: dict
    public_map: dict
    initial_receipt: dict
    def __init__(self,root,plan,world,frame):
        name=plan['room']['mapName']
        identity=plan.get('map_identity')
        if name!=world.map_name or not isinstance(identity,str) or not re.fullmatch('[0-9a-f]{64}',identity):
            raise ValueError('shore plan map and geometry fingerprint required')
        envelope,receipt=bind_island_navigation(root,world,frame)
        if receipt['frozen_map_identity']!=identity:
            raise ValueError('map geometry mismatch: shore plan fingerprint')
        for key,value in (('name',name),('identity',identity),('report',envelope['report']),
                          ('public_map',envelope['public_map']),('initial_receipt',receipt)):
            object.__setattr__(self,key,value)

    def check(self,world,frame):
        if not self.name or self.name!=world.map_name or self.public_map.get('mapName')!=self.name:
            raise ValueError('shore plan map differs from observed map')
        receipt=validate_navigation_map_binding(self.report,world,frame,public_map=self.public_map)
        if receipt['frozen_map_identity']!=self.identity:
            raise ValueError('shore plan geometry fingerprint mismatch')


def bind_island_navigation(root, world, frame):
    envelope=build_public_navigation_map(root,world,frame)
    if not envelope['usable_for_local_navigation']:
        raise ValueError('island navigation map unavailable: '+str(envelope['report'].get('reason')))
    frozen=envelope['public_map']
    receipt=validate_navigation_map_binding(envelope['report'],world,frame,public_map=frozen)
    return envelope,receipt
