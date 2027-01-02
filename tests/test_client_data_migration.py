"""Offline release gates for prepared ship data and confirmed version changes."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

import portable_service as service
from tests.test_install_access import icacls
from wows_autopilot.client_data import armor,catalogue,compatibility,enemy,migration,navigation,profile,roster,task
from wows_autopilot.client_data.worker import _folder
from wows_autopilot.duty_plan import ASYM,COOP,allowed_ship
from wows_autopilot.ship_identity import MARCEAU, KLEBER

BUILD=profile.SCHEMA_BUILD
NEXT=str(int(BUILD)+1)


class Migration(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.game=Path(tmp.name).resolve()
        self.root=self.game/'installation'
        profile.atomic(self.root/profile.MARKER,dict(format=profile.FORMAT,build=BUILD))
        exe=self.game/'bin'/NEXT/'bin64/WorldOfWarships64.exe'
        exe.parent.mkdir(parents=True)
        exe.touch()
        self.store=catalogue.Catalogue(profile.local_path(self.root,'registry.sqlite'))
        self.one=self.create(BUILD,'a',True)
        self.two=self.create(NEXT,'b',False)
        profile.atomic(self.root/profile.ACTIVE,self.one)
        fresh=patch.dict(os.environ,{migration.CONFIRM:NEXT})
        fresh.start()
        self.addCleanup(fresh.stop)

    def create(self,build,key,publish):
        stamp=key*64
        self.store.activate(build,stamp,'3'*64,{1:dict(id=1,group='premium',status='candidate')},publish=publish)
        directory=profile.local_path(self.root,'revisions',stamp)
        identity=dict(format=profile.FORMAT,schema_build=BUILD,build=build,source='3'*64,
                      recipe=profile.checksum(self.root/profile.MARKER),revision=stamp,stamp=stamp)
        profile.atomic(directory/'verified.json',dict(identity=identity,files={}))
        return dict(identity,proof=profile.checksum(directory/'verified.json'))

    def test_latest_is_not_approval(self):
        with patch.dict(os.environ,{migration.CONFIRM:''}):
            with self.assertRaises(ValueError):migration.requested(self.game,self.root)
        with patch.dict(os.environ,{migration.CONFIRM:BUILD}):
            with self.assertRaises(ValueError):migration.requested(self.game,self.root)
        self.assertEqual(migration.requested(self.game,self.root),NEXT)
        self.assertEqual(profile.read_profile(self.root),self.one)

    def test_failure_leaves_old_revision_and_reports_phase(self):
        with patch.object(migration,'prepare',side_effect=ValueError('missing territory')):
            with self.assertRaises(ValueError),migration.activate(self.game,self.root):
                self.fail('broken candidate reached activation')
        self.assertEqual(profile.read_profile(self.root),self.one)
        self.assertEqual(self.store.current()[0],self.one['stamp'])
        report=json.loads((self.root/migration.REPORT).read_bytes())
        self.assertFalse(report['ok'])
        self.assertIn('territory',report['error'])

    def test_recover_if_activation_fails_after_scan(self):
        with patch.object(migration,'prepare',return_value=(self.two,{})):
            with self.assertRaisesRegex(RuntimeError,'abort'),migration.activate(self.game,self.root):
                self.assertEqual(profile.read_profile(self.root),self.two)
                raise RuntimeError('abort')
            self.assertEqual(profile.read_profile(self.root),self.one)
            self.assertEqual(self.store.current()[0],self.one['stamp'])
            with migration.activate(self.game,self.root):
                pass
            self.assertEqual(profile.read_profile(self.root),self.two)
            self.assertEqual(self.store.current()[0],self.two['stamp'])
        target=profile.profile_root(self.root)
        (target/'verified.json').write_text('{}')
        with self.assertRaises(ValueError):profile.verify_files(self.root)

    def prepare(self,assemble):
        """The real preparation around a client whose checks all pass."""
        def refresh(store,client,*,validate,publish):
            validate({},'3'*64)
            return dict(stamp='b'*64,total=1,source='3'*64)
        client=NS(stamp=lambda path:'b'*64,parameter_file=lambda:None)
        with patch.object(catalogue,'InstalledBuild',return_value=client), \
                patch.object(catalogue.Catalogue,'refresh',refresh), \
                patch.object(compatibility,'check_parameters',return_value=({},{})), \
                patch.object(migration,'_inventory',return_value={}), patch.object(task,'prime'), \
                patch.object(navigation,'assemble',side_effect=assemble), \
                patch.object(enemy,'export',return_value={}), patch.object(armor,'prepare',return_value={}):
            return migration.prepare(self.game,NEXT,self.root)[0]

    @unittest.skipUnless(os.name=='nt','Windows permissions')
    def test_new_revision_has_the_permissions_of_the_installation(self):
        # An elevated update owns what it writes. The service reads it later with the user's ordinary token.
        icacls(self.game,'/grant','*S-1-5-11:(OI)(CI)M')
        def assemble(client,source,modes,out,**_):
            (out/'maps').mkdir()
            profile.atomic(out/'maps/one.json',{})
            return {}
        record=self.prepare(assemble)
        revisions=profile.local_path(self.root,'revisions')
        made=revisions/record['revision']
        self.assertIn('AU',{entry[5] for entry in service.folder_access(revisions)})
        for path in (made,made/'maps'):
            self.assertEqual(service.folder_access(path),service.folder_access(revisions),path)
        self.assertEqual(service.folder_access(made/'verified.json'),service.folder_access(self.root/profile.MARKER))
        self.assertEqual(self.prepare(assemble),record,'the same data is recognized')
        self.assertFalse(list(revisions.glob('.inspection-*')))

    def test_failed_inspection_leaves_no_folder(self):
        def assemble(client,source,modes,out,**_):
            (out/'partial.json').write_text('{}')
            raise ValueError('missing territory')
        with self.assertRaisesRegex(ValueError,'territory'):self.prepare(assemble)
        self.assertEqual({p.name for p in profile.local_path(self.root,'revisions').iterdir()},{'a'*64,'b'*64})

    def test_only_preferences_migrate_never_start_or_takeover(self):
        source=self.game/'bin'/BUILD/'res_mods/PnFMods/AutoTask'
        profile.atomic(source/'control-mode.json',dict(schema=1,mode='external'))
        cards=[dict(mode=ASYM,ship_choice=0,count=3)]
        profile.atomic(source/'external-task.json',dict(schema=1,guard=True,count=3,daily_plan=cards,
            login_start=False,exit_when_done=True,action='start',session='old',battle_seq=52,
            at=100,run_token=5,unexpected=1))
        mode,(target,settings)=migration.migration_settings(self.game,NEXT,BUILD)
        self.assertEqual(mode,'external')
        self.assertEqual(settings['daily_plan'],cards)
        self.assertEqual((settings['session'],settings['action'],settings['at']),(None,'save',0))
        self.assertFalse({'run_token','unexpected'}&settings.keys())
        self.assertFalse(target.exists())
        profile.atomic(target,{'user':'keep'})
        self.assertEqual(migration.migration_settings(self.game,NEXT,BUILD,'internal'),('internal',None))

    def test_research_rounds_migrate_once(self):
        source=self.game/'bin'/BUILD/'res_mods/PnFMods/AutoTask/research-record.json'
        row=dict(stamp=1055000,line=2,cycles=1,open=0,lost=0)
        self.assertIsNone(migration.migration_record(self.game,NEXT,BUILD))
        profile.atomic(source,dict(row,extra='x'))
        target,saved=migration.migration_record(self.game,NEXT,BUILD)
        self.assertEqual((target.parts[-5],saved),(NEXT,row))
        profile.atomic(source,dict(row,cycles='1'))
        self.assertIsNone(migration.migration_record(self.game,NEXT,BUILD))
        profile.atomic(source,row)
        profile.atomic(target,dict(row,cycles=2))
        self.assertIsNone(migration.migration_record(self.game,NEXT,BUILD))

    def test_generated_paths_never_reach_installation(self):
        for invalid in ('','..','../next','../'+'1'*32,'duty-'+'x'*32,'duty-'+'0'*32+'/foo'):
            with self.assertRaises(ValueError):_folder(self.root,invalid)
        with self.assertRaises(ValueError):profile.local_path(self.root,'revisions','..','x')
        self.assertTrue(_folder(self.root,'duty-'+'f'*32).is_relative_to(self.root/profile.LOCAL))

    def test_exact_build_on_receipts_not_calibration_source(self):
        with patch.object(profile,'active',return_value=self.two):
            self.assertFalse(profile.calibrated(BUILD,BUILD))
            self.assertTrue(profile.calibrated(NEXT,BUILD))
            self.assertFalse(profile.calibrated(NEXT,'unknown'))
            self.assertFalse(profile.calibrated('unknown',BUILD))


class Admission(unittest.TestCase):
    def test_groups_and_identity_do_not_expand_own_permissions(self):
        for group in ('event','clan','demoWithoutStatsPrem','experimental','disabled','unknown',None):
            self.assertEqual(catalogue.catalogue_group(group),'excluded')
        self.assertEqual(catalogue.catalogue_group('special'),'requires_roster')
        self.assertEqual(catalogue.catalogue_group('coopOnly'),'requires_roster')
        self.assertEqual(catalogue.catalogue_group('premium'),'candidate')
        self.assertFalse(allowed_ship(99999991,ASYM))
        self.assertFalse(allowed_ship(KLEBER,ASYM))
        self.assertTrue(allowed_ship(KLEBER,COOP))

    def test_roster_requires_current_two_sides_in_one_verified_mode(self):
        info=dict(battleType='CooperativeBattle',battleTypeGameParamsId=0,
                  isReplayPlaying=False,scenario='armsrace_coop')
        def ship(uid,pid,team):
            return dict(ui_id=uid,team_id=team,binding=dict(ui_id=uid,parameter_id=pid,
                         source='avatar.ship.ref.ship.id'))
        frame={'session':'x','battle_serial':4,'game_version':'15,11,0,'+BUILD,
               'own_ship':dict(uiId=5,teamId=0,parameter_binding=dict(parameter_id=KLEBER)),
               'components':{'global':{'battleInfo':[{'data':info}]}},
               'roster_parameters':[ship(5,KLEBER,0),ship(6,MARCEAU,1)]}
        match=roster.Match.from_record(frame)
        self.assertEqual((match.mode,match.own,match.enemies),(COOP,KLEBER,(MARCEAU,)))
        for modified in (dict(isReplayPlaying=True),dict(scenario='asymm_3point_coop'),
                         dict(scenario='training'),dict(battleType='EventBattle'),dict(battleTypeGameParamsId=True)):
            with self.assertRaises(ValueError):roster.duty_mode(dict(info,**modified))
        for changed in (ship(5,MARCEAU,1),ship(6,MARCEAU,0),ship(True,MARCEAU,1)):
            frame['roster_parameters'][1]=changed
            with self.assertRaises(ValueError):roster.Match.from_record(frame)

    def test_only_reviewed_event_definition_can_contribute_a_map(self):
        name='PCVE027_EV27AsymCoop'
        row=dict(id=4266503088,battleProvider='AsymCoopBattles',
                 scenariosByMap={'spaces/77_River':['asymm_3point_coop']})
        definitions,variants=navigation.modes_from({name:row,'specialEvent':row})
        self.assertEqual(len(definitions),1)
        self.assertEqual(list(variants),['spaces/77_river'])
        for modified in (dict(id=1),dict(battleProvider='Random'),
                         dict(scenariosByMap={'spaces/77_River':['training']}),
                         dict(scenariosByMap={'spaces/../Other':['asymm_3point_coop']})):
            with self.assertRaises(ValueError):navigation.modes_from({name:dict(row,**modified)})

    def test_additive_interface_changes_do_not_erase_required_types(self):
        def fields(t,extra=''):
            return compatibility._fields(('<components><component name="Gun"><property name="state" type="'+
                t+'"/>'+extra+'</component></components>').encode(),{'Gun':['state']})
        self.assertEqual(fields('Integer'),fields('Integer','<property name="unused"/>'))
        self.assertNotEqual(fields('Integer'),fields('String'))
        with self.assertRaises(ValueError):fields('Integer','<property name="state"/>')
        with self.assertRaises(ValueError):compatibility._fields(b'<components/>',{'Gun':['state']})
