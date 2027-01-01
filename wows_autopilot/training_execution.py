"""Training-only bridge from passive strategy to the single input owner.

Neither a replay proposal nor this gate proves a weapon solution. The actual
main executor still owns lock, projection, reload and pre-press validation.
"""
from dataclasses import asdict
from copy import deepcopy
from math import isclose
import time

from .navigation_validation import maneuver_only_hold
from .viewport_contract import ClientRect, hud_marker_point, validate_stage_client_mapping
from .control_feedback import navigation_interval
from .observation_expiry import ObservationExpired
from .training_scope import BoundedTrainingScope
from .weapon_ui import observed_weapon_mode
from .windows_input import CTRL_HOVER_MS, InputPreconditionRejected, WindowBinding
from .world_state import component_rows, number, vector
from .consumable_observation import VALID_STATE, decode_consumable_observation, acknowledge_consumable, CONSUMABLE_BINDINGS
from .combat_instruction import INSTRUCTION, clear_secondary_target


class NavigationHandoff(InputPreconditionRejected):
    """The active helm window has closed before key-down."""


class ObservationLeaseExpired(ObservationExpired):
    """An original navigation/camera order expired before the next operation."""


class NavigationCheckExpired(ObservationLeaseExpired):
    """A completed geometric check aged out before any axis was authorized."""


class TrainingExecutionGate:
    def __init__(self, scope, *, clock=time.monotonic):
        if not isinstance(scope, BoundedTrainingScope):
            raise ValueError('bounded training scope required')
        self.scope, self.clock = scope, clock
        self.world = self.frame = self.lease = self.decision = None
        self.anchor_game = self.anchor_mono = None
        self.serial = 0
        self.receipts = []
        self.input_events = []
        self.accepted_focus = self.accepted_controls = None
        self.accepted_depth = self.depth_reserved = None
        # A torpedo slot can have a different owner from the gunner. Never
        # copy its owner into the main-battery lease or the steering target.
        self.torpedo_handoff = None
        self.knife_main_check = None
        self.navigation_cutoff = None
        self.navigation_permit = None
        self.last_navigation_input = float('-inf')
        self.helm_sent_at = {}
        self.accepted_secondary_order = None
        self.secondary_permit = None
        self.secondary_binding = None
        self.last_camera_input_game_clock = float('-inf')
        self.consumable_permit = None
        self.consumable_pending = {}
        self.consumable_attempted_epochs = set()
        self.consumable_acknowledgments = []

    def observe(self, world, frame, now_game, now_monotonic):
        self.scope.observe(world, frame, now_game=now_game, now_monotonic=now_monotonic)
        controls=getattr(self,'battle_keys',None)
        if controls is not None:controls.observe(frame)
        if self.world is None or self.world.sequence != world.sequence:
            self.navigation_permit = None
            self.secondary_permit = None
            self.consumable_permit = None
        self.world, self.frame = world, frame
        self.anchor_game, self.anchor_mono = now_game, now_monotonic
        self._observe_consumable_acknowledgments(now_game,now_monotonic)

    def times(self):
        mono = self.clock()
        if self.anchor_mono is None:
            raise ValueError('training observation unavailable')
        return dict(now_game=self.anchor_game+mono-self.anchor_mono, now_monotonic=mono)

    def accept(self, decision):
        proposal = (decision.get('foundation') or {}).get('proposal')
        if proposal is None:
            raise ValueError('whole-battle proposal required')
        lease = self.scope.lease(proposal, self.world, self.frame, **self.times())
        focus = decision.get('focus_id')
        if focus is not None and str(focus) != lease.target_id:
            raise ValueError('execution target differs from strategic target')
        expected = proposal['execution']['steeringProposal']
        control = decision['navigation']['control']
        if not decision['navigation'].get('foundation_safety_override') and control != {
                'telegraph': expected['gear'], 'rudder': expected['rudder']}:
            raise ValueError('execution controls differ from strategic proposal')
        expiry = lease.effective_expires_at
        report = decision.get('weapon_preparation') or {}
        secondary = [o for o in report.get('orders', []) if o.get('weapon') == 'secondary']
        if len(secondary)>1:
            raise ValueError('one accepted secondary order required')
        if secondary and (decision.get('world') is None or
                          secondary[0].get('source_frame')!=decision['world'].sequence or
                          secondary[0].get('context')!=decision['world'].source_session+'/'+str(decision['world'].battle_serial)):
            raise ValueError('secondary order must belong to the accepted decision observation')
        for order in report.get('orders', []):
            if order['weapon'] != 'main':
                continue
            if order['target_id'] != focus:
                raise ValueError('main order differs from strategic target')
            order['expires_at'] = min(order['expires_at'], expiry)
            # A local evasive maneuver invalidates the old fire posture.
            if decision['navigation'].get('foundation_safety_override'):
                order['target_id'] = None
                report['view_task'] = None
        decision['training_lease'] = asdict(lease)
        decision['training_experiment'] = True
        self.lease, self.decision = lease, decision
        self.accepted_focus = focus
        self.accepted_controls = dict(control)
        self.accepted_depth = deepcopy(((proposal.get('strategy') or {}).get('knife') or {}).get('depthCharge'))
        self.navigation_permit = None
        self.accepted_secondary_order = deepcopy(secondary[0]) if secondary else None
        self.secondary_permit = None
        self.consumable_permit = None
        accepted=self.times()
        decision['execution_acceptance']={'game_clock':accepted['now_game'],'monotonic':accepted['now_monotonic'],
                                         'observed_sequence':self.world.sequence}
        return lease

    def discard_decision(self):
        """Revoke old permits without losing acknowledgments of submitted inputs."""
        self.lease = self.decision = None
        self.accepted_focus = self.accepted_controls = self.accepted_secondary_order = None
        self.accepted_depth = None
        self.navigation_permit = self.secondary_permit = self.consumable_permit = None

    def current(self, decision=None):
        if self.lease is None or (decision is not None and decision is not self.decision):
            return False
        t = self.times()
        return (self.lease.issued_at <= t['now_game'] <= self.lease.effective_expires_at and
                t['now_monotonic'] <= self.lease.deadline_monotonic)

    def require(self, action, *, decision=None, io=None, fire_mode=None,consumable_name=None):
        if not self.current(decision):
            # Live battle 13 (11361.6 s): the lease was current when the step began and expired a few ms later at
            # commit_main; the plain ValueError ended the whole battle. A time-expired lease is recoverable for
            # every input kind: the runtime waits for the next order instead of exiting.
            if (action in ('camera','navigation','fire','secondary_lock','consumable','main_he','weapon_selection','torpedo_trial','depth_charge','main_fire_mode') and self.lease is not None
                    and (decision is None or decision is self.decision)):
                stamp=self.times()
                if (stamp['now_game']>self.lease.effective_expires_at or
                        stamp['now_monotonic']>self.lease.deadline_monotonic):
                    raise ObservationLeaseExpired('original strategic training lease unavailable: '+action+' expired')
            raise ValueError('original strategic training lease unavailable: '+action)
        if io is not None and (not isinstance(io, ScopedTrainingInput) or io.gate is not self):
            raise ValueError('scoped training input owner required')
        if (self.decision.get('focus_id') != self.accepted_focus or
                self.decision['navigation']['control'] != self.accepted_controls):
            raise ValueError('accepted strategic target or controls mutated')
        proposal = self.decision['foundation']['proposal']
        if ((proposal.get('tactical') or {}).get('side') != self.lease.side or
                (proposal.get('execution') or {}).get('fireTarget') != self.lease.target_id):
            raise ValueError('accepted main target or firing side mutated')
        if action == 'camera':
            preparation = self.decision.get('weapon_preparation') or {}
            view = preparation.get('view_task') or {}
            main = next((o for o in preparation.get('orders', []) if o['weapon'] == 'main'), None)
            if (view and (view.get('weapon') != 'main' or view.get('target_id') != self.accepted_focus) or
                    main and main['target_id'] != self.accepted_focus and
                    not self.decision['navigation'].get('foundation_safety_override')):
                raise ValueError('camera order differs from accepted strategic target')
        if action == 'fire':
            if observed_weapon_mode(self.frame) != 0:
                raise ObservationExpired('main weapon mode not confirmed on current HUD frame')
            from .fleet_weapons import own_id
            from .ship_identity import KNIFE_SHIPS,GUNBOATS
            owner=own_id(self.frame)
            shared_pass=owner in KNIFE_SHIPS or (owner in GUNBOATS and 'torpedo_trial' in self.scope.allowed_actions)
            if shared_pass and (not self.knife_main_check or
                    not self.knife_main_check(self.decision,self.times()['now_game'])):
                raise ObservationExpired('knife support fire no longer owns this target or view')
            if 'main_he' in self.scope.allowed_actions:
                from .main_ammunition import selected_shell
                if selected_shell(self.frame,own_id(self.frame))!='HE':
                    raise ObservationExpired('main HE selection not confirmed')
            if (self.decision['navigation'].get('foundation_safety_override') or
                    self.decision['navigation'].get('execution_hold') and not maneuver_only_hold(self.decision['navigation'].get('latest_execution_validation'))):
                raise ValueError('local safety maneuver holds strategic main fire')
            focus = self.decision.get('focus_id')
            if focus is None or str(focus) != self.lease.target_id:
                raise ValueError('strategic main-fire hold')
            preparation = self.decision.get('weapon_preparation') or {}
            view = preparation.get('view_task') or {}
            main = next((o for o in preparation.get('orders', []) if o['weapon'] == 'main'), None)
            if (main is None or main['target_id'] != focus or view.get('weapon') != 'main' or
                    view.get('target_id') != focus or self.times()['now_game'] > main['expires_at']):
                raise ValueError('strategic main order or view no longer permits fire')
            own = next((s for s in self.world.ships if s.own), None)
            if not own or not any(s.entity_id == focus and s.alive and s.team_id != own.team_id
                                  for s in self.world.ships):
                raise ValueError('strategic target no longer observed')
            from .ship_roles import main_target_permitted
            target=next(s for s in self.world.ships if s.entity_id==focus)
            if self.scope.battle_binding is not None and not main_target_permitted(
                    own_id(self.frame),getattr(target,'kind',None),getattr(target,'distance_km',None),
                    reach=(proposal.get('diagnostics') or {}).get('mainRangeKm')):
                raise ObservationExpired('target outside gunboat engagement window')
        return self.scope.check(self.lease, self.world, self.frame, action=action,
                                fire_mode=fire_mode,consumable_name=consumable_name, **self.times())

    def reserve(self, action, fire_mode=None,consumable_name=None):
        self.require(action, fire_mode=fire_mode,consumable_name=consumable_name)
        self.serial += 1
        receipt = self.scope.reserve('input-'+str(self.serial), self.lease, self.world, self.frame,
                                     action=action, fire_mode=fire_mode,consumable_name=consumable_name, **self.times())
        self.receipts.append(receipt)
        return receipt

    def authorize_navigation(self, key, validation):
        """Bind a fresh local path check to the exact next control transition."""
        self.navigation_permit = None
        self.require('navigation')
        if not isinstance(validation, dict) or validation.get('allowed') is not True:
            raise ValueError('current navigation path validation required')
        t = self.times()
        if (validation.get('source_sequence') != self.world.sequence or
                tuple(validation.get('context', ())) != (self.world.source_session, self.world.battle_serial) or
                validation.get('observed_game_clock') != self.world.game_clock or
                validation.get('desired_controls') != self.accepted_controls or validation.get('proposed_key') != key):
            raise ValueError('navigation validation does not match current strategy and frame')
        checked = validation.get('validation_game_clock')
        if type(checked) not in (float, int) or not 0 <= t['now_game']-checked <= .15:
            raise ObservationLeaseExpired('navigation path check expired')
        current_gear, current_rudder = self.world.telegraph, self.world.rudder_command
        desired = self.accepted_controls
        jammed=getattr(self.world,'jammed_axes',())
        from .control_feedback import next_axis
        from .control_rollout import Controls
        axis = next_axis(Controls(current_gear, current_rudder), Controls(desired['telegraph'], desired['rudder']), jammed)
        expected = ('w' if desired['telegraph'] > current_gear else 's') if axis == 'telegraph' else (
            ('e' if desired['rudder'] > current_rudder else 'q') if axis == 'rudder' else None)
        if key is None or key != expected:
            raise ValueError('navigation key is not the next observed control transition')
        self.navigation_permit = {'key': key, 'sequence': self.world.sequence,
                                  'expires': min(checked+.15, self.lease.effective_expires_at)}

    def authorize_helm(self,keys,proof):
        from .control_feedback import helm_axis
        self.navigation_permit=None
        self.require('navigation')
        t=self.times()
        if (not keys or len({helm_axis(k) for k in keys})!=len(keys)
                or proof.get('allowed') is not True or proof.get('authorized_axis_keys')!=list(keys)
                or proof.get('source_sequence')!=self.world.sequence or proof.get('observed_game_clock')!=self.world.game_clock
                or tuple(proof.get('context',()))!=(self.world.source_session,self.world.battle_serial)
                or proof.get('desired_controls')!=self.accepted_controls):
            raise ValueError('helm group does not match current validation and strategy')
        checked=proof['validation_game_clock']
        if not 0<=t['now_game']-checked<=.15:
            if t['now_game']-checked>.15:
                raise NavigationCheckExpired('helm group path check expired')
            raise ObservationLeaseExpired('invalid helm group path check time')
        for key in keys:
            axis=helm_axis(key)
            current=self.world.telegraph if axis=='telegraph' else self.world.rudder_command
            delta=self.accepted_controls[axis]-current
            if not delta or (delta>0)!=(key in ('w','e')) or axis in self.world.jammed_axes:
                raise ValueError('helm direction no longer matches observation')
        self.navigation_permit=dict(keys=list(keys),sequence=self.world.sequence,expires=min(checked+.15,self.lease.effective_expires_at))

    def consume_helm_step(self,key):
        from .control_feedback import helm_axis
        self.require('navigation');self.check_navigation_cutoff()
        t=self.times();permit=self.navigation_permit
        if not permit or key not in permit.get('keys',[]) or permit['sequence']!=self.world.sequence or t['now_game']>permit['expires']:
            raise ObservationLeaseExpired('fresh helm axis permit required')
        axis=helm_axis(key)
        if t['now_monotonic']-self.helm_sent_at.get(axis,float('-inf'))<navigation_interval(key):
            raise ValueError('helm axis pulse interval has not elapsed')
        self.reserve('navigation')
        permit['keys'].remove(key);self.helm_sent_at[axis]=self.last_navigation_input=t['now_monotonic']

    def check_navigation_cutoff(self):
        if self.navigation_cutoff is not None and self.clock() >= self.navigation_cutoff:
            raise NavigationHandoff('navigation handoff window')

    def consume_navigation(self, key):
        self.require('navigation')
        t = self.times()
        self.check_navigation_cutoff()
        permit = self.navigation_permit
        if (permit is None or permit['key'] != key or permit['sequence'] != self.world.sequence or
                t['now_game'] > permit['expires']):
            raise ValueError('fresh one-use navigation permit required')
        if t['now_monotonic']-self.last_navigation_input < navigation_interval(key):
            raise ValueError('navigation pulse interval has not elapsed')
        self.navigation_permit = None
        self.reserve('navigation')
        self.last_navigation_input = t['now_monotonic']

    def _check_secondary(self, action, world, frame, binding, secondary_range_km, *, headroom=0.):
        self.require('secondary_lock')
        order = self.accepted_secondary_order
        current_orders = (self.decision.get('weapon_preparation') or {}).get('orders', [])
        actual = [o for o in current_orders if o.get('weapon') == 'secondary']
        t = self.times()
        if (order is None or len(actual)!=1 or actual[0]!=order or order.get('action')!='priority_lock' or
                type(order.get('target_id')) is not int or order['target_id']<=0 or
                order.get('context')!=self.world.source_session+'/'+str(self.world.battle_serial) or
                type(order.get('source_frame')) is not int or order['source_frame']>world.sequence or
                not number(order.get('expires_at')) or not number(order.get('issued_at')) or t['now_game']<order['issued_at']):
            raise ValueError('current accepted secondary priority order required')
        view=(self.decision.get('weapon_preparation') or {}).get('view_task')
        if view and (view.get('weapon')!='main' or view.get('target_id')!=self.accepted_focus):
            raise ValueError('secondary priority may not acquire the main camera owner')
        if (t['now_game']+headroom>order['expires_at'] or t['now_game']+headroom>self.lease.effective_expires_at or
                t['now_monotonic']+headroom>self.lease.deadline_monotonic):
            raise InputPreconditionRejected('secondary priority order lacks remaining input headroom')
        if (not isinstance(action,dict) or action.get('kind')!='secondary_lock' or
                action.get('target_id')!=order['target_id']):
            raise ValueError('secondary click target differs from accepted order')
        identity = (world.source_session,world.battle_serial,world.sequence,world.game_clock)
        if (identity!=(self.world.source_session,self.world.battle_serial,self.world.sequence,self.world.game_clock) or
                identity!=(frame.get('session'),frame.get('battle_serial'),frame.get('sequence'),frame.get('game_clock'))):
            raise ValueError('secondary screen observation context changed')
        if (not 0<=t['now_game']-world.game_clock<=.15-headroom or not number(world.age_seconds) or
                not 0<=world.age_seconds<=.15-headroom or self.last_camera_input_game_clock>=world.game_clock):
            raise InputPreconditionRejected('secondary screen observation expired or camera changed after observation')
        if (not isinstance(binding,WindowBinding) or type(binding.width) is not int or type(binding.height) is not int or
                min(binding.width,binding.height)<=0 or
                self.secondary_binding is not None and binding!=self.secondary_binding):
            raise ValueError('secondary window binding changed or unavailable')
        own = next((s for s in world.ships if s.own),None)
        target = next((s for s in world.ships if s.entity_id==order['target_id']),None)
        raw = next((s for s in frame.get('visible_ships',[]) if s.get('uiId')==order['target_id']),None)
        if (own is None or target is None or target.own or target.alive is not True or target.team_id==own.team_id or
                raw is None or type(raw.get('alive')) not in (int,bool) or raw.get('alive')!=1 or
                raw.get('teamId')!=target.team_id or not number(target.distance_km) or
                target.distance_km<=0):
            raise ValueError('secondary priority needs a visible alive enemy at a measured distance')
        entity = frame.get('components',{}).get('visible_entities',{}).get(str(target.entity_id),{})
        if getattr(target,'secondary_priority',None) is True or (entity.get('target') or {}).get('atbaPriorityTarget') is True:
            raise InputPreconditionRejected('secondary priority target is already confirmed')
        screen=entity.get('screenPosition') or {}; xy=vector(screen.get('position'),('x','y'))
        distance=(entity.get('distance') or {}).get('distanceToShip')
        stages=component_rows(frame,'stage');cameras=component_rows(frame,'camera')
        if (screen.get('behindCamera') is not False or screen.get('extended') is not False or xy is None or
                target.screen_xy is None or tuple(target.screen_xy)!=xy or not number(distance) or
                not isclose(distance,target.distance_km,rel_tol=0.,abs_tol=1e-6) or len(stages)!=1 or len(cameras)!=1 or
                cameras[0].get('isAnimating') is not False or cameras[0].get('observing') is not False or
                cameras[0].get('isTactical') is not False or type(cameras[0].get('observedShipId')) is not int or
                cameras[0].get('observedShipId')!=(frame['own_ship'].get('status') or {}).get('vehicle_id')):
            raise ValueError('secondary target has no coherent current on-screen projection')
        validate_stage_client_mapping(frame,binding,require_physical=False)
        # Same reviewed marker-relative point used by BattleSupport. This is
        # cursor selection in the current view, never a camera tracking target.
        expected=hud_marker_point(xy,stages[0],ClientRect(0,0,binding.width,binding.height))
        point=action.get('point')
        if (not isinstance(point,(list,tuple)) or len(point)!=2 or any(type(v) is not int for v in point) or
                tuple(point)!=expected or not 0<=expected[0]<binding.width or not 0<=expected[1]<binding.height):
            raise ValueError('secondary click point is not the current projected target marker')
        return expected

    def secondary_available(self):
        budget=self.scope.budget
        return budget['reserved']['secondary_locks']<budget['limits']['secondary_locks']

    def authorize_secondary(self, action, world, frame, *, binding, secondary_range_km):
        """Authorize one same-screen priority click; never alter main intent."""
        self.secondary_permit=None
        point=self._check_secondary(action,world,frame,binding,secondary_range_km,headroom=.065)
        budget=self.scope.budget
        if not self.secondary_available():
            raise InputPreconditionRejected('secondary priority budget exhausted')
        self.secondary_binding=binding
        self.secondary_permit={'action':deepcopy(action),'point':point,'sequence':world.sequence,
            'lease':self.lease,'decision':self.decision,'binding':binding,'secondary_range_km':secondary_range_km}
        return {'allowed':True,'target_id':action['target_id'],'point':list(point),'source_sequence':world.sequence,
                'expires_at':min(world.game_clock+.15,self.accepted_secondary_order['expires_at'],self.lease.effective_expires_at)}

    def consume_secondary(self, position, binding):
        permit=self.secondary_permit
        self.secondary_permit=None
        if permit is None or tuple(position)!=permit['point'] or binding!=permit['binding']:
            raise ValueError('fresh one-use secondary priority permit required')
        self.check_secondary_press(permit,binding)
        receipt=self.reserve('secondary_lock')
        receipt.update(secondary_target_id=permit['action']['target_id'],point=list(permit['point']))
        return permit,receipt

    def check_secondary_press(self, permit, binding):
        if (permit['lease'] is not self.lease or permit['decision'] is not self.decision or
                permit['sequence']!=self.world.sequence or binding!=permit['binding']):
            raise ValueError('secondary priority permit no longer matches accepted strategy/frame/window')
        self._check_secondary(permit['action'],self.world,self.frame,binding,permit['secondary_range_km'])

    def _check_special(self,action,observation):
        name=action['name']
        if name in (INSTRUCTION,'auxiliary_boost'):
            target=clear_secondary_target(self.decision,self.world,observation)
            if target is None or action.get('secondary_opportunity_id')!=target:
                raise InputPreconditionRejected('no current clear target inside the secondary opportunity')

    def authorize_consumable(self, action, world, frame):
        """Bind one observed support command to this frame and its ownship."""
        self.consumable_permit=None
        if not isinstance(action,dict) or action.get('kind')!='consumable' or action.get('name') not in CONSUMABLE_BINDINGS:
            raise ValueError('only declared support actions are supported')
        name=action['name']
        self.require('consumable',consumable_name=name)
        identity=(world.source_session,world.battle_serial,world.sequence,world.game_clock)
        if (identity!=(self.world.source_session,self.world.battle_serial,self.world.sequence,self.world.game_clock) or
                identity!=(frame.get('session'),frame.get('battle_serial'),frame.get('sequence'),frame.get('game_clock'))):
            raise ValueError('consumable permit requires the current accepted observation')
        observation=decode_consumable_observation(world,frame,self.times()['now_game'],name,
            battle_binding=self.scope.battle_binding)
        if observation['state']!=VALID_STATE or not observation['eligible']:
            raise InputPreconditionRejected('consumable currently unavailable: '+observation.get('reason',observation.get('trigger_reason','not ready')))
        self._check_special(action,observation)
        binding=observation['binding']
        if not binding.get('control'):
            raise InputPreconditionRejected(observation['key_unavailable_reason'])
        if action.get('key')!=binding['key']:
            raise InputPreconditionRejected('consumable key differs from observed command binding')
        epoch=(name,binding['ui_entity_id'],binding['charges'])
        budget=self.scope.budget
        if (name in self.consumable_pending or epoch in self.consumable_attempted_epochs or
                budget['consumable_reserved'][name]>=budget['consumable_limits'][name]):
            raise InputPreconditionRejected('consumable request pending, attempted, or budget exhausted')
        # The dispatcher passes this same action to BattleSupport.submitted
        # only after insertion; the binding makes its later ACK equally strict.
        action['consumable_binding']=deepcopy(binding)
        self.consumable_permit={'action':action,'binding':deepcopy(binding),'epoch':epoch,
                               'lease':self.lease,'decision':self.decision,'sequence':world.sequence}
        return {'allowed':True,'name':name,'key':action['key'],'source_sequence':world.sequence,
                'charges_before':binding['charges'],'effect_verified':False}

    def check_consumable_press(self, permit):
        name=permit['binding']['name']
        self.require('consumable',consumable_name=name)
        if (permit['lease'] is not self.lease or permit['decision'] is not self.decision or
                permit['sequence']!=self.world.sequence or
                permit['action'].get('consumable_binding')!=permit['binding'] or
                permit['action'].get('key')!=permit['binding']['key'] or permit['action'].get('name')!=name):
            raise ValueError('consumable one-use permit changed before input')
        observed=decode_consumable_observation(self.world,self.frame,self.times()['now_game'],name,
            battle_binding=self.scope.battle_binding)
        if observed['state']!=VALID_STATE or not observed['eligible'] or observed['binding']!=permit['binding']:
            raise InputPreconditionRejected('consumable state, charges, or trigger changed before input')
        self._check_special(permit['action'],observed)
        return observed

    def consume_consumable(self,key):
        permit=self.consumable_permit
        self.consumable_permit=None
        if permit is None or key!=permit['binding']['key']:
            raise ValueError('fresh one-use consumable permit required')
        self.check_consumable_press(permit)
        name=permit['binding']['name']
        if name in self.consumable_pending or permit['epoch'] in self.consumable_attempted_epochs:
            raise ValueError('consumable charge epoch already attempted')
        receipt=self.reserve('consumable',consumable_name=name)
        self.consumable_attempted_epochs.add(permit['epoch'])
        self.consumable_pending[name]={'binding':deepcopy(permit['binding']),'receipt':receipt,
            'state':'reserved','input_inserted':False,'reserved_monotonic':self.clock()}
        return permit,receipt

    def consumable_prepress_checked(self,permit,receipt):
        times=self.times();name=permit['binding']['name']
        binding=dict(permit['binding'],input_game_clock=times['now_game'],input_monotonic=times['now_monotonic'])
        permit['action']['consumable_binding']=deepcopy(binding)
        self.consumable_pending[name].update(binding=binding,state='input_precondition_checked')
        receipt.update(prepress_game_clock=times['now_game'],prepress_monotonic=times['now_monotonic'])

    def consumable_input_finished(self,permit,receipt,error=None):
        name=permit['binding']['name'];pending=self.consumable_pending[name]
        if error is None:
            pending.update(state='submitted_awaiting_observation',input_inserted=True)
            receipt.update(input_confirmed=True,effect_verified=False)
            self.recorded_input('consumable_key',name=name,key=permit['binding']['key'],effect_verified=False)
        else:
            attempted='input_game_clock' in pending['binding']
            receipt.update(input_confirmed=False,input_error=str(error),input_outcome_unverified=attempted,
                           effect_verified=False,retry_same_permit_allowed=False)
            if attempted:pending.update(state='input_outcome_unknown')
            else:self.consumable_pending.pop(name,None)

    def _observe_consumable_acknowledgments(self,now_game,now_monotonic):
        for name,pending in list(self.consumable_pending.items()):
            if 'input_game_clock' not in pending['binding']:continue
            result=acknowledge_consumable(pending['binding'],self.world,self.frame,now_game,
                battle_binding=self.scope.battle_binding)
            if result['confirmed']:
                event=dict(kind='consumable_acknowledgment',**result,
                    input_insertion_confirmed=pending['input_inserted'],request_id=pending['receipt']['request_id'],
                    input_sent=False,now_monotonic=now_monotonic)
                self.consumable_acknowledgments.append(event);self.input_events.append(event)
                pending['receipt']['activation_observed']=True
                # Repeatable controls have no charge decrement. Only a real
                # active ACK releases this epoch, never a timeout.
                if pending['binding']['charges']==-1:
                    self.consumable_attempted_epochs.discard((name,pending['binding']['ui_entity_id'],-1))
                self.consumable_pending.pop(name)
            elif now_monotonic-pending['reserved_monotonic']>=3 and pending['state']!='ack_timeout':
                pending['state']='ack_timeout'
                event={'kind':'consumable_ack_timeout','name':name,'request_id':pending['receipt']['request_id'],
                       'confirmed':False,'effect_verified':False,'retry_same_charge_allowed':False,
                       'source_frame':self.world.sequence,'reason':result.get('reason'),'input_sent':False}
                self.consumable_acknowledgments.append(event);self.input_events.append(event)

    def wrap(self, io):
        return ScopedTrainingInput(self, io)

    def recorded_input(self, kind, **details):
        times=self.times()
        if kind in ('camera_mouse','camera_key','scope_notch'):
            if kind=='camera_mouse' and getattr(self,'lens',None):
                self.lens.note_input(details['dx'],details['dy'],times['now_game'])
            self.last_camera_input_game_clock=times['now_game']
        controls=getattr(self,'battle_keys',None)
        if controls is not None and kind in ('camera_key','navigation_key','main_he_key','weapon_slot_key',
                                              'scope_notch','torpedo_trial_click','secondary_lock'):
            if kind=='scope_notch':action='zoom_in' if details['direction']>0 else 'zoom_out'
            elif kind=='torpedo_trial_click':action='shoot'
            elif kind=='secondary_lock':action='select_marker'
            else:action=controls.command('key',details['key'])
            button=controls.action(action)
            details.update(action_name=action,physical_key=button.key,binding_revision=controls.revision)
        receipt=dict(kind=kind, **details, **times,
            source_sequence=self.lease.source_sequence, observed_sequence=self.world.sequence,
            target_id=self.lease.target_id, input_inserted=True)
        self.input_events.append(receipt)
        return receipt


class ScopedTrainingInput:
    """Recheck original strategy before each camera packet and mouse-down."""
    def __init__(self, gate, io):
        self.gate, self.raw = gate, io

    def check(self):
        self.raw.check()

    def release_all(self):
        self.raw.release_all()

    def stop(self):
        self.raw.stop()

    def scope_notch(self,direction,sequence,target,angle):
        from .scope_steps import same
        from .world_state import component_rows
        gate=self.gate
        def verify():
            gate.require('camera',io=self)
            frames=component_rows(gate.frame,'camera')
            camera=frames[0] if len(frames)==1 else {}
            lens=getattr(gate,'lens',None)
            restoring=bool(lens and direction==1 and lens.can_home(angle))
            if (not lens or lens.pending or type(direction) is not int or direction not in (-2,-1,1,2)
                    or not restoring and (lens.level is None or not 0<=lens.level-direction<=2
                       or not same(lens.fov.get(lens.level),angle) or abs(direction)==2 and len(lens.fov)!=3)
                    or gate.accepted_focus!=target or
                    getattr(gate,'last_scope_step',None)==sequence or gate.world.sequence!=sequence or
                    not same(camera.get('frustumAngle'),angle) or camera.get('isBinocular') is not True or
                    any(camera.get(k) is not False for k in ('isAnimating','isTactical','observing')) or
                    observed_weapon_mode(gate.frame)!=0):
                raise InputPreconditionRejected('scope step requires the original active gun view')
        verify()
        self.raw.scope_notch(direction,before_send=verify)
        gate.last_scope_step=sequence
        gate.recorded_input('scope_notch',direction=direction,frustum_before=angle,level=gate.lens.level)

    def aim_step(self, dx, dy):
        self.gate.require('camera', io=self)
        result = self.raw.aim_step(dx, dy)
        self.gate.recorded_input('camera_mouse', dx=dx, dy=dy)
        return result

    def helm_pulses(self,keys,on_attempt,*,opening_retry=False):
        self.gate.require('navigation',io=self)
        attempts={};receipts=[]
        focus=getattr(getattr(self.raw,'backend',None),'keyboard_focus',None)
        observation=focus() if callable(focus) else None
        def before(key):
            try:self.gate.consume_helm_step(key)
            except ObservationExpired as error:
                # Refusal before native key-down must not permanently stop the owner.
                raise InputPreconditionRejected(str(error)) from error
            # Injection failures may be ambiguous. Track this axis before native key-down.
            attempts[key]=self.gate.last_navigation_input
            on_attempt(key,attempts[key])
        def after(key):
            receipts.append(self.gate.recorded_input('navigation_key',key=key,
                attempted_monotonic=attempts[key],timing_source='native_key_down_returned'))
        if opening_retry:
            if 'w' not in keys or self.gate.world.telegraph!=0:
                raise ValueError('an opening retry requires a fresh neutral telegraph')
            self.raw.helm_pulses(keys,before,after,duration=.12)
        else:self.raw.helm_pulses(keys,before,after)
        for r in receipts:
            r.update(opening_retry=opening_retry,dwell_seconds=.12 if opening_retry else .06)
            if observation is not None:r['keyboard_focus']=observation
        return receipts

    def key_pulse(self, key, duration=.06):
        permit=self.gate.consumable_permit
        if permit is not None and key==permit['binding']['key']:
            name=permit['binding']['name']
            if name not in self.gate.scope.allowed_consumables:
                raise ValueError('key outside scoped navigation/camera/declared consumable experiment')
            return self._consumable_key(key,duration,name)
        action = 'navigation' if key in ('w', 's', 'q', 'e') else 'camera'
        if action == 'camera' and key not in ('shift', 'x'):
            raise ValueError('key outside scoped navigation/camera experiment')
        self.gate.require(action, io=self)
        if action == 'navigation':
            self.gate.consume_navigation(key)
        if action == 'navigation' and self.gate.navigation_cutoff is not None:
            result = self.raw.key_pulse(key, duration, before_press=self.gate.check_navigation_cutoff)
        else:
            result = self.raw.key_pulse(key, duration)
        self.gate.recorded_input(action+'_key', key=key)
        return result

    def advance_torpedo_slot(self, exchange, target_id):
        """Apply a camera-owner slot step under the active weapon-selection scope."""
        from .torpedo_hud import current_torpedo_options
        self.gate.require('weapon_selection', io=self)
        frame=self.gate.frame
        now=self.gate.times()['now_game']
        proposal=self.gate.decision['foundation']['proposal']
        review=current_torpedo_options(frame,proposal,now)
        eligible={item['target'] for item in (review or {}).get('options',())}
        target=str(target_id) if target_id is not None and str(target_id) in eligible else None
        # A normal cached planner tick can coincide with the first HUD reply.
        # Consume that reply only for the original pending switch. A fresh
        # proposal is still required to start a new exchange.
        if (exchange.phase == 'waiting_torpedo' and not exchange.cancelled
                and target_id is not None and str(target_id) == exchange.target
                and (review or {}).get('state') == 'await_current_proposal'
                and proposal.get('battleId') == str(frame['session'])+'/'+str(frame['battle_serial'])
                and proposal['sourceSequence'] < frame['sequence']
                and proposal['issuedAt'] <= now <= proposal['expiresAt']
                and exchange.target in proposal['strategy']['torpedoAttackCandidates']):
            entities = frame['components']['visible_entities']
            distance = (entities.get(exchange.target, {}).get('distance') or {}).get('distanceToShip')
            visible = any(str(ship.get('uiId')) == exchange.target and ship.get('alive')
                          and ship.get('teamId') != frame['own_ship']['teamId']
                          for ship in frame.get('visible_ships', []))
            if visible and number(distance) and 0 < distance <= 4:
                target = exchange.target
        def send(key):
            if key not in ('1','2','3') or (key=='3' and target is None):
                raise InputPreconditionRejected('slot key outside current weapon selection')
            def check_slot():
                self.gate.require('weapon_selection',io=self)
                if self.gate.frame is not frame:
                    raise InputPreconditionRejected('weapon selection frame superseded')
            self.raw.key_pulse(key,.06,before_press=check_slot)
            self.gate.recorded_input('weapon_slot_key',key=key)
        previous=exchange.phase
        phase=exchange.advance(frame,now,target,send)
        if previous=='idle' and phase=='waiting_torpedo':
            # Only a fresh reviewed entry can start this handoff. The HUD
            # must acknowledge the same slot before it can ever be used.
            self.gate.torpedo_handoff=None
            if target is not None and proposal['strategy'].get('focus')==target:
                from .training_torpedo_cycle import review_for
                row=review_for(proposal,target) or {}
                own=next((v for v in self.gate.world.ships if v.own),None)
                rival=next((v for v in self.gate.world.ships if str(v.entity_id)==target),None)
                if own and rival and rival.alive and own.team_id!=rival.team_id:
                    self.gate.torpedo_handoff=(exchange,exchange.context,target,row.get('side'),
                        own.parameter_id,rival.parameter_id,frame['sequence'])
        if phase not in ('waiting_torpedo','torpedo_selected') or exchange.cancelled:
            self.gate.torpedo_handoff=None
        return phase

    def select_main_mode(self,intent,*,check,armed):
        """Toggle one confirmed two-mode battery using its current native binding."""
        from .consumable_keys import CONSUMABLE_VK
        from .fixed_ammo import sap_pair
        from .main_fire_mode import active_round,binding
        from .fleet_weapons import own_id
        gate=self.gate
        frame=gate.frame
        order=gate.decision
        pair=sap_pair(own_id(frame))
        key=intent['binding']['key']
        def verify():
            gate.require('main_fire_mode',decision=order,io=self)
            gate.require('fire',decision=order,io=self,fire_mode='salvo')
            active=active_round(frame,pair)
            if (not active or active.ammo!=intent['observed'] or gate.frame is not frame
                    or active.ship!=intent['ship'] or intent['seq']!=frame['sequence']
                    or pair[0 if active.alternate else 1].ammo!=intent['desired']
                    or (frame['session'],frame['battle_serial'],gate.accepted_focus)!=intent['context']
                    or binding(frame,active)!=intent['binding']
                    or getattr(gate,'battle_keys',None) is None and (key not in CONSUMABLE_VK
                        or getattr(getattr(self.raw,'operator_control',None),'toggle_vk',None)==CONSUMABLE_VK[key])
                    or not check(gate.times()['now_game'])):
                raise InputPreconditionRejected('SAP mode evidence or key changed')
        verify()
        receipt=gate.reserve('main_fire_mode')
        def before():
            verify()
            # Reserve the transition before the operating system sees it.
            # An ambiguous partial input must not become a second toggle.
            armed(gate.times()['now_game'])
        self._bound_button(intent['binding'],.04,before)
        receipt['input_confirmed']=True
        gate.recorded_input('main_fire_mode_key',key=key,command=intent['binding']['command'],
            observed=intent['observed'],desired=intent['desired'],parts=intent['parts'],
            effect_verified=False)

    def _he_key_conflict(self):
        toggle=getattr(getattr(self.raw,'operator_control',None),'toggle_vk',None)
        keys=getattr(self.gate,'battle_keys',None)
        vk=keys.action('ammo_1').vk if keys is not None else ord('1')
        return toggle is not None and vk==toggle

    def select_main_he(self,index):
        """Fixed HE command only. Recheck the current ship, mode and slot before every pulse."""
        from .main_ammunition import selected_shell
        from .fleet_weapons import own_id
        from .ship_roles import role_for
        gate=self.gate
        frame=gate.frame
        def check():
            gate.require('main_he',io=self)
            parameter=own_id(frame)
            if (frame is not gate.frame or index not in (1,2) or
                    role_for(parameter).main_ammunition!='HE' or selected_shell(frame,parameter)!='AP' or
                    self._he_key_conflict()):
                raise InputPreconditionRejected('HE slot is no longer actionable')
        check()
        receipt=gate.reserve('main_he')
        self.raw.key_pulse('1',.06,before_press=check)
        receipt['input_confirmed']=True
        gate.recorded_input('main_he_key',key='1',press=index,selected_before='AP',
                            command='CMD_AMMO_SLOT_1',effect_verified=False)

    def knife_restore_main(self, *, check):
        """Return to the confirmed HE slot on a registered destroyer."""
        from .ship_identity import DUTY_DESTROYERS
        from .fleet_weapons import own_id
        from .ship_roles import role_for
        gate=self.gate
        frame=gate.frame
        order=gate.decision
        def verify():
            gate.require('weapon_selection',decision=order,io=self)
            if (gate.frame is not frame or own_id(frame) not in DUTY_DESTROYERS
                    or role_for(own_id(frame)).main_ammunition!='HE'
                    or not {'fire','main_he','torpedo_trial'}<=gate.scope.allowed_actions
                    or observed_weapon_mode(frame)!=2
                    or self._he_key_conflict()
                    or not check(gate.times()['now_game'])):
                raise InputPreconditionRejected('knife return to HE no longer current')
        verify()
        self.raw.key_pulse('1',.06,before_press=verify)
        gate.recorded_input('weapon_slot_key',key='1',target=gate.accepted_focus,
                            reason='return_to_main_after_knife_pass')

    def _current_encounter(self,frame,proposal,target):
        """The exception belongs to this visible contact, never to a slot key."""
        from .fleet_weapons import own_id
        from .ship_identity import GUNBOATS
        if own_id(frame) not in GUNBOATS:return True
        body=proposal.get('strategy',{}).get('closeEncounter') or {}
        if (body.get('phase')!='pass' or body.get('target')!=str(target) or
                body.get('side') not in (-1,1) or self.gate.lease.side!=body['side'] or
                not {'fire','main_he','weapon_selection','torpedo_trial'}<=self.gate.scope.allowed_actions):
            return False
        world=self.gate.world
        own=next((s for s in world.ships if s.own),None)
        rival=next((s for s in world.ships if str(s.entity_id)==str(target)),None)
        return bool(own and rival and rival.alive and rival.team_id is not None and rival.team_id!=own.team_id
                    and rival.parameter_id==body.get('parameter') and rival.map_xy is not None
                    and type(rival.distance_km) in (int,float) and 0<rival.distance_km<=4.)

    def knife_select(self, target, *, check):
        """A close pass enters slot 2 once. A repeated '3' changes spread."""
        from .ship_identity import DUTY_DESTROYERS, GUNBOATS
        from .fleet_weapons import own_id
        gate=self.gate
        frame=gate.frame
        def verify():
            gate.require('weapon_selection',io=self)
            proposal=gate.decision['foundation']['proposal']
            role='closeEncounter' if own_id(frame) in GUNBOATS else 'knife'
            body=(proposal.get('strategy') or {}).get(role) or {}
            if (gate.frame is not frame or own_id(frame) not in DUTY_DESTROYERS
                    or not self._current_encounter(frame,proposal,target)
                    or 'torpedo_trial' not in gate.scope.allowed_actions
                    or observed_weapon_mode(frame)!=0 or body.get('phase')!='pass'
                    or gate.accepted_focus!=target or body.get('side')!=gate.lease.side
                    or str(target)!=gate.lease.target_id or not check(gate.times()['now_game'])):
                raise InputPreconditionRejected('knife slot evidence changed')
        verify()
        self.raw.key_pulse('3',.06,before_press=verify)
        gate.recorded_input('weapon_slot_key',key='3',target=target)

    def depth_charge(self, intent, *, check):
        """An instantaneous, scoped weapon. Does not take the camera or change slot."""
        from .fleet_weapons import own_id
        from .knife_depth import equipped_for_coop, ready_key, submarines
        gate=self.gate
        frame=gate.frame
        gate.require('depth_charge',io=self)
        battery=equipped_for_coop(own_id(frame),gate.scope.battle_binding)
        if gate.depth_reserved==gate.lease.source_sequence or not battery:
            raise InputPreconditionRejected('depth charge already reserved or unavailable')
        def verify():
            gate.require('depth_charge',io=self)
            proposal=gate.decision['foundation']['proposal']
            order=((proposal.get('strategy') or {}).get('knife') or {}).get('depthCharge')
            binding=ready_key(frame,battery)
            if (not binding or gate.frame is not frame or intent!=gate.accepted_depth or order!=intent
                    or not intent or intent.get('state')!='drop' or intent.get('binding')!=binding
                    or gate.lease.source_sequence!=intent['source'] or gate.world.sequence!=intent['source']
                    or not any(s.uid==intent['submarine'] and s.parameter==intent['parameter']
                               for s in submarines(gate.world,frame))
                    or not check(gate.times()['now_game'])):
                raise InputPreconditionRejected('depth charge track, binding or footprint changed')
        verify()
        receipt=gate.reserve('depth_charge')
        gate.depth_reserved=gate.lease.source_sequence
        key=intent['binding']['key']
        self._bound_button(intent['binding'],.06,verify)
        receipt['input_confirmed']=True
        gate.recorded_input('depth_charge_key',submarine=intent['submarine'],key=key,
                            ammo=battery.ammo,effect_verified=False)

    def _independent_torpedo(self, proposal, target, launchers, check):
        """Revalidate a live surface pass while the main battery watches a different ship."""
        from .fleet_weapons import own_id
        from .ship_identity import supported_ship
        from .ship_roles import role_for
        from .training_torpedo_cycle import (TrainingTorpedoCycle, mode_target, review_for,
            usable_paths, posture_allows, forecast_blocked, target_low_hp, PLAN_MAX_AGE_S)
        from .torpedo_slot_exchange import TorpedoSlotExchange
        gate=self.gate
        handoff=getattr(gate,'torpedo_handoff',None)
        if not isinstance(handoff,tuple) or len(handoff)!=7:return False
        exchange,ctx,bound,side,ship,parameter,started=handoff
        frame,lease=gate.frame,gate.lease
        own=frame.get('own_ship') or {}
        if (not isinstance(exchange,TorpedoSlotExchange) or exchange.phase!='torpedo_selected' or
                exchange.cancelled or exchange.target!=bound or bound!=target or exchange.context!=ctx or
                ctx!=(frame.get('session'),frame.get('battle_serial'),own.get('uiId')) or
                not supported_ship(ship) or ship!=own_id(frame) or role_for(ship).solver!='secondary_surface' or
                not {'weapon_selection','torpedo_trial'}<=gate.scope.allowed_actions or
                not frame.get('battle_started') or own.get('alive')!=1):
            return False
        cycle=getattr(check,'__self__',None)
        if (not isinstance(cycle,TrainingTorpedoCycle) or check!=cycle.click_check or
                cycle.target!=target or cycle.last_frame!=frame.get('sequence') or
                cycle.reason or cycle.pending or not launchers or
                not set(launchers)<=(cycle.entry_launchers or set())-set(cycle.reloaded)):
            return False
        now=gate.times()['now_game']
        if (gate.decision['foundation']['proposal'] is not proposal or
                proposal.get('battleId')!=str(ctx[0])+'/'+str(ctx[1]) or
                proposal.get('sourceSequence')!=lease.source_sequence or
                not started<lease.source_sequence<=gate.world.sequence==frame['sequence'] or
                not 0<=now-frame['game_clock']<=.75 or not 0<=now-lease.issued_at<=PLAN_MAX_AGE_S or
                now>=cycle.deadline or side not in ('port','starboard')):
            return False
        # Reuse the accepted observation's immutable snapshot. Never
        # backdate the click, substitute a new review or renew its lease.
        from .training_scope import proposal_fingerprint
        if proposal_fingerprint(proposal)!=lease.proposal_sha256:return False
        visible=[s for s in gate.world.ships if str(s.entity_id)==target]
        if len(visible)!=1:return False
        rival=visible[0]
        if (not rival.alive or rival.team_id is None or rival.team_id==own.get('teamId') or
                rival.parameter_id!=parameter or not parameter or rival.kind!='Battleship' or
                rival.map_xy is None or not number(rival.distance_km) or not 0<rival.distance_km<=4):
            return False
        entities=frame['components']['visible_entities']
        if [key for key in entities if mode_target(frame,key)]!=[target] or target_low_hp(frame,target):
            return False
        strategy=proposal.get('strategy') or {}
        current=review_for(proposal,target) or {}
        if (sum(r.get('id')==target for r in strategy.get('torpedoTerrainReview',()))!=1 or
                current.get('side')!=side or current.get('crossSide') or current.get('turnUncertain') or
                current.get('currentCentreLine')!='water' or not number(current.get('rangeKm')) or
                not 0<current['rangeKm']<=4 or not posture_allows(frame,current) or
                forecast_blocked(current,holding=True)):
            return False
        if current.get('runningTorpedoes'):
            if not cycle.reloaded:return False
        elif target not in strategy.get('torpedoAttackCandidates',()):return False
        return set(launchers)<={p['index'] for p in usable_paths(current)}

    def training_torpedo_click(self, target, launchers, *, check):
        """One left click for one launcher. ``check(frame, proposal, now, world)`` re-validates the
        2-D firing solution on the latest frame immediately before the press."""
        from .training_torpedo_cycle import mode_target

        gate = self.gate
        frame = gate.frame
        proposal = gate.decision['foundation']['proposal']

        def precondition():
            gate.require('torpedo_trial', io=self)
            if gate.frame is not frame or gate.decision['foundation']['proposal'] is not proposal:
                raise InputPreconditionRejected('torpedo observation changed')
            if str(gate.accepted_focus)!=target and not self._independent_torpedo(proposal,target,launchers,check):
                raise InputPreconditionRejected('torpedo target not confirmed')
            if observed_weapon_mode(frame) != 2 or not mode_target(frame, target):
                raise InputPreconditionRejected('torpedo HUD changed')
            if not self._current_encounter(frame,proposal,target):
                raise InputPreconditionRejected('close engagement no longer current')
            if not launchers:
                raise InputPreconditionRejected('no launcher requested')
            reason = check(frame, proposal, gate.times()['now_game'], getattr(gate, 'world', None))
            if reason:
                raise InputPreconditionRejected(reason)

        precondition()
        receipt = gate.reserve('torpedo_trial')
        self.raw.click(before_press=precondition)
        receipt['input_confirmed'] = True
        gate.recorded_input('torpedo_trial_click',launchers=sorted(launchers),torpedo_target_id=target,
                            main_target_id=gate.accepted_focus,effect_verified=False)

    def _bound_button(self,binding,duration,check):
        if getattr(self.gate,'battle_keys',None) is None:
            return self.raw.key_pulse(binding['key'],duration,before_press=check)
        return self.raw.observed_pulse(binding,duration,before_press=check)

    def _consumable_key(self,key,duration,name):
        if not number(duration) or not .01<=duration<=.1:
            raise ValueError('bounded consumable key pulse required')
        self.gate.require('consumable',io=self,consumable_name=name)
        permit,receipt=self.gate.consume_consumable(key)
        def check_press():
            try:self.gate.check_consumable_press(permit)
            except ValueError as error:
                if self.gate.scope.revoked or self.raw.cancel.is_set():raise
                raise InputPreconditionRejected(str(error)) from error
            self.gate.consumable_prepress_checked(permit,receipt)
        try:
            if getattr(self.gate,'battle_keys',None) is not None:
                self._bound_button(permit['binding']['control'],duration,check_press)
            else:self.raw.key_pulse(key,duration,before_press=check_press)
        except Exception as error:
            self.gate.consumable_input_finished(permit,receipt,error)
            raise
        self.gate.consumable_input_finished(permit,receipt)
        return receipt

    def _fire(self, mode, position, ctrl, duration, before_press, progress, interval=.04):
        if position is not None or ctrl:
            raise ValueError('only current-ray main fire is in this training scope')
        self.gate.require('fire', io=self, fire_mode=mode)
        self.gate.reserve('fire', mode)
        def check_gate():
            try:
                self.gate.require('fire', io=self, fire_mode=mode)
            except ValueError as error:
                if self.gate.scope.revoked or self.raw.cancel.is_set():
                    raise
                raise InputPreconditionRejected(str(error)) from error
        def check_press():
            check_gate()
            if before_press is not None:
                before_press()
            check_gate()
        if mode == 'salvo':
            return self.raw.double_click(duration=duration, interval=interval,
                                         before_press=check_press, progress=progress)
        return self.raw.click_with_progress(duration=duration, before_press=check_press, progress=progress)

    def _secondary_click(self, position, duration, before_press):
        if (not isinstance(position,(list,tuple)) or len(position)!=2 or
                any(type(v) is not int for v in position) or not number(duration) or not .01<=duration<=.15):
            raise ValueError('bounded secondary cursor click required')
        binding=getattr(self.raw.backend,'binding',None)
        self.gate.require('secondary_lock',io=self)
        permit,receipt=self.gate.consume_secondary(position,binding)
        receipt['prepress_checks']=[]
        def validate():
            try:self.gate.check_secondary_press(permit,getattr(self.raw.backend,'binding',None))
            except ValueError as error:
                if self.gate.scope.revoked or self.raw.cancel.is_set():raise
                raise InputPreconditionRejected(str(error)) from error
        def check_press():
            validate()
            if before_press is not None:before_press()
            # Observation only. No extra motion or polling, and no change
            # to the hover duration. Cursor arrival does not prove a UI ACK.
            sample=getattr(self.raw.backend,'cursor_at_client_point',None)
            matched=sample(position) if sample is not None else None
            validate()
            times=self.gate.times()
            receipt['prepress_checks'].append(dict(times,screen_age_seconds=times['now_game']-self.gate.world.game_clock,
                                                   cursor_at_point=matched if type(matched) is bool else None,
                                                   source_sequence=self.gate.world.sequence))
        try:
            factory=getattr(self.raw,'marker_feedback_factory',None)
            feedback=factory(self.gate,permit['action']['target_id']) if factory else None
            if feedback is None:
                self.raw.click(position,ctrl=True,duration=duration,before_press=check_press)
            else:
                self.raw.click(position,ctrl=True,duration=duration,before_press=check_press,marker_feedback=feedback)
        except Exception as error:
            receipt.update(input_confirmed=False,input_error=str(error),retry_same_permit_allowed=False,
                           input_outcome_unverified=bool(receipt['prepress_checks']) and not isinstance(error,InputPreconditionRejected))
            raise
        receipt['input_confirmed']=True
        sample=receipt['prepress_checks'][-1]
        event=self.gate.recorded_input('secondary_lock',secondary_target_id=permit['action']['target_id'],point=list(position),
                                 cursor_at_point=sample['cursor_at_point'],
                                 hover_ms=CTRL_HOVER_MS,requested_hold_ms=round(1000*duration,2),
                                 screen_age_ms=round(1000*sample['screen_age_seconds'],2))
        if feedback is not None:
            event.update(hold_ms=feedback.hold_ms,hover_state=feedback.status,hover_reads=feedback.samples)
            if feedback.retry_reason:
                event['hover_reread']=feedback.retry_reason
            if feedback.failure:
                event['hover_unavailable_reason']=feedback.failure
        return receipt

    def click(self, position=None, ctrl=False, duration=.04, *, before_press=None):
        if ctrl:return self._secondary_click(position,duration,before_press)
        return self._fire('single', position, ctrl, duration, before_press, None)

    def click_with_progress(self, position=None, ctrl=False, duration=.04, *, before_press=None, progress=None):
        return self._fire('single', position, ctrl, duration, before_press, progress)

    def double_click(self, position=None, ctrl=False, duration=.04, interval=.04, *, before_press=None, progress=None):
        return self._fire('salvo', position, ctrl, duration, before_press, progress, interval)
