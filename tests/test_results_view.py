"""Recorded ROI measurements and synthetic crops only. No desktop access."""
from importlib.util import find_spec
from io import StringIO
import json
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import TestCase,skipUnless
from unittest.mock import Mock

from PIL import Image

from wows_autopilot.results_view import (button_regions, check_pair, scan_buttons, scan_results, scan_exit_again,
                                         measure_solo_result, measure_solo_exit)


class ResultButtonTests(TestCase):
    def setUp(self):
        data=json.loads((Path(__file__).parent/'fixtures/port-results-13699633.json').read_bytes())
        data['changes']=[next(c for c in data['changes'] if c['seq']==323)]
        self.sample=data
        self.binding=NS(width=1920,height=1080,dpi=96,coordinate_space='physical_client_pixels')
        self.regions=button_regions(data,self.binding)
        self.labels=[('继续战斗！',(1578,1000)),('回到港口',(960,1000))]
        self.rects=[[45,41,146,31,3937]]

    @skipUnless(find_spec('cv2'),'packaged vision environment')
    def test_measured_solo_result_requires_both_controls_and_matching_dock_state(self):
        fields=self.sample['changes'][-1]['fields']
        fields.update(division='empty',port_routes=dict(state='observed',flags=dict(port=False,balancer=False,
                      research=False,ship_preview=False,default_ship_preview=False,collection_preview=False)))
        def detect():
            return measure_solo_result(lambda rect:again if rect.left>self.binding.width/2 else back,
                                       self.sample,self.binding,now=self.sample['at'],build='13699633')
        for width,height,x,y in [(1920,1080,1582,1001),(1440,900,1213,848)]:
            self.binding.width,self.binding.height=width,height
            fields['stage']['rows'][0].update(width=width,height=height,widthNotScaled=width,heightNotScaled=height)
            again=Image.new('RGB',(220,70))
            left=37 if width==1920 else 38
            again.paste((180,60,0),(left,20,left+146,51))
            back=Image.new('RGB',(220,70))
            back.paste((70,70,70),(26,20,194,51))
            self.assertIsNone(detect())
            for im,start,end in ((again,73,137),(back,81,138)):
                for k in (start,start+13,start+26,start+39,end-4):
                    im.paste('white',(k,28,k+4,41))
                im.paste('white',(start+4,28,start+13,31))
            self.assertEqual(detect(),(x,y))
            back_point=measure_solo_result(lambda rect:again if rect.left>self.binding.width/2 else back,
                self.sample,self.binding,now=self.sample['at'],build='13699633',return_control=True)
            self.assertEqual(back_point[0],width//2)
            self.assertLessEqual(abs(back_point[1]-y),1)
            fields['division']='unknown'
            self.assertIsNone(detect())
            fields['division']='empty'
            fields['port_routes']['flags']['balancer']=True
            self.assertIsNone(detect())
            fields['port_routes']['flags']['balancer']=False
            back.paste('black',(0,0,40,70))
            self.assertIsNone(detect())

    def test_unverified_solo_state_and_exit_modal_do_not_even_capture(self):
        grab=Mock()
        for battle in (False,True):
            sample=dict(self.sample,in_battle=battle)
            self.assertIsNone(measure_solo_result(grab,sample,self.binding,now=sample['at'],build='13699633'))
        grab.assert_not_called()

    @skipUnless(find_spec('cv2'),'packaged vision environment')
    def test_recorded_panel_offsets_reach_replay_request_without_ocr(self):
        from tools.leave_dead_battle import request_again
        fields=self.sample['changes'][-1]['fields']
        fields.update(division='empty',port_routes=dict(state='observed',flags=dict(port=False,balancer=False,
                      research=False,ship_preview=False,default_ship_preview=False,collection_preview=False)))
        # Measured upper left of the accent control, synthetic title and back button.
        for w,h,x,y in ((1280,720,1018,679),(1366,768,1084,720),(1280,960,1018,883),
                        (1320,880,1048,815),(1536,864,1214,802),(1600,900,1263,832),
                        (1440,900,1140,832),(1920,1080,1509,985)):
            with self.subTest(client=(w,h)):
                self.binding.width,self.binding.height=w,h
                stage=fields['stage']['rows'][0]
                stage.update(width=w,height=h,widthNotScaled=w,heightNotScaled=h,scale=1)
                img=Image.new('RGB',(w,h))
                img.paste((180,60,0),(x,y,x+146,y+31))
                img.paste((70,70,70),(w//2-84,y,w//2+84,y+31))
                for start,end in ((x+36,x+100),(w//2-29,w//2+28)):
                    for k in (start,start+13,start+26,start+39,end-4):
                        img.paste('white',(k,y+8,k+4,y+21))
                    img.paste('white',(start+4,y+8,start+13,y+11))
                def grab(r):
                    self.assertTrue(0<=r.left<r.box[2]<=w and 0<=r.top<r.box[3]<=h)
                    self.assertEqual(r.width,220)
                    self.assertLessEqual(r.height,70)
                    return img.crop(r.box)
                def measure(s):
                    return measure_solo_result(grab,s,self.binding,now=s['at'],build='13699633')
                next_sample=dict(self.sample,seq=self.sample['seq']+1,at=self.sample['at']+.55)
                def request(pause):
                    read=Mock(side_effect=AssertionError('unexpected OCR'))
                    check=Mock(side_effect=[self.sample,next_sample])
                    output=StringIO()
                    click=Mock()
                    result=request_again(read,check,click,pause=pause,clock=lambda:next_sample['at'],
                                         output=output,measure=measure)
                    return result,click,output.getvalue()
                result,click,record=request(lambda _:None)
                self.assertEqual(result,'requested')
                click.assert_called_once()
                px,py=click.call_args.args[0]
                self.assertEqual(px,x+73)
                self.assertLessEqual(abs(py-y-15.5),.5)
                self.assertEqual(len(record.splitlines()),1)
                # Losing the second control between heartbeats must cancel before reservation.
                result,click,record=request(lambda _:img.paste('black',(w//2-100,y,w//2+100,y+31)))
                self.assertEqual((result,record),('geometry_changed',''))
                click.assert_not_called()

    @skipUnless(find_spec('cv2'),'packaged vision environment')
    def test_scaled_real_stage_requires_both_result_buttons_and_returns_physical_points(self):
        fields=self.sample['changes'][-1]['fields']
        fields.update(division='empty',port_routes=dict(state='observed',flags=dict(port=False,balancer=False,
                      research=False,ship_preview=False,default_ship_preview=False,collection_preview=False)))
        stage=fields['stage']['rows'][0]
        again=Image.new('RGB',(220,70))
        back=Image.new('RGB',(220,70))
        again.paste((180,60,0),(37,20,183,51))
        back.paste((70,70,70),(26,20,194,51))
        for im,start,end in ((again,73,137),(back,81,138)):
            for k in (start,start+13,start+26,start+39,end-4):
                im.paste('white',(k,28,k+4,41))
            im.paste('white',(start+4,28,start+13,31))
        for scale in (1.25,1.5,2.):
            w,h=int(1920*scale),int(1080*scale)
            self.binding.width,self.binding.height,self.binding.dpi=w,h,int(96*scale)
            stage.update(width=1920,height=1080,scale=scale,widthNotScaled=w,heightNotScaled=h)
            def grab(rect):
                tile=again if rect.left>w/2 else back
                return tile.resize((rect.width,rect.height),Image.Resampling.NEAREST)
            for returning,x in ((False,1582),(True,960)):
                p=measure_solo_result(grab,self.sample,self.binding,now=self.sample['at'],build='13699633',
                                      return_control=returning)
                self.assertIsNotNone(p,scale)
                self.assertLessEqual(abs(p[0]-x*scale),2)
                self.assertLessEqual(abs(p[1]-1000*scale),2)
            def missing_back(r):
                return grab(r) if r.left>w/2 else Image.new('RGB',(r.width,r.height))
            self.assertIsNone(measure_solo_result(missing_back,self.sample,self.binding,now=self.sample['at'],build='13699633'))
            del stage['heightNotScaled']
            self.assertIsNone(measure_solo_result(self.fail,self.sample,self.binding,now=self.sample['at'],build='13699633'))

    def test_unmeasured_scaled_and_unrequested_results_use_no_shortcut(self):
        fields=self.sample['changes'][-1]['fields']
        fields.update(division='empty',port_routes=dict(state='observed',flags=dict(port=False,balancer=False,
                      research=False,ship_preview=False,default_ship_preview=False,collection_preview=False)))
        grab=Mock()
        for w,h,s in ((1600,900,1.25),(1680,720,1),(1300,900,1),(1280,721,1),(2560,1440,1)):
            self.binding.width,self.binding.height=w,h
            fields['stage']['rows'][0].update(width=w/s,height=h/s,widthNotScaled=w,heightNotScaled=h,scale=s)
            self.assertIsNone(measure_solo_result(grab,self.sample,self.binding,now=self.sample['at'],build='13699633'))
        grab.assert_not_called()

    def test_measured_positions_require_the_two_distinct_controls(self):
        self.assertEqual([r.box for r in self.regions],[(1464,944,1700,1038),(840,944,1080,1038)])
        self.assertEqual(check_pair(self.labels,self.rects,self.regions),[('继续战斗',(1578,1000))])
        for labels in [self.labels[:1],self.labels*2,self.labels[::-1][:1],
                       [('继续战斗',(960,1000)),self.labels[1]],
                       [self.labels[0],('回到港口',(960,965))]]:
            self.assertFalse(check_pair(labels,self.rects,self.regions))
        for shapes in [[],self.rects*2,[[45,41,146,31,250]],[[15,41,146,31,3937]]]:
            self.assertFalse(check_pair(self.labels,shapes,self.regions))

    def test_unverified_stage_cannot_inherit_regions(self):
        self.assertIsNone(button_regions(dict(self.sample,in_battle=True),self.binding))
        self.binding.width=1600
        self.assertIsNone(button_regions(self.sample,self.binding))
        self.binding.width=1920
        stage=self.sample['changes'][-1]['fields']['stage']['rows'][0]
        stage.update(width=1536,height=864,scale=1.25)
        self.assertIsNone(button_regions(self.sample,self.binding))

    def test_sunk_exit_only_returns_the_left_btn_ok_of_a_verified_complete_row(self):
        # The danger case is the accent button on the right. The native
        # heading is 'confirm', but it is not an input control.
        from wows_autopilot.results_view import measure_spectator_return
        sample=self.sample
        sample['in_battle']=True
        fields=sample['changes'][-1]['fields']
        fields.update(preBattle='empty',battle=True,ended=False,own=dict(alive=False,respawn=0))
        win=fields['windowManager']['rows'][0]['windows']
        win['top']='ConfirmExitBattleModalWindow'
        def review(image):
            return measure_spectator_return(lambda rect:image,sample,self.binding,now=sample['at'],build='13699633')
        def add(image,cx,accent=False):
            image.paste((180,60,0) if accent else (50,99,99),(cx-64,16,cx+65,47))
            offsets=range(-37,27,12) if accent else [-6,-1,4]
            for dx in offsets:
                image.paste('white',(cx+dx,25,cx+dx+(4 if accent else 2),38))
        row=Image.new('RGB',(472,64))
        add(row,389,True)
        self.assertIsNone(review(row))
        add(row,83)
        self.assertIsNone(review(row))
        add(row,236)
        self.assertEqual(review(row),(807,543))
        # Physical 2400x1350 with a 1920x1080 HUD as in the Dec 28
        # reports. The continue control cannot be mistaken for btn_ok.
        from wows_autopilot.results_view import measure_solo_exit
        stage=fields['stage']['rows'][0]
        prior=dict(stage)
        stage.update(width=1920,height=1080,widthNotScaled=2400,heightNotScaled=1350,scale=1.25)
        scaled=NS(width=2400,height=1350,dpi=120,coordinate_space='physical_client_pixels')
        def detect(img,fn):
            return fn(lambda r:img.resize((r.width,r.height),Image.Resampling.NEAREST),sample,
                      scaled,now=sample['at'],build='13699633')
        self.assertLess(detect(row,measure_spectator_return)[0],1050)
        self.assertGreater(detect(row,measure_solo_exit)[0],1350)
        obscured=row.copy()
        obscured.paste('black',(0,0,156,64))
        self.assertIsNone(detect(obscured,measure_solo_exit))
        fields['own']['alive']=True
        self.assertIsNone(detect(row,measure_solo_exit))
        fields['own']['alive']=False
        stage.clear();stage.update(prior)
        # Actual 53_Shoreside return row: neutral boxes 18/171, accent
        # 324, y=16 and ink 352..415, y=24..36 in the 472x64 ROI.
        measured=Image.new('RGB',(472,64))
        for x,color in ((18,(49,101,100)),(171,(50,99,99)),(324,(182,62,2))):
            measured.paste(color,(x,16,x+129,47))
        for start,top in ((76,24),(229,25)):
            for dx in (0,5,11):measured.paste('white',(start+dx,top,start+dx+2,top+13))
        for dx in range(0,64,12):measured.paste('white',(352+dx,24,356+dx,37))
        self.assertEqual(review(measured),(807,543))
        measured.paste((182,62,2),(324,16,453,47))
        for dx in range(0,64,12):measured.paste('white',(358+dx,24,362+dx,37))
        self.assertIsNone(review(measured))
        self.assertIsNone(review(row.transpose(Image.Transpose.FLIP_LEFT_RIGHT)))
        # No accent when re-queue is unavailable: the yes/no pair is centred.
        pair=Image.new('RGB',(472,64))
        for cx in (159,312):add(pair,cx)
        self.assertEqual(review(pair),(883,543))
        for raw in [dict(alive=True,respawn=0),dict(alive=False,respawn=1),dict(alive=False)]:
            fields['own']=raw
            self.assertIsNone(review(row))
        fields['own']=dict(alive=False,respawn=0)
        for top in ('Battle','ConfirmExitGameModalWindow','ResultsScreen'):
            win['top']=top
            self.assertIsNone(review(pair))
        win['top']='ConfirmExitBattleModalWindow'
        fields['surveyData']=dict(state='observed',count=1)
        self.assertIsNone(review(row))

    def test_full_spectator_row_for_variable_aspect_rounded_ui_and_independent_dpi(self):
        from wows_autopilot.results_view import measure_spectator_return
        s=self.sample
        s['in_battle']=True
        f=s['changes'][-1]['fields']
        f.update(preBattle='empty',battle=True,ended=False,own=dict(alive=False,respawn=0))
        f['windowManager']['rows'][0]['windows']['top']='ConfirmExitBattleModalWindow'
        stage=f['stage']['rows'][0]
        row=Image.new('RGB',(472,64))
        for cx in (83,236,389):
            accent=cx==389
            row.paste((180,60,0) if accent else (50,99,99),(cx-64,16,cx+65,47))
            for dx in (range(-37,27,12) if accent else [-6,-1,4]):
                row.paste('white',(cx+dx,25,cx+dx+(4 if accent else 2),38))
        for w,h,scale,dpi in [(854,480,1.,96),(1280,960,1.,144),(1600,1000,1.25,96),
                           (1920,1083,1.25,144),(2400,1350,1.25,120),(2560,1440,1.5,96),
                           (3440,1440,1.5,120),(3840,2160,2.,144),(7680,4320,3.,192)]:
            with self.subTest(size=(w,h),ui=scale,dpi=dpi):
                self.binding.width,self.binding.height,self.binding.dpi=w,h,dpi
                stage.update(width=round(w/scale),height=round(h/scale),
                             widthNotScaled=w,heightNotScaled=h,scale=scale)
                def detect(img,again):
                    func=measure_solo_exit if again else measure_spectator_return
                    return func(lambda r:img.resize((r.width,r.height),Image.Resampling.NEAREST),
                                s,self.binding,now=s['at'],build='13699633',
                                **({'full_row':True} if again else {}))
                back=detect(row,False)
                again=detect(row,True)
                self.assertIsNotNone(back)
                self.assertIsNotNone(again)
                self.assertLess(back[0],w/2)
                self.assertGreater(again[0],w/2)
                self.assertEqual(back[1],again[1])
                partial=row.copy()
                partial.paste('black',(0,0,156,64))
                self.assertIsNone(detect(partial,True))
                f['own']['respawn']=1
                self.assertIsNone(detect(row,True))
                self.assertIsNone(detect(row,False))
                f['own']['respawn']=0

    @skipUnless(find_spec('cv2'),'packaged vision environment')
    def test_solo_spectator_needs_exact_modal_and_title_not_just_width(self):
        # Geometry from cycle 19 samples 722/723. Synthetic fill and title.
        self.sample['in_battle']=True
        fields=self.sample['changes'][-1]['fields']
        fields.update(preBattle='empty',battle=True,ended=False,own=dict(alive=False,respawn=0))
        manager=fields['windowManager']['rows'][0]['windows']
        manager['top']='ConfirmExitBattleModalWindow'
        tile=Image.new('RGB',(240,360))
        tile.paste((180,60,0),(48,168,177,199))
        grab=Mock(return_value=tile)
        def point():
            return measure_solo_exit(grab,self.sample,self.binding,now=self.sample['at'],build='13699633')
        self.assertIsNone(point())
        for x in range(76,137,12):
            tile.paste('white',(x,176,x+4,189))
        tile.paste('black',(49,169,175,171))
        self.assertEqual(point(),(1108,542))
        grab.reset_mock()
        for key,bad in [('ended',True),('own',dict(alive=False,respawn=2)),('preBattle','present'),
                        ('preBattle','unknown'),('own',dict(alive=True,respawn=0))]:
            with self.subTest(key=key,bad=bad):
                original=fields[key]
                fields[key]=bad
                self.assertIsNone(point())
                fields[key]=original
        manager['top']='ConfirmExitGameModalWindow'
        self.assertIsNone(point())
        manager['top']='ConfirmExitBattleModalWindow'
        self.binding.dpi=144
        self.assertIsNone(point())
        grab.assert_not_called()
        self.binding.dpi=96
        tile.paste('black',(76,176,140,189))
        tile.paste('white',(97,176,121,189))
        self.assertIsNone(point())

    @skipUnless(find_spec('cv2'),'packaged vision environment')
    def test_exit_modal_follows_measured_eye_level_not_half_client_height(self):
        # Shared SmallModalWindow label line from the VM's *game exit* prompt.
        # Only the vertical shift is reused. Accent shape/title are synthetic
        # and based on the separately observed 1080p spectator prompt.
        from tools.leave_dead_battle import request_again
        self.sample['in_battle']=True
        fields=self.sample['changes'][-1]['fields']
        fields.update(preBattle='empty',battle=True,ended=False,own=dict(alive=False,respawn=0))
        manager=fields['windowManager']['rows'][0]['windows']
        for w,h,label_y in ((1920,1080,542),(1600,900,474),(1280,720,407),(1366,768,425),
                            (1280,960,497),(1320,880,467),(1440,900,474),(1536,864,461)):
            with self.subTest(client=(w,h)):
                self.binding.width,self.binding.height=w,h
                fields['stage']['rows'][0].update(width=w,height=h,widthNotScaled=w,heightNotScaled=h,scale=1)
                def panel(y):
                    img=Image.new('RGB',(w,h))
                    x,top=w//2+88,y-14
                    img.paste((180,60,0),(x,top,x+129,top+31))
                    for a in range(x+28,x+89,12):
                        img.paste('white',(a,top+8,a+4,top+21))
                    img.paste('black',(x+1,top+1,x+127,top+3))
                    return img
                img=panel(label_y)
                def grab(rect):
                    self.assertEqual(rect.box,(w//2+40,label_y-182,w//2+280,label_y+178))
                    return img.crop(rect.box)
                def measure(s):
                    return measure_solo_exit(grab,s,self.binding,now=s['at'],build='13699633')
                manager['top']='ConfirmExitGameModalWindow'
                self.assertIsNone(measure(self.sample))
                manager['top']='ConfirmExitBattleModalWindow'
                second=dict(self.sample,seq=self.sample['seq']+1,at=self.sample['at']+.55)
                click=Mock()
                output=StringIO()
                result=request_again(Mock(side_effect=AssertionError('unexpected OCR')),
                    Mock(side_effect=[self.sample,second]),click,pause=lambda _:None,
                    clock=lambda:second['at'],output=output,measure=measure,follow_quit=True)
                self.assertEqual(result,'requested')
                click.assert_called_once_with((w//2+148,label_y))
                self.assertEqual(len(output.getvalue().splitlines()),1)
                engine=Mock(return_value=([([[108,183]]*4,'继续战斗!',.97)],None))
                self.assertEqual(scan_exit_again(grab,engine,self.sample,self.binding),
                                 [('继续战斗',(w//2+148,label_y+1))])
                if h!=1080:
                    img=panel(h//2+2)
                    self.assertIsNone(measure(self.sample))
                    engine.reset_mock()
                    self.assertEqual(scan_exit_again(grab,engine,self.sample,self.binding),[])
                    engine.assert_not_called()

    @skipUnless(find_spec('cv2'),'packaged vision environment')
    def test_scaled_exit_uses_logical_anchor_and_requires_text(self):
        self.sample['in_battle']=True
        fields=self.sample['changes'][-1]['fields']
        fields.update(preBattle='empty',battle=True,ended=False,own=dict(alive=False,respawn=0))
        fields['windowManager']['rows'][0]['windows']['top']='ConfirmExitBattleModalWindow'
        self.binding.width,self.binding.height=2400,1350
        fields['stage']['rows'][0].update(width=1600,height=900,widthNotScaled=2400,heightNotScaled=1350,scale=1.5)
        tile=Image.new('RGB',(360,540))
        tile.paste((180,60,0),(72,252,265,298))
        grab=Mock(return_value=tile)
        self.assertIsNone(measure_solo_exit(grab,self.sample,self.binding,now=self.sample['at'],build='13699633'))
        grab.assert_not_called()
        engine=Mock(return_value=([([[108,183]]*4,'继续战斗!',.97)],None))
        self.assertEqual(scan_exit_again(grab,engine,self.sample,self.binding),[('继续战斗',(1422,713))])
        self.assertEqual(grab.call_args.args[0].box,(1260,439,1620,979))
        engine.return_value=([([[108,183]]*4,'确认',.99)],None)
        self.assertEqual(scan_exit_again(grab,engine,self.sample,self.binding),[])

    @skipUnless(find_spec('cv2'),'packaged vision environment')
    def test_recorded_exit_battle_button_separate_from_the_results_pair(self):
        self.sample['in_battle']=True
        fields=self.sample['changes'][-1]['fields']
        manager=fields['windowManager']['rows'][0]['windows']
        manager['top']='ConfirmExitBattleModalWindow'
        stage=fields.pop('stage')
        # Measured in the guest twice at sequences 2354 and 2355.
        tile=Image.new('RGB',(240,360))
        tile.paste((190,60,0),(48,168,177,199))
        grab=Mock(return_value=tile)
        hit=([[108,183]]*4,'继续战斗!',.969*5/6)
        engine=Mock(return_value=([hit],None))
        def scan():return scan_exit_again(grab,engine,self.sample,self.binding)
        self.assertEqual(scan(),[('继续战斗',(1108,543))])
        self.assertEqual(grab.call_args.args[0].box,(1000,360,1240,720))
        self.binding.width=1600
        self.assertFalse(scan())
        self.binding.width=1920
        fields['stage']=stage
        self.assertEqual(scan(),[('继续战斗',(1108,543))])
        for lines in ([hit,hit],[([[108,183]]*4,'确认',.99)],[([[108,183]]*4,'继续战斗!',.3)],
                      [([[200,183]]*4,'继续战斗!',.98)]):
            engine.return_value=(lines,None)
            self.assertFalse(scan())
        engine.return_value=([hit],None)
        manager['top']='ConfirmExitGameModalWindow'
        self.assertFalse(scan())
        manager['top']='ConfirmExitBattleModalWindow'
        tile.paste((190,60,0),(15,60,144,91))
        self.assertFalse(scan())
        stage['rows'][0]['width']=1921
        grab.reset_mock()
        self.assertFalse(scan())
        grab.assert_not_called()

    @skipUnless(find_spec('cv2'),'packaged vision environment')
    def test_windows_results_panel_recorded_offsets_and_partial_bottom_context(self):
        # Client 13699633. Component positions measured in physical client
        # pixels. Width and height do not follow the screen's aspect ratio.
        measured=[(1280,720,1018,679),(1366,768,1084,720),(1280,960,1018,883),
                  (1440,900,1140,832),(1680,720,1325,679),(1600,900,1263,832),
                  (1536,864,1214,802),(1760,768,1386,720),(1320,880,1048,815)]
        for w,h,x,y in measured:
            with self.subTest(client=(w,h)):
                self.binding.width,self.binding.height=w,h
                self.sample['changes'][-1]['fields']['stage']['rows'][0].update(
                    width=w,height=h,widthNotScaled=w,heightNotScaled=h,scale=1)
                def grab(r):
                    self.assertTrue(0<=r.left<r.box[2]<=w and 0<=r.top<r.box[3]<=h)
                    tile=Image.new('RGB',(r.width,r.height))
                    tile.paste((180,60,0),(x-r.left,y-r.top,x+146-r.left,y+31-r.top))
                    return tile
                def engine(img):
                    self.assertEqual(img.shape[0],94)
                    if img.shape[1]==236:
                        self.assertTrue(img[56,114].any())
                        return [([[114,56]]*4,'继续战斗!',.85)],None
                    return [([[120,56]]*4,'回到港口',.85)],None
                found=scan_results(grab,engine,self.sample,self.binding)
                self.assertEqual(found[0][1][0],x+69)
                self.assertLessEqual(abs(found[0][1][1]-(y+15)),1)

    @skipUnless(find_spec('cv2'),'packaged vision environment')
    def test_adaptive_result_crops_use_measured_component_and_return_label(self):
        from tests.test_viewport_matrix import SIZES,SCALES
        for w,h in SIZES:
            for scale in SCALES:
                with self.subTest(size=(w,h),scale=scale):
                    stage=self.sample['changes'][-1]['fields']['stage']['rows'][0]
                    self.binding.width,self.binding.height=w,h
                    stage.update(width=round(w/scale),height=round(h/scale),scale=scale,
                                 widthNotScaled=w,heightNotScaled=h)
                    s=min(w/1920,h/1080)
                    x,y=w/2+622*s,h-80*s
                    def grab(r):
                        self.assertLess(r.height,h/2)
                        im=Image.new('RGB',(r.width,r.height))
                        left,top=round(x-73*s)-r.left,round(y-15*s)-r.top
                        im.paste((180,60,0),(left,top,left+round(146*s),top+round(31*s)))
                        return im
                    engine=Mock(side_effect=[([([[114,56]]*4,'继续战斗!',.85)],None),
                                             ([([[120,56]]*4,'回到港口',.85)],None)])
                    found=scan_results(grab,engine,self.sample,self.binding)
                    self.assertTrue(found)
                    self.assertLessEqual(abs(found[0][1][0]-x),6*s+1)
                    self.assertLessEqual(abs(found[0][1][1]-y),2)
                    self.assertEqual(engine.call_count,2)

    @skipUnless(find_spec('cv2'),'packaged vision environment')
    def test_other_results_never_authorize_a_label_without_geometry(self):
        engine=Mock()
        self.binding.width=1600
        self.binding.height=900
        grab=Mock()
        self.assertFalse(scan_results(grab,engine,self.sample,self.binding))
        grab.assert_not_called()
        self.sample['changes'][-1]['fields']['stage']['rows'][0].update(
            width=1600,height=900,widthNotScaled=1600,heightNotScaled=900)
        self.assertFalse(scan_results(lambda r:Image.new('RGB',(r.width,r.height)),engine,self.sample,self.binding))
        engine.assert_not_called()

    @skipUnless(find_spec('cv2'),'packaged vision environment')
    def test_native_resolution_regions_are_sufficient_and_low_confidence_fails(self):
        a=Image.new('RGB',(236,94))
        a.paste((180,60,0),(45,41,191,72))
        b=Image.new('RGB',(240,94))
        def response(text,x,score):
            return [([[x,56]]*4,text,score*len(text)/(len(text)+1))],None
        for confidence in (.9248,.8527):
            engine=Mock(side_effect=[response('继续战斗!',114,confidence),response('回到港口',120,.9788)])
            capture=Mock(side_effect=[a,b])
            result=scan_buttons(capture,engine,self.regions)
            self.assertEqual(result,[('继续战斗',(1578,1000))] if confidence>.90 else [])
            self.assertEqual([call.args[0] for call in capture.call_args_list],list(self.regions))
