"""Read only named local parameters, geometry and navigation resources."""
from pathlib import Path
import re
import struct
import zlib


def inflate(data, limit=256*1024*1024):
    stream=zlib.decompressobj(-15)
    value=stream.decompress(data,limit+1)
    if len(value)>limit or not stream.eof or stream.unused_data or stream.unconsumed_tail:
        raise ValueError('invalid bounded compressed resource')
    return value


class Resources:
    def __init__(self,game,build,package):
        if (not re.fullmatch(r'[0-9]{6,10}',build) or
                not re.fullmatch(r'system_data|vehicles[a-zA-Z0-9_-]*|spaces_[a-zA-Z0-9_-]+',package)):
            raise ValueError('unexpected client resource')
        game=Path(game).resolve()
        path=game/'bin'/build/'idx'/(package+'.idx')
        if path.resolve()!=path or path.stat().st_size>128*1024*1024:
            raise ValueError('invalid resource index')
        data=path.read_bytes()
        if len(data)<80:
            raise ValueError('truncated resource index')
        nodes,records=struct.unpack_from('<II',data,16)
        pos=56+32*nodes
        if max(nodes,records)>1000000 or pos+nodes+48*records+24>=len(data):
            raise ValueError('unsupported resource index')
        parts={}
        for i in range(nodes):
            key,parent=struct.unpack_from('<QQ',data,72+i*32)
            stop=data.index(b'\x00',pos)
            if key in parts:
                raise ValueError('duplicate resource key')
            parts[key]=(parent,data[pos:stop].decode('utf8'))
            pos=stop+1
        tail=pos+48*records+24
        if tail>=len(data):raise ValueError('missing resource package')
        name=data[tail:].rstrip(b'\x00').decode('utf8')
        if not re.fullmatch(r'[a-zA-Z0-9_.-]+[.]pkg',name):
            raise ValueError('unexpected package name')
        folder=game/'res_packages'
        self.package=folder/name
        if self.package.resolve()!=self.package:
            raise ValueError('unexpected package path')
        self.files={}
        for i in range(records):
            key,offset,size=struct.unpack_from('<Q8xI12xI',data,pos+i*48)
            if key not in parts or not parts[key][1].endswith((
                    '.geometry','GameParams.data','terrain.bin','space.settings','minimap.png','minimap_water.png')):
                continue
            components=[]
            while key in parts:
                if len(components)>64:raise ValueError('invalid resource tree')
                key,leaf=parts[key]
                if leaf in ('.','..') or any(c in leaf for c in '/\\:'):
                    raise ValueError('invalid resource component')
                components.append(leaf)
            value='/'.join(reversed(components))
            if value in self.files:
                raise ValueError('duplicate resource location')
            self.files[value]=(offset,size)

    def read(self,name):
        offset,size=self.files[name]
        if not 0<size<=256*1024*1024 or offset+size>self.package.stat().st_size:
            raise ValueError('truncated resource')
        with self.package.open('rb') as disk:
            disk.seek(offset)
            data=disk.read(size)
        if len(data)!=size:
            raise ValueError('package changed while reading')
        return data
