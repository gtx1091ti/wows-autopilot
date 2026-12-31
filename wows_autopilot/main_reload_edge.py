"""Observe the end of one magazine cycle on the fast weapon clock.

A prediction is neither a READY observation nor a firing receipt. The only
extra input path is the existing two-press salvo, with its full set of
target, projection, per-mount terrain, lease and operator checks.
"""
from collections import deque
from dataclasses import dataclass

from .main_fire_policy import current_salvo_member, number, observed_battery


# The original verified pair is the upper interval. A shorter pair
# must still end at least 12 ms past the edge at the earliest start.
TAP_SECONDS = .022
EDGE_LEAD = .032
EDGE_LATE = .035
EDGE_HEADROOM = 2*TAP_SECONDS + .035
# Allow the quiet interval to shrink for a continuously observed battery.
# Keep a full down/up and revalidate at the boundary of both presses.
FAST_DOWN = .016
FAST_UP = .010


def pair_timing(edge, dispatch_at):
    """Minimum gap that still covers the expected zero with the original guard."""
    minimum = FAST_DOWN+FAST_UP
    if edge is None:
        return FAST_DOWN,FAST_UP
    early = max(0.,edge.due-dispatch_at)
    gap = min(2*TAP_SECONDS,max(minimum,early+(2*TAP_SECONDS-EDGE_LEAD)))
    return FAST_DOWN,max(FAST_UP,gap-FAST_DOWN)


@dataclass(frozen=True, slots=True)
class FollowingBank:
    """Independent confirmed clocks in the same fast battery observation."""
    due: float
    mounts: tuple

    @property
    def ids(self):
        return tuple(gun for gun, _, _ in self.mounts)


@dataclass(frozen=True)
class ReloadEdge:
    context: tuple
    own_id: int
    parameter: int
    ammo_id: int
    capture: str
    observation_id: str
    stamp: float
    due: float
    mounts: tuple
    lead: float
    callback_gap: float
    following: tuple = ()

    @property
    def ids(self):
        return tuple(row[0] for row in self.mounts)

    def current(self, now):
        return (number(now) and 0 <= now-self.stamp <= .075 and
                -self.lead <= now-self.due <= EDGE_LATE)

    def preferred_start(self, delays):
        """Shared deadline for the last camera correction and button pair."""
        return self.due-min(self.lead,max(delays,default=.010)+.002)

    def insertion_time(self, now, delays, deadline):
        """Latest useful first press, with room to finish the existing pair.

        The caller keeps polling the live scope. This is an opportunity, not
        a lease, a reservation, a fabricated READY or an instruction to wait.
        """
        if not number(now) or not 0 <= now-self.stamp <= .075:
            return None
        # Allow for revalidation, the durable reservation and a controller poll.
        cost = max(delays, default=.010)
        latest = min(self.stamp+.150-EDGE_HEADROOM, self.stamp+.075,
                     deadline-EDGE_HEADROOM)-max(cost,.010)-.007
        target = self.preferred_start(delays)
        # A new projection request may spend its first callback rebuilding
        # anchors. If feasible, place this pair before that callback rather
        # than racing the instant the old packet is superseded. Never let
        # this hint expand the validated window in either direction.
        before_next=self.stamp+self.callback_gap-.008
        earliest=self.due-self.lead+.0001
        if now<before_next and earliest<=before_next:
            target=min(target,before_next)
        when = max(now,min(target,latest))
        if when <= latest and self.current(when):
            return when
        return now if self.current(now) else None

    def same_countdown(self, prior):
        """Two different measurements of the same mounted group and reload."""
        return (self.context==prior.context and self.capture==prior.capture and
                self.own_id==prior.own_id and self.parameter==prior.parameter and
                self.ammo_id==prior.ammo_id and self.mounts==prior.mounts and
                self.observation_id!=prior.observation_id and
                0.<self.stamp-prior.stamp<=.075 and abs(self.due-prior.due)<=.006)

    def matches(self, weapon, context, now):
        return (weapon is not None and weapon.get('domain')=='own_weapon_fast'
                and self.context==context and self.own_id==weapon.get('own_id')
                and self.parameter==weapon.get('own_parameter_id')
                and context[-1]==weapon.get('target_id') and self.ammo_id==weapon.get('ammo_id')
                and self.capture==weapon.get('capture_id') and self.observation_id==weapon.get('observation_id')
                and self.stamp==weapon.get('observed_at') and self.current(now))

    def receipt(self):
        return dict(source='same_entity_fast_reload', observed_at=self.stamp,
                    expected_at=self.due, observation_id=self.observation_id,ammo_id=self.ammo_id,
                    own_parameter_id=self.parameter,own_id=self.own_id,
                    guns={str(g):entity for g,entity,_ in self.mounts},
                    interval_seconds=2*TAP_SECONDS, advance_limit_s=self.lead, ready_observed=False)


class ReloadEdgeTracker:
    """Require the same mounted, aimed battery to count down in real time."""
    def __init__(self):
        self.samples=deque(maxlen=16)
        self.reset()

    def reset(self):
        self.key=None
        self.samples.clear()
        self.camera_clock=None
        self._aligned_ready=()
        self._selected=frozenset()
        self._confirmed_alignment=frozenset()

    def observe(self, ui, reload, context, own_id, now, *, recent_input_delays=(), unconfirmed=(),
                combined_wait=2., cycling_guns=(), follow_seconds=0.):
        self.camera_clock=None
        stamp=ui.get('weapon_observed_at')
        token=ui.get('weapon_observation_id')
        tick=ui.get('source_projection_tick')
        ammo=ui.get('weapon_ammo_id')
        capture=ui.get('weapon_capture_id')
        if (ui.get('weapon_observation_domain')!='own_weapon_fast' or
                not isinstance(token,str) or not token or type(tick) is not int or
                not isinstance(capture,str) or not capture or type(ammo) is not int or ammo<=0 or
                ui.get('weapon_own_id')!=own_id or ui.get('weapon_target_id')!=context[-1]
                or type(ui.get('own_parameter_id')) is not int or
                not number(stamp) or not 0<=now-stamp<=.075 or not isinstance(reload,dict) or
                reload.get('state') not in ('decoded_reload_observation','reload_progress_candidate') or
                reload.get('weapon_observation_id')!=token or reload.get('observed_at')!=stamp or
                reload.get('source_frame')!=ui.get('source_frame') or
                tuple(reload.get('context') or ())!=context[:2] or reload.get('own_id')!=own_id):
            self.reset()
            return None
        battery=observed_battery(ui)
        if not battery:
            self.reset()
            return None
        # Reload progress is observable while a turret traverses. Record
        # each physical clock separately from current firing eligibility.
        # No clock is ever filled in from another member of a group.
        selected=[]
        ends={}
        for i in battery['operational']:
            gun=battery['rows'][i]
            # A stale tail or a missing progress bar on an already
            # issued gun says nothing about the next turret's clock.
            if i in unconfirmed or (i in reload.get('omitted_pending_guns',()) and
                                    gun['state_name']=='RELOAD'):
                continue
            entity=gun.get('ui_entity_id')
            if (gun['state_name'] not in ('READY','RELOAD') or
                    type(gun.get('aim_ready_from_ui')) is not bool):
                self.reset()
                return None
            aligned=gun['aim_ready_from_ui']
            if type(entity) is not int:
                if not aligned:continue
                self.reset()
                return None
            if aligned:selected.append((i,entity))
            if gun['state_name']=='READY':
                continue
            sample=(reload.get('progress_by_gun') or {}).get(str(i)) or {}
            period,value=sample.get('max'),sample.get('value')
            if (sample.get('state')!='RELOAD' or sample.get('entity_id')!=entity or
                    sample.get('min')!=0 or not number(period) or not .5<=period<=120
                    or not number(value) or not 0<=value<period
                    or gun.get('reload_sample')!={'max':period,'value':value}):
                if not aligned:continue
                self.reset()
                return None
            ends[i]=(period,stamp+(period-value),entity)
        key=(context,own_id,ui['own_parameter_id'],ammo,capture)
        if self.key!=key:
            self.reset()
            self.key=key
        if self.samples:
            previous,seq,_,_=self.samples[-1]
            if stamp<=previous or tick<=seq or any(row[2]==token for row in self.samples):
                return None
        # A single flicker back into arc is not enough to request an
        # early trigger. Require the same mount aligned on consecutive
        # fresh reads, in addition to its complete countdown evidence.
        current=frozenset(selected)
        self._confirmed_alignment=current & self._selected
        self._selected=current
        self._aligned_ready=tuple(i for i in battery['aimed'] if i not in unconfirmed)
        self.samples.append((stamp,tick,token,ends))
        while self.samples and stamp-self.samples[0][0]>.45:
            self.samples.popleft()

        if not selected:
            if unconfirmed:self.camera_clock=(stamp,token,None,True)
            return None
        if any(i not in ends for i,_ in selected):
            return None
        first=min(ends[i][1] for i,_ in selected)
        mounts=tuple((i,entity,ends[i][0]) for i,entity in selected if ends[i][1]-first<=.012)
        if any((i,entity) not in self._confirmed_alignment for i,entity,_ in mounts):
            return None
        gap=self._verified_gap(mounts)
        if gap is None:
            return None
        due=max(ends[i][1] for i,_,_ in mounts)
        self.camera_clock=(stamp,token,due,False)
        # Pending mounts may still show READY but have been excluded from
        # selected. Only the verified leading group is eligible for input.
        if due-stamp>1.25:
            return None
        if len(mounts)!=len(selected) and any(ends[i][0]>5. for i,_ in selected):
            # Apply the same short-wait membership before and after
            # READY. An old group's delayed reset must not split B and C.
            later=[ends[i][1] for i,_ in selected if ends[i][1]>due and
                   current_salvo_member(i,ends[i][1]-first,cycling_guns,combined_wait)]
            if later and max(later)-first<=combined_wait:
                return None
        # Short sampling gaps favour first-tap delivery. On sparse streams
        # retain enough of the existing pair to bracket the predicted edge.
        lead=EDGE_LEAD
        if gap<=2*TAP_SECONDS:
            fastest=min(recent_input_delays,default=0.)
            lead=min(EDGE_LEAD,max(0.,fastest-.002))
        following = ()
        if follow_seconds and 0 <= due-now <= follow_seconds:
            # Only the first bank can become a terminal firing candidate.
            # Later, separately proven banks are timing and clearance inputs.
            pending = sorted((ends[i][1],i,e,ends[i][0]) for i,e in selected
                             if due < ends[i][1] <= due+follow_seconds)
            banks = []
            while pending:
                cut = pending[0][0]+.012
                group = tuple((i,e,p) for t,i,e,p in pending if t<=cut)
                pending = [item for item in pending if item[0]>cut]
                if (any((i,e) not in self._confirmed_alignment for i,e,_ in group)
                        or self._verified_gap(group) is None):
                    continue
                banks.append(FollowingBank(max(ends[i][1] for i,_,_ in group),group))
            following = tuple(banks)
        return ReloadEdge(context,own_id,ui['own_parameter_id'],ammo,capture,token,stamp,due,mounts,lead,gap,following)

    def _verified_gap(self, mounts):
        """Check slope and time to completion within this exact reload cycle."""
        latest,_,_,ends=self.samples[-1]
        last,previous=ends,latest
        shortest=float('inf')
        count=1
        for stamp,_,_,values in reversed(self.samples):
            if stamp==latest:
                continue
            dt=previous-stamp
            if dt>.22 or any(g not in values or values[g][0]!=period or values[g][2]!=entity or
                             abs(values[g][1]-last[g][1])>.006 or
                             values[g][1]-stamp<=last[g][1]-previous
                             for g,entity,period in mounts):
                break
            if any(abs(values[g][1]-ends[g][1])>.008 for g,_,_ in mounts):
                return None
            if count<=3:
                shortest=min(shortest,dt)
            count+=1
            last,previous=values,stamp
        return shortest if count>=3 and latest-previous>=.07 else None

    def other_bank_seconds(self, context, excluded, now, window):
        """View only. A fresh spare can bridge the slow frame after a press."""
        if not self.samples or not self.key or self.key[0]!=context:
            return None
        stamp,_,_,ends=self.samples[-1]
        if not 0<=now-stamp<=.22:
            return None
        if any(g not in excluded for g in self._aligned_ready):
            return 0.
        nearest=None
        for g,(period,due,entity) in ends.items():
            if g in excluded or (g,entity) not in self._confirmed_alignment or due-now>window:
                continue
            if self._verified_gap(((g,entity,period),)) is not None:
                left=max(0.,due-now)
                nearest=left if nearest is None else min(nearest,left)
        return nearest

    def camera_window(self, weapon, now):
        """Camera scheduling only, bound to this fast reading."""
        if not self.camera_clock or not weapon:
            return None,False
        stamp,token,due,pending=self.camera_clock
        if (weapon.get('observed_at')!=stamp or weapon.get('observation_id')!=token
                or not 0<=now-stamp<=.075):
            return None,False
        return (max(0.,due-now) if due is not None else None),pending
