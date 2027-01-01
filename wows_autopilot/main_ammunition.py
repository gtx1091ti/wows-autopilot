"""Role-bound main shell selection. A key receipt never counts as loaded ammunition."""
from .client_data import profile as client_profile
from .fleet_weapons import battery, own_id, shell_type
from .weapon_ui import observed_weapon_mode


def selected_shell(frame,parameter):
    """The selfVehicle ammo index can stay zero for both AP and HE."""
    if str(frame.get('game_version','')).split(',')[-1].strip()!=client_profile.build() or own_id(frame)!=parameter:
        return None
    own=frame.get('own_ship') or {}
    if own.get('alive')!=1 or frame.get('battle_started') is not True or observed_weapon_mode(frame)!=0:
        return None
    fc=own.get('fire_control') or {}
    ammo_id=(fc.get('selected_ammo_ids') or {}).get('main')
    detail=(fc.get('ammo_parameters') or {}).get('main') or {}
    name=shell_type(parameter,ammo_id)
    if not name or detail.get('id')!=ammo_id or detail.get('ammoType')!=name:
        return None
    return name


class MainHESelection:
    """Two short slot-1 pulses, scheduled without waiting in the tactical loop.

    Build 13699633 uses CMD_AMMO_SLOT_1 for HE on the registered HE roles.
    A single press may only queue a change. Verify a new observation of the
    selected shell separately from turret readiness and the fast shot lease.
    """
    def __init__(self,parameter):
        from .ship_roles import role_for
        if role_for(parameter).main_ammunition!='HE':
            raise ValueError('automatic HE selection requires a matching combat role')
        self.parameter=parameter
        self.he_id=battery(parameter)['shells']['HE']['id']
        self.state=None
        self.reset()

    def reset(self):
        self.request_frame=None
        self.sent=0
        self.attempts=0
        self.next_press=0.
        self.status='awaiting_battery'
        self.recovery_used=False

    def update(self,frame,ui,now,*,may_press,send,events,budget,helm_ack_frame=None):
        seq=frame['sequence']
        shell=selected_shell(frame,self.parameter)
        def state(name):
            self.status=name
            if name!=self.state:
                self.state=name
                events.append(dict(kind='main_shell_status',source_frame=seq,game_clock=now,
                    desired='HE',selected=shell,expected_id=self.he_id,state=name,attempts=self.attempts))
            return name=='he_selected'
        if not shell or not ui or ui.get('state')!='decoded_ui_observation':
            return state('awaiting_battery')
        if shell=='HE':
            if self.request_frame is not None and seq<=self.request_frame:
                return state('awaiting_fresh_shell')
            self.sent=self.attempts=0
            self.request_frame=None
            self.recovery_used=False
            return state('he_selected')
        if now<self.next_press:
            return state('awaiting_shell_ack')
        if self.sent==2:
            if seq<=self.request_frame:
                return state('awaiting_shell_ack')
            # Some clients ignore every key during the first few seconds.
            # Keep the final pair for a *later observed* helm response.
            # Do not alternate status on fast ticks with no active lease.
            if self.attempts>=2 and (self.recovery_used or type(helm_ack_frame) is not int
                    or not self.request_frame<helm_ack_frame<=seq):
                return state('he_not_confirmed')
            if not may_press:return state('he_not_confirmed')
            if budget<2:return state('shell_budget_exhausted')
            if self.attempts>=2:
                self.recovery_used=True
                events.append(dict(kind='main_shell_recovery',source_frame=seq,
                    last_request_frame=self.request_frame,helm_ack_frame=helm_ack_frame))
            self.sent=0
        if not may_press:
            return state('awaiting_shell_ack' if self.sent else 'pending_automatic_selection')
        if budget<2-self.sent:return state('shell_budget_exhausted')
        if self.sent==0:self.attempts+=1
        send(self.sent+1)
        self.request_frame=seq
        self.sent+=1
        self.next_press=now+(.12 if self.sent==1 else 2.)
        return state('selecting_he' if self.sent==1 else 'awaiting_shell_ack')
