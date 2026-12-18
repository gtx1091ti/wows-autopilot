"""Structured secondary targeting and consumables, with observed acknowledgments."""
from copy import deepcopy
from .viewport_contract import ClientRect, hud_marker_point
from .consumable_observation import (acknowledge_consumable, consumable_trigger,
    CONSUMABLE_BINDINGS, consumable_identity)
from .consumable_keys import command_for_identity
from .combat_instruction import INSTRUCTION, observe_meter

CONSUMABLES={name:spec['icon'] for name,spec in CONSUMABLE_BINDINGS.items()}

SECONDARY_RETRY_SECONDS=2.  # battle 11: lock clicks are camera-neutral; a missed lock is retried quickly
SECONDARY_ATTEMPT_RESET_SECONDS=12.

class BattleSupport:
    def __init__(self,secondary_range=12.5,dwell=12,max_attempts_per_state=2,allowed_kinds=None,allowed_consumable_names=None):
        if type(max_attempts_per_state) is not int or not 1<=max_attempts_per_state<=5:raise ValueError('bounded support attempts required')
        self.secondary_range=secondary_range;self.dwell=dwell;self.context=None
        self.pending={};self.suppressed_until={};self.confirmed_target=None;self.lock_since=0
        self.last_marker_miss=None
        self.max_attempts_per_state=max_attempts_per_state;self.attempts={};self.attempt_expiry={}
        self.allowed_kinds=frozenset(('secondary_lock','consumable') if allowed_kinds is None else allowed_kinds)
        if not self.allowed_kinds<={'secondary_lock','consumable'}:raise ValueError('unknown support input kind')
        self.last_consumable_keys={}
        self.last_binding_frame=None
        self.allowed_consumable_names=frozenset(CONSUMABLES if allowed_consumable_names is None else allowed_consumable_names)
        if not self.allowed_consumable_names<=set(CONSUMABLES):raise ValueError('unknown allowed consumable name')

    def attempt_key(self,token,target_id=None,view=None):
        if token in CONSUMABLES:return (token,self.consumables.get(CONSUMABLES[token],{}).get('num',0))
        return (token,target_id,view)

    def marker_hold_seconds(self,action,world,now):
        """Choose dwell for an already authorized click. Never schedule a retry."""
        miss=self.last_marker_miss
        if (miss is not None and self.context==(world.source_session,world.battle_serial)
                and action['target_id']==miss[0] and world.sequence>miss[1]
                and 0<=now-miss[2]<=SECONDARY_RETRY_SECONDS):
            return .125
        return .04

    def update(self,world,frame,now):
        context=(world.source_session,world.battle_serial)
        if context!=self.context:
            self.last_marker_miss=None
            self.last_consumable_keys.clear()
            self.last_binding_frame=None
            self.pending.clear();self.suppressed_until.clear();self.attempts.clear();self.attempt_expiry.clear();self.confirmed_target=None;self.context=context
        own=next(s for s in world.ships if s.own)
        self.consumables={v['icon']:v for v in world.consumables}
        # Refilling battle instructions are not API consumables. Keep only
        # the observed readiness in this local scheduling view, never in world.
        meter=observe_meter(frame)
        if meter and (meter['ready'] or meter['active']):
            self.consumables[INSTRUCTION]=dict(currentState=3 if meter['active'] else 0,num=-1)
        # Live battle 11 (363-412 s): two failed clicks per (target, view) exhausted the budget for the rest of the
        # target's life, so a later wide view never re-clicked. Failed secondary attempts now expire.
        for key,expiry in list(self.attempt_expiry.items()):
            if now>=expiry:self.attempt_expiry.pop(key);self.attempts.pop(key,None)
        priorities=[s.entity_id for s in world.ships if s.secondary_priority is True and
                    s.alive and s.team_id!=own.team_id]
        target=priorities[0] if len(priorities)==1 else None
        if target!=self.confirmed_target:
            self.confirmed_target=target;self.lock_since=now
            if target is not None:
                if self.last_marker_miss and self.last_marker_miss[0]==target:
                    self.last_marker_miss=None
                for key in list(self.attempts):
                    if key[:2]==('secondary_lock',target):self.attempts.pop(key)
        for name,icon in CONSUMABLES.items():
            c=self.consumables.get(icon,{})
            if c.get('currentState')==3:self.attempts.pop((name,c.get('num',0)),None)
        events=[]
        for token,pending in list(self.pending.items()):
            if world.sequence<=pending['sequence']:continue
            action=pending['action'];confirmed=False
            negative=False
            if action['kind']=='secondary_lock':
                confirmed=target==action['target_id']
                # Canada/Faroe: all successful click ACKs arrived on the next
                # full frame. Require two distinct, explicit negative samples
                # before an early retry. Missing visibility is not a negative.
                marked=next((s for s in world.ships if s.entity_id==action['target_id'] and
                    s.alive and s.team_id!=own.team_id),None)
                if not confirmed and pending.get('last_check')!=world.sequence:
                    pending['last_check']=world.sequence
                    pending['negatives']=(pending.get('negatives',0)+1 if marked and
                        marked.secondary_priority is False else 0)
                negative=pending.get('negatives',0)>=2 and now-pending['time']>=.7
            else:
                c=self.consumables.get(CONSUMABLES[action['name']],{})
                if pending.get('consumable_binding'):
                    proof=acknowledge_consumable(pending['consumable_binding'],world,frame,world.game_clock+world.age_seconds,
                        battle_binding=pending['consumable_binding'].get('battle_binding'))
                    confirmed=proof['confirmed']
                else:confirmed=c.get('currentState')==3 or c.get('num',pending['charges'])<pending['charges']
            if confirmed or negative or now-pending['time']>=3:
                event={'action':action,'confirmed':confirmed,'sequence':world.sequence}
                if action['kind']=='secondary_lock':
                    # Two distinct negative samples are affirmative evidence.
                    # A timeout, lost visibility or ambiguous receipt is not.
                    self.last_marker_miss=(action['target_id'],world.sequence,now) if negative and not confirmed else None
                    event.update(negative_samples=pending.get('negatives',0),early_retry=negative,
                                 ack_elapsed_s=now-pending['time'])
                if pending.get('consumable_binding'):event.update(consumable_confirmation=proof,effect_verified=False)
                events.append(event)
                self.pending.pop(token)
                if confirmed:self.attempts.pop(pending.get('attempt_key'),None)
                if not confirmed:
                    retry_slot=(token,action['target_id']) if token=='secondary_lock' else token
                    # One more observation before retry. Existing per-view
                    # attempt caps and the battle-wide input budget still apply.
                    self.suppressed_until[retry_slot]=now+(.35 if negative else SECONDARY_RETRY_SECONDS)
                    if token=='secondary_lock':self.attempt_expiry[pending.get('attempt_key')]=now+SECONDARY_ATTEMPT_RESET_SECONDS
        # Bindings are private to this battle and can change while the UI
        # is open. Record transitions once, never assume a missing key.
        if 'consumable' in self.allowed_kinds and 'components' in frame and self.last_binding_frame!=world.sequence:
            self.last_binding_frame=world.sequence
            parameter=((frame.get('own_ship') or {}).get('parameter_binding') or {}).get('parameter_id')
            for name,icon in CONSUMABLES.items():
                if name not in self.allowed_consumable_names or icon not in self.consumables:continue
                binding=command_for_identity(frame,consumable_identity(name,parameter))
                key=binding.get('key') if binding else None
                if name in self.last_consumable_keys and key!=self.last_consumable_keys[name]:
                    events.append(dict(kind='consumable_binding_change',source_sequence=world.sequence,
                                       name=name,key=key,previous=self.last_consumable_keys[name],
                                       reason='observed' if key else 'no_unique_supported_command',input_sent=False))
                self.last_consumable_keys[name]=key
        return events

    def propose(self,world,frame,assessment,binding,now,target_id,*,resource=None):
        own=next(s for s in world.ships if s.own)
        if not own.alive or own.hp is None or not own.max_hp:return None
        enemies=[s for s in world.ships if s.alive and s.team_id!=own.team_id and s.distance_km is not None]
        threat_by_id={s['entity_id']:s for s in assessment.get('enemies',[])}
        def emergency(s):
            return (s.kind in ('Destroyer','Cruiser','Submarine') and s.distance_km<=6 and
                    threat_by_id.get(s.entity_id,{}).get('torpedo_threat')!='not_in_catalog_configuration')
        target=next((s for s in enemies if s.entity_id==target_id and s.distance_km>0),None)
        cameras=(frame.get('components') or {}).get('global',{}).get('camera',[])
        camera=cameras[0].get('data',{}) if len(cameras)==1 else {}
        binocular=camera.get('isBinocular')
        view=('scope' if binocular else 'wide') if type(binocular) is bool else None
        def available(token,target_id=None):
            retry_slot=(token,target_id) if token=='secondary_lock' else token
            return (token not in self.pending and now>=self.suppressed_until.get(retry_slot,0)
                    and self.attempts.get(self.attempt_key(token,target_id,view),0)<self.max_attempts_per_state)
        def ready(name):
            c=self.consumables.get(CONSUMABLES[name],{})
            return ('consumable' in self.allowed_kinds and name in self.allowed_consumable_names and
                    available(name) and c.get('currentState')==0 and (c.get('num',0)>0 or name in ('damage_control',INSTRUCTION) and c.get('num')==-1))
        for name in CONSUMABLES:
            if resource in (None,name) and ready(name):
                trigger=consumable_trigger(world,frame,name)
                if trigger['triggered']:
                    parameter=((frame.get('own_ship') or {}).get('parameter_binding') or {}).get('parameter_id')
                    command=command_for_identity(frame,consumable_identity(name,parameter))
                    return {'kind':'consumable','name':name,'key':command['key'] if command else None,
                            'reason':trigger['reason'],'trigger_evidence':trigger['evidence']}
        # Live battle 4: 68 secondary reviews returned nothing and no reason was recorded. Diagnostics only.
        if resource not in (None,'secondary_lock'):return None
        self.last_secondary_reason=('secondary_lock_not_allowed' if 'secondary_lock' not in self.allowed_kinds else
            'target_not_current_enemy' if target is None else 'already_confirmed' if target.entity_id==self.confirmed_target else
            'target_not_on_screen' if target.screen_xy is None else 'camera_animating' if camera.get('isAnimating') else
            'attempts_pending_or_suppressed' if not available('secondary_lock',target.entity_id) else None)
        if self.last_secondary_reason is not None:return None
        # Battle 8 (21973-22024 s): the requested secondary target alternated 44795/44786 every 4-5 s and every
        # alternation clicked, moving the confirmed priority back and forth. Keep a confirmed, alive priority in
        # secondary range unless the new request is a torpedo emergency and the confirmed one is not.
        held=next((s for s in enemies if s.entity_id==self.confirmed_target),None)
        if (target is not None and held is not None and held.entity_id!=target.entity_id and
                resource!='secondary_lock' and held.distance_km<=self.secondary_range and not (emergency(target) and not emergency(held))):
            self.last_secondary_reason='retain_confirmed_secondary_priority';return None
        stage=frame.get('components',{}).get('global',{}).get('stage',[])
        if len(stage)!=1:self.last_secondary_reason='stage_dimensions_unavailable';return None
        dims=stage[0]['data'];width=dims.get('width');height=dims.get('height')
        if not width or not height:self.last_secondary_reason='stage_dimensions_unavailable';return None
        try:
            x,y=hud_marker_point(target.screen_xy,dims,ClientRect(0,0,binding.width,binding.height))
        except ValueError:
            self.last_secondary_reason='target_outside_window';return None
        return {'kind':'secondary_lock','target_id':target.entity_id,'point':[x,y],'camera_view':view,
                'reason':'near torpedo threat' if emergency(target) else 'secondary target priority'}

    def submitted(self,action,world,now):
        token=action.get('name','secondary_lock')
        if token in self.pending:raise ValueError('action already awaiting acknowledgment')
        attempt_key=self.attempt_key(token,action.get('target_id'),action.get('camera_view'))
        if self.attempts.get(attempt_key,0)>=self.max_attempts_per_state:raise ValueError('support attempt budget exhausted for observed state')
        charges=self.consumables.get(CONSUMABLES[token],{}).get('num',0) if token in CONSUMABLES else 0
        self.attempts[attempt_key]=self.attempts.get(attempt_key,0)+1;self.attempt_expiry.pop(attempt_key,None)
        self.pending[token]={'action':action,'sequence':world.sequence,'time':now,'charges':charges,'attempt_key':attempt_key}
        if token=='secondary_lock':self.last_marker_miss=None
        if action.get('kind')=='consumable' and action.get('consumable_binding'):
            self.pending[token]['consumable_binding']=deepcopy(action['consumable_binding'])
