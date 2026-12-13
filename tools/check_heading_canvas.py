"""Render a reconstructed heading forecast through the sandbox canvas in an isolated Chromium instance."""
import argparse
import html
import json
import re
import subprocess
import tempfile
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path

from check_heading_display_eligibility import ROOT,audit
from serve_battle_status import Handler
from wows_autopilot.motion_runtime import load_shared_motion


def check(folder,browser):
    with tempfile.TemporaryDirectory() as tmp:
        sample=Path(tmp)/'sample.json'
        audit(folder,sample)
        data=json.loads(sample.read_bytes());state=data['state'];map_data=state['sandbox']['map']
        identity=json.loads((folder/'director-training-summary.json').read_bytes())['motion_model_identity']
        _,bundle=load_shared_motion(folder/'source-snapshot',candidate_path=identity['candidate_path'])
        if bundle['identity']!=identity:raise ValueError('archive motion identity mismatch')
        js="""const r=JSON.parse(require('fs').readFileSync(0,'utf8'));
        const {SustainedPlanner}=require('./wows_autopilot/sustained_tactics');
        const {headingForecast}=require('./tools/director_training_worker.cjs');
        const base=require('./output/board-planner-input.json').model;
        const b=r.bundle,m=r.motion;
        const p=new SustainedPlanner({...base,sharedMotion:b,motion:{...b.parameters,turning_radius_km:b.kinematics.turning_radius_km,yaw_tau:b.kinematics.yaw_tau_s}},{navigationIntervalSeconds:.5});
        p.independentHelm=true;
        const own={x:m.x-r.width/2,n:m.north-r.height/2,h:m.heading_deg,speed:m.speed_knots,yaw:m.yaw_rate_deg_s,rudder:m.rudder_fraction,power:m.engine_power,down:m.engine_downshift,enginePreviousGear:m.engine_previous_gear,courseSlip:m.course_slip_deg,turnDrag:m.turn_drag_fraction,cruising:m.engine_cruising};
        console.log(JSON.stringify(headingForecast(p,{own,applied:{gear:r.applied.telegraph,rudder:r.applied.rudder}},r.proposal)));"""
        data.update(bundle=bundle,width=map_data['width_km'],height=map_data['height_km'])
        forecast=json.loads(subprocess.check_output(['node','-e',js],cwd=ROOT,input=json.dumps(data).encode()))
        state['sandbox']['predicted_paths'].append(dict(label='planned_heading',points=[
            dict(x=p['x']/data['width']+.5,y=.5-p['n']/data['height'],seconds=p['seconds']) for p in forecast['points']]))
        probe="""<script>
        (async()=>{const f=await (await fetch('/fixture')).json();S.frame=f;draw();
        const rgb=()=>ctx.getImageData(0,0,canvas.width,canvas.height).data;
        const on=rgb(), paths=f.sandbox.predicted_paths;
        f.sandbox.predicted_paths=paths.filter(p=>p.label!=='planned_heading');draw();const removed=rgb();
        f.sandbox.predicted_paths=paths;S.layers.forecast=false;draw();const hidden=rgb();
        f.sandbox.predicted_paths=paths.filter(p=>p.label!=='planned_heading');draw();const hiddenControl=rgb();
        let visiblePixels=0,turquoisePixels=0,hiddenPixels=0;
        for(let i=0;i<on.length;i+=4){
          if(on[i]!==removed[i]||on[i+1]!==removed[i+1]||on[i+2]!==removed[i+2]){
            visiblePixels++;
            if(on[i+1]-on[i]>50&&on[i+2]-on[i]>50)turquoisePixels++;
          }
          if(hidden[i]!==hiddenControl[i]||hidden[i+1]!==hiddenControl[i+1]||hidden[i+2]!==hiddenControl[i+2])hiddenPixels++;
        }
        document.body.dataset.previewResult=JSON.stringify({visiblePixels,turquoisePixels,hiddenPixels,width:canvas.width,height:canvas.height});
        })();</script>"""
        class FixtureHandler(Handler):
            def log_message(self,*args):pass
            def do_GET(self):
                if self.path=='/':
                    page=(ROOT/'assets/battle-status.html').read_text(encoding='utf8')
                    self.send_data(page.replace('</body>',probe+'</body>').encode(),'text/html; charset=utf-8')
                elif self.path in ('/fixture','/status'):
                    self.send_data(json.dumps(state).encode())
                else:super().do_GET()
        server=ThreadingHTTPServer(('127.0.0.1',0),FixtureHandler)
        threading.Thread(target=server.serve_forever,daemon=True).start()
        try:
            run=subprocess.run([str(browser),'--headless','--disable-gpu','--disable-extensions','--no-first-run',
                '--user-data-dir='+str(Path(tmp)/'profile'),'--window-size=1440,900','--virtual-time-budget=2500','--dump-dom',
                f'http://127.0.0.1:{server.server_port}/'],capture_output=True,timeout=35,check=True)
        finally:
            server.shutdown();server.server_close()
        match=re.search(r'data-preview-result="([^"]+)"',run.stdout.decode('utf8',errors='replace'))
        if not match:raise RuntimeError('browser did not return canvas measurements')
        measure=json.loads(html.unescape(match[1]))
        if measure['turquoisePixels']<=0 or measure['hiddenPixels']!=0:raise ValueError(measure)
        return dict(capture=folder.name,source_frame=state['source_frame'],points=len(forecast['points']),**measure)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('folder',type=Path);p.add_argument('output',type=Path)
    p.add_argument('--browser',type=Path,required=True)
    a=p.parse_args();result=check(a.folder,a.browser)
    a.output.write_text(json.dumps(result,indent=2),encoding='utf8');print(result)
