"""Controlled Yamato -> Des Moines -> Shimakaze trial schedule, no camera input."""
from threading import Lock


class ThreeClassTrainingCycle:
    PARAMETER_IDS=(4276041424,4273911792,4282267344)
    def __init__(self,max_distance_km=16.,*,skip_destroyer=False):
        self.max_distance=max_distance_km;self.step=0;self.identities={};self.context=None;self.guard=Lock()
        self.parameter_ids=self.PARAMETER_IDS[:2] if skip_destroyer else self.PARAMETER_IDS

    def __call__(self,world,default_target):
        context=(world.source_session,world.battle_serial)
        own=next(s for s in world.ships if s.own)
        enemies=[s for s in world.ships if s.alive and s.team_id!=own.team_id]
        with self.guard:
            if self.context is not None and self.context!=context:raise ValueError('training cycle battle changed')
            self.context=context
            for parameter in self.parameter_ids:
                candidates=[s for s in enemies if s.parameter_id==parameter]
                if len(candidates)>1:raise ValueError('training cycle requires one ship of each requested type')
                if candidates:
                    ident=candidates[0].entity_id
                    if parameter in self.identities and self.identities[parameter]!=ident:raise ValueError('training target identity replaced')
                    self.identities[parameter]=ident
            parameter=self.parameter_ids[self.step%len(self.parameter_ids)]
            target=next((s for s in enemies if s.parameter_id==parameter and s.distance_km is not None
                         and s.distance_km<=self.max_distance),None)
            return target.entity_id if target else None

    def observe_outcome(self,shot):
        with self.guard:
            expected=self.identities.get(self.parameter_ids[self.step%len(self.parameter_ids)])
            if shot['target_id']!=expected or shot['number']!=self.step+1:raise ValueError('outcome does not match controlled cycle')
            self.step+=1

    def report(self):
        with self.guard:return {'parameter_ids':self.parameter_ids,'resolved_target_ids':dict(self.identities),'completed_shots':self.step}
