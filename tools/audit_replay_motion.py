"""Read a completed replay's fixed-format position packets; no game process access.

Format reference: toalba/wows-replay-parser, commit
bdddbae7fc7e489ee42d821d32c7756c00616238 (Apache-2.0).
This audit does not interpret entity methods or assume direction means velocity.
"""
import argparse,json,struct,zlib,hashlib,math,statistics
from pathlib import Path
from collections import Counter,defaultdict
from Cryptodome.Cipher import Blowfish
ROOT=Path(__file__).resolve().parents[1]


def read_archive(source):
    data=source.read_bytes();magic,count=struct.unpack_from('<II',data);offset=8;blocks=[];non_json=[]
    if magic!=0x11343212 or not 1<=count<=8:raise ValueError('unexpected replay header')
    for index in range(count):
        size=struct.unpack_from('<I',data,offset)[0];offset+=4
        if offset+size>len(data):raise ValueError('header block exceeds file')
        try:blocks.append(json.loads(data[offset:offset+size]))
        except (ValueError,UnicodeError):blocks.append({});non_json.append(index)
        offset+=size
    expected,compressed=struct.unpack_from('<II',data,offset);encrypted=data[offset+8:]
    key=bytes.fromhex('29b7c909383f8488fa98ec4e131979fb')
    if len(encrypted)%8:raise ValueError('unaligned replay payload')
    raw=Blowfish.new(key,Blowfish.MODE_ECB).decrypt(encrypted);previous=0;decoded=bytearray(len(raw))
    for i in range(0,len(raw),8):
        value=struct.unpack_from('<Q',raw,i)[0]^previous;struct.pack_into('<Q',decoded,i,value);previous=value
    stream=zlib.decompress(decoded)
    if len(stream)!=expected:raise ValueError('replay decoded size mismatch')
    return blocks,non_json,stream,hashlib.sha256(data).hexdigest()


def packets(stream):
    offset=0
    while offset+12<=len(stream):
        size,kind,clock=struct.unpack_from('<IIf',stream,offset);offset+=12
        if offset+size>len(stream):raise ValueError('packet extends past stream')
        payload=stream[offset:offset+size];offset+=size
        yield kind,clock,payload
    if offset!=len(stream):raise ValueError('incomplete final packet header')


def main():
    parser=argparse.ArgumentParser();parser.add_argument('replay');args=parser.parse_args()
    source=Path(args.replay)
    blocks,non_json,stream,digest=read_archive(source)
    types=Counter();positions=defaultdict(list);lengths=Counter()
    for kind,clock,payload in packets(stream):
        size=len(payload);types[kind]+=1
        if kind==10:
            lengths[size]+=1
            if size!=45:continue
            identity,space,*values,ground=struct.unpack('<II9fB',payload)
            positions[identity].append({'clock':clock,'position':values[:3],'direction':values[3:6],'rotation':values[6:9]})
    summary=[]
    for identity,rows in positions.items():
        intervals=[b['clock']-a['clock'] for a,b in zip(rows,rows[1:]) if b['clock']>a['clock']]
        norms=[math.sqrt(sum(x*x for x in r['direction'])) for r in rows]
        summary.append({'entity_id':identity,'samples':len(rows),'median_interval_s':statistics.median(intervals) if intervals else None,
            'clock_range':[rows[0]['clock'],rows[-1]['clock']],'direction_norm_range':[min(norms),max(norms)],
            'example':rows[min(500,len(rows)-1)]})
    report={'source':str(source),'sha256':digest,'game_version':blocks[0].get('clientVersionFromExe'),
        'non_json_header_blocks':non_json,'expected_size':len(stream),'decoded_size':len(stream),'remaining_bytes':0,
        'position_packet_sizes':dict(lengths),'positions':summary,'position_packets':sum(lengths.values()),'packet_count':sum(types.values()),
        'roster_anonymized':[{k:v for k,v in r.items() if k in ('id','shipId','relation')} for r in blocks[0].get('vehicles',[])],
        'source_reference':'https://github.com/toalba/wows-replay-parser/tree/bdddbae7fc7e489ee42d821d32c7756c00616238',
        'live_interface_verified':False}
    (ROOT/'output/replay-motion-packet-audit.json').write_text(json.dumps(report,indent=2))
    with (ROOT/'output/replay-position-packets.jsonl').open('w') as f:
        for identity,rows in positions.items():
            for row in rows:f.write(json.dumps(dict(row,entity_id=identity))+'\n')
    print(json.dumps(report))


if __name__=='__main__':main()
