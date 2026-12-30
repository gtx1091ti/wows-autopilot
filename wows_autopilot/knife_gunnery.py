"""Passive main battery on a knife run. No choice of route or alternate target."""
from math import degrees, isfinite

from .knife_fire import MAX_DISTANCE, preparation_times
from .knife_geometry import KNOT, centre, difference, nominal_ray
from .training_torpedo_cycle import mode_target
from .world_state import component_rows

# Extra lead for seeing the scope close. The same tube/lock/slew model
# that drives slot 3 controls the handoff, not a second range threshold.
WIDE_OBSERVATION = .52


def torpedo_window(frame, pose, contact, side, ready, kit, water, now):
    """When to give the wide view back to the launcher controller.

    An approaching target may be on a torpedo course for a long time before
    this point. This forecast does not select a weapon or authorize a click.
    """
    if not ready or not contact or side not in (-1,1):
        return None
    delta=contact.pos-centre(pose)
    distance=delta.norm()
    if distance<.01:
        return None
    cams=component_rows(frame,'camera')
    yaw=cams[0].get('yaw') if len(cams)==1 else None
    if type(yaw) not in (int,float) or not isfinite(yaw):
        return None
    ray,_=nominal_ray(contact,centre(pose),kit,water)
    if not ray:
        return None
    until,lead=preparation_times(pose,contact,ray[0],ready,degrees(yaw),
                                 mode_target(frame,str(contact.id)))
    # Start before a new/slow marker has built a full track, but never treat
    # its estimated bearing as a real lock or an aligned torpedo mount.
    if not contact.tracked and distance>MAX_DISTANCE:
        # Same maximum observed contact speed as visible_contacts.
        until=min(until,(distance-MAX_DISTANCE)/(.22+max(0.,pose.speed_knots)*KNOT))
    return dict(target=contact.id,side=side,launchers=[r.key for r in ready],rangeKm=round(distance,4),
                releaseIn=until,trainSeconds=lead,wideAt=now+until-lead-WIDE_OBSERVATION)


def attach_gunnery(strategy, body, focus, contacts, pose, racks, inventory, kit, water, frame, now):
    """Bind only a visible surface subject already chosen for this run."""
    selected=focus if focus is not None else body.get('courseTarget')
    q=next((c for c in contacts if c.id==selected and c.hp!=0),None)
    if q is None or (body.get('depthCharge') and focus is None):
        return focus,None
    delta=q.pos-centre(pose)
    if delta.norm()<.01:
        return focus,None
    bearing=delta.bearing()
    strategy['watchBearing']=dict(heading=bearing)
    body['mainTarget']=q.id
    side=body.get('side')
    if body['phase']=='pass' and side in (-1,1) and not inventory.ram:
        ready=[r for r in racks if r.side==side and r.key in inventory.ready and r.ready]
        body['torpedoWindow']=torpedo_window(frame,pose,q,side,ready,kit,water,now)
    # The side is required for the battery release revision. It cannot
    # feed back into the approach, which has already selected both axes.
    return q.id,side if side in (-1,1) else (1 if difference(bearing,pose.heading_deg)>=0 else -1)


def needs_torpedo_view(body, inventory, target, now, *, held=None):
    """One camera owner through the last acknowledgement of a bank."""
    if inventory.pending:
        return True
    handoff=body.get('torpedoWindow')
    if (inventory.ram or body.get('phase')!='pass' or not target or not handoff or
            handoff['target']!=target or handoff['side']!=body.get('side') or
            not inventory.ready.intersection(handoff['launchers'])):
        return False
    if body.get('fullPattern') or now>=handoff['wideAt']:
        return True
    # Turning the camera makes the computed preparation time shorter.
    # Do not reopen scope just because that preparation succeeded.
    return bool(held==(target,body['side']) and handoff['rangeKm']<=5. and
                handoff['wideAt']-now<=1.25)
