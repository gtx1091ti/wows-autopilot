using System;
using System.Collections.Generic;
using System.IO;
using System.Diagnostics;
using System.IO.Compression;
using System.Text;
using System.Threading;
using System.Windows.Forms;

internal static class Setup {
    internal static int Client(string game) {
        if (String.IsNullOrWhiteSpace(game) || !Directory.Exists(Path.Combine(game,"bin"))) return 0;
        int newest=0;
        foreach (string folder in Directory.GetDirectories(Path.Combine(game,"bin"))) {
            int build;
            if (Int32.TryParse(Path.GetFileName(folder),out build) &&
                File.Exists(Path.Combine(folder,@"bin64\WorldOfWarships64.exe"))) newest=Math.Max(build,newest);
        }
        return newest;
    }
    internal static int ActiveClient(string game) {
        string path=Path.Combine(game,@"WoWSAutopilot\output\client-profile.json");
        if(!File.Exists(path)) return Channel.Build;
        try {
            if(new FileInfo(path).Length>8192) return 0;
            var json=new System.Web.Script.Serialization.JavaScriptSerializer {MaxJsonLength=8192};
            var row=json.Deserialize<Dictionary<string,object>>(File.ReadAllText(path,Encoding.UTF8));
            int id;
            return row!=null && (int)row["format"]==1 && Int32.TryParse((string)row["build"],out id)
                && id>=Channel.Build && ((string)row["proof"]).Length==64 ? id : 0;
        } catch(Exception) {return 0;}
    }
    internal static string Detect() {
        var candidates=new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        foreach(var p in Process.GetProcessesByName("WorldOfWarships64")) {
            try {
                var game=new FileInfo(p.MainModule.FileName).Directory.Parent.Parent.Parent.FullName;
                if(Client(game)>0) return game;
            } catch(Exception) { }
        }
        string saved=Path.Combine(Application.LocalUserAppDataPath,"game.txt");
        if(File.Exists(saved) && Client(File.ReadAllText(saved))>0) return File.ReadAllText(saved);
        foreach(var drive in DriveInfo.GetDrives()) {
            if(drive.DriveType!=DriveType.Fixed || !drive.IsReady) continue;
            foreach(var folder in new []{@"Games","",@"Program Files (x86)\Steam\steamapps\common",@"SteamLibrary\steamapps\common"})
            foreach(var name in new []{"World_of_Warships","World of Warships","World_of_Warships_ASIA","World_of_Warships_EU","World_of_Warships_NA"}) {
                var path=Path.Combine(drive.Name,folder,name);
                if(Client(path)>0) candidates.Add(path);
            }
        }
        if(candidates.Count==1) foreach(var path in candidates) return path;
        return "";
    }
    internal static string Installed(string game) {
        var path=Path.Combine(game,"WoWSAutopilot","version.txt");
        try {return File.Exists(path)?File.ReadAllText(path).Trim():"";}
        catch(UnauthorizedAccessException) {
            // Files from an elevated update can belong to Administrators only.
            throw new IOException("现有安装只有管理员能访问。请退出安装器，右键选择“以管理员身份运行”，再点一次“修复或迁移”。");
        }
    }
    // No elevated downloads, Python processes, HKCU writes or background services.
    // The UAC worker can only provision missing locations under this game.
    internal static bool Writable(string path) {
        while(!Directory.Exists(path)) {
            var parent=Directory.GetParent(path);
            if(parent==null) throw new DirectoryNotFoundException(path);
            path=parent.FullName;
        }
        try {
            string probe=Path.Combine(path,".wows-write-"+Guid.NewGuid().ToString("N"));
            using(new FileStream(probe,FileMode.CreateNew,FileAccess.Write,FileShare.None,1,FileOptions.DeleteOnClose)) {}
            return true;
        } catch(UnauthorizedAccessException) {return false;}
    }
    static string[] Locations(string game,int build) {
        return new []{Path.Combine(game,"WoWSAutopilot"),
                      Path.Combine(game,"bin",build.ToString(),"res_mods"),
                      Path.Combine(game,@"replays\WoWSAutopilot")};
    }
    static void CheckLocal(string path) {
        if(path.StartsWith(@"\\") || new DriveInfo(Path.GetPathRoot(path)).DriveType!=DriveType.Fixed)
            throw new IOException("提权安装仅支持本地固定磁盘。");
        for(var d=new DirectoryInfo(path); d!=null; d=d.Parent) {
            try {
                if((File.GetAttributes(d.FullName)&FileAttributes.ReparsePoint)!=0)
                    throw new IOException("提权安装不支持链接或联接目录。");
            } catch(DirectoryNotFoundException) {} catch(FileNotFoundException) {}
        }
    }
    internal static int Prepare(string[] argv) {
        if((argv.Length!=4 && argv.Length!=5) || argv[1]!="--prepare-folders") return 2;
        try {
            var identity=System.Security.Principal.WindowsIdentity.GetCurrent();
            if(!new System.Security.Principal.WindowsPrincipal(identity).IsInRole(
                    System.Security.Principal.WindowsBuiltInRole.Administrator) ||
                    identity.User.Value!=argv[3]) return 3;
            string game=Path.GetFullPath(argv[2]);
            CheckLocal(game);
            int build=Channel.Build;
            if((argv.Length==5 && !Int32.TryParse(argv[4],out build)) || build<Channel.Build ||
               Client(game)!=build || Process.GetProcessesByName("WorldOfWarships64").Length>0) return 4;
            var access=new System.Security.AccessControl.DirectorySecurity();
            access.AddAccessRule(new System.Security.AccessControl.FileSystemAccessRule(
                identity.User,System.Security.AccessControl.FileSystemRights.Modify,
                System.Security.AccessControl.InheritanceFlags.ContainerInherit |
                System.Security.AccessControl.InheritanceFlags.ObjectInherit,
                System.Security.AccessControl.PropagationFlags.None,
                System.Security.AccessControl.AccessControlType.Allow));
            foreach(string path in Locations(game,build)) {
                CheckLocal(path);
                if(Directory.Exists(path)) continue;
                Directory.CreateDirectory(Path.GetDirectoryName(path));
                Directory.CreateDirectory(path,access);
            }
            return 0;
        } catch(Exception) { return 5; }
    }
    internal static bool EnsureAccess(string game,Action<string,int> report,int build=0) {
        if(build!=0 && Client(game)!=build) throw new IOException("客户端已发生变化，请重新确认。");
        if(build==0) build=Channel.Build;
        string[] dirs=Locations(game,build);
        bool useContainer=!Writable(game);
        if(!Array.TrueForAll(dirs,Writable)) {
            foreach(string path in dirs) {
                CheckLocal(path);
                if(Directory.Exists(path) && !Writable(path))
                    throw new IOException("现有目录不可写。若曾以管理员身份安装，请右键安装器并以管理员身份运行一次。否则请检查权限 "+path);
            }
            var identity=System.Security.Principal.WindowsIdentity.GetCurrent();
            if(!new System.Security.Principal.WindowsPrincipal(identity).IsInRole(
                    System.Security.Principal.WindowsBuiltInRole.Administrator)) {
                report("目录不可写，正在申请权限创建安装目录",81);
                var start=new ProcessStartInfo(Application.ExecutablePath,
                    "--prepare-folders \""+game+"\" "+identity.User.Value+" "+build);
                start.UseShellExecute=true;
                start.Verb="runas";
                start.WorkingDirectory=Environment.SystemDirectory;
                try {
                    using(var proc=Process.Start(start)) {
                        proc.WaitForExit();
                        if(proc.ExitCode!=0) throw new IOException("创建安装目录失败，请使用当前账户确认权限，或将游戏移至可写目录。");
                    }
                } catch(System.ComponentModel.Win32Exception ex) {
                    if(ex.NativeErrorCode!=1223) throw;
                    throw new IOException("已取消管理员授权，未替换安装文件。");
                }
            }
            if(!Array.TrueForAll(dirs,Writable))
                throw new IOException("现有目录仍不可写。请将游戏移至当前用户可写的目录。");
        }
        // A worker may also have provisioned an empty product directory
        // while only the mods or replay path was protected.
        return useContainer || (Directory.Exists(dirs[0]) && Directory.GetFileSystemEntries(dirs[0]).Length==0);
    }
    // The last line can be a generic CalledProcessError from the outer installer.
    // Preserve the first concrete cause, including diagnostics from older bundles.
    internal static string InstallationError(string error) {
        string detail=null;
        foreach(string line in error.Split(new[]{'\r','\n'},StringSplitOptions.RemoveEmptyEntries)) {
            if(line.StartsWith("CLIENT_CHECK_ERROR ",StringComparison.Ordinal))
                return line.Substring(19);
            if(line.StartsWith("MigrationCancelled: ",StringComparison.Ordinal))
                throw new OperationCanceledException(line.Substring("MigrationCancelled: ".Length));
            if(line.StartsWith("StartupConflict: ",StringComparison.Ordinal))
                return line.Substring("StartupConflict: ".Length);
            if(line.StartsWith("RuntimeError: Disable the previous WoWS Autopilot installation first",StringComparison.Ordinal))
                return @"旧安装包检测到另一条登录启动命令。请使用修订版安装器，或从原目录运行 WoWSAutopilot\Disable.cmd，注销后重试。";
            if(line.StartsWith("RuntimeError: Close the running task",StringComparison.Ordinal))
                return "旧版值守仍有任务，请先停止任务并退出游戏，再重试。";
            if(line.StartsWith("RuntimeError: The current service is still running",StringComparison.Ordinal))
                return "旧版值守尚未退出。请先停止任务，必要时注销后重试。";
            if(line.StartsWith("RuntimeError: Service failed to report ready",StringComparison.Ordinal))
                return @"值守服务未能启动。请检查游戏目录下的 WoWSAutopilot\output\portable-service.log。";
            if(line.StartsWith("ValueError: Game location exceeds",StringComparison.Ordinal))
                return "登录命令超过 Windows 的路径长度限制。请选择较短的游戏目录。";
            if(detail==null && !Char.IsWhiteSpace(line[0]) &&
               (line.Contains("Error: ") || line.Contains("Exception: "))) detail=line;
        }
        if(detail==null) return "安装进程异常退出，请查看安装日志。";
        return "安装失败，"+(detail.Length>360 ? detail.Substring(0,360)+"…" : detail);
    }

    internal static bool BundledServiceMatches(string root) {
        // A failed install may have copied version.txt before registration.
        // Let an offline hotfix replace an older helper with the same version.
        string script=Path.Combine(root,"portable_service.py");
        if(!File.Exists(script))return false;
        using(var bundle=Channel.Resource("bundle")) {
            if(bundle==null)return true;
            using(var zip=new ZipArchive(bundle,ZipArchiveMode.Read)) {
                var entry=zip.GetEntry("WoWSAutopilot/portable_service.py");
                if(entry==null || entry.Length!=new FileInfo(script).Length)return false;
                using(var remote=entry.Open())
                using(var local=File.OpenRead(script))
                using(var hash=System.Security.Cryptography.SHA256.Create())
                    return Convert.ToBase64String(hash.ComputeHash(remote))==Convert.ToBase64String(hash.ComputeHash(local));
            }
        }
    }

    static void Run(string root,string args,int build,Action<string,int> report,bool inside=false) {
        var start=new ProcessStartInfo(Path.Combine(root,@".venv-runtime\Scripts\python.exe"),"-B portable_service.py "+args);
        start.WorkingDirectory=root;
        start.UseShellExecute=false;
        start.CreateNoWindow=true;
        start.RedirectStandardOutput=true;
        start.RedirectStandardError=true;
        start.EnvironmentVariables["PYTHONUTF8"]="1";
        start.EnvironmentVariables["WOWS_INSTALL_INSIDE"]=inside?"1":"0";
        start.EnvironmentVariables["WOWS_CONFIRMED_MIGRATION"]=build.ToString();
        start.StandardErrorEncoding=Encoding.UTF8;
        start.StandardOutputEncoding=Encoding.UTF8;
        using(var process=Process.Start(start)) {
            int progress=83;
            process.OutputDataReceived+=(sender,e)=>{
                if(e.Data!=null && e.Data.StartsWith("CLIENT_CHECK ",StringComparison.Ordinal))
                    report(e.Data.Substring(13),Math.Min(97,progress+=2));
            };
            process.BeginOutputReadLine();
            string error=process.StandardError.ReadToEnd();
            process.WaitForExit();
            if(process.ExitCode!=0) {
                string log=Path.Combine(Application.LocalUserAppDataPath,"install.log");
                File.WriteAllText(log,error);
                throw new IOException(InstallationError(error)+"\n日志位置  "+log);
            }
        }
    }
    internal static void Unpack(Stream source,string folder,Action<int> advance) {
        using(var zip=new ZipArchive(source,ZipArchiveMode.Read)) {
            int i=0, previous=-1;
            long total=0;
            foreach(var item in zip.Entries) {
                string file=Path.GetFullPath(Path.Combine(folder,item.FullName));
                if(!file.StartsWith(folder+Path.DirectorySeparatorChar,StringComparison.OrdinalIgnoreCase) ||
                   item.FullName.Contains(":") || (total+=item.Length)>4294967296L) throw new IOException("安装包目录异常");
                Directory.CreateDirectory(Path.GetDirectoryName(file));
                item.ExtractToFile(file,false);
                int pct=++i*100/zip.Entries.Count;
                if(previous!=pct) advance(previous=pct);
            }
        }
    }
    internal static string Apply(string game,string mode,Action<string,int> report,int approved=0) {
        game=Path.GetFullPath(game);
        int build=Client(game);
        if(build<=0) throw new IOException("请选择包含 bin 文件夹的游戏根目录。");
        string root=Path.Combine(game,"WoWSAutopilot");
        string current=Installed(game);
        string version=Channel.VersionText;
        Channel.Entry cloud=null;
        bool repair=mode=="repair";
        bool onlineOnly=Array.IndexOf(typeof(Channel).Assembly.GetManifestResourceNames(),"bundle")<0;
        if(build<Channel.Build) throw new IOException("客户端早于当前版本的校准基线。");
        if(approved!=0 && build!=approved) throw new IOException("客户端已发生变化，请重新确认。");
        if(build>Channel.Build && build!=approved && build!=ActiveClient(game))
            throw new OperationCanceledException("请先确认客户端迁移。");
        bool prepared=File.Exists(Path.Combine(root,@"assets\fleet\local-contact.json"));
        bool localRepair=repair && build>Channel.Build && prepared && current==version && BundledServiceMatches(root);
        if(mode=="update" || onlineOnly && !localRepair) {
            report("正在读取 OneDrive 签名清单",5);
            cloud=Channel.Latest();
            version=cloud.version;
            if(cloud.build>build) throw new IOException("完整包需要更新的游戏客户端 "+cloud.build+"。");
            if(mode=="update" && current!="" && new Version(current)>=new Version(version)
               && (build==Channel.Build || prepared && ActiveClient(game)==build))
                return "已是最新版本  "+current;
            if(!onlineOnly && version==Channel.VersionText && mode!="update") cloud=null;
        }
        if(Process.GetProcessesByName("WorldOfWarships64").Length>0)
            throw new IOException("请先退出游戏，再继续安装或迁移。");
        if(current!="" && new Version(current)>new Version(version)) throw new IOException("已安装更新版本，请使用检查更新。");
        if(localRepair || !repair && current==version && BundledServiceMatches(root) &&
            (build==Channel.Build || prepared)) {
            report("正在校验本体并合并港口组件",65);
            EnsureAccess(game,report,build);
            Run(root,"repair",build,report);
        } else {
            string tmp=Path.Combine(Path.GetTempPath(),"WoWS-"+Guid.NewGuid().ToString("N"));
            Directory.CreateDirectory(tmp);
            try {
                string path=Path.Combine(tmp,"release.zip");
                var delta=mode=="update"?Delta.Select(cloud,current):null;
                string stage=Path.Combine(tmp,"stage");
                bool restored=false;
                if(delta!=null) {
                    string patch=Path.Combine(tmp,"delta.zip");
                    string size=(delta.bytes/1048576.0).ToString("0.00")+" MiB";
                    Channel.Download(delta,patch,p=>report("正在下载增量包  "+size+"  "+p+"%",5+p/3));
                    restored=Delta.Restore(patch,game,stage,version,p=>report("正在复用并校验本地文件  "+p+"%",40+p*4/10));
                }
                if(!restored) {
                    stage=Path.Combine(tmp,"full");
                    string label=delta==null?"正在下载完整包  ":"本地文件缺失或已变更，正在下载完整包  ";
                    if(cloud!=null) Channel.Download(cloud,path,p=>report(label+p+"%",5+p/2));
                    using(Stream input=cloud==null?Channel.Resource("bundle"):File.OpenRead(path))
                        Unpack(input,stage,p=>report("正在展开安装文件  "+p+"%",55+p/4));
                    if(Installed(stage)!=version) throw new IOException("完整包版本不一致");
                }
                if(build>Channel.Build && !File.Exists(Path.Combine(stage,@"WoWSAutopilot\assets\fleet\local-contact.json")))
                    throw new IOException("安装包不支持本地版本检查，请更新启动器。");
                bool inside=EnsureAccess(game,report,build);
                report("正在注册模组、启动沙盘和自动任务",83);
                Run(Path.Combine(stage,"WoWSAutopilot"),"install \""+game+"\"",build,report,inside);
            } finally {
                try {Directory.Delete(tmp,true);} catch(IOException) { }
            }
        }
        if(build>Channel.Build && ActiveClient(game)!=build)
            throw new IOException("新客户端未通过本地资料检查，未启用本次迁移。");
        File.WriteAllText(Path.Combine(Application.LocalUserAppDataPath,"game.txt"),game);
        return (repair?"已完成组件迁移与校验":"安装完成")+"   ·   开启游戏，在港口点击「自动任务」";
    }
}
