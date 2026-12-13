"""Refresh an existing board's embedded offline engine and versioned model."""
import argparse,json,re
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]


def main():
    parser=argparse.ArgumentParser();parser.add_argument('fragment',type=Path);args=parser.parse_args()
    bundle=json.loads((ROOT/'output/board-planner-input.json').read_text(encoding='utf-8'))
    model=dict(bundle['model'],userScene=bundle['scene'])
    fragment=args.fragment.read_text(encoding='utf-8')
    engine=(ROOT/'wows_autopilot/board_planner.js').read_text(encoding='utf-8')
    for pattern,payload in [
        (r'(<script type="application/json" id="wows-board-model">)[\s\S]*?(</script>)',json.dumps(model,separators=(',',':'))),
        (r'(<script data-board-engine="offline">)[\s\S]*?(</script>)',engine)]:
        fragment,n=re.subn(pattern,lambda m:m[1]+payload+m[2],fragment)
        if n!=1:raise ValueError('unique existing embedded block required')
    if len(fragment.encode('utf-8'))>1_000_000:raise ValueError('board too large')
    args.fragment.write_text(fragment,encoding='utf-8')
    print(json.dumps({'bytes':args.fragment.stat().st_size,'client_inputs':0,'embedded_engine_matches_source':True}))


if __name__=='__main__':main()
