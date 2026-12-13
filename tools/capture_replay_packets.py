"""Record the actual offline planner inputs in a compressed diagnostic stream."""
import argparse
import gzip
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from tools.replay_engagement_line import replay
from wows_autopilot.foundation_replay_bridge import FoundationWorker


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('capture',type=Path)
    parser.add_argument('--end-frame',type=int,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    original=FoundationWorker.request
    with gzip.open(args.output,'wt',encoding='utf8',compresslevel=5) as target:
        def record(worker,packet):
            target.write(json.dumps(packet,ensure_ascii=False)+'\n')
            return original(worker,packet)
        FoundationWorker.request=record
        try:result=replay(args.capture,end_frame=args.end_frame)
        finally:FoundationWorker.request=original
    print(json.dumps({'capture':args.capture.name,'decisions':len(result['decisions']),
                      'last_frame':result['decisions'][-1]['frame'],'game_inputs':0,'output':str(args.output)}))


if __name__=='__main__':main()
