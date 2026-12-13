"""Read hull armor triangle soup and join exact material/layer thickness keys.

Format adapted from landaire/wows-toolkit geometry.rs, MIT, commit
31d011a5f1449a6bc3d7badbd72509bfd1516da4. No aggregate material thicknesses.
"""
import struct
from math import isfinite,sqrt,acos,degrees

def parse_armor(data,thickness_by_key):
    def check(offset,size):
        if offset<0 or size<0 or offset+size>len(data):raise ValueError('armor data outside resource')
    check(0,72);header=struct.unpack_from('<6I6q',data)
    count,offset=header[5],header[-1]
    if count>256:raise ValueError('unsupported armor model count')
    check(offset,count*32);models=[]
    for index in range(count):
        base=offset+index*32;size,length,name_relative,blob_relative=struct.unpack_from('<QQqq',data,base)
        name_offset=base+8+name_relative;check(name_offset,length)
        name=data[name_offset:name_offset+length].decode('utf-8')
        start=base+blob_relative;check(start,size)
        if size<32 or size%16:raise ValueError('invalid armor entry stream')
        cursor=start+32;end=start+size;triangles=[];groups=0
        while cursor<end:
            if cursor+32>end:raise ValueError('truncated armor group')
            key=struct.unpack_from('<I',data,cursor)[0]
            if key&0xff00ff00:raise ValueError('unsupported material-key bits')
            count_vertices=struct.unpack_from('<I',data,cursor+28)[0];cursor+=32;groups+=1
            if count_vertices%3 or cursor+count_vertices*16>end:raise ValueError('invalid armor vertex count')
            for i in range(0,count_vertices,3):
                vertices=[];normals=[]
                for j in range(3):
                    at=cursor+(i+j)*16;point=struct.unpack_from('<3f',data,at)
                    if not all(isfinite(v) for v in point):raise ValueError('non-finite armor vertex')
                    vertices.append(point);normals.append(tuple(v/127.5-1 for v in data[at+12:at+15]))
                thickness=thickness_by_key.get(str(key),thickness_by_key.get(key))
                if thickness is not None and (not isfinite(thickness) or thickness<0):raise ValueError('invalid plate thickness')
                triangles.append({'vertices':vertices,'packed_normals':normals,'material_id':key&255,
                                  'layer_index':(key>>16)&255,'material_key':key,'thickness_mm':thickness})
            cursor+=count_vertices*16
        models.append({'name':name,'groups':groups,'triangles':triangles})
    return models

def geometric_normal(vertices):
    a,b,c=vertices;u=[b[i]-a[i] for i in range(3)];v=[c[i]-a[i] for i in range(3)]
    n=(u[1]*v[2]-u[2]*v[1],u[2]*v[0]-u[0]*v[2],u[0]*v[1]-u[1]*v[0]);length=sqrt(sum(x*x for x in n))
    return tuple(x/length for x in n) if length>1e-12 else None

def ap_angle_result(thickness_mm,normal,direction,caliber_mm,start_angle=45,always_angle=60):
    if thickness_mm is None:return {'category':'unknown_thickness'}
    if thickness_mm<=0:return {'category':'zero_thickness'}
    if (not isfinite(caliber_mm) or caliber_mm<=0 or normal is None or
        not 0<=start_angle<=always_angle<=90):return {'category':'invalid_geometry_or_ammo'}
    if len(normal)!=3 or len(direction)!=3 or not all(isfinite(v) for v in (*normal,*direction)):raise ValueError('finite 3D directions required')
    length=sqrt(sum(v*v for v in direction));normal_length=sqrt(sum(v*v for v in normal))
    if length<=0 or normal_length<=0:raise ValueError('zero incoming direction or plate normal')
    angle=degrees(acos(min(1,max(0,abs(sum(a*b for a,b in zip(normal,direction)))/(length*normal_length)))))
    if caliber_mm>14.3*thickness_mm:category='overmatch_bypasses_ricochet'
    elif angle>=always_angle-1e-9:category='angle_auto_ricochet'
    elif angle>=start_angle-1e-9:category='angle_possible_ricochet'
    else:category='no_angle_ricochet'
    return {'category':category,'impact_angle_from_normal_degrees':angle,'damage_prediction_verified':False}
