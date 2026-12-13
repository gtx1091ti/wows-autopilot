"""Explicit training target schedule, selected from global structural geometry."""
from math import atan2,pi
from threading import Event


class TrainingTargetHandoff:
    def __init__(self):
        self.advance=Event();self.selection=None;self.context=None

    def __call__(self,world,default_target):
        context=(world.source_session,world.battle_serial)
        if self.context is not None and context!=self.context:raise ValueError('handoff battle changed')
        self.context=context
        own=next(s for s in world.ships if s.own)
        enemies=[s for s in world.ships if s.alive and s.team_id!=own.team_id and s.metric_xz_km]
        if self.selection is None:
            yamatos=[s for s in enemies if s.parameter_id==4276041424]
            germans=[s for s in enemies if s.parameter_id==4074714928]
            if len(yamatos)!=1 or len(germans)!=2 or own.metric_xz_km is None:return None
            def bearing(s):return atan2(s.metric_xz_km[0]-own.metric_xz_km[0],s.metric_xz_km[1]-own.metric_xz_km[1])
            other=yamatos[0]
            first=max(germans,key=lambda s:abs((bearing(s)-bearing(other)+pi)%(2*pi)-pi))
            self.selection=(first.entity_id,other.entity_id)
        target=self.selection[int(self.advance.is_set())]
        return target if any(s.entity_id==target for s in enemies) else None

    def observe_outcome(self,shot):
        if self.selection is None or shot['target_id']!=self.selection[0] or shot['number']!=1:
            raise ValueError('handoff requires completed first-target shot')
        self.advance.set()
