"""Bounded decoder for the TRB terrain payload; spatial/height calibration separate.

Format reference: landaire/wows-toolkit, crates/wowsunpack/src/models/terrain.rs.
See THIRD_PARTY_NOTICES.md for its MIT license. Does not execute game data.
"""
from array import array
from dataclasses import dataclass
import struct
import sys


@dataclass
class TerrainGrid:
    width: int
    height: int
    header_low16: int
    header_high16: int
    preamble_values: int
    heights: array


def decode_terrain(payload, max_cells=16_000_000, max_preamble=1_000_000):
    if len(payload)<16 or payload[:4]!=b'trb\0':
        raise ValueError('invalid TRB header')
    width,height,info=struct.unpack_from('<III',payload,4)
    expected=width*height
    if not width or not height or expected>max_cells or (len(payload)-16)%4:
        raise ValueError('invalid or oversized terrain dimensions/body')
    raw=array('I');raw.frombytes(payload[16:])
    if sys.byteorder!='little':raw.byteswap()
    decoded=array('I');index=0;limit=expected+max_preamble
    while index<len(raw):
        value=raw[index]
        if index+2<len(raw) and raw[index+1]==value and 0<raw[index+2]<0x100000:
            count=raw[index+2];index+=3
        else:
            count=1;index+=1
        if len(decoded)+count>limit:
            raise ValueError('terrain expansion exceeds bounded dimensions')
        decoded.extend(array('I',[value])*count)
    if len(decoded)<expected:
        raise ValueError('truncated decoded height grid')
    preamble=len(decoded)-expected
    heights=array('f');heights.frombytes(decoded[preamble:].tobytes())
    return TerrainGrid(width,height,info&65535,info>>16,preamble,heights)
