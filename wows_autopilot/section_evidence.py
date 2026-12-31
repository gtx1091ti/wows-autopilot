"""Local evidence of WoWS compartment saturation from own main hits only.

A reduction in direct-hit damage is not an observation of exact section HP.
Keep separate compartments and conservative, revocable evidence. No command
or weapon permission is inferred here.
"""
from dataclasses import dataclass,field
from math import isfinite

from .fleet_weapons import own_id

OTHER,STRUCTURE,CASEMATE,UPPER_CASEMATE,BOW,STERN=range(6)
FRESH=(1.,)*6
STRUCTURE_REDUCED=(1.,.5,1.,1.,1.,1.)
NAMES=('other','superstructure','casemate','upper_casemate','bow','stern')
# Only materials with one unambiguous compartment. Composite materials,
# bulges, shields, guns, barbettes and module damage are not receipts.
MATERIAL={}
for index,values in (
        (STRUCTURE,(89,90,107,108,109,131,132,133,206,207)),
        (CASEMATE,(19,55,56,57,58,110,115,116,117,118,198,199,234,235)),
        (UPPER_CASEMATE,(20,84,85,86,87,88,119,120,121,122,200,201,236,237)),
        (BOW,(46,47,48,49,50,51,71,123,124,125,126,202,203)),
        (STERN,(72,91,92,93,94,95,96,127,128,129,130,204,205))):
    MATERIAL.update(dict.fromkeys(values,index))


def _positive(v):
    return type(v) in (int,float) and isfinite(v) and v>0


@dataclass
class _Hull:
    ui: int
    parameter: int
    hp: float
    factors: tuple=FRESH
    hits: dict=field(default_factory=dict)

    def account(self,section,alpha,damage):
        # Require a normal hit as a reference, then repeated reductions.
        # Ignore zero, nonstandard results and a single boundary hit. The
        # 33%, 16.5% and 10% amounts are rounded by the client.
        if not _positive(damage) or not _positive(alpha):return
        scale=next((s for s in (.33,.165,.10) if abs(damage-alpha*s)<=1.),None)
        if scale is None:return
        if scale==.33:
            self.hits[section]=(0,0)
            self.factors=self.factors[:section]+(1.,)+self.factors[section+1:]
            return
        if section not in self.hits:return
        reduced,full=self.hits[section]
        reduced+=1
        full+=int(scale==.10)
        self.hits[section]=(reduced,full)
        if reduced>=2:
            factor=10./33. if full>=2 else .5
            self.factors=self.factors[:section]+(factor,)+self.factors[section+1:]


class SectionEvidence:
    def __init__(self):
        self.context=None
        self.frame=-1
        self.last_event=-1
        self.tracks={}
        self.current={}

    def observe(self,frame,battery):
        own=frame.get('own_ship') or {}
        own_vehicle=(own.get('status') or {}).get('vehicle_id')
        capture=((frame.get('probe_sampling') or {}).get('capture_limits') or {}).get('id')
        context=(frame.get('session'),frame.get('battle_serial'),capture,own_vehicle,own_id(frame))
        if self.context!=context:
            self.__init__()
            self.context=context
        seq=frame.get('sequence')
        if not (type(seq)is int and seq>self.frame and type(own_vehicle)is int and own_vehicle>0
                and own.get('teamId') is not None and capture and context[0]):
            return
        self.frame=seq
        self.current.clear()
        entities=(frame.get('components') or {}).get('visible_entities') or {}
        seen=set()
        for ship in frame.get('visible_ships') or ():
            if (ship.get('teamId') in (None,own['teamId']) or ship.get('alive')!=1):continue
            ui=ship.get('uiId')
            bind=ship.get('parameter_binding') or {}
            pid=bind.get('parameter_id')
            row=entities.get(str(ui)) or {}
            vehicle=(row.get('vehicle') or {}).get('id')
            hp=(row.get('health') or {}).get('value')
            if (not all(type(x)is int and x>0 for x in (ui,vehicle,pid)) or
                    bind.get('ui_id')!=ui or own_vehicle==vehicle or not _positive(hp)):continue
            if vehicle in seen:
                self.current.pop(vehicle,None)
                self.tracks.pop(vehicle,None)
                continue
            seen.add(vehicle)
            track=self.tracks.get(vehicle)
            # Healing and a changed entity binding both invalidate old
            # local evidence. Never attribute a whole-ship HP loss to a site.
            if track is None or (track.ui,track.parameter)!=(ui,pid) or hp>track.hp+1.:
                track=self.tracks[vehicle]=_Hull(ui,pid,hp)
            track.hp=hp
            self.current[vehicle]=track
        events=(frame.get('battle_feedback') or {}).get('events') or ()
        for item in events:
            if not isinstance(item,dict) or item.get('event')!='onReceiveShellInfo':continue
            event=item.get('sequence')
            if (type(event)is not int or event<=self.last_event or
                    (item.get('session'),item.get('battle_serial'),item.get('capture_id'))!=context[:3]):continue
            self.last_event=event
            stamp=item.get('game_clock')
            if (item.get('payload_truncated') is not False or not _positive(stamp) or
                    not 0<=frame['game_clock']-stamp<=1.):continue
            args=(item.get('payload') or {}).get('args')
            if not isinstance(args,(list,tuple)) or len(args)<7:continue
            victim,shooter,ammo,material,_,_,damage=args[:7]
            if (not all(type(v)is int for v in (victim,shooter,ammo,material))
                    or shooter!=own_vehicle or victim not in self.current):continue
            shot=battery.get(ammo)
            part=MATERIAL.get(material)
            if shot and shot.ship==context[-1] and part:
                self.current[victim].account(part,shot.alpha,damage)

    def factors(self,ui,parameter):
        matched=[s.factors for s in self.current.values() if (s.ui,s.parameter)==(ui,parameter)]
        return matched[0] if len(matched)==1 else FRESH
