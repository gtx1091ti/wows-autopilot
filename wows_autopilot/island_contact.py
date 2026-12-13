"""Own-ship tip-to-circle measurements; recording only, never helm authority."""
from collections import deque
import math
from .collision_state import collision_danger_snapshot

# Report both the reviewer-requested ship-length approximation and the wider
# capsule already used by the training route planner. Neither is a collision mesh.
HALF_LENGTHS_KM={'review_approx':.12,'route_capsule':.5641/2}

def circle_gap(x,n,circles):
    distance,index=min((math.hypot(x-c['x'],n-c['n'])-c['radiusKm'],i)
                       for i,c in enumerate(circles))
    return dict(x=x,n=n,circle=index,clearance_km=distance)

def hull_frame(world,frame,arena):
    own=next(s for s in world.ships if s.own)
    x=(own.map_xy[0]-.5)*arena['widthKm']
    n=(.5-own.map_xy[1])*arena['heightKm']
    h=math.radians(own.heading_degrees);circles=arena['obstacles']
    row=dict(sequence=world.sequence,game_clock=world.game_clock,heading_deg=own.heading_degrees,
             speed_knots=world.speed_knots,telegraph=world.telegraph,rudder=world.rudder_command,
             center=circle_gap(x,n,circles),collision_ui=collision_danger_snapshot(frame))
    for label,half in HALF_LENGTHS_KM.items():
        dx,dn=half*math.sin(h),half*math.cos(h)
        row[label]=dict(half_length_km=half,bow=circle_gap(x+dx,n+dn,circles),stern=circle_gap(x-dx,n-dn,circles))
    return row

def visual_contact(frame,marker=None):
    if marker:
        limits=(frame.get('probe_sampling') or {}).get('capture_limits') or {}
        if ((marker.get('capture_id'),marker.get('session'),marker.get('battle_serial')) !=
                (limits.get('id'),frame.get('session'),frame.get('battle_serial')) or
                type(marker.get('sequence')) is not int or not 0<=frame['sequence']-marker['sequence']<=2 or
                marker.get('kind') not in ('grounding','shore_touch') or not marker.get('evidence')):
            raise ValueError('invalid visual contact observation')
        return dict(source='visual_contact',observation=marker,sequence=frame['sequence'],shore_contact_verified=True)
    return None


class ContactLatch:
    """Observe verified frames before active key-down. Never issues input."""
    def __init__(self):
        self.latch=None
        self.outcome=None
        self.last_decision=None
        self.last_a=None
        self.last_b=None
        self.samples=deque()

    def note_decision(self,row):
        if 'desired' not in row:return
        guard=row.get('terrain_guard') or {}
        fast=row.get('terrain_recovery') and row.get('estimated_speed_knots',0)>17
        if fast and guard.get('candidateCount') is not None:self.last_a=row['sequence']
        if fast and (guard.get('eligibleForwardTurns') or 0)>0:self.last_b=row['sequence']
        self.last_decision={'sequence':row['sequence'],'desired':row['desired'],'last_a':self.last_a,'last_b':self.last_b}

    def inspect(self,w,frame,mono,active_deadline,marker=None,*,motion=None):
        if self.outcome:return 'recover'
        visual=visual_contact(frame,marker)
        current=dict(sequence=w.sequence,game_clock=w.game_clock,monotonic=mono,speed_knots=w.speed_knots,
                     telegraph=w.telegraph,rudder_command=w.rudder_command)
        qualified=(motion is not None and motion.speed_source in ('short_fit','five_point') and motion.n_points>=3)
        current.update(position_speed_knots=motion.speed_knots if qualified else None,
                       speed_source=motion.speed_source if motion else None,n_points=motion.n_points if motion else 0)
        if visual:
            self.outcome=dict(kind='confirmed_contact',reason='visual',evidence=visual,current=current,
                              last_decision=self.last_decision)
            return 'recover'
        hit=[v for v in collision_danger_snapshot(frame).get('observations',[]) if v['label']=='collision']
        if self.latch is None:
            if not hit or mono>=active_deadline:return 'active'
            self.latch=dict(current=current,observations=hit,last_decision=self.last_decision,
                            last_a=self.last_a,last_b=self.last_b)
        # Never compare across a downshift, even when a later upshift restores the original gear.
        if self.samples and w.telegraph<self.samples[-1]['telegraph']:self.samples.clear()
        while self.samples and w.game_clock-self.samples[0]['game_clock']>1.:self.samples.popleft()
        origin=next((v for v in self.samples if qualified and v['position_speed_knots'] is not None
                     and 0<w.game_clock-v['game_clock']<=1.
                     and abs(v['position_speed_knots'])-abs(motion.speed_knots)>=3.),None)
        self.samples.append(current)
        reason=('observed_motion_obstructed' if getattr(motion,'obstructed',False) else
                'position_drop_3kn_in_1s' if origin else 'forward_gear_low_speed'
                if w.telegraph>0 and max(abs(w.speed_knots),abs(motion.speed_knots) if motion else 0)<=2 else None)
        if reason and mono-self.latch['current']['monotonic']<=10. and mono<=active_deadline:
            self.outcome=dict(kind='confirmed_contact',reason=reason,current=current,origin=origin)
        elif mono>=active_deadline or mono-self.latch['current']['monotonic']>=10.:
            self.outcome=dict(kind='state4_no_contact_confirmed',reason='active_end' if mono>=active_deadline else 'ten_seconds',
                              current=current)
        return 'recover' if self.outcome else 'hold'

    def dispatch(self,disposition,active,recover):
        if disposition=='hold':
            return dict(sequence=self.latch['current']['sequence'],contact_state='latched_hold',input=None)
        if disposition=='recover':return dict(recovery=recover())
        if disposition!='active':raise ValueError('unknown contact disposition')
        row=active()
        self.note_decision(row)
        return row
