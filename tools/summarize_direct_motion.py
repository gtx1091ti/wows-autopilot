"""Summarize actual public-interface reads without treating absence as a zero value."""
import argparse,json,hashlib
from pathlib import Path
from collections import Counter
ROOT=Path(__file__).resolve().parents[1]
QUANTITIES={'speed_or_velocity':{'speed','velocity','getSpeed','getCurrentSpeed','getVelocity','getLinearVelocity'},
    'acceleration':{'acceleration','getAcceleration'},
    'turn_rate':{'angularVelocity','yawRate','turnRate','getAngularVelocity','getYawRate','getTurnRate','getRotationSpeed'},
    'encoded_speed':{'serverSpeedRaw','speedSignDir'},'encoded_maximum_speed':{'maxServerSpeedRaw'},
    'encoded_engine_state':{'engineDir','enginePower'},'rudder_state_unvalidated':{'ruddersAngle'},
    'boost_state_unvalidated':{'isOnForsage'}}
REPLICATED_FIELDS={'serverSpeedRaw','maxServerSpeedRaw','speedSignDir','engineDir','enginePower','ruddersAngle','isOnForsage'}

def summarize(frames):
    groups={};failures=[];samples=Counter();ship_ids={'own':set(),'enemy':set()}
    def collect(scope,interface,observation):
        samples[(scope,interface)]+=1
        for name,value in observation.get('values',{}).items():
            key=(scope,interface,name);g=groups.setdefault(key,{'states':Counter(),'examples':[],'members_listed':False})
            g['states'][value.get('state','unknown')]+=1
            g['members_listed']|=name in observation.get('public_motion_member_names',[])
            if value.get('state')=='value_unvalidated' and value.get('value') not in g['examples'] and len(g['examples'])<3:g['examples'].append(value.get('value'))
    for f in frames:
        own=f.get('own_ship') or {};ships={s['uiId']:s for s in f.get('visible_ships',[]) if 'uiId' in s}
        if own.get('uiId') is not None:ships[own['uiId']]=own
        entities=f.get('components',{}).get('visible_entities',{})
        for identity,ship in ships.items():
            scope='own' if identity==own.get('uiId') else 'enemy'
            if scope=='enemy' and ship.get('teamId')==own.get('teamId'):continue
            sample=ship.get('direct_motion_probe',{});ship_ids[scope].add(identity)
            if sample.get('state')=='sampled':collect(scope,'Ship',sample)
            elif sample.get('state')=='inspection_failed':failures.append({'scope':scope,'id':identity,'sequence':f.get('sequence'),'error':sample.get('error')})
            for name,component in entities.get(str(identity),{}).items():
                if isinstance(component,dict) and 'motion_interface_check' in component:collect(scope,name,component['motion_interface_check'])
    rows=[{'scope':k[0],'interface':k[1],'member':k[2],'states':dict(v['states']),
           'listed_in_public_members':v['members_listed'],'value_examples':v['examples']} for k,v in sorted(groups.items())]
    candidates={category:[{'interface':r['interface'],'member':r['member'],'examples':r['value_examples']}
        for r in rows if r['scope']=='enemy' and r['member'] in names and r['states'].get('value_unvalidated',0)>0]
        for category,names in QUANTITIES.items()}
    return {'state':'observed_interface_samples' if samples else 'no_interface_samples_yet',
        'replicated_fields_not_tested_on_any_enemy_interface':sorted(REPLICATED_FIELDS-{r['member'] for r in rows if r['scope']=='enemy'}),
        'sample_counts':{'/'.join(k):v for k,v in samples.items()},'ship_ids':{k:sorted(v) for k,v in ship_ids.items()},
        'enemy_direct_value_candidates':candidates,'observations':rows,'inspection_failures':failures,
        'units_or_physical_accuracy_verified':False,
        'scope':'Only sampled public Ship wrappers and visible UI components; not a claim about every client-internal interface.'}

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--frames',type=Path,required=True);parser.add_argument('--output',type=Path,required=True);args=parser.parse_args()
    payload=args.frames.read_bytes();lines=payload.splitlines();frames=[]
    for i,line in enumerate(lines):
        try:frames.append(json.loads(line))
        except ValueError:
            if i!=len(lines)-1 or payload.endswith(b'\n'):raise
    result=summarize(frames);result.update(source=str(args.frames.resolve()),source_sha256=hashlib.sha256(payload).hexdigest())
    args.output.write_text(json.dumps(result,indent=2),encoding='utf-8')
    print(json.dumps({k:v for k,v in result.items() if k!='observations'},indent=2))

if __name__=='__main__':main()
