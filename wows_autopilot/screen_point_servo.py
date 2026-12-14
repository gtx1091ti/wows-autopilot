"""Small bounded mouse proposals toward a game-projected world anchor."""
from math import hypot,isfinite,tan,pi

def acquisition_view_action(binocular,behind_camera,screen_xy,stage_size,*,acquiring=True,
                            wide_frustum_angle=None,binocular_frustum_angle=None,
                            cursor_range=None,target_range=None):
    """Recommend a view from valid screen evidence, in logical stage units."""
    width,height=stage_size
    if width<=0 or height<=0:raise ValueError('invalid stage')
    valid=(isinstance(screen_xy,(tuple,list)) and len(screen_xy)==2
           and all(type(v) in (int,float) and isfinite(v) for v in screen_xy))
    in_screen=valid and not behind_camera and 0<=screen_xy[0]<=width and 0<=screen_xy[1]<=height
    if not acquiring:return 'track_zoom' if binocular else 'zoom_in'
    if behind_camera is True:return 'zoom_out' if binocular else 'turn_wide'
    if behind_camera is not False or not valid:return 'wait_projection'
    if binocular:return 'track_zoom' if in_screen else 'zoom_out'
    # While zoom is settling, projected coordinates can be millions of
    # pixels off stage even when behindCamera is false. Recover yaw from
    # the ship bearing; do not turn a divergent projection into pitch.
    if not 0<=screen_xy[0]<=width or not -height<=screen_xy[1]<=2*height:
        return 'turn_wide'
    if (isinstance(wide_frustum_angle,(int,float)) and isinstance(binocular_frustum_angle,(int,float)) and
        0<binocular_frustum_angle<wide_frustum_angle):
        aspect=width/height
        if not wide_frustum_angle<pi or abs(wide_frustum_angle/aspect-40*pi/180)<.002:
            wide_frustum_angle/=aspect
            binocular_frustum_angle/=aspect
        if not 0<wide_frustum_angle<pi:return 'turn_wide'
        ratio=tan(binocular_frustum_angle/2)/tan(wide_frustum_angle/2)
        # The game changes viewpoint as well as FOV. A far sea cursor
        # magnifies vertical parallax for a nearer contact below centre.
        # Use the depth ratio as a conservative uncertainty allowance,
        # never as an instruction to move the mouse by that extra amount.
        dy=screen_xy[1]-height/2
        limit=height*.5*ratio*.7
        if dy>0 and type(target_range) in (int,float) and isfinite(target_range) and target_range>0:
            if type(cursor_range) in (int,float) and isfinite(cursor_range) and cursor_range>target_range:
                limit*=target_range/cursor_range
            elif cursor_range==-1:
                # No sea intersection. Require optical centering instead.
                limit=min(limit,height/540)
        if abs(screen_xy[0]-width/2)<=width*.5*ratio*.7 and abs(dy)<=limit:return 'zoom_in'
        return 'track_wide'
    if abs(screen_xy[0]-width/2)<=max(10,width*.015) and abs(screen_xy[1]-height/2)<=max(10,height*.02):return 'zoom_in'
    return 'track_wide'

class ScreenPointServo:
    def __init__(self,tolerance=4,gain=.30,max_step=60):
        self.tolerance=tolerance;self.gain=gain;self.max_step=max_step;self.key=None;self.stable=0;self.sequence=None

    def update(self,key,sequence,screen_xy,stage_size):
        if key!=self.key:self.key=key;self.stable=0;self.sequence=None
        if self.sequence is not None and sequence<=self.sequence:return {'state':'duplicate','delta':None}
        self.sequence=sequence
        if not all(isfinite(v) for v in (*screen_xy,*stage_size)) or min(stage_size)<=0:raise ValueError('invalid projection')
        ex=screen_xy[0]-stage_size[0]/2;ey=screen_xy[1]-stage_size[1]/2;error=hypot(ex,ey)
        self.stable=self.stable+1 if error<=self.tolerance else 0
        if error<=self.tolerance:return {'state':'settled' if self.stable>=3 else 'confirming','delta':None,'error_ui_pixels':error}
        def step(e):
            if abs(e)<=self.tolerance/2:return 0
            n=round(e*self.gain)
            return max(-self.max_step,min(self.max_step,n if n else (1 if e>0 else -1)))
        return {'state':'moving','delta':(step(ex),step(ey)),'error_ui_pixels':error}

def smooth_steps(delta,count=5):
    previous=(0,0);steps=[]
    for i in range(1,count+1):
        current=tuple(round(v*i/count) for v in delta)
        steps.append(tuple(current[j]-previous[j] for j in (0,1)));previous=current
    return steps
