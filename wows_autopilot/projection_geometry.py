"""Closed-form camera calibration and structural marker/range reconstruction."""
import numpy as np
from .observation_expiry import ObservationExpired


def calibration_points(center_native,span=20.):
    x,y,z=center_native
    if not np.isfinite([x,y,z,span]).all() or not 0<span<=50:raise ValueError('bounded calibration geometry required')
    return {'p0':(x-span,0.,z-span),'p1':(x+span,0.,z-span),
            'p2':(x+span,0.,z+span),'p3':(x-span,0.,z+span),
            'v0':(x-.3*span,5.,z+.2*span),'v1':(x+.4*span,10.,z-.3*span)}


def normalized_homography(source,destination):
    def normalize(points):
        mean=points.mean(axis=0);radius=np.sqrt(np.mean(np.sum((points-mean)**2,axis=1)))
        if radius<1e-10:raise ValueError('coincident calibration points')
        scale=np.sqrt(2)/radius;transform=np.array([[scale,0,-scale*mean[0]],[0,scale,-scale*mean[1]],[0,0,1.]])
        return (points-mean)*scale,transform
    a,ta=normalize(np.asarray(source,float));b,tb=normalize(np.asarray(destination,float));rows=[]
    for (x,z),(u,v) in zip(a,b):
        rows.extend([[-x,-z,-1,0,0,0,u*x,u*z,u],[0,0,0,-x,-z,-1,v*x,v*z,v]])
    _,singular,vt=np.linalg.svd(np.array(rows),full_matrices=True)
    if singular[-1]<1e-10 or singular[0]/singular[-1]>1e8:raise ValueError('degenerate calibration plane')
    return np.linalg.inv(tb)@vt[-1].reshape(3,3)@ta


class CameraCalibrationRejected(ValueError):
    """This projection does not supply a consistent camera transform."""


def calibrate_camera(points,stage,frustum_angle,*,tolerance_pixels=.25,wide=False):
    names=('p0','p1','p2','p3','v0','v1');rows={p['name']:p for p in points}
    if set(rows)!=set(names) or len(points)!=6:raise ValueError('four plane and two independent validation points required')
    if not 0<frustum_angle or not np.isfinite(frustum_angle) or min(stage['width'],stage['height'])<=0:raise ValueError('invalid camera intrinsics')
    xyz=[];uv=[]
    for name in names:
        p=rows[name];screen=p['screen']
        if screen.get('behindCamera') is not False or screen.get('extended') is True:raise ValueError('calibration point not directly projected')
        xyz.append([p['world_position_native'][a] for a in ('x','y','z')]);uv.append([screen['position'][a] for a in ('x','y')])
    xyz=np.array(xyz,float);uv=np.array(uv,float)
    if not np.isfinite(xyz).all() or not np.isfinite(uv).all() or np.ptp(xyz[:4,1])>1e-8:raise ValueError('invalid horizontal calibration plane')
    vertical=frustum_angle*stage['height']/stage['width']
    if frustum_angle>=np.pi and not (wide and 0<vertical<np.pi):
        raise ValueError('invalid camera intrinsics')
    nominal_focal=(stage['width']/(2*np.tan(frustum_angle/2)) if frustum_angle<np.pi
                   else stage['height']/(2*np.tan(vertical/2)))
    principal=np.array([stage['width']/2,stage['height']/2])
    # The exposed frustum angle is an approximate intrinsic in the live client.
    # Recover square-pixel focal length from the two orthogonal, equal-length
    # rotation columns of the plane homography. Elevated points remain held out.
    centered=normalized_homography(xyz[:4][:,[0,2]],uv[:4]-principal)
    a=centered[:,0];b=centered[:,1]
    coefficients=np.array([2*a[2]*b[2],a[2]**2-b[2]**2])*nominal_focal**2
    constants=np.array([2*(a[:2]@b[:2]),a[:2]@a[:2]-b[:2]@b[:2]])
    strength=float(coefficients@coefficients)
    if strength<1e-12*max(float((a@a+b@b)**2),1e-30):
        raise ValueError('calibration plane cannot constrain focal length')
    focal_ratio_squared=-float(coefficients@constants)/strength
    # In the guest's wide view the game reports vertical FoV times
    # aspect (40 deg * 16/9). The horizontal focal length uses tan(Fv/2).
    # Keep both independent height checks and the same 2% acceptance band.
    basis='horizontal'
    expected=nominal_focal
    if not .98**2<=focal_ratio_squared<=1.02**2:
        vertical=frustum_angle*stage['height']/stage['width']
        if not wide or not 0<vertical<np.pi:
            raise ValueError('plane-derived focal length disagrees with camera mode')
        expected=stage['height']/(2*np.tan(vertical/2))
        corrected=focal_ratio_squared*(nominal_focal/expected)**2
        if not .98**2<=corrected<=1.02**2:
            raise ValueError('plane-derived focal length disagrees with camera mode')
        basis='vertical_times_aspect'
    focal=nominal_focal*np.sqrt(focal_ratio_squared)
    intrinsic=np.array([[focal,0,principal[0]],[0,focal,principal[1]],[0,0,1.]])
    h=np.linalg.inv(intrinsic)@normalized_homography(xyz[:4][:,[0,2]],uv[:4])
    scale=2/(np.linalg.norm(h[:,0])+np.linalg.norm(h[:,1]));candidates=[]
    for sign in (-1,1):
        r1=sign*scale*h[:,0];r3=sign*scale*h[:,1];translation=sign*scale*h[:,2]
        for vertical_sign in (-1,1):
            r2=vertical_sign*np.cross(r3,r1);u,_,vt=np.linalg.svd(np.column_stack((r1,r2,r3)))
            rotation=u@vt;t=translation-rotation[:,1]*xyz[0,1];center=-rotation.T@t
            view=(xyz-center)@rotation.T
            if center[1]<=xyz[0,1] or np.any(view[:,2]<=0):continue
            predicted=principal+focal*view[:,:2]/view[:,2,None];errors=np.linalg.norm(predicted-uv,axis=1)
            candidates.append((float(max(errors)),center,rotation,errors))
    if not candidates:raise ValueError('camera pose is physically inconsistent with points')
    error,center,rotation,errors=min(candidates,key=lambda c:c[0])
    if error>tolerance_pixels:raise CameraCalibrationRejected('independent height points reject camera calibration')
    return {'center_native':center,'rotation':rotation,'focal':focal,'principal':principal,
            'nominal_focal':nominal_focal,'focal_ratio':float(focal/nominal_focal),
            'fov_basis':basis,'mode_focal_ratio':float(focal/expected),
            'maximum_error_ui_pixels':error,'validation_error_ui_pixels':float(max(errors[4:]))}


def surface_reference(position, ray, depth, unit):
    """Cross-check the range sphere against the independently calibrated marker ray.

    The range HUD can hold an old radius while the camera, own position and marker
    have already advanced. Surface markers in 13699633 show two measured vertical
    residual bands. The second is an empirical display correction, not a physical
    trim law. Accept it only when the observed residual supports that band. A
    near-horizontal, ambiguous or inconsistent ray keeps the measured range.
    """
    norm = float(np.linalg.norm(ray))
    slope = float(ray[1])/norm
    if abs(slope) <= .00008:
        return position, 0.
    distance_km = depth*norm*unit
    y_m = float(position[1])*unit*1000.
    raised_m = .00355*distance_km**2
    surface_m = 0.
    if raised_m > .34 and slope < -.003 and y_m > .5*raised_m:
        surface_m = raised_m
    residual_m = surface_m-y_m
    correction_m = residual_m/slope
    confidence = max(0., min(1., (abs(slope)-.00008)/.00024,
                              (.50-abs(residual_m))/.16, (52.-abs(correction_m))/12.))
    if not confidence:
        return position, 0.
    point = position + ray*(confidence*correction_m/(unit*1000.*norm))
    point[1] = (1.-confidence)*position[1]
    return point, float(confidence)


def reconstruct_target(projection,*,allow_wide=False,surface_unit_km=None):
    reference=projection.get('target_reference') or {}
    if reference.get('state')!='observed':raise ValueError('same-callback target reference unavailable')
    camera=reference['camera'];screen=reference['screen']
    if ((not camera.get('isBinocular') and not allow_wide) or camera.get('isAnimating') or camera.get('isTactical') or camera.get('observing') or
        screen.get('behindCamera') is not False or screen.get('extended') is True):
        raise CameraCalibrationRejected('unsupported camera or marker mode')
    start=projection['projection_game_clock'];end=reference['read_finished_game_clock']
    if not 0<=end-start<=.05:raise ValueError('projection/reference read interval too wide')
    pose=calibrate_camera(projection['points'],reference['stage'],camera['frustumAngle'],
                          wide=allow_wide and camera.get('isBinocular') is False)
    pixel=np.array([screen['position'][a] for a in ('x','y')]);height=screen['heightOffset']
    own=np.array([reference['own_position_native'][a] for a in ('x','y','z')]);distance=reference['distance']['distanceToShipBW']
    if not np.isfinite([*pixel,*own,height,distance]).all() or distance<=0:raise ValueError('finite marker and range required')
    ray=np.array([*((pixel-pose['principal'])/pose['focal']),1.])@pose['rotation']
    delta=pose['center_native']-np.array([0,height,0])-own
    aa=ray@ray;bb=2*ray@delta;cc=delta@delta-distance**2;discriminant=bb*bb-4*aa*cc
    if discriminant<0:raise ValueError('marker ray does not intersect range sphere')
    roots=[r for r in ((-bb+np.sqrt(discriminant))/(2*aa),(-bb-np.sqrt(discriminant))/(2*aa)) if r>0]
    if len(roots)!=1:raise ValueError('marker range reconstruction is ambiguous')
    position=pose['center_native']+roots[0]*ray-np.array([0,height,0])
    original_height = float(position[1])
    correction = 0.
    if (surface_unit_km is not None and camera.get('isBinocular') is True
            and screen.get('useRealPosition') is False and height > 0
            and .02999 < surface_unit_km < .03001):
        position, correction = surface_reference(position, ray, roots[0], surface_unit_km)
    return {'target_ui_id':reference['target_ui_id'],'position_native':position.tolist(),
        'observed_game_clock':end,'read_started_game_clock':start,'callback_read_interval_s':end-start,
        'camera_center_native':pose['center_native'].tolist(),'calibration_error_ui_pixels':pose['maximum_error_ui_pixels'],
        'camera_rotation_world_to_view':pose['rotation'].tolist(),
        'focal_ui_pixels':float(pose['focal']),'principal_ui_pixels':pose['principal'].tolist(),
        'focal_ratio_to_reported_angle':pose['focal_ratio'],
        'fov_basis':pose['fov_basis'],'mode_focal_ratio':pose['mode_focal_ratio'],
        'held_out_height_point_error_ui_pixels':pose['validation_error_ui_pixels'],
        'base_height_residual_native':original_height,'source_update_times_verified':False,
        'surface_marker_weight':correction,
        'gameplay_inputs':False,'weapon_release_authorized':False}


def project_native_point(measurement,point_native,now_game_clock,*,max_age=.15,allow_behind=False):
    """Project a decision's world point using one recent calibrated camera pose.

    This does not forecast, move the mouse, or compensate for native lock. The
    decision layer supplies the intended point; a newer camera observation is
    required if this pose has expired.
    """
    age=now_game_clock-measurement['observed_game_clock']
    if np.isfinite([age,max_age]).all() and 0<max_age<=.25 and age>max_age:
        raise ObservationExpired('camera pose expired')
    if not np.isfinite([age,max_age]).all() or not 0<max_age<=.25 or not 0<=age<=max_age:
        raise ValueError('camera pose expired')
    center=np.array(measurement['camera_center_native']);rotation=np.array(measurement['camera_rotation_world_to_view'])
    point=np.array(point_native,float);principal=np.array(measurement['principal_ui_pixels']);focal=measurement['focal_ui_pixels']
    if (point.shape!=(3,) or center.shape!=(3,) or rotation.shape!=(3,3) or principal.shape!=(2,) or
        not all(np.isfinite(v).all() for v in (point,center,rotation,principal,np.array(focal))) or focal<=0):
        raise ValueError('invalid calibrated camera geometry')
    view=rotation@(point-center)
    if view[2]<=0:
        if allow_behind:return None
        raise ValueError('aim point behind calibrated camera')
    return (principal+focal*view[:2]/view[2]).tolist()
