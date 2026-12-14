"""Mode-specific screen error to mouse displacement; no input or feedback loop."""
from math import atan,tan,isfinite,isclose,pi

REFERENCE_ASPECT=16/9

def frustum_for_stage(stage_size, reference_angle):
    width,height=stage_size
    if min(width,height)<=0 or not all(isfinite(n) for n in (width,height,reference_angle)):
        raise ValueError('positive finite viewport required')
    return reference_angle*(width/height)/REFERENCE_ASPECT


def wide_focal(stage_size,angle):
    width,height=stage_size
    # The observed client encodes its default vertical 40 degree FoV
    # multiplied by the stage aspect. Preserve the calibrated reference gain.
    vertical=angle*height/width
    if isclose(vertical,40*pi/180,rel_tol=.002):
        return height*REFERENCE_ASPECT/(2*tan(vertical*REFERENCE_ASPECT/2))
    if not 0<angle<pi:raise ValueError('unrecognized wide view')
    return width/(2*tan(angle/2))


def wide_mouse_counts(error_pixels,stage_size,frustum_angle,calibration):
    if not all(isfinite(v) for v in (*error_pixels,*stage_size,frustum_angle)) or min(stage_size)<=0 or not 0<frustum_angle:
        raise ValueError('invalid camera geometry')
    if calibration.get('mode')!='wide':raise ValueError('wide response calibration required')
    focal=wide_focal(stage_size,frustum_angle)
    result=[]
    for axis,error in zip(('x','y'),error_pixels):
        response=calibration['axes'][axis]['radians_per_count']
        if not isfinite(response) or response<=0:raise ValueError('invalid angular camera response')
        result.append(atan(error/focal)/response)
    return tuple(result)


def _rounded_stage_matches(stage, size, angle, original, fov):
    """A second aspect hypothesis only for independently known stage rounding."""
    if not isinstance(stage,dict) or (stage.get('width'),stage.get('height'))!=tuple(size):
        return False
    w,h,k=(stage.get(key) for key in ('widthNotScaled','heightNotScaled','scale'))
    if any(type(v) not in (float,int) or not isfinite(v) or v<=0 for v in (w,h,k)):
        return False
    if not float(w).is_integer() or not float(h).is_integer():
        return False
    rounded=False
    for logical,physical in zip(size,(w,h)):
        if abs(logical*k-physical)<=.01:
            continue
        if not float(logical).is_integer() or abs(logical-physical/k)>.5:
            return False
        rounded=True
    # Same linear aspect encoding as the measured 4:3 and 16:10 views.
    ratio=w*original[1]/(h*original[0])
    return rounded and isclose(angle/ratio,fov,rel_tol=5e-5,abs_tol=1e-9)


def scope_pixels_per_count(stage_size,frustum_angle,reference,*,stage_metadata=None):
    """Rescale a reviewed scope gain in UI units at the SAME magnification.

    This is a same-native-sensitivity transfer hypothesis, not a live viewport
    calibration. Unscaled dimensions can disambiguate a rounded logical
    aspect, but gain is always calculated in logical units.
    Both axes use the horizontal-FOV focal length (square UI pixel model), so
    changing height alone moves the principal point, not the vertical gain.
    A different scope FOV may change native zoom sensitivity and is rejected.
    """
    def positive(value):return type(value) in (int,float) and isfinite(value) and value>0
    def pair(value):return isinstance(value,(tuple,list)) and len(value)==2 and all(positive(v) for v in value)
    if not isinstance(reference,dict) or reference.get('schema')!=1 or reference.get('mode')!='binocular':
        raise ValueError('versioned binocular response reference required')
    original=reference.get('reference_stage_ui');gains=reference.get('pixels_per_count');fov=reference.get('reference_fov')
    if not pair(stage_size) or not pair(original) or not pair(gains):
        raise ValueError('positive finite UI stage dimensions and two-axis gains required')
    if not positive(frustum_angle) or not frustum_angle<pi or not positive(fov) or not fov<pi:
        raise ValueError('bounded scope frustum required')
    # Recorded 1080p scope differs from the original by 1.247e-5 relative.
    # Allow only 50 ppm numeric/projection variation, far below a zoom step.
    if not isclose(frustum_angle,fov,rel_tol=5e-5,abs_tol=1e-9):
        ratio=stage_size[0]*original[1]/(stage_size[1]*original[0])
        scaled=frustum_angle/ratio
        horizontal=2*atan(tan(fov/2)*ratio)
        if isclose(scaled,fov,rel_tol=5e-5,abs_tol=1e-9):
            return tuple(g*stage_size[1]/original[1] for g in gains)
        if not isclose(frustum_angle,horizontal,rel_tol=5e-5,abs_tol=1e-9):
            if _rounded_stage_matches(stage_metadata,stage_size,frustum_angle,original,fov):
                return tuple(g*stage_size[1]/original[1] for g in gains)
            raise ValueError('scope FOV differs from reviewed magnification; native zoom sensitivity unknown')
    elif (isinstance(stage_metadata,dict) and reference.get('build')=='13699633'
          and stage_size[0]*original[1]!=stage_size[1]*original[0]):
        # A zoom change can cancel the aspect change and imitate the 16:9
        # reference. The measured client encodes FOV with the viewport aspect.
        # Retain near-native layouts consistent with independent half-pixel
        # rounding on each dimension (e.g. 1366x768). Bare calibration calls
        # without verified display metadata retain the fixed-FOV model.
        w,h=(stage_metadata.get(k) for k in ('widthNotScaled','heightNotScaled'))
        if positive(w) and positive(h):
            aspect=original[0]/original[1]
            if (abs(w-h*aspect)>.5*(1+aspect)
                    and not isclose(frustum_angle*h*aspect/w,fov,rel_tol=5e-5,abs_tol=1e-9)
                    and not isclose(frustum_angle*stage_size[1]*aspect/stage_size[0],fov,
                                    rel_tol=5e-5,abs_tol=1e-9)):
                raise ValueError('scope FOV differs from reviewed magnification for the bound client')
    current_focal=stage_size[0]/(2*tan(frustum_angle/2))
    reference_focal=original[0]/(2*tan(fov/2))
    ratio=current_focal/reference_focal
    result=tuple(gain*ratio for gain in gains)
    if not pair(result):raise ValueError('scope response rescale is outside finite positive domain')
    return result
