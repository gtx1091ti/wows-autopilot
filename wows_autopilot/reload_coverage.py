"""Bounded, opt-in timing of a rapid battery's single reload opportunity.

The two leading pairs and the ordinary edge/ready pair share one countdown.
A provisional press is evidence of input only. It never reports a discharge.
All times are in the client's game clock except explicitly monotonic fields.
"""
from dataclasses import dataclass
from statistics import median
import time

from .fire_freshness import MIN_OBSERVED_AFTER_INPUT_S
from .main_fire_policy import number
from .main_reload_edge import EDGE_LEAD
from .observation_expiry import ObservationExpired
from .windows_input import InputPreconditionRejected

# Absolute targets avoid accumulating the per-click scheduling delay.
PRESS_LEADS = (.150, .120, .090, .060, .030, 0.)
PAIR_PREPARE = .011
MAX_LATE = .012
DOWN = .010
UP = .010
PAIR_MARGIN = .025
RESERVE_HEADROOM = .003


@dataclass(frozen=True, slots=True)
class PairWindow:
    index: int
    first: float
    second: float

    @classmethod
    def at(cls, due, index):
        if index not in (0, 1):
            raise ValueError('the final pair belongs to the ordinary release path')
        return cls(index, due-PRESS_LEADS[index*2], due-PRESS_LEADS[index*2+1])

    @classmethod
    def join(cls, due, now):
        # A newly qualified projection between the opening and the middle
        # must not sit idle for up to 50 ms. Consume the middle pair once.
        gap = PRESS_LEADS[0] - PRESS_LEADS[1]
        at = min(due-PRESS_LEADS[2],now+RESERVE_HEADROOM)
        return cls(1,at,at+gap)

    def can_begin(self, now):
        return self.first-PAIR_PREPARE <= now <= self.first+MAX_LATE


@dataclass(slots=True)
class Burst:
    edge: object
    policy: tuple
    generation: object
    tick: int
    began: float
    end: float
    pairs: int
    cancelled: bool = False

    def includes(self, edge):
        old = self.edge
        return (edge is not None and old.context == edge.context and old.capture == edge.capture
                and old.own_id == edge.own_id and old.parameter == edge.parameter
                and old.ammo_id == edge.ammo_id and old.mounts == edge.mounts
                and abs(old.due-edge.due) <= .008)


class RapidSalvoCoverage:
    """One input owner. Requires explicit timed-salvo capability and a bounded ledger.

    The camera may use the earlier timing as a preparation deadline, never as
    its proof of accuracy. Scheduled pairs reuse neither stale aim nor READY.
    """
    first_lead = PRESS_LEADS[0]
    bank_horizon = .225

    def __init__(self, *, sleep=time.sleep, combined=False):
        self.combined = combined
        self.sleep = sleep
        self.reading = None
        self.burst = None
        self.reserved = 0
        self.completed = 0
        self.partial = 0
        self.last_check = None
        self.last_pair_end = -float('inf')
        self.excluded_until = -float('inf')

    def cancel(self):
        self.reading = None
        if self.burst is not None:
            self.burst.cancelled = True

    def can_track(self, actor, edge):
        if (not edge or not actor.timed_salvos or not actor.poll_reload_edge
                or actor.minimum_shot_gap != 0 or actor.stopped or actor.release_blockers
                or not edge.mounts or set(edge.ids).intersection(actor.pending_gun_ids)):
            return False
        if all(.5 <= period <= 5. for _, _, period in edge.mounts):
            return True
        # A slow combined salvo never acquires early permission for one
        # partial group. A complete synchronous battery can use the same
        # calendar after the normal tactical wait and clock verification.
        policy = actor.fire_policy_report or {}
        return (self.combined and not actor.pending_gun_ids and
                policy.get('reason') == 'insufficient_ready_aligned_barrels' and
                set(edge.ids) == set(policy.get('operational_gun_ids',())) and
                all(.5 <= period <= 120. for _, _, period in edge.mounts))

    @staticmethod
    def _first_free_pair(actor, edge):
        """Skip only slots occupied by an actual, balanced left-button pair.

        Treat an incomplete receipt conservatively. This never asserts that
        a mount fired and doesn't remove a mount from the READY pipeline.
        """
        last = actor.shots[-1] if actor.shots else None
        if not last or not last.get('input_inserted'):
            return 0
        first = last['input_game_clock']
        if edge.due-first > .200:
            return 0
        end = last.get('last_input_game_clock')
        if not last.get('input_sequence_complete') or not number(end) or end < first:
            return 2
        for i in (0, 1):
            slot = PairWindow.at(edge.due,i)
            if end + DOWN + UP <= slot.first and first < slot.first-PAIR_PREPARE:
                return i
        return 2

    def active(self, edge):
        return bool(self.burst and self.burst.includes(edge) and not self.burst.cancelled)

    def allows_sample(self,edge,policy,generation,tick,read):
        # Only the same continuous gesture may use a NEW reading from
        # inside a pair. A different or cancelled cycle needs post-UP data.
        if read > self.last_pair_end:
            return True
        return bool(self.active(edge) and self.burst.began < read
                    and tick > self.burst.tick and policy == self.burst.policy
                    and generation == self.burst.generation)

    def prepare_early(self, actor, edge):
        if not self.can_track(actor, edge):
            return False
        if self.burst and self.burst.includes(edge):
            return not self.burst.cancelled
        # Keep one physical pair for the terminal shot. When only two
        # pairs remain, the middle slot is still independently usable.
        return (edge.due > self.excluded_until and self._first_free_pair(actor,edge) < 2
                and len(actor.shots)+self.reserved+2 <= actor.max_shots)

    def next_slot(self, actor, edge, now):
        """Index of the next attainable leading slot, or 2 for terminal."""
        start = self.burst.pairs if self.active(edge) else self._first_free_pair(actor,edge)
        left = actor.max_shots - len(actor.shots) - self.reserved
        for i in range(max(start,3-left),2):
            slot = PairWindow.at(edge.due,i)
            if now+RESERVE_HEADROOM <= slot.first+MAX_LATE:
                return i
        return 2

    def next_lead(self,actor,edge,now):
        index=self.next_slot(actor,edge,now)
        return PRESS_LEADS[2*index] if index < 2 else 0.

    @staticmethod
    def shared_banks(edge):
        return tuple(bank for bank in edge.following
                     if bank.due-edge.due <= PRESS_LEADS[0]+PAIR_MARGIN)

    @classmethod
    def shared_mounts(cls, edge):
        # Diagnostic only. Never replace the leading group's receipt.
        return edge.ids + tuple(g for bank in cls.shared_banks(edge) for g in bank.ids)

    @staticmethod
    def _shared_start(edge, now, when, cost):
        # Prefer a first tap approximately 150 ms before a neighbouring
        # deadline. Do not move past the original headroom or the leading
        # bank's deadline. The same logic covers an overlapping middle slot.
        if not edge.following or not now < when:
            return None
        options = []
        for later in RapidSalvoCoverage.shared_banks(edge):
            for lead in (PRESS_LEADS[0], PRESS_LEADS[2]):
                ideal = later.due - lead - cost
                at = max(now, edge.due-edge.lead+.0001, min(when,ideal))
                if (abs(at-ideal) <= MAX_LATE and at <= when and edge.current(at)):
                    options.append((abs(at-ideal),-len(later.ids),at))
        return min(options)[-1] if options else None

    def terminal_time(self, edge, now, when, frame, delays=()):
        """All timing hints are subordinate to the already approved edge."""
        if when is None:
            return None
        sampling = frame.get('probe_sampling')
        period = sampling.get('interval_game_seconds') if isinstance(sampling, dict) else None
        stamp = frame.get('game_clock')
        if (number(period) and period > 0 and number(stamp) and stamp <= edge.stamp
                and now < when and stamp + period <= when and edge.current(now)):
            return now
        if self.active(edge) and self.burst.pairs==1 and now <= self.burst.edge.due-PRESS_LEADS[2]+MAX_LATE:
            return None
        if edge.following:
            cost = min(.012,max(RESERVE_HEADROOM,median(delays))) if delays else .006
            shared = self._shared_start(edge,now,when,cost)
            if shared is not None:
                return shared
        if not self.active(edge):
            return when
        at = max(now, edge.due-min(EDGE_LEAD, edge.lead)+.0001)
        return min(when, at) if edge.current(at) else when

    def offer(self, actor, preparation, world, frame, ui, tick, observed, deadline, anchor_game, anchor_mono):
        edge = actor._edge
        self.reading = None
        if not (self.prepare_early(actor, edge) and deadline is not None
                and .070 <= edge.due-observed <= .225
                and actor.pending is None and actor.candidate is None and not actor.moving):
            return
        weapon = preparation.get('weapon_observation') or {}
        generation = preparation['motion'].get('contact_generation')
        if (weapon.get('domain') != 'own_weapon_fast' or
                weapon.get('observation_id') != edge.observation_id or weapon.get('observed_at') != edge.stamp or
                weapon.get('capture_id') != edge.capture or weapon.get('own_id') != edge.own_id or
                weapon.get('own_parameter_id') != edge.parameter or weapon.get('ammo_id') != edge.ammo_id or
                weapon.get('target_id') != edge.context[-1] or not preparation['motion'].get('final_fire_eligible')
                or not actor.fire_policy_report or ui.get('ui_ready_and_aimed_gun_ids')):
            return
        policy = actor._policy_identity(actor.fire_policy_report)
        if self.active(edge):
            b = self.burst
            if not (b.pairs == 1 and b.tick < tick and edge.stamp > b.began
                    and b.generation == generation and b.policy == policy):
                return
        self.reading = (preparation,world,frame,ui,tick,observed,deadline,anchor_game,anchor_mono,
                        edge,actor.last_helm_completed,policy,generation)

    def _verify(self, rt, sample, now, mono, margin):
        a = rt.actor
        prep,world,frame,ui,tick,seen,deadline,ag,am,edge,helm,policy,generation = sample
        m = prep['measurement']
        lease = rt.training_gate.lease
        p = a.fire_policy_report
        if (self.reading is not sample or a._edge is not edge or a.last_observation_sequence != tick
                or not self.can_track(a,edge) or a.moving or a.pending is not None or a.candidate is not None
                or a.last_helm_completed != helm or a.final_not_before > mono
                or rt.input_handoff or not rt.allow_fire or rt.mode != 'aim'
                or rt.observation_subject != edge.context or a.context != edge.context
                or rt.world.sequence != world.sequence or world.sequence != frame['sequence']
                or (world.source_session,world.battle_serial) != edge.context[:2]
                or (rt.world.source_session,rt.world.battle_serial,rt.world.own_id) != (*edge.context[:2],edge.own_id)
                or not rt.lock or not rt.lock.semantics_verified or rt.lock.target_id != edge.context[-1]
                or not p or a._policy_identity(p) != policy
                or not rt.training_gate.current(rt.decision) or lease is None
                or a.lease_expires_monotonic is None
                or mono+margin > min(a.lease_expires_monotonic,lease.deadline_monotonic)
                or not 0 <= now-seen <= .15 or not 0 <= now-edge.stamp <= .15
                or now+margin > min(deadline,p['expires_at'],lease.effective_expires_at,edge.due)
                or not any(t.entity_id==edge.context[-1] and t.alive and t.hp and t.hp>0 for t in world.ships)):
            raise ValueError('rapid salvo observation, owner or order changed')
        read = m['read_started_game_clock']
        if (read <= a._trigger_returned or am+(read-ag) <= helm
                or am+(read-ag)-a.last_input < MIN_OBSERVED_AFTER_INPUT_S):
            raise ValueError('camera or helm not settled')
        if self.active(edge):
            if read <= self.burst.began or tick <= self.burst.tick:
                raise ValueError('another independent reading required between pairs')
        elif read <= self.last_pair_end:
            raise ValueError('old firing cycle')
        candidate = dict(minimum_ready_guns=p['minimum_ready_guns'],fire_policy=p,fire_policy_identity=policy,
                         reload_edge=edge,constructor_minimum_ready_guns=a.minimum_ready_guns,
                         ready_guns=ui.get('ready_ui_gun_ids',()),aimed_ready_guns=(),frozen_aimed_gun_ids=(),
                         gun_states_before=a._gun_states(ui),check={'frame':world.sequence})
        a._check_candidate_battery(candidate,edge.ids)

    def _review(self, rt, io, sample, now):
        a=rt.actor
        prep,world,frame,ui,tick,seen,deadline,ag,am,edge,helm,policy,generation=sample
        rt.controller._require_foundation_execution('fire',io=io,fire_mode='salvo')
        if rt.controller.observe_live_weapon_ranges(rt.training_gate.world,rt.training_gate.frame,now)['main_release_blocked_by_range']:
            raise ValueError('unconfirmed live range')
        core=a.core
        sel,stamp=core.selection,core.selection_at
        try:
            flight=prep['flight_time_game_s']
            lead=core.make_lead(prep,flight,final=True,aim_part=prep['lead']['aim_part'],reselect=True)
            if lead is None:
                raise ValueError('no current final lead')
            final=core.project_solution(prep,lead,now)
            settled=am+(prep['measurement']['read_started_game_clock']-ag)-a.last_input
            review=core.check_release(final,world,frame,flight,now,trajectory_complete=not a.moving,
                         settled_seconds=settled,final_started_at=seen,ready_gun_ids=(),due_gun_ids=edge.ids)
            gates=review['conditions']
            if not gates.get('verified_mount_clearance') or not all(gates.values()):
                raise ValueError('recheck failed: '+','.join(k for k,v in gates.items() if not v))
            return core.freshness(final,world,ag,am),review
        finally:
            core.selection,core.selection_at=sel,stamp

    def service(self,rt,io,packet):
        sample=self.reading
        a=rt.actor
        if (not sample or not packet or not rt.training_gate or not rt.allow_fire or rt.fire_mode!='salvo'
                or self.reserved+len(a.shots)>=a.max_shots-1):
            return
        prep,world,frame,ui,tick,seen,deadline,ag,am,edge,helm,policy,generation=sample
        if (packet.get('projection_tick')!=tick or packet.get('capture_id')!=edge.capture
                or packet.get('source_frame')!=world.sequence or tick==self.last_check):
            return
        if not self.prepare_early(a,edge):
            return
        now=ag+(a.clock()-am)
        index=self.next_slot(a,edge,now)
        if index == 2:
            return
        slot=PairWindow.at(edge.due,index)
        can_join = (not self.active(edge) and not self._first_free_pair(a,edge)
                    and edge.due-PRESS_LEADS[0]+MAX_LATE-RESERVE_HEADROOM < now
                    and 0. <= now-seen <= PAIR_PREPARE)
        if index == 1 and can_join and now < slot.first-PAIR_PREPARE:
            slot=PairWindow.join(edge.due,now)
        if not slot.can_begin(now) or now < self.last_pair_end+UP-.003:return
        if now+RESERVE_HEADROOM>slot.first+MAX_LATE:return
        self.last_check=tick
        try:
            margin=max(0.,slot.second-now)+PAIR_MARGIN
            self._verify(rt,sample,now,a.clock(),margin)
            freshness,review=self._review(rt,io,sample,now)
            freshness.require_current(a.clock()+margin)
        except (ValueError,ObservationExpired) as exc:
            a.events.append(dict(kind='coverage_declined',tick=tick,due=edge.due,pair=index,at=now,reason=str(exc)))
            return
        reviewed_at = ag+(a.clock()-am)
        if reviewed_at+RESERVE_HEADROOM>slot.first+MAX_LATE:
            # No reservation or down took place. A late first review can
            # still claim the middle pair if it covers the new horizon.
            if (index != 0 or reviewed_at-seen > PAIR_PREPARE or
                    reviewed_at >= edge.due-PRESS_LEADS[2]-PAIR_PREPARE):
                return
            slot=PairWindow.join(edge.due,reviewed_at)
            index=1
            try:
                margin=slot.second-reviewed_at+PAIR_MARGIN
                self._verify(rt,sample,reviewed_at,a.clock(),margin)
                freshness.require_current(a.clock()+margin)
            except (ValueError,ObservationExpired) as exc:
                a.events.append(dict(kind='coverage_declined',tick=tick,due=edge.due,pair=index,
                                     at=reviewed_at,reason=str(exc)))
                return
        entry = ('continued' if self.active(edge) else 'shared' if self._first_free_pair(a,edge)
                 else 'catchup' if index and slot.first < edge.due-PRESS_LEADS[2]
                 else 'middle' if index else 'opening')
        q=dict(kind='coverage_pair',pair=index,entry=entry,due=edge.due,ids=list(edge.ids),frame=world.sequence,tick=tick,
               planned=[slot.first,slot.second],eligible=now,observed=edge.stamp,checks=[],progress={},
               center=review['aim_error_ui_pixels'],ray=review['hoop_ray_error_ui_pixels'],review=review['conditions'])
        # All pairs, including rejected or partial ones, consume the same
        # durable and physical allowances as a normal double-click.
        try:
            rt.reserve(dict(number=len(a.shots)+self.reserved+1,input_game_clock=now,fire_mode='salvo',
                            requested_clicks=2,experiment='advance'+str(index+1)))
        except Exception:
            a.stop()
            raise
        self.reserved+=1
        def before_press():
            try:
                i=len(q['checks'])
                if i>=2:raise ValueError('exhausted pair')
                target=(slot.first,slot.second)[i]
                if not i:target=max(target,self.last_pair_end+UP)
                left=target-(ag+(a.clock()-am))
                if left>PAIR_PREPARE+.001:raise ValueError('early timing drift')
                if left>0:self.sleep(left)
                mono=a.clock();at=ag+(mono-am)
                latest=slot.first+MAX_LATE if not i else min(edge.due,slot.second+PAIR_MARGIN)
                if not target-.0001<=at<=latest:
                    raise ValueError('missed absolute tap time')
                margin=max(0.,slot.second-at)+PAIR_MARGIN if i==0 else 0.
                self._verify(rt,sample,at,mono,margin)
                freshness.require_current(mono+margin)
                q['checks'].append(at)
            except (ValueError,ObservationExpired) as exc:
                raise InputPreconditionRejected(str(exc)) from exc
        try:
            io.double_click(duration=DOWN,interval=UP,before_press=before_press,progress=q['progress'])
            count=1 if q['progress'].get('native_salvo') is True else 2
            if not (q['progress'].get('sequence_complete') and q['progress']['mouse_downs_confirmed']==count
                    and q['progress']['mouse_ups_confirmed']==count and len(q['checks'])==count):
                raise ValueError('incomplete rapid salvo gesture')
            q['state']='inserted'
        except InputPreconditionRejected as exc:
            q.update(state='revoked',reason=str(exc))
        finally:
            q['done']=ag+(a.clock()-am)
            if q.get('state') == 'inserted':
                self.completed += 1
            elif q['progress'].get('mouse_downs_confirmed'):
                self.partial += 1
            self.reading=None
            a.events.append(q)
            if q['progress'].get('mouse_down_attempts',0):
                began=q['checks'][0]
                self.last_pair_end=q['done']
                self.excluded_until=edge.due+.040
                self.burst=Burst(edge,policy,generation,tick,began,q['done'],index+1,
                                 cancelled=q.get('state')!='inserted')
                a._staged=a._timing_hint=None
                # A continuation requires a new measurement since the
                # beginning of this pair, plus the full same-group review.
                rt.exchange.after_press(a.context,began if not self.burst.cancelled else q['done'])
