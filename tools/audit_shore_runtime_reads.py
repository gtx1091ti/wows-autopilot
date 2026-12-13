"""Audit project file reads for a full simulated shore run, including Node workers."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT=Path(__file__).resolve().parents[1]
NODE_AUDIT="""
const fs=require('node:fs'),path=require('node:path'),Module=require('node:module');
const seen=new Set();
function record(name){
  if(typeof name!=='string')return;
  const f=path.resolve(name);
  if(f.startsWith(process.cwd()+path.sep))seen.add(f);
}
const read=fs.readFileSync;
fs.readFileSync=function(file,...args){const out=read.call(fs,file,...args);record(file);return out};
const load=Module.prototype.load;
Module.prototype.load=function(file){const out=load.call(this,file);record(file);return out};
// Workers can be terminated without an exit callback; record each new path immediately.
const add=seen.add.bind(seen);
seen.add=function(f){if(!this.has(f))fs.appendFileSync(process.env.SHORE_READ_LOG,JSON.stringify(f)+'\\n');return add(f)};
"""
PYTHON_AUDIT="""
import sys,os,json
from pathlib import Path
base=Path.cwd(); files=set()
def observe(event,args):
    if event=='open' and isinstance(args[0],str) and 'w' not in str(args[1]):
        p=Path(os.path.abspath(args[0]))
        if p.is_relative_to(base):files.add(p)
sys.addaudithook(observe)
if os.environ.get('SHARDS_SITE_AUDIT'):
    from tools.rehearse_shards_shore_site import rehearse
    result=rehearse((0,0,0),os.environ['SHARDS_SITE_AUDIT'])
elif os.environ.get('SHORE_SITE_AUDIT'):
    from tools.rehearse_tierra_shore_site import run_one
    result=run_one(os.environ['SHORE_SITE_AUDIT'],(0,0,0))
else:
    from tools.rehearse_formal_shore import rehearse
    result=rehearse()
if not result['stopped']:raise RuntimeError('incomplete simulation')
for m in tuple(sys.modules.values()):
    path=getattr(m,'__file__',None)
    if path and Path(path).is_absolute() and Path(path).is_relative_to(base):files.add(Path(path))
print(json.dumps(sorted(str(p) for p in files if p.is_file() and '__pycache__' not in p.parts)))
"""
def audit(site=None,shards=False):
    with TemporaryDirectory() as temp:
        hook=Path(temp)/'read-hook.cjs';hook.write_text(NODE_AUDIT,encoding='utf8')
        node_log=Path(temp)/'node.jsonl'
        env=dict(os.environ,NODE_OPTIONS=f'--require "{hook.as_posix()}"',SHORE_READ_LOG=str(node_log))
        if site:env['SHARDS_SITE_AUDIT' if shards else 'SHORE_SITE_AUDIT']=site
        process=subprocess.run([sys.executable,'-X','utf8','-c',PYTHON_AUDIT],cwd=ROOT,env=env,
                               check=True,capture_output=True,text=True)
        groups=dict(python=json.loads(process.stdout),node=[json.loads(v) for v in node_log.read_text().splitlines()])
    files={}
    for runtime,paths in groups.items():
        for name in set(paths):
            p=Path(name)
            entry=files.setdefault(p.relative_to(ROOT).as_posix(),dict(sha256=hashlib.sha256(p.read_bytes()).hexdigest(),runtimes=[]))
            entry['runtimes'].append(runtime)
    return dict(scope='all observed repository reads in one complete nominal simulated shore run; excludes OS, interpreter, external dependencies and live-only I/O',files=files)
if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--site')
    parser.add_argument('--shards',action='store_true')
    parser.add_argument('--output',type=Path,default=ROOT/'output/wp-reports/WP6-shore-runtime-reads.json')
    args=parser.parse_args()
    report=audit(args.site,args.shards)
    args.output.write_text(json.dumps(report,indent=2,sort_keys=True))
    print(len(report['files']),sum('node' in v['runtimes'] for v in report['files'].values()))
