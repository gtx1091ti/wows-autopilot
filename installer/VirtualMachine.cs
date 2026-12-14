using System;
using System.IO;
using System.Linq;
using System.Text;
using System.Diagnostics;
using System.Drawing;
using System.Management;
using System.Management.Automation;
using System.Security.Principal;
using System.Text.RegularExpressions;
using System.Threading.Tasks;
using System.Windows.Forms;

internal sealed class VirtualMachine : Form {
    readonly TextBox game,iso,parent,center,name;
    readonly Label info;
    readonly ProgressBar bar;
    readonly Button go;
    bool busy;
    static readonly Color Ink=Color.FromArgb(15,36,56);
    static readonly Color Sea=Color.FromArgb(0,111,109);
    static readonly string VmConnect=Path.Combine(Environment.SystemDirectory,"vmconnect.exe");

    internal static bool Admin() {
        return new WindowsPrincipal(WindowsIdentity.GetCurrent()).IsInRole(WindowsBuiltInRole.Administrator);
    }

    TextBox Field(string label,int y,string value,string filter) {
        Controls.Add(new Label {Text=label,Bounds=new Rectangle(28,y,126,32),TextAlign=ContentAlignment.MiddleLeft});
        var box=new TextBox {Text=value,Bounds=new Rectangle(155,y+3,435,29)};
        Controls.Add(box);
        if(filter!=null) {
            var choose=new Button {Text="浏览…",Bounds=new Rectangle(601,y,88,32),FlatStyle=FlatStyle.Flat,BackColor=Color.White};
            choose.Click+=(s,e)=>{
                if(filter=="") {
                    using(var pick=new FolderBrowserDialog {Description=label,SelectedPath=box.Text})
                        if(pick.ShowDialog(this)==DialogResult.OK) box.Text=pick.SelectedPath;
                } else {
                    using(var pick=new OpenFileDialog {Filter=filter})
                        if(pick.ShowDialog(this)==DialogResult.OK) box.Text=pick.FileName;
                }
            };
            Controls.Add(choose);
        }
        return box;
    }

    internal VirtualMachine(string selected) {
        Text="WoWS Autopilot   ·   Hyper-V 虚拟机";
        ClientSize=new Size(720,531);
        StartPosition=FormStartPosition.CenterScreen;
        FormBorderStyle=FormBorderStyle.FixedDialog;
        MaximizeBox=false;
        BackColor=Color.FromArgb(244,248,250);
        ForeColor=Ink;
        Font=new Font("Microsoft YaHei UI",10);
        AutoScaleDimensions=new SizeF(96,96);
        AutoScaleMode=AutoScaleMode.Dpi;
        Controls.Add(new Label {Text="    创建独立的游戏虚拟机",Font=new Font(Font.FontFamily,16,FontStyle.Bold),
            Bounds=new Rectangle(0,0,720,68),BackColor=Ink,ForeColor=Color.White,TextAlign=ContentAlignment.MiddleLeft});
        game=Field("宿主游戏目录",88,selected,"");
        iso=Field("Windows 11 ISO",132,"","Windows 11 Pro x64|*.iso");
        parent=Field("虚拟机存放目录",176,Environment.GetFolderPath(Environment.SpecialFolder.MyDocuments),"");
        name=Field("新虚拟机名称",220,"WoWS-Play",null);
        center=Field("WGC 安装包",264,"","Wargaming Game Center|*.exe");
        Controls.Add(new Label {Text="启动器安装包可选。需要已启用的 Hyper-V、可分区的 NVIDIA 显卡和 Windows 11 Pro x64 镜像。",
            Bounds=new Rectangle(30,311,660,48),ForeColor=Sea});
        bar=new ProgressBar {Bounds=new Rectangle(30,369,660,8)};
        Controls.Add(bar);
        info=new Label {Text="检查通过后会显示资源用量，确认后才创建。首次进入虚拟机时需完成 Windows 设置和游戏登录。",
            Bounds=new Rectangle(30,391,660,55)};
        Controls.Add(info);
        go=new Button {Text="检查环境并继续",Bounds=new Rectangle(476,455,214,48),
            FlatStyle=FlatStyle.Flat,BackColor=Sea,ForeColor=Color.White};
        go.Click+=async (s,e)=>await BeginSetup();
        Controls.Add(go);
        FormClosing+=(s,e)=>{if(busy)e.Cancel=true;};
    }

    static void ValidatePath(string path) {
        if(!Regex.IsMatch(path,@"^[A-Za-z]:\\") || path.IndexOfAny(new[]{'*','?','[',']'})>=0 ||
            new DriveInfo(Path.GetPathRoot(path)).DriveType!=DriveType.Fixed)
            throw new IOException("请选择本地固定磁盘中的文件或目录。");
        for(string p=Path.GetFullPath(path); p!=null; p=Path.GetDirectoryName(p))
            if((File.GetAttributes(p)&FileAttributes.ReparsePoint)!=0)
                throw new IOException("请选择实际路径，避免目录链接或云端占位文件。");
    }

    internal static GameCopy Inspect(string source,string image,string storage,string machine,string launcher) {
        if(!Regex.IsMatch(machine,@"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,39}$") ||
           Regex.IsMatch(machine,@"^(CON|PRN|AUX|NUL|COM[0-9]|LPT[0-9])$",RegexOptions.IgnoreCase))
            throw new IOException("虚拟机名称请使用英文、数字、下划线和短横线。");
        if(!Directory.Exists(storage)||!Directory.Exists(source)||!File.Exists(image)||
            !image.EndsWith(".iso",StringComparison.OrdinalIgnoreCase))
            throw new IOException("请先选择游戏目录、Windows ISO 和存放目录。");
        ValidatePath(source);ValidatePath(storage);ValidatePath(image);
        if(launcher!="") {
            if(!File.Exists(launcher)||!launcher.EndsWith(".exe",StringComparison.OrdinalIgnoreCase))
                throw new IOException("请检查 WGC 安装包路径。");
            ValidatePath(launcher);
        }
        string target=Path.GetFullPath(Path.Combine(storage,machine));
        if(Directory.Exists(target)||File.Exists(target)||target.StartsWith(Path.GetFullPath(source).TrimEnd('\\')+"\\",StringComparison.OrdinalIgnoreCase))
            throw new IOException("请选择游戏目录之外的新位置，同名目录将被保留。");
        if(!File.Exists(VmConnect)) throw new IOException("请在 Windows 功能中启用 Hyper-V 和管理工具，重启后继续。");
        GameCopy plan=new GameCopy(source,Channel.Build);
        long free=new DriveInfo(Path.GetPathRoot(storage)).AvailableFreeSpace;
        if(free<plan.Bytes+60L*1073741824) throw new IOException("空间不足，建议至少预留 "+(60+Math.Ceiling(plan.Bytes/1073741824.0))+" GiB。");
        return plan;
    }

    async Task BeginSetup() {
        busy=true;
        foreach(Control c in Controls) if(c is Button || c is TextBox) c.Enabled=false;
        bool completed=false;
        string source=game.Text.Trim(), image=iso.Text.Trim(), storage=parent.Text.Trim(),
            machine=name.Text.Trim(), launcher=center.Text.Trim();
        try {
            info.Text="正在核对目录、资源包与可用空间…";
            bar.Value=1;
            var plan=await Task.Run(()=>Inspect(source,image,storage,machine,launcher));
            int cores=Math.Min(Environment.ProcessorCount/2,8);
            int memory=0;
            using(var query=new ManagementObjectSearcher("SELECT FreePhysicalMemory FROM Win32_OperatingSystem"))
                foreach(var row in query.Get()) memory=Math.Min(24,(int)(Convert.ToUInt64(row["FreePhysicalMemory"])/1048576)-6);
            if(cores<4 || memory<12) throw new IOException("请至少准备 8 个逻辑处理器和 18 GiB 空闲内存。");
            string summary=String.Format("新虚拟机  {0}\n目录  {1}\n\n{2} 核  ·  {3} GiB 内存  ·  NVIDIA 分区 50%  ·  1080p\n动态磁盘上限 {4} GiB，复制游戏 {5:F1} GiB。\n\n将展开 Windows 11 专业版，复制显卡驱动、游戏和求解器，并启动虚拟机。首次登录后自动启用来宾机值守。是否继续？",
                machine,Path.Combine(storage,machine),cores,memory,Math.Max(320,Math.Ceiling(plan.Bytes/1073741824.0+100)),plan.Bytes/1073741824.0);
            if(MessageBox.Show(this,summary,"确认创建",MessageBoxButtons.OKCancel,MessageBoxIcon.Question)!=DialogResult.OK) {
                info.Text="已取消，仍可调整配置。";bar.Value=0;return;
            }
            Action<string,int> report=(text,n)=>BeginInvoke(new Action(()=>{info.Text=text;bar.Value=n;}));
            await Task.Run(()=>Deploy(plan,image,storage,machine,launcher,memory,cores,report));
            completed=true;
            info.Text="已启动。请在连接窗口完成 Windows 设置，随后按来宾桌面提示登录 WGC 并定位游戏。";
            Process.Start(VmConnect,"localhost "+machine);
        } catch(Exception ex) {
            info.Text=ex.GetBaseException().Message;
            MessageBox.Show(this,info.Text,"虚拟机部署",MessageBoxButtons.OK,MessageBoxIcon.Warning);
        } finally {
            busy=false;
            foreach(Control c in Controls) if(c is Button || c is TextBox) c.Enabled=true;
            go.Enabled=!completed;
        }
    }

    static void Deploy(GameCopy plan,string iso,string storage,string name,string center,int memory,int cores,Action<string,int> progress) {
        if(!Admin()) throw new UnauthorizedAccessException("需要管理员权限创建 Hyper-V 虚拟机。");
        using(var reader=new StreamReader(Channel.Resource("provision")))
        using(var ps=PowerShell.Create()) {
            ps.AddScript(reader.ReadToEnd()).AddParameter("Iso",iso).AddParameter("Parent",storage)
                .AddParameter("Name",name).AddParameter("Plan",plan).AddParameter("MemoryGB",memory)
                .AddParameter("Cores",cores).AddParameter("Center",center).AddParameter("Installer",Application.ExecutablePath)
                .AddParameter("Report",progress).AddParameter("StageGuest",new Action<string>(StageGuest));
            ps.Invoke();
            if(ps.HadErrors) throw new IOException(ps.Streams.Error[0].ToString());
        }
    }

    internal static void StageGuest(string volume) {
        string desktop=Path.Combine(volume,@"Users\Public\Desktop");
        Directory.CreateDirectory(desktop);
        string games=Path.Combine(volume,@"Games\World_of_Warships");
        string temp=Path.Combine(games,"WoWS-Install");
        using(var archive=Channel.Resource("bundle")) Setup.Unpack(archive,temp,p=>{});
        Directory.Move(Path.Combine(temp,"WoWSAutopilot"),Path.Combine(games,"WoWSAutopilot"));
        File.Delete(Path.Combine(temp,"Install.cmd"));
        Directory.Delete(temp);
        const string boot=@"@echo off
cd /d C:\Games\World_of_Warships\WoWSAutopilot || exit /b 1
.venv-runtime\Scripts\python.exe -B portable_service.py enable
if errorlevel 1 (pause & exit /b 1)
echo Open Wargaming Game Center and locate C:\Games\World_of_Warships
if exist ""%PUBLIC%\Desktop\Wargaming-Game-Center.exe"" (start """" ""%PUBLIC%\Desktop\Wargaming-Game-Center.exe"") else (start """" https://wargaming.net/wgc/)
pause
";
        File.WriteAllText(Path.Combine(desktop,"Finish-WoWS.cmd"),boot.Replace("\r\n","\n").Replace("\n","\r\n"),Encoding.ASCII);
        string panther=Path.Combine(volume,@"Windows\Panther");
        Directory.CreateDirectory(panther);
        using(var output=new FileStream(Path.Combine(panther,"unattend.xml"),FileMode.CreateNew))
        using(var answer=Channel.Resource("firstLogin")) answer.CopyTo(output);
    }
}
