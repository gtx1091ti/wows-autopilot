"""Bound shoreline field and conservative capsule queries for offline cutover validation."""
from .client_data import profile as client_profile
from dataclasses import dataclass
import hashlib
import math
from pathlib import Path
import struct
from tempfile import NamedTemporaryFile
import numpy as np
from PIL import Image
from scipy.ndimage import map_coordinates
from scipy.spatial import cKDTree

from .land_distance import field_cache_path
from .map_visualization import MapVisualizationAssets
from .navigation_map_binding import validate_navigation_map_binding
from .observation_expiry import ObservationExpired

HALF_BEAM=.0336
STATIONS=np.linspace(-.28205+HALF_BEAM,.28205-HALF_BEAM,17)
STATION_RESERVE=(STATIONS[1]-STATIONS[0])/2
EXIT_KM=.100
GUARD_KM=.300
ROUTE_KM=.650


def capsule_clearance(field,poses):
    """Poses use centered east/north km and degrees. Returns minimum km per pose."""
    poses=np.asarray(poses,dtype=float)
    if poses.ndim!=2 or poses.shape[0]==0 or poses.shape[1]!=3 or not np.isfinite(poses).all():
        raise ValueError('finite centered pose sequence required')
    stations,beam,reserve=getattr(field,'hull_samples',(STATIONS,HALF_BEAM,STATION_RESERVE))
    theta=np.radians(poses[:,2:3])
    x=poses[:,0:1]+np.sin(theta)*stations
    n=poses[:,1:2]+np.cos(theta)*stations
    vals=map_coordinates(field.field,[(field.n0-n)/field.dn,(x-field.x0)/field.dx],
                         order=1,mode='nearest',prefilter=False)
    border=np.minimum(field.width/2-np.abs(x),field.height/2-np.abs(n)).min(axis=1)
    # Between sampled yaws a station travels on an arc. Bound the arc length
    # plus translation, including transitions through zero degrees.
    turn=np.radians((np.diff(poses[:,2])+180)%360-180)
    half_sweep=(np.hypot(np.diff(poses[:,0]),np.diff(poses[:,1]))+abs(stations[-1])*np.abs(turn))/2
    per_pose=np.maximum(np.r_[0.,half_sweep],np.r_[half_sweep,0.])
    field_gap=vals.min(axis=1)-.5*math.hypot(field.dx,field.dn)
    return np.minimum(field_gap,border)-beam-reserve-per_pose


def export_worker_field(directory,binding):
    if binding.source!='field':raise ValueError('verified shoreline field required')
    f=binding.field
    edges=binding.edges
    mask=getattr(binding,'mask',None)
    magic=b'WLF3' if mask is not None else b'WLF2'
    header=struct.pack('<4sII6d32sId',magic,*f.field.shape,f.x0,f.n0,f.dx,f.dn,f.width,f.height,
                       bytes.fromhex(binding.field_id),len(edges.centers),edges.radius)
    raw=header+np.asarray(f.field,dtype='<f4').tobytes()+np.asarray(edges.centers,dtype='<f8').tobytes()
    if mask is not None:
        # Same authenticated alpha>0 squares used by ShoreEdges, for exact capsule queries.
        rows,cols=mask.shape;r=binding.rect
        x0=(r['x']-.5)*f.width;n0=(.5-r['y'])*f.height
        dx=r['width']*f.width/cols;dn=r['height']*f.height/rows
        raw+=struct.pack('<II4d',rows,cols,x0,n0,dx,dn)+np.packbits(np.asarray(mask,dtype=bool).ravel()).tobytes()
    digest=hashlib.sha256(raw).hexdigest()
    directory=Path(directory);directory.mkdir(parents=True,exist_ok=True)
    path=directory/(digest+'.bin')
    if not path.exists():
        with NamedTemporaryFile(dir=directory,delete=False) as temp:temp.write(raw)
        tmp=Path(temp.name)
        try:tmp.replace(path)
        finally:tmp.unlink(missing_ok=True)
    elif hashlib.sha256(path.read_bytes()).hexdigest()!=digest:raise ValueError('corrupt packed worker field')
    return dict(sha256=digest,field_id=binding.field_id)


class ShoreEdges:
    """Stable per-pixel boundary segment IDs for a single checked alpha mask."""
    def __init__(self,mask,rect,width,height):
        h,w=mask.shape
        dx=rect['width']*width/w;dn=rect['height']*height/h
        left=(rect['x']-.5)*width;top=(.5-rect['y'])*height
        edges=[]
        for horizontal in (True,False):
            y,x=np.nonzero(mask[:-1]!=mask[1:] if horizontal else mask[:,:-1]!=mask[:,1:])
            if horizontal:
                a=np.column_stack((left+x*dx,top-(y+1)*dn));b=a+[dx,0.]
            else:
                a=np.column_stack((left+(x+1)*dx,top-y*dn));b=a+[0.,-dn]
            edges.append(np.stack((a,b),axis=1))
        self.edges=np.concatenate(edges)
        self.centers=self.edges.mean(axis=1)
        self.tree=cKDTree(self.centers);self.radius=.5*max(dx,dn)

    def nearby(self,x,n,heading,margin):
        # Each boundary midpoint represents a segment entirely inside a disc
        # of radius self.radius. This deliberately includes borderline edges.
        stations,beam,_=getattr(self,'hull_samples',(STATIONS,HALF_BEAM,STATION_RESERVE))
        idx=self.tree.query_ball_point((x,n),stations[-1]+beam+margin+self.radius)
        if not idx:return frozenset()
        theta=math.radians(heading);u=np.array([math.sin(theta),math.cos(theta)])
        d=self.centers[idx]-[x,n]
        along=np.clip(d@u,stations[0],stations[-1])
        dist=np.linalg.norm(d-along[:,None]*u,axis=1)
        return frozenset(int(i) for i,keep in zip(idx,dist<=beam+margin+self.radius) if keep)


class OccupiedShore:
    """Bound once on contact. Advancing along a connected island cannot add IDs."""
    def __init__(self,binding,pose):
        self.field_id=binding.field_id
        self.stations,self.beam,reserve=getattr(binding.field,'hull_samples',(STATIONS,HALF_BEAM,STATION_RESERVE))
        self.allowance=GUARD_KM+reserve+.5*math.hypot(binding.field.dx,binding.field.dn)
        self.initial=binding.edges.nearby(*pose,self.allowance)

    def intersections(self,binding,poses):
        if binding.source!='field' or binding.field_id!=self.field_id:
            raise ValueError('occupied shoreline cannot transfer to another geometry')
        poses=np.asarray(poses,dtype=float)
        if poses.ndim!=2 or poses.shape[1]!=3 or not len(poses):raise ValueError('hull poses required')
        edges=binding.edges;theta=np.radians(poses[:,2])
        turns=np.abs(np.radians((np.diff(poses[:,2])+180)%360-180))
        sweep=.5*(np.linalg.norm(np.diff(poses[:,:2],axis=0),axis=1)+self.stations[-1]*turns)
        radius=self.beam+self.allowance+edges.radius+np.maximum(np.r_[0.,sweep],np.r_[sweep,0.])
        neighbours=edges.tree.query_ball_point(poses[:,:2],self.stations[-1]+radius)
        count=np.fromiter(map(len,neighbours),dtype=int,count=len(poses))
        seen=set()
        if count.sum():
            ids=np.concatenate(neighbours).astype(np.intp)
            frames=np.repeat(np.arange(len(poses)),count)
            deltas=edges.centers[ids]-poses[frames,:2]
            u=np.column_stack((np.sin(theta),np.cos(theta)))[frames]
            along=np.clip(np.sum(deltas*u,axis=1),self.stations[0],self.stations[-1])
            hit=np.linalg.norm(deltas-along[:,None]*u,axis=1)<=radius[frames]
            seen=set(np.unique(ids[hit]).tolist())
        return dict(initial=sorted(self.initial),inherited=sorted(seen&self.initial),new=sorted(seen-self.initial))


@dataclass
class TerrainBinding:
    source: str='unbound'
    reason: str|None=None
    field: object=None
    edges: object=None
    field_id: str|None=None
    last_seq: int=-1
    occupied: object=None
    exit_since: float|None=None
    previous_gap: tuple|None=None
    mask: object=None
    rect: object=None
    alpha: object=None

    def reject(self, reason):
        # An unverified frame cannot authorize a path. Keep the proven geometry
        # and the occupied shoreline identity for revalidation on a fresh frame.
        self.source='unavailable'
        self.reason=str(reason)
        return self.source

    def _check_frame(self, world):
        age=world.age_seconds
        if type(age) not in (float,int) or not math.isfinite(age) or not 0<=age<=.75:
            raise ObservationExpired('fresh navigation observation required')
        if world.sequence<self.last_seq:
            raise ObservationExpired('navigation observation superseded')

    def _verify(self, report, arena, world, frame):
        receipt=validate_navigation_map_binding(report,world,frame,public_map=arena)
        identity=(world.source_session,world.battle_serial,world.map_name,receipt['frozen_map_identity'])
        if self.field is not None and identity!=self.identity:
            raise ValueError('bound navigation map changed')
        return identity

    def contact(self,pose,clock,*,obstructed,confirmed):
        gap=float(capsule_clearance(self.field,[pose])[0])
        old=self.previous_gap
        self.previous_gap=(clock,gap)
        if self.occupied is not None and not self.occupied.initial:
            # Obstruction without nearby land grants no continuing shoreline exemption.
            self.occupied=None
        if self.occupied is not None and old and clock>old[0]:
            if 0<clock-old[0]<=1.5 and gap>old[1] and gap>=EXIT_KM and not obstructed:
                if self.exit_since is None:self.exit_since=clock
                if clock-self.exit_since>=2:
                    self.occupied=None;self.exit_since=None
                    return
            else:self.exit_since=None
        if self.occupied is None and (obstructed or confirmed):
            self.occupied=OccupiedShore(self,pose)

    def match_worker(self,receipt,sequence):
        return (self.source=='field' and bool(self.field_id) and isinstance(receipt,dict)
                and receipt.get('source')=='field' and receipt.get('field_id')==self.field_id
                and type(receipt.get('sequence')) is int and receipt['sequence']==sequence)

    def recheck(self,world,frame):
        """Re-verify the bound transform on a newer frame without a planner submission (no IO).

        Live battle 4: while the planner worker was busy the binding stayed one frame behind the
        execution frame and every navigation key was refused for 28 s under fire. The same
        validate_navigation_map_binding check as observe() runs here. Out-of-date
        samples cannot mutate the binding or move the sequence high-water mark.
        """
        if self.source!='field' or getattr(self,'_recheck_inputs',None) is None:return self.source
        self._check_frame(world)
        report,arena=self._recheck_inputs
        try:
            self._verify(report,arena,world,frame)
            self.last_seq=world.sequence
        except (ValueError,KeyError,TypeError) as e:
            return self.reject(e)
        return self.source

    def observe(self,root,world,frame,report,arena,manifest):
        # Age and sequence describe an observation, never the map itself.
        self._check_frame(world)
        try:
            identity=self._verify(report,arena,world,frame)
            if self.field is None:
                root=client_profile.data_root(root);visual=MapVisualizationAssets(root).resolve(world.map_name,frame=frame)
                w,h=arena['widthKm'],arena['heightKm'];path=field_cache_path(root,visual,w,h)
                if path is None:raise ValueError('no bound shoreline field')
                entries=[e for e in manifest if e['map']==world.map_name and (root/e['field']).resolve()==path.resolve()]
                if not entries:raise ValueError('no reviewed field digest')
                entry=entries[0];img=visual['asset']['minimap'];data=path.read_bytes()
                if any(e['sha256']!=entry['sha256'] for e in entries) or hashlib.sha256(data).hexdigest()!=entry['sha256']:
                    raise ValueError('field digest mismatch')
                if hashlib.sha256(Path(img['path']).read_bytes()).hexdigest()!=entry['source_image_sha256']:
                    raise ValueError('alpha source digest mismatch')
                # Load precisely the bytes checked above. Never reuse an
                # in-process path cache after checking a different file.
                from io import BytesIO
                with np.load(BytesIO(data),allow_pickle=False) as stored:
                    from .land_distance import LandDistance
                    f=LandDistance.__new__(LandDistance);f.field=stored['field']
                    for k in ('width','height','x0','n0','dx','dn'):setattr(f,k,float(stored[k]))
                if (f.width,f.height)!=(w,h) or not np.isfinite(f.field).all():raise ValueError('field geometry mismatch')
                f.field.setflags(write=False)
                with Image.open(img['path']) as image:mask=np.asarray(image.getchannel('A'))>0
                from .alpha_capsule import AlphaCapsule
                edges=ShoreEdges(mask,visual['drawRect'],w,h)
                mask.setflags(write=False)
                rect=dict(visual['drawRect'])
                from .fleet_motion import hull_capsule
                own=next((s for s in getattr(world,'ships',()) if s.own),None)
                axis,beam=hull_capsule(getattr(own,'parameter_id',None))
                stations=np.linspace(-axis,axis,17)
                f.hull_samples=edges.hull_samples=(stations,beam,(stations[1]-stations[0])/2)
                alpha=AlphaCapsule(f,edges,mask,rect,half_length_km=axis+beam,half_beam_km=beam)
                # Do not publish a partially constructed field on load failure.
                self.field,self.edges,self.field_id=f,edges,entry['sha256']
                self.mask,self.rect,self.alpha=mask,rect,alpha
                self.identity=identity
            self._recheck_inputs=(report,arena)
            self.last_seq=world.sequence
            self.source='field'
            self.reason=None
        except (ValueError,OSError,KeyError,TypeError) as e:
            return self.reject(e)
        return self.source
