"""Compare possible future WoWS motion against *already observed* rounds.

A frozen scene is independent of both who we want to shoot and how the
candidate positions were produced. This module produces no controls or
target rankings. It is usable on recorded observations and hypothetical
rollouts without a running client.
"""
from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass
import math
from .enemy_battery import delta
from .shell_contact import Hull, Pose, Surface, approach
from .shell_path import ShellPath


@dataclass(frozen=True, slots=True)
class ProjectedRoute:
    times: tuple[float,...]
    positions: tuple[Pose,...]

    def __post_init__(self):
        if (len(self.times)<2 or len(self.times)!=len(self.positions) or self.times[0]!=0 or
                any(not math.isfinite(t) for t in self.times) or
                any(b<=a for a,b in zip(self.times,self.times[1:])) or
                not all(math.isfinite(v) for p in self.positions for v in (p.x,p.z,p.heading))):
            raise ValueError('a finite time-ordered route starting at 0 is required')

    @classmethod
    def from_rollout(cls, initial, steps, anchor_m):
        """Map control_rollout km to native metres using the matching initial pose.

        A centred map, a cropped rectangle and an asymmetric spawn can have
        different origins. Never assume that map width equals its height.
        """
        x,z=anchor_m
        points=[Pose(x,z,initial.heading_deg)]
        times=[0.]
        for t,state in steps:
            times.append(float(t))
            points.append(Pose(x+(state.x-initial.x)*1000,z+(state.north-initial.north)*1000,
                               state.heading_deg))
        return cls(tuple(times),tuple(points))

    def __call__(self,seconds):
        if not 0 <= seconds <= self.times[-1]+1e-8:
            raise ValueError('candidate does not cover this instant')
        i=min(len(self.times)-2,bisect_right(self.times,seconds)-1)
        u=(seconds-self.times[i])/(self.times[i+1]-self.times[i])
        a,b=self.positions[i:i+2]
        return Pose(a.x+(b.x-a.x)*u, a.z+(b.z-a.z)*u,
                    (a.heading+delta(b.heading,a.heading)*u)%360.)


@dataclass(frozen=True, slots=True)
class IncomingScene:
    clock: float
    anchor: Pose
    volume: Hull
    trajectories: tuple[tuple[ShellPath,Surface],...]
    unresolved: int

    @classmethod
    def snapshot(cls, ledger, now, anchor):
        if (ledger.at is None or not math.isfinite(now) or not 0<=now-ledger.at<=1.5
                or not ledger.hull or not all(math.isfinite(v) for v in (anchor.x,anchor.z,anchor.heading))):
            raise ValueError('fresh aligned shot and motion evidence required')
        candidates=[]
        unresolved=0
        for entry in ledger.rounds.values():
            if entry.arc is None or entry.uid is None:
                unresolved+=1
            if entry.arc is None:
                continue
            if 0<=now-entry.shot.clock<entry.arc.sea.time_s:
                candidates.append((entry.arc,entry.surface))
        return cls(now,anchor,ledger.hull,tuple(candidates),unresolved)

    def review(self,route: ProjectedRoute):
        """Geometry only, conservative to uncertain island and friendly cover.

        Do not treat a past predicted intercept on someone else as immunity.
        A propagation stopping short of the projected water crossing is
        explicitly incomplete. It cannot improve a candidate by truncation.
        """
        pose=route(0.)
        if (math.hypot(pose.x-self.anchor.x,pose.z-self.anchor.z)>.01
                or abs(delta(pose.heading,self.anchor.heading))>.01):
            raise ValueError('all candidates must share this observation anchor')
        rows=[]
        for arc,terrain in self.trajectories:
            s=arc.shot
            row=dict(vehicle=s.owner,sid=s.serial,ammo=s.ammo)
            age=self.clock-s.clock
            if route.times[-1]+1e-8 < arc.sea.time_s-age:
                rows.append(dict(row,state='insufficient_horizon'))
                continue
            crossing=approach(arc,Surface('water',arc.sea),route,age_s=age,hull=self.volume)
            if crossing is None:
                rows.append(dict(row,state='unavailable'))
                continue
            point=crossing.intercept or crossing.nearest
            pose=route(max(0.,point.time_s-age))
            relative=abs(delta(arc.bearing+180.,pose.heading))
            rows.append(dict(row,state='estimated',contact=crossing.intercept is not None,
                        contact_model=crossing.model,eta_s=round(point.time_s-age,4),
                        possible_wet_path_m=crossing.waterline_m,
                        miss_horizontal_m=round(crossing.distance_m,2),height_m=round(point.height_m,2),
                        heading_deg=round(pose.heading%360,3),aspect_deg=round(min(relative,180-relative),3),
                        arrival_deg=round(-point.physical_tangent_deg,4),
                        terrain=terrain.kind,possible_cover=terrain.kind=='terrain' and
                        terrain.point.distance_m<point.distance_m))
        return dict(clock=self.clock,unresolved=self.unresolved,rounds=rows,
                    complete_projection=self.unresolved==0 and all(r['state']=='estimated' for r in rows))
