"""Causal enemy motion history in the current map's metric coordinate scale."""
from collections import deque
from math import radians,pi,sin,cos,hypot,isfinite
from .target_motion import slope
from bisect import bisect_right


class EnemyMotionHistory:
    def __init__(self, km_per_second_per_knot=.0026854, window_seconds=6.):
        if not 2 <= window_seconds <= 8 or not isfinite(km_per_second_per_knot) or km_per_second_per_knot <= 0:
            raise ValueError('bounded history and positive game speed scale required')
        self.speed_scale=km_per_second_per_knot;self.window=window_seconds
        self.context=None;self.rows=deque()

    def update(self,world,target_id):
        target=next((s for s in world.ships if s.entity_id==target_id and s.alive),None)
        context=(world.source_session,world.battle_serial,world.map_name,target_id,
                 target.parameter_id if target else None)
        if context!=self.context:
            self.context=context;self.rows.clear()
        if (target is None or target.map_xy is None or target.metric_xz_km is None or target.heading_degrees is None or
            not world.map_width_km or not world.map_height_km):
            self.rows.clear();return
        if self.rows:
            if world.sequence<=self.rows[-1]['sequence']:
                raise ValueError('motion history frame must advance')
            if not 0 < world.game_clock-self.rows[-1]['game_clock'] <= 1:
                self.rows.clear()
        self.rows.append(dict(sequence=world.sequence,game_clock=world.game_clock,map_xy=target.map_xy,
                              heading_radians=radians(target.heading_degrees)))
        while self.rows and world.game_clock-self.rows[0]['game_clock']>self.window+3:
            self.rows.popleft()

    def observations(self,world,target_id):
        target=next((s for s in world.ships if s.entity_id==target_id and s.alive),None)
        context=(world.source_session,world.battle_serial,world.map_name,target_id,
                 target.parameter_id if target else None)
        if context!=self.context or not self.rows or self.rows[-1]['sequence']!=world.sequence:
            return []
        rows=list(self.rows);times=[r['game_clock'] for r in rows];result=[]
        for index,row in enumerate(rows):
            previous_index=bisect_right(times,row['game_clock']-1.5)-1
            if previous_index<0:continue
            previous=rows[previous_index]
            # Reconstruct the entire history using the current map dimensions.
            # Neither map recalibration nor own-ship movement becomes enemy speed.
            dx=(row['map_xy'][0]-previous['map_xy'][0])*world.map_width_km
            dz=-(row['map_xy'][1]-previous['map_xy'][1])*world.map_height_km
            dt=row['game_clock']-previous['game_clock'];yaw=row['heading_radians']
            sign=1 if dx*sin(yaw)+dz*cos(yaw)>=0 else -1
            position=(target.metric_xz_km[0]+(row['map_xy'][0]-target.map_xy[0])*world.map_width_km,
                      target.metric_xz_km[1]-(row['map_xy'][1]-target.map_xy[1])*world.map_height_km)
            previous_position=(position[0]-dx,position[1]-dz)
            result.append(dict(sequence=row['sequence'],game_clock=row['game_clock'],position_km=position,
                speed_knots=sign*hypot(dx,dz)/dt/self.speed_scale,heading_radians=yaw,
                turn_rate_rad_s=((yaw-previous['heading_radians']+pi)%(2*pi)-pi)/dt,
                turn_rate_window=dict(start_game_clock=previous['game_clock'],start_heading_radians=previous['heading_radians']),
                speed_window=dict(start_game_clock=previous['game_clock'],start_position_km=previous_position,
                                  km_per_second_per_knot=self.speed_scale)))
        return result

    def inference_arguments(self,world,target_id,profiles):
        rows=self.observations(world,target_id)
        history=[r for r in rows if r['game_clock']>=world.game_clock-self.window]
        if len(history)<5 or history[-1]['game_clock']-history[0]['game_clock']<self.window-.6:
            return None
        before=[r for r in rows if history[0]['game_clock']-2<=r['game_clock']<=history[0]['game_clock']]
        if len(before)<4:
            return None
        yaw=[]
        for row in before:
            angle=row['heading_radians']
            if yaw:angle=yaw[-1][1]+(angle-yaw[-1][1]+pi)%(2*pi)-pi
            yaw.append((row['game_clock'],angle))
        left,right=yaw[:3],yaw[-3:]
        gap=sum(t for t,a in right)/len(right)-sum(t for t,a in left)/len(left)
        acceleration=(slope(right,1)-slope(left,1))/gap if gap>0 else None
        return dict(observations=history,profiles=tuple(profiles),context=world.source_session+'/'+str(world.battle_serial),
            target_id=target_id,ship_parameter_id=self.context[-1],initial_turn_rate_rad_s=slope(yaw,1),
            initial_turn_acceleration_rad_s2=acceleration,speed_source='position_window_difference')
