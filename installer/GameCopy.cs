using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Threading;
using System.Threading.Tasks;

// A fixed file list gives the space check and the progress counter the same denominator.
public sealed class GameCopy {
    readonly string source;
    readonly List<FileInfo> files = new List<FileInfo>();
    public long Bytes {get; private set;}
    public int Count {get {return files.Count;}}
    static readonly HashSet<string> Omit = new HashSet<string>(StringComparer.OrdinalIgnoreCase) {
        "res_mods","logs","crashes","replays","screenshots","screenshot","Reports","updates",
        "preferences.xml","user_preferences.xml","mods_preferences.xml","WoWSAutopilot"
    };

    static void CheckLocal(string path) {
        if ((File.GetAttributes(path)&FileAttributes.ReparsePoint)!=0)
            throw new IOException("请使用本地实际目录，路径包含链接  "+path);
    }
    public GameCopy(string game,int build) {
        source=Path.GetFullPath(game).TrimEnd('\\')+"\\";
        CheckLocal(source);
        CheckLocal(Path.Combine(source,"bin"));
        if(Setup.Client(source)!=build) throw new IOException("请选择与安装器适配的最新游戏目录。");
        foreach(string file in Directory.GetFiles(source)) {
            string name=Path.GetFileName(file);
            if(name.EndsWith(".dll",StringComparison.OrdinalIgnoreCase) ||
                new[]{"WorldOfWarships.exe","wgc_api.exe","app_type.xml","bfk.bin","game_info.xml"}.Contains(name))
                Include(file);
        }
        foreach(string dir in new[]{"res_packages","game_metadata","lib","WGCheck","bin\\"+build})
            if(Directory.Exists(Path.Combine(source,dir))) Scan(Path.Combine(source,dir));
        if(!files.Any(f=>f.DirectoryName.Equals(Path.Combine(source,"res_packages"),StringComparison.OrdinalIgnoreCase)))
            throw new IOException("游戏资源包缺失，请先在启动器中检查并修复游戏。");
        files.Sort((a,b)=>b.Length.CompareTo(a.Length));
    }
    void Include(string path) {
        CheckLocal(path);
        var f=new FileInfo(path);
        files.Add(f);
        Bytes+=f.Length;
    }
    void Scan(string dir) {
        CheckLocal(dir);
        foreach(string file in Directory.GetFiles(dir))
            if(!Omit.Contains(Path.GetFileName(file))) Include(file);
        foreach(string child in Directory.GetDirectories(dir))
            if(!Omit.Contains(Path.GetFileName(child))) Scan(child);
    }

    public void Transfer(string destination,Action<string,int> report) {
        if(Directory.Exists(destination) || File.Exists(destination))
            throw new IOException("来宾游戏目录已存在。");
        long copied=0,lastUpdate=0;
        var timer=Stopwatch.StartNew();
        var sync=new object();
        Parallel.ForEach(files,new ParallelOptions {MaxDegreeOfParallelism=3},file=>{
            string path=Path.Combine(destination,file.FullName.Substring(source.Length));
            Directory.CreateDirectory(Path.GetDirectoryName(path));
            CheckLocal(file.FullName);
            using(var input=new FileStream(file.FullName,FileMode.Open,FileAccess.Read,FileShare.Read,65536,FileOptions.SequentialScan))
            using(var output=new FileStream(path,FileMode.CreateNew,FileAccess.Write,FileShare.None,65536,FileOptions.SequentialScan)) {
                if(input.Length!=file.Length || File.GetLastWriteTimeUtc(file.FullName)!=file.LastWriteTimeUtc)
                    throw new IOException("客户端文件已变化，请等更新完成后重试。");
                var buffer=new byte[file.Length>=4194304?4194304:65536];
                int n;
                while((n=input.Read(buffer,0,buffer.Length))!=0) {
                    output.Write(buffer,0,n);
                    long done=Interlocked.Add(ref copied,n);
                    if(timer.ElapsedMilliseconds-Interlocked.Read(ref lastUpdate)<500) continue;
                    lock(sync) {
                        if(timer.ElapsedMilliseconds-lastUpdate<500) continue;
                        lastUpdate=timer.ElapsedMilliseconds;
                        double mib=done/1048576.0;
                        report(String.Format("正在复制游戏   {0:F1} / {1:F1} GiB     平均 {2:F0} MiB/s     剩余 {3:F1} GiB",
                            mib/1024,Bytes/1073741824.0,mib/timer.Elapsed.TotalSeconds,(Bytes-done)/1073741824.0),
                            40+(int)(done*43/Bytes));
                    }
                }
                if(output.Length!=file.Length) throw new IOException("游戏文件写入不完整。");
            }
        });
        if(copied!=Bytes) throw new IOException("游戏文件总量校验失败。");
        report("游戏复制完成，共 "+Count+" 个文件",83);
    }
}
