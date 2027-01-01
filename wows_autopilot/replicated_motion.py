"""Schema-bound delayed measurements joined to freshly visible UI ship IDs."""
from .client_data import profile as client_profile
from math import isfinite
import struct


class ReplicatedMotion:
    # Audited current-build scalar property indices. Initial values are not
    # invented when a property has not changed in the observed stream.
    FIELDS={4:('isOnForsage','?'),8:('speedSignDir','b'),9:('enginePower','B'),
            10:('engineDir','b'),25:('serverSpeedRaw','H'),38:('maxServerSpeedRaw','I'),40:('ruddersAngle','f')}

    def __init__(self,build):
        if build!=client_profile.build():raise ValueError('unverified replica schema build')
        self.context=None;self.stream=None;self.visible={};self.states={};self.last_ui_clock=None;self.last_sequence=None

    def bind_visible(self,world,stream_identity):
        context=(world.source_session,world.battle_serial)
        if not 0<=world.age_seconds<=1:raise ValueError('fresh UI visibility observation required')
        if context!=self.context or stream_identity!=self.stream:
            self.states={};self.last_sequence=None
        elif self.last_sequence is not None and world.sequence<=self.last_sequence:
            raise ValueError('UI binding must advance')
        visible={s.entity_id:s.replicated_entity_id for s in world.ships
                 if s.alive and s.replicated_entity_id is not None}
        if len(set(visible.values()))!=len(visible):raise ValueError('ambiguous UI/network entity binding')
        self.context=context;self.stream=stream_identity;self.visible=visible
        self.states={e:v for e,v in self.states.items() if e in visible.values()}
        self.last_ui_clock=world.game_clock;self.last_sequence=world.sequence

    def ingest(self,packet,stream_identity):
        if self.context is None or stream_identity!=self.stream:raise ValueError('packet stream does not match current battle binding')
        if packet.kind==10:
            if len(packet.payload)!=45:raise ValueError('position packet layout changed')
            entity,space,*values,ground=struct.unpack('<II9fB',packet.payload)
            if entity not in self.visible.values():return
            position=values[:3];rotation=values[6:9]
            if not all(isfinite(v) for v in (*position,*rotation)):raise ValueError('nonfinite position/heading')
            state=self.states.setdefault(entity,{'fields':{}})
            if packet.clock>=state.get('position_clock',-1):
                state.update(position_native=tuple(position),rotation=tuple(rotation),position_clock=packet.clock)
        elif packet.kind==7:
            if len(packet.payload)<12:raise ValueError('property header incomplete')
            entity,field,length=struct.unpack_from('<III',packet.payload)
            if entity not in self.visible.values() or field not in self.FIELDS:return
            name,fmt=self.FIELDS[field]
            if length!=struct.calcsize('<'+fmt) or len(packet.payload)!=12+length:
                raise ValueError('motion property layout changed')
            value=struct.unpack_from('<'+fmt,packet.payload,12)[0]
            if isinstance(value,float) and not isfinite(value):raise ValueError('nonfinite motion field')
            state=self.states.setdefault(entity,{'fields':{}});previous=state['fields'].get(name)
            if previous is None or packet.clock>=previous['last_change_clock']:
                state['fields'][name]={'raw':value,'last_change_clock':packet.clock}

    def observation(self,ui_id,now_game,replay_clock_bounds,*,caught_up,maximum_age_s=2.5):
        base={'state':'waiting_for_fresh_visible_binding','input_sent':False,'weapon_release_authorized':False}
        if (self.last_ui_clock is None or not isfinite(now_game) or not 0<=now_game-self.last_ui_clock<=1 or ui_id not in self.visible):return base
        if not caught_up:return dict(base,state='historical_backlog_not_current')
        state=self.states.get(self.visible[ui_id],{})
        if 'position_clock' not in state:return dict(base,state='waiting_for_position')
        if replay_clock_bounds is None:return dict(base,state='waiting_for_clock_alignment')
        if (len(replay_clock_bounds)!=2 or not all(isfinite(v) for v in replay_clock_bounds) or
            replay_clock_bounds[0]>replay_clock_bounds[1] or not isfinite(maximum_age_s) or not 0<maximum_age_s<=5):
            raise ValueError('bounded replay clock and age limit required')
        age=tuple(t-state['position_clock'] for t in replay_clock_bounds)
        if age[0]<0:return dict(base,state='clock_alignment_inconsistent',age_bounds_s=age)
        if age[1]>maximum_age_s:return dict(base,state='motion_observation_expired',age_bounds_s=age)
        # A later property must not be mixed with an earlier position epoch.
        fields={k:dict(v) for k,v in state['fields'].items() if v['last_change_clock']<=state['position_clock']}
        return dict(base,state='delayed_motion_observation',context=self.context,source_ui_frame=self.last_sequence,
            ui_id=ui_id,replicated_entity_id=self.visible[ui_id],position_native=state['position_native'],rotation=state['rotation'],
            observed_replay_clock=state['position_clock'],age_bounds_s=age,fields=fields,
            position_is_current=False,rudder_is_command_target=True,engine_direction_is_velocity_sign=False,
            initial_property_state_complete=False)
