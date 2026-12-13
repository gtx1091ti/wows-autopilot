"""Incremental read-only temporary replay transport; not a firing data guarantee.

The 12-byte packet envelope is independently checked against current temporary
replay files. Completed encrypted archives require a different reader.
"""
from dataclasses import dataclass
from math import isfinite
from pathlib import Path
import struct,time


@dataclass(frozen=True)
class ReplayPacket:
    kind:int
    clock:float
    payload:bytes


class RawPacketDecoder:
    def __init__(self,max_payload=4*1024*1024):
        self.max_payload=max_payload;self.buffer=b'';self.complete_bytes=0

    def feed(self,data):
        self.buffer+=data;cursor=0;packets=[]
        while cursor+12<=len(self.buffer):
            size,kind,clock=struct.unpack_from('<IIf',self.buffer,cursor)
            if size>self.max_payload or kind>65535 or not isfinite(clock) or clock<0:
                raise ValueError('invalid replay packet header; decoding stopped')
            if cursor+12+size>len(self.buffer):break
            packets.append(ReplayPacket(kind,clock,self.buffer[cursor+12:cursor+12+size]))
            cursor+=12+size
        self.buffer=self.buffer[cursor:];self.complete_bytes+=cursor
        return tuple(packets)


class LiveReplayTail:
    def __init__(self,path,*,max_read_bytes=1024*1024,clock=time.monotonic):
        if type(max_read_bytes) is not int or not 64<=max_read_bytes<=4*1024*1024:
            raise ValueError('bounded read size required')
        self.path=Path(path);stat=self.path.stat();self.identity=(stat.st_dev,stat.st_ino)
        self.offset=0;self.decoder=RawPacketDecoder();self.clock=clock;self.limit=max_read_bytes
        self.failed=False;self.last_growth=None;self.latest_packet_clock=None

    def poll(self):
        if self.failed:raise ValueError('reader invalidated; refresh battle binding before creating another reader')
        try:
            with self.path.open('rb') as source:
                import os
                stat=os.fstat(source.fileno())
                if (stat.st_dev,stat.st_ino)!=self.identity or stat.st_size<self.offset:
                    raise ValueError('replay replaced or truncated; old battle binding invalid')
                available=stat.st_size-self.offset
                source.seek(self.offset);chunk=source.read(min(available,self.limit))
                if len(chunk)!=min(available,self.limit):raise ValueError('replay changed during read')
                self.offset+=len(chunk);packets=self.decoder.feed(chunk)
            now=self.clock()
            if chunk:self.last_growth=now
            if packets:self.latest_packet_clock=packets[-1].clock
            return {'packets':packets,'bytes_read':len(chunk),'bytes_remaining_at_observation':available-len(chunk),
                'caught_up_to_observed_file':available==len(chunk),'trailing_partial_bytes':len(self.decoder.buffer),
                'observed_monotonic':now,'last_file_growth_monotonic':self.last_growth,
                'latest_packet_clock':self.latest_packet_clock,'absolute_state_age_verified':False,
                'weapon_release_authorized':False}
        except (OSError,ValueError):
            self.failed=True
            raise
