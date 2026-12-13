"""Last-seen threat regions. No guessed positions enter weapon targeting."""
from math import asin,atan2,degrees,hypot,isfinite


class ContactMemory:
    def __init__(self,max_speed_km_s=.15,measurement_radius_km=.05):
        if not isfinite(max_speed_km_s) or max_speed_km_s<=0 or not isfinite(measurement_radius_km) or measurement_radius_km<0:
            raise ValueError('positive assumed speed and nonnegative position radius required')
        self.max_speed=max_speed_km_s;self.measurement_radius=measurement_radius_km
        self.context=None;self.sequence=None;self.clock=None;self.records={}

    def update(self,context,sequence,now,visible_contacts,retired_ids=()):
        if not context or type(sequence) is not int or not isfinite(now):raise ValueError('contact observation identity required')
        if context!=self.context:
            self.context=context;self.sequence=None;self.clock=None;self.records.clear()
        if self.sequence is not None and (sequence<=self.sequence or now<self.clock):raise ValueError('ordered contact observations required')
        self.sequence=sequence;self.clock=now
        visible=list(visible_contacts);identities=[c['id'] for c in visible]
        if len(set(identities))!=len(identities):raise ValueError('duplicate contact identity')
        retired=set(retired_ids)
        for identity in retired:self.records.pop(identity,None)
        current=[]
        for contact in visible:
            if contact['id'] in retired:continue
            if not all(isinstance(contact.get(k),(int,float)) and isfinite(contact[k]) for k in ('x','north')):raise ValueError('finite contact position required')
            observed_speed=hypot(contact['vx'],contact['vn']) if all(isinstance(contact.get(k),(int,float)) and isfinite(contact[k]) for k in ('vx','vn')) else 0
            speed_cap=max(self.max_speed,observed_speed)
            record=dict(contact,currently_visible=True,can_target=True,last_seen_at=now,last_seen_frame=sequence,
                        position_uncertainty_km=self.measurement_radius,max_assumed_speed_km_s=speed_cap,
                        uncertainty_source='provisional speed cap and measurement radius; not a verified reachability guarantee')
            self.records[contact['id']]=record;current.append(dict(record))
        if len(self.records)>128:raise ValueError('contact memory exceeds bounded battle capacity')
        for identity,record in self.records.items():
            if identity in identities:continue
            age=now-record['last_seen_at']
            current.append(dict(record,currently_visible=False,can_target=False,velocity_known=False,vx=0.,vn=0.,
                                last_seen_age_s=age,position_uncertainty_km=self.measurement_radius+record['max_assumed_speed_km_s']*age,
                                line_of_fire_known_clear=False,position_is_last_seen=True))
        return current


def contact_region(contact,elapsed=0):
    """Center/radius in caller's consistent map-km frame; no probability meaning."""
    radius=contact.get('position_uncertainty_km',0.)
    if contact.get('currently_visible') is False or contact.get('velocity_known') is False:
        speed=contact.get('max_assumed_speed_km_s')
        if speed is None:
            # Missing speed bounds cannot justify a stationary point estimate.
            return contact['x'],contact['north'],float('inf')
        return contact['x'],contact['north'],radius+speed*elapsed
    return contact['x']+contact.get('vx',0)*elapsed,contact['north']+contact.get('vn',0)*elapsed,radius


def contact_geometry(state,contact,elapsed=0):
    x,n,radius=contact_region(contact,elapsed);dx,dn=x-state.x,n-state.north;distance=hypot(dx,dn)
    bearing=degrees(atan2(dx,dn));angle=abs((bearing-state.heading_deg+180)%360-180)
    axis=min(angle,180-angle)
    angular_radius=90. if radius>=distance and radius>0 else degrees(asin(min(1,radius/distance))) if radius and distance else 0.
    return {'bearing_degrees':bearing,'center_distance_km':distance,'nearest_possible_distance_km':max(0,distance-radius),
            'worst_axis_angle_degrees':min(90,axis+angular_radius),'angular_radius_degrees':angular_radius,
            'position_uncertainty_km':radius}
