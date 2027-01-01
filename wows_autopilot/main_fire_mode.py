"""SAP mode intent, observed binding and acknowledgement for a single battle.

Mode selection cannot create lock, authorize fire or infer loaded state from
a key press. The executor keeps the gun view and target track throughout.
"""
from .client_data import profile as client_profile
from .consumable_keys import FIRE_MODE_COMMAND, command_peers, observed_control
from .fast_weapon_observation import release_observation_matches
from .fleet_weapons import own_id
from .weapon_ui import observed_weapon_mode


def active_round(frame,pair):
    own=frame.get('own_ship') or {}
    if (str(frame.get('game_version','')).split(',')[-1]!=client_profile.build() or
            frame.get('battle_started') is not True or own.get('alive')!=1 or
            observed_weapon_mode(frame)!=0):
        return None
    fc=own.get('fire_control') or {}
    current=(fc.get('selected_ammo_ids') or {}).get('main')
    info=(fc.get('ammo_parameters') or {}).get('main')
    return next((s for s in pair if s.ship==own_id(frame) and s.ammo==current and s.matches(info)),None)


def binding(frame,active):
    own=frame.get('own_ship') or {}
    command=own.get('main_fire_mode')
    if (not isinstance(command,dict) or command.get('cmd_name')!=FIRE_MODE_COMMAND or
            command.get('own_parameter_id')!=active.ship or command.get('ammo_id')!=active.ammo):
        return None
    peers=command_peers(frame)
    return observed_control(command,peers,fire_mode=True,frame=frame)[0] if command in peers else None


def mode_intent(core,frame,world,preparation,lead,now):
    """Accept only the current view's own, matched full and fast shell identity."""
    if not core.sap_modes or core.impact_wait or preparation.get('state')!='structured_aim_ready':
        return None
    active=active_round(frame,core.sap_modes)
    tid=preparation.get('target_id')
    sample=preparation.get('motion') or {}
    selection=lead.get('impact_selection') or {}
    mode=selection.get('mode_choice') or {}
    weapon=preparation.get('weapon_observation')
    if (not active or not mode.get('switch') or active.ammo!=mode.get('observed_ammo')
            or core.ammo_id!=active.ammo or not core.surface_round or
            mode.get('desired_ammo')!=core.sap_modes[0 if active.alternate else 1].ammo or
            (not active.alternate and not mode.get('unlocked_parts')) or
            selection.get('method')!='fixed_penetration_area' or
            selection.get('shell_key')!=core._round().identity or
            selection.get('selected_part')!=lead.get('aim_part') or
            not isinstance(weapon,dict) or not weapon.get('observation_id') or
            weapon.get('flight_time_s')!=lead.get('flight_time_s') or
            (selection.get('impact_pose') or {}).get('flight_time_s')!=lead.get('flight_time_s') or
            selection.get('target_parameter_id')!=preparation.get('target_parameter_id') or
            core.context!=(world.source_session,world.battle_serial,tid) or
            lead.get('target_id')!=tid or tuple(lead.get('context',()))!=core.context[:2] or
            frame.get('sequence')!=world.sequence or preparation.get('source_frame')!=world.sequence or
            (frame.get('session'),frame.get('battle_serial'))!=core.context[:2] or
            lead.get('impact_sample')!=(sample.get('sequence'),sample.get('observed_at'),core._round().identity)
            or lead.get('contact_generation')!=sample.get('contact_generation')
            or not release_observation_matches(weapon,world,frame,tid,now,ammo_id=active.ammo)):
        return None
    control=binding(frame,active)
    if not control:return None
    return dict(context=core.context,seq=world.sequence,ship=active.ship,observed=active.ammo,
                desired=mode['desired_ammo'],parts=tuple(mode['unlocked_parts']),
                binding=control,weapon_id=weapon['observation_id'])


class ModeFeedback:
    """A single unacknowledged toggle blocks the old round, never queues another."""
    def __init__(self):
        self.pending=None
        self.unresponsive=None
        self.last_sent=-1

    def may_request(self,intent):
        return (self.pending is None and intent is not None and intent['seq']>self.last_sent
                and intent['observed']!=self.unresponsive)

    def sent(self,intent,now):
        if not self.may_request(intent):
            raise ValueError('duplicate or uncertain main mode command')
        self.last_sent=intent['seq']
        self.pending=(intent,now)

    def observe(self,core,frame,now,events):
        current=active_round(frame,core.sap_modes)
        if not current or current.ammo!=core.ammo_id or core.impact_wait:
            return self.pending is not None
        if self.unresponsive is not None and current.ammo!=self.unresponsive:
            self.unresponsive=None
        if self.pending is None:return False
        request,when=self.pending
        if (frame['sequence']<=request['seq'] or frame['game_clock']<=when or
                request['context'][:2]!=(frame['session'],frame['battle_serial']) or
                request['ship']!=current.ship):
            return True
        acknowledged=current.ammo==request['desired']
        if not acknowledged:
            # No inferred success, and no blind toggle retry. A newly
            # confirmed old ID can resume using only that actual round;
            # the normal fast-weapon check still applies before any shot.
            if frame['game_clock']-when<2. or current.ammo!=request['observed']:return True
            self.unresponsive=current.ammo
        self.pending=None
        events.append(dict(kind='main_mode_feedback',source_frame=frame['sequence'],
            observed_ammo=current.ammo,desired_ammo=request['desired'],confirmed=acknowledged,
            request_frame=request['seq'],game_clock=now))
        return False
