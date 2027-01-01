"""Build-bound World of Warships main HE and SAP profiles.

The selected projectile, not a local F keypress, identifies an alternate
shell. No observation here is a reload receipt or permission to fire.
"""
from .client_data import profile as client_profile
from dataclasses import dataclass, replace
from functools import lru_cache
import json
from math import isclose, isfinite
from pathlib import Path

from .fleet_weapons import ROOT, BUILD, own_id


def positive(x):
    return type(x) in (int,float) and isfinite(x) and x>0


@lru_cache(maxsize=2)
def catalog(root=ROOT):
    from .fleet_motion import catalogue
    folder=Path(root)/'assets/fleet'
    data=json.loads((folder/'fixed-ammo.json').read_bytes())
    if (data.get('schema')!=1 or data.get('build')!=BUILD
            or data.get('source_sha256')!=catalogue(root)['source_sha256']
            or data.get('reference_sha256')!=json.loads((folder/'weapons.json').read_bytes())['sector_reference']['sha256']):
        raise ValueError('unbound fixed-penetration shell catalog')
    return data


@dataclass(frozen=True, slots=True)
class FixedRound:
    ship: int
    ammo: int
    kind: str
    alternate: bool
    caliber_mm: float
    penetration_mm: float
    ricochet_start: float | None
    ricochet_always: float | None
    reload_s: float
    alpha: float
    salvo_count: int
    range_km: float
    sigma: float
    spread: float
    dispersion: tuple
    fall: tuple
    physics: tuple
    arc_id: int | None

    @property
    def identity(self):
        return self.ship,self.ammo,self.kind,self.penetration_mm,self.spread,self.range_km

    def matches(self, detail):
        if not isinstance(detail,dict) or detail.get('id')!=self.ammo or detail.get('ammoType')!=self.kind:
            return False
        for key,value in zip(('bulletSpeed','bulletMass','bulletDiametr','bulletAirDrag'),self.physics):
            observed=detail.get(key)
            if observed is not None and (not positive(observed) or not isclose(
                    observed,value,rel_tol=1.e-5,abs_tol=1.e-6)):
                return False
        return True

    def pattern(self, km):
        """Game spread transverse to the arriving ray, in map metres."""
        if not positive(km) or km>len(self.fall):
            raise ValueError('outside the measured fall-angle envelope')
        lo=max(1,int(km))
        tilt=self.fall[lo-1]
        if lo<len(self.fall) and km>lo:
            tilt+=(km-lo)*(self.fall[lo]-tilt)
        taper,ideal,minimum,denom,split,v0,v1,v2=self.dispersion
        horizontal=(km*1000*(ideal-minimum)/denom+minimum*30*min(1.,km*1000/taper))*self.spread
        t=min(1.,km/self.range_km)
        coef=(v0+(v1-v0)*t/split if t<split else
              v1+(v2-v1)*(t-split)/(1.-split))
        return horizontal,horizontal*coef,tilt

    def fitted(self, installed=None, *, modifiers=None, range_km=None,root=ROOT):
        """Start from the immutable base every time. Never compound live and fitted IFHE."""
        if installed is not None and installed.get('ship')!=self.ship:
            raise ValueError('fitted shell owner mismatch')
        effects=(installed or {}).get('effects') or {}
        live=modifiers or {}
        def coefficient(key):
            v=live.get(key)
            value=v if positive(v) else effects.get(key,1.)
            if not positive(value):
                raise ValueError('invalid main battery coefficient')
            return value
        pen=coefficient('GMPenetrationCoeffHE') if self.kind=='HE' else 1.
        reach=range_km
        if reach is None:
            from .fleet_loadout import _fire_control_range
            reach=self.range_km*coefficient('GMMaxDist')*_fire_control_range(installed or {},root)
        spread=self.spread*coefficient('GMIdealRadius')
        if not (.25<=spread<=2. and .5<=pen<=2. and positive(reach)):
            raise ValueError('invalid main battery dispersion or penetration')
        return replace(self,penetration_mm=self.penetration_mm*pen,range_km=reach,spread=spread)


@lru_cache(maxsize=2048)
def fixed_round(ship,ammo,root=ROOT):
    if type(ship) is not int or type(ammo) is not int:
        return None
    data=catalog(root)
    gun=data['ships'].get(str(ship),{}).get('rounds',{}).get(str(ammo))
    item=data['rounds'].get(str(ammo))
    if not gun or not item or item.get('id')!=ammo:
        return None
    kind=item['ammoType']
    start,always=item.get('bulletRicochetAt'),item.get('bulletAlwaysRicochetAt')
    dispersion=tuple(gun[k] for k in ('taper','idealRadius','minRadius','idealDistance','delim',
                                      'radiusOnZero','radiusOnDelim','radiusOnMax'))
    physics=tuple(item[k]for k in ('bulletSpeed','bulletMass','bulletDiametr','bulletAirDrag'))
    fall=tuple(item['fall_deg'])
    if (kind not in ('HE','CS') or type(gun['alternate']) is not bool
            or not all(positive(v)for v in (*physics,*dispersion,item['penetration_mm'],
                        gun['sigma'],gun['spread'],gun['max_range_m'],gun['reload_s']))
            or not 0<dispersion[4]<1 or dispersion[1]<dispersion[2]
            or not positive(item['alphaDamage']) or type(gun['salvo_count']) is not int or gun['salvo_count']<1
            or len(fall)<2 or not all(0<=v<=90 for v in fall)
            or (kind=='CS' and not (positive(start) and positive(always) and
                         45<=start<=always<=90 and item['penetration_mm']<=120))):
        return None
    return FixedRound(ship,ammo,kind,gun['alternate'],physics[2]*1000.,item['penetration_mm'],
                      start,always,gun['reload_s'],item['alphaDamage'],gun['salvo_count'],
                      gun['max_range_m']/1000.,gun['sigma'],gun['spread'],
                      dispersion,fall,physics,gun.get('arc_id'))


@lru_cache(maxsize=256)
def sap_pair(ship,root=ROOT):
    """A true single-shot alternate SAP pair, never burst fire or a rage meter."""
    modes=catalog(root)['ships'].get(str(ship),{}).get('rounds',{})
    if len(modes)!=2:
        return ()
    shots=[fixed_round(ship,int(a),root)for a in modes]
    if not all(s and s.kind=='CS' and s.salvo_count==1 for s in shots):
        return ()
    base,alternate=sorted(shots,key=lambda s:s.alternate)
    if (base.alternate or not alternate.alternate or base.physics!=alternate.physics
            or base.fall!=alternate.fall or base.range_km!=alternate.range_km):
        return ()
    return base,alternate


def observed_round(frame, installed=None, *, root=ROOT, range_km=None):
    """Bind on a real own-shell observation, including an observed alternative mode."""
    if str(frame.get('game_version','')).split(',')[-1]!=client_profile.build():
        return None
    own=frame.get('own_ship') or {}
    fc=own.get('fire_control') or {}
    shell=fixed_round(own_id(frame),(fc.get('selected_ammo_ids') or {}).get('main'),root)
    if not shell or not shell.matches((fc.get('ammo_parameters') or {}).get('main')):
        return None
    if installed is None and own.get('loadout'):
        from .fleet_motion import from_frame
        from .fleet_loadout import bind_effects
        try:
            installed=bind_effects(from_frame(frame,active_boost=False,root=root),own,root)
        except (KeyError,ValueError,TypeError):
            return None
    return shell.fitted(installed,modifiers=fc.get('ammo_modifiers'),range_km=range_km,root=root)
