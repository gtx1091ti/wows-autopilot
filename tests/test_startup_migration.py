"""Windows installation tests. All Run entries and service processes are fakes."""
import json
import os
from contextlib import ExitStack, nullcontext
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch


def command_for(root):
    return subprocess.list2cmdline([str(root/'.venv-runtime/Scripts/pythonw.exe'),
                                    '-B',str(root/'portable_service.py'),'start'])


@unittest.skipUnless(os.name=='nt','Windows deployment')
class StartupTests(unittest.TestCase):
    def setUp(self):
        import portable_service as service
        self.s=service
        scope=ExitStack()
        self.addCleanup(scope.close)
        self.root=Path(scope.enter_context(tempfile.TemporaryDirectory())).resolve()
        self.current=self.root/'新 游戏'/'WoWSAutopilot'
        self.old=self.root/'Old Game'/'WoWSAutopilot'
        self.old_value=command_for(self.old)
        self.new_value=command_for(self.current)
        self.value=self.old_value
        self.changes=[]
        self.kind=service.winreg.REG_SZ
        key=object()
        def open_fake(hive,name):
            self.assertEqual((hive,name),(service.winreg.HKEY_CURRENT_USER,service.RUN))
            return nullcontext(key)
        def query(k,name):
            self.assertEqual((k,name),(key,service.NAME))
            if self.value is None:raise FileNotFoundError()
            return self.value,self.kind
        def save(k,name,reserved,kind,value):
            self.assertEqual((k,name,reserved,kind),(key,service.NAME,0,service.winreg.REG_SZ))
            self.changes.append(value)
            self.value=value
        def remove(k,name):
            self.assertEqual((k,name),(key,service.NAME))
            self.changes.append(None)
            self.value=None
        scope.enter_context(patch.multiple(service.winreg,OpenKey=open_fake,CreateKey=open_fake,
                                           SetValueEx=save,QueryValueEx=query,DeleteValue=remove))
        scope.enter_context(patch.multiple(service,ROOT=self.current,SCRIPT=self.current/'portable_service.py',
                                           PYTHON=self.current/'.venv-runtime/Scripts/python.exe'))
        self.register=scope.enter_context(patch.object(service,'register_wake'))
        self.unregister=scope.enter_context(patch.object(service,'unregister_wake'))
        self.confirm=scope.enter_context(patch.object(service,'confirm_migration',return_value=False))
        self.setup=scope.enter_context(patch('solver.configure_mods'))
        self.ready=scope.enter_context(patch.object(service,'ready',return_value=True))
        self.spawn=scope.enter_context(patch.object(service.subprocess,'Popen'))
        self.run=scope.enter_context(patch.object(service.subprocess,'run'))
        scope.enter_context(patch.object(service.subprocess,'check_output',return_value=b''))
        scope.enter_context(patch.dict(os.environ,WOWS_INSTALL_INSIDE='0'))

    def old_files(self):
        exe=self.old/'.venv-runtime/Scripts/pythonw.exe'
        exe.parent.mkdir(parents=True)
        exe.write_bytes(b'not executable')
        (self.old/'portable_service.py').write_text('old')
        (self.old/'output').mkdir()

    def test_first_install_and_same_path_quoting_case_are_idempotent(self):
        self.value=None
        self.s.enable()
        self.s.enable()
        self.register.assert_called()
        self.assertEqual(self.changes,[self.new_value])
        self.value=self.new_value.replace('WoWSAutopilot','WOWSAUTOPILOT').replace(' -B ','  -B  ')
        self.s.enable()
        self.assertEqual(self.value,self.new_value)
        self.confirm.assert_not_called()
        bare=Path(r'D:\World_of_Warships\WoWSAutopilot')
        quoted='"'+str(bare/'.venv-runtime/Scripts/pythonw.exe')+'" -B "'+str(bare/'portable_service.py')+'" start'
        self.assertEqual(self.s.startup_root(quoted),bare)
        self.assertEqual(self.s.startup_root(command_for(bare)),bare)

    def test_missing_old_folder_replaced_only_after_ready(self):
        def readiness(*a):
            self.assertEqual(self.value,self.old_value)
            self.assertFalse(self.changes)
            return bool(a)
        self.ready.side_effect=readiness
        self.spawn.return_value.poll.return_value=None
        self.s.enable()
        self.confirm.assert_not_called()
        self.assertEqual(self.changes,[self.new_value])
        self.assertEqual(self.spawn.call_args.args[0],self.s.command())
        self.assertFalse(self.old.exists())

    def test_missing_runtime_repaired_no_intermediate_delete(self):
        self.old_files()
        (self.old/'.venv-runtime/Scripts/pythonw.exe').unlink()
        self.s.enable()
        self.assertEqual(self.changes,[self.new_value])
        self.confirm.assert_not_called()
        self.assertEqual((self.old/'portable_service.py').read_text(),'old')

    def test_missing_disk_or_access_denied_does_not_make_a_stale_registration(self):
        with patch('ctypes.windll.kernel32.GetDriveTypeW',return_value=1):
            with self.assertRaises(self.s.StartupConflict):
                self.s.enable()
        with patch.object(Path,'lstat',side_effect=PermissionError()):
            with self.assertRaises(self.s.StartupConflict):
                self.s.local_install_present(self.old)
        self.assertFalse(self.changes)
        self.confirm.assert_not_called()
        self.setup.assert_not_called()

    def test_unknown_and_mixed_entries_remain_untouched(self):
        for val in ('', 'other.exe start',self.old_value+' --extra',
                    self.old_value.replace('-B','-c'),self.old_value.replace('pythonw.exe','python.exe'),
                    self.old_value.replace(str(self.old),str(self.root/'Unrelated')),
                    self.old_value.replace(str(self.old),str(self.current),1),
                    r'\\server\other\app.exe -B script.py start',
                    self.old_value.replace('Old Game','other\\..\\Old Game')):
            self.value=val
            with self.subTest(value=val),self.assertRaises(self.s.StartupConflict):
                self.s.enable()
        self.value=self.old_value
        self.kind=self.s.winreg.REG_EXPAND_SZ
        with self.assertRaises(self.s.StartupConflict):
            self.s.enable()
        self.assertFalse(self.changes)
        self.launch_not_started()

    def launch_not_started(self):
        self.setup.assert_not_called()
        self.run.assert_not_called()
        self.spawn.assert_not_called()

    def test_cancel_precedes_any_service_stop_or_installation(self):
        self.old_files()
        destination=self.root/'other'
        destination.mkdir()
        with patch.object(self.s,'stop_for_update') as stop,self.assertRaises(self.s.MigrationCancelled):
            self.s.install(destination)
        self.confirm.assert_called_once_with(self.old,destination/'WoWSAutopilot')
        self.assertEqual(list(destination.iterdir()),[])
        self.assertEqual(self.value,self.old_value)
        stop.assert_not_called()
        self.launch_not_started()

    def test_migrate_once_child_rechecks_exact_command(self):
        self.old_files()
        self.confirm.return_value=True
        _,_,stamp=self.s.review_startup(self.current)
        with patch.object(self.s,'stop_for_update') as stop:
            self.s.enable(stamp)
        self.confirm.assert_called_once_with(self.old,self.current)
        stop.assert_called_once_with(self.old,migrating=True)
        self.assertEqual(self.changes,[self.new_value])
        self.assertTrue((self.old/'portable_service.py').is_file())

    def test_changed_registration_or_previous_install_cannot_reuse_a_decision(self):
        _,_,stamp=self.s.review_startup(self.current)
        self.old_files()
        with self.assertRaises(self.s.StartupConflict):self.s.enable(stamp)
        self.confirm.return_value=True
        _,_,stamp=self.s.review_startup(self.current)
        self.value=command_for(self.root/'different'/'WoWSAutopilot')
        with self.assertRaises(self.s.StartupConflict):self.s.enable(stamp)
        self.assertFalse(self.changes)
        self.launch_not_started()

    def test_no_clobber_on_startup_failure_or_parallel_edit(self):
        self.ready.return_value=False
        self.spawn.return_value.poll.return_value=1
        with self.assertRaisesRegex(RuntimeError,'Service failed'):self.s.enable()
        self.assertFalse(self.changes)
        self.assertEqual(self.value,self.old_value)
        def changed():
            self.value='unrelated'
            return True
        self.ready.side_effect=changed
        with self.assertRaises(self.s.StartupConflict):self.s.enable()
        self.assertFalse(self.changes)
        self.assertEqual(self.value,'unrelated')

    def test_old_task_and_foreign_pid_are_never_stopped(self):
        self.old_files()
        out=self.old/'output'
        (out/'service.lock').write_bytes(b'{}')
        for busy in (True,False):
            (out/'auto-task-status.json').write_text(json.dumps({'daemon_pid':321,'run_pid':777 if busy else None}))
            with patch('msvcrt.locking',side_effect=PermissionError()), \
                 patch('wows_autopilot.windows_session.local_process',return_value=True), \
                 patch('tools.auto_task_daemon.process_path',return_value=str(self.current/'other.exe')), \
                 self.assertRaisesRegex(RuntimeError,'running task' if busy else '原值守进程'):
                self.s.stop_for_update(self.old,migrating=True)
            self.assertFalse((out/'installer-stop.json').exists())

    def test_idle_service_is_requested_to_exit_only_after_identity_check(self):
        self.old_files()
        out=self.old/'output'
        (out/'service.lock').write_bytes(b'{}')
        (out/'auto-task-status.json').write_text('{"daemon_pid":321, "task":null}')
        with patch('msvcrt.locking',side_effect=[PermissionError(),None]), \
             patch('wows_autopilot.windows_session.local_process',return_value=True), \
             patch('tools.auto_task_daemon.process_path',return_value=str(self.old/'.venv-runtime/Scripts/python.exe')), \
             patch.object(self.s.time,'sleep'):
            self.s.stop_for_update(self.old,migrating=True)
        self.assertEqual(json.loads((out/'installer-stop.json').read_bytes()),{'pid':321})
        self.assertFalse(self.changes)

    def test_disable_only_owns_the_same_registration(self):
        with self.assertRaises(self.s.StartupConflict):self.s.disable()
        self.assertFalse(self.changes)
        self.value=self.new_value.swapcase().replace('-b','-B').replace('START','start')
        self.s.disable()
        self.assertEqual(self.changes,[None])
        self.unregister.assert_called_once()

@unittest.skipUnless(os.name=='nt','Windows installer')
class SetupTests(unittest.TestCase):
    def test_setup_explains_nested_trace_and_repairs_old_same_version_bundle(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)

        import zipfile
        src=Path(__file__).resolve().parents[1]/'installer'
        bundle=self.root/'stub.zip'
        with zipfile.ZipFile(bundle,'w') as z:
            z.writestr('WoWSAutopilot/portable_service.py',b'fixed')
        test=self.root/'test.cs'
        test.write_text(r'''
using System;
using System.IO;
class Test {
    static int Main() {
        string log="Traceback (most recent call last):\r\n"+
            "RuntimeError: Disable the previous WoWS Autopilot installation first\r\n"+
            "subprocess.CalledProcessError: returned non-zero exit status 1.";
        string detail=Setup.InstallationError(log);
        if(!detail.Contains("Disable.cmd") || detail.Contains("8766"))return 1;
        if(Setup.InstallationError("StartupConflict: 不匹配\nsubprocess.CalledProcessError: failed")!="不匹配")return 2;
        try {Setup.InstallationError("MigrationCancelled: 取消");return 3;}
        catch(OperationCanceledException ex) { if(ex.Message!="取消")return 4; }
        if(!Setup.InstallationError("PermissionError: denied").Contains("denied"))return 5;
        if(Setup.BundledServiceMatches("."))return 6;
        File.WriteAllText("portable_service.py","older");
        if(Setup.BundledServiceMatches("."))return 7;
        File.WriteAllText("portable_service.py","fixed");
        if(!Setup.BundledServiceMatches("."))return 8;
        Directory.CreateDirectory("game\\WoWSAutopilot");
        if(Setup.Installed("game")!="")return 9;
        string version="game\\WoWSAutopilot\\version.txt";
        File.WriteAllText(version,"1.1.3\n");
        if(Setup.Installed("game")!="1.1.3")return 10;
        // A denied read must explain the one-time elevated repair.
        var deny=new System.Security.AccessControl.FileSystemAccessRule(
            System.Security.Principal.WindowsIdentity.GetCurrent().User,
            System.Security.AccessControl.FileSystemRights.ReadData,
            System.Security.AccessControl.AccessControlType.Deny);
        var access=File.GetAccessControl(version);
        access.AddAccessRule(deny);
        File.SetAccessControl(version,access);
        try {Setup.Installed("game");return 11;}
        catch(IOException ex) {if(!ex.Message.Contains("以管理员身份运行"))return 12;}
        access.RemoveAccessRule(deny);
        File.SetAccessControl(version,access);
        return 0;
    }
}
''',encoding='utf8')
        compiler=Path(os.environ['WINDIR'])/'Microsoft.NET/Framework64/v4.0.30319/csc.exe'
        # Only run the isolated console harness, never the installation UI.
        exe=self.root/'test.exe'
        subprocess.run([compiler,'/nologo','/codepage:65001','/nowarn:0649','/out:'+str(exe),
            '/r:System.Web.Extensions.dll,System.Windows.Forms.dll,System.IO.Compression.dll,System.IO.Compression.FileSystem.dll',
            '/resource:'+str(bundle)+',bundle',src/'Setup.cs',src/'Channel.cs',src/'Delta.cs',test],
            cwd=self.root,check=True)
        subprocess.run([exe],cwd=self.root,check=True)
