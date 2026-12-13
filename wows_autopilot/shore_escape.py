"""Local helm selection during a strategically requested shoreline release."""
from dataclasses import asdict
from .control_rollout import Controls


class ShoreEscape:
    def __init__(self):
        self.denied_since=None
        self.last_clock=None
        self.rudder_intent=None

    def reset(self):
        self.denied_since=None
        self.last_clock=None
        self.rudder_intent=None

    def choose(self,clock,current,validate):
        if self.last_clock is not None and not 0<=clock-self.last_clock<=1.5:
            self.reset()
        self.last_clock=clock
        trials=[]
        if current.telegraph>0:
            neutral=Controls(0,current.rudder)
            proof=validate(neutral)
            if proof['allowed'] and proof.get('reachable_controls')==asdict(neutral):
                self.rudder_intent=None
                self.denied_since=None
                return neutral,dict(reason='remove_ahead_thrust_on_contact',
                                    trials=[dict(gear=0,rudder=current.rudder,allowed=True,reasons=[],
                                                 lowering_checks=proof.get('shore_relief',[]))],reverse_denied_seconds=0.)
        # If the helm is centered, try both full-rudder directions in addition
        # to holding center; otherwise the opposite command mirrors the actual helm.
        rudders=(0,-2,2) if current.rudder==0 else (current.rudder,0,-current.rudder)
        def best(gear):
            scores={}
            intent=self.rudder_intent
            continuing=intent is not None and intent.telegraph==gear and intent.rudder!=current.rudder
            candidates=tuple(dict.fromkeys((*rudders,intent.rudder))) if continuing else rudders
            if current.rudder==0:candidates=(*candidates,-1,1)
            for rudder in candidates:
                desired=Controls(gear,rudder)
                proof=validate(desired)
                forecast=next((b for b in proof.get('shore_relief',[]) if b['mode']=='ack_paced_convergence'),{})
                gain=forecast.get('terminal_tip_gain_km')
                eligible=proof['allowed'] and gain is not None and proof.get('reachable_controls')==asdict(desired)
                trials.append(dict(gear=gear,rudder=rudder,allowed=eligible,terminal_tip_gain_km=gain,
                                   reasons=sorted({h['kind'] for h in proof['hazards']})))
                if eligible:scores[rudder]=gain
            original=[r for r in rudders if r in scores]
            if not original:return None
            ranked=max(original,key=scores.get)
            if current.rudder in scores:
                if continuing and intent.rudder in scores and scores[intent.rudder]>scores[ranked]+1e-12:
                    ranked=intent.rudder
                if scores[ranked]-scores[current.rudder]<=.001+1e-12:
                    ranked=current.rudder
                elif current.rudder==0 and abs(ranked)==2:
                    intermediate=ranked//2
                    if (intermediate in scores and scores[intermediate]>scores[current.rudder]+.001
                            and scores[ranked]-scores[intermediate]<=.001+1e-12):
                        ranked=intermediate
            return Controls(gear,ranked)
        chosen=best(-1)
        if chosen is not None:
            self.denied_since=None;reason='reverse_clearance'
        else:
            if self.denied_since is None:self.denied_since=clock
            reason='waiting_for_reverse_clearance'
            if clock-self.denied_since>=3:
                chosen=best(1)
                reason='forward_clearance' if chosen else 'escape_blocked'
        previous=self.rudder_intent
        self.rudder_intent=chosen if chosen and chosen.rudder!=current.rudder else None
        if (chosen and chosen.rudder==current.rudder and previous and previous.telegraph==chosen.telegraph
                and previous.rudder!=current.rudder and any(t['allowed'] and t['gear']==previous.telegraph
                and t['rudder']==previous.rudder for t in trials)):
            self.rudder_intent=previous
        return chosen or Controls(0,current.rudder),dict(reason=reason,trials=trials,
                          reverse_denied_seconds=0 if self.denied_since is None else clock-self.denied_since)
