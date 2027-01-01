using System;
using System.IO;
using System.Drawing;
using System.Diagnostics;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Forms;

internal class MainWindow : Form {
    readonly Color navy=Color.FromArgb(15,36,56), teal=Color.FromArgb(0,111,109);
    TextBox location;
    ComboBox entry;
    Label detail, status;
    ProgressBar progress;
    Button install,update,repair,browse,board,replay,tasks;
    bool busy;

    Label Caption(Control parent,string text,int x,int y,int w,int h,float size,Color color,bool bold=false) {
        var label=new Label {Text=text,Bounds=new Rectangle(x,y,w,h),ForeColor=color,
            Font=new Font("Microsoft YaHei UI",size,bold?FontStyle.Bold:FontStyle.Regular),
            TextAlign=ContentAlignment.MiddleLeft,AutoEllipsis=true,UseMnemonic=false};
        parent.Controls.Add(label);
        return label;
    }
    Button ActionButton(string text,int x,int y,int w,int h,Action action,bool primary=false) {
        var b=new Button {Text=text,Bounds=new Rectangle(x,y,w,h),BackColor=primary?teal:Color.White,
            ForeColor=primary?Color.White:navy,FlatStyle=FlatStyle.Flat,Cursor=Cursors.Hand,
            Font=new Font("Microsoft YaHei UI",10,primary?FontStyle.Bold:FontStyle.Regular)};
        b.FlatAppearance.BorderColor=primary?teal:Color.FromArgb(195,211,218);
        b.Click+=(s,e)=>action();
        Controls.Add(b);
        return b;
    }
    public MainWindow() {
        Text="WoWS Autopilot   ·   安装与更新";
        BackColor=Color.FromArgb(244,248,250);
        ClientSize=new Size(690,470);
        StartPosition=FormStartPosition.CenterScreen;
        FormBorderStyle=FormBorderStyle.FixedSingle;
        MaximizeBox=false;
        AutoScaleDimensions=new SizeF(96,96);
        AutoScaleMode=AutoScaleMode.Dpi;
        var top=new Panel {Bounds=new Rectangle(0,0,690,107),BackColor=navy};
        Controls.Add(top);
        Caption(top,"WoWS Autopilot",32,12,440,51,22,Color.White,true);
        Caption(top,"战舰世界    /    安装与更新",35,62,420,28,10,Color.FromArgb(165,202,213));
        Caption(top,"v"+Channel.VersionText,580,30,85,34,11,Color.FromArgb(114,226,209),true);
        Caption(this,"游戏安装目录",34,122,210,32,11,navy,true);
        Caption(this,"任务入口",374,122,90,32,10,navy);
        entry=new ComboBox {Bounds=new Rectangle(462,123,193,30),DropDownStyle=ComboBoxStyle.DropDownList,
            Font=new Font("Microsoft YaHei UI",10)};
        entry.Items.AddRange(new object[]{"沿用设置（默认局内）","游戏内控制","局外控制"});
        entry.SelectedIndex=0;
        Controls.Add(entry);
        location=new TextBox {Bounds=new Rectangle(36,164,515,31),Font=new Font("Segoe UI",12)};
        Controls.Add(location);
        location.TextChanged+=(s,e)=>RefreshInfo();
        browse=ActionButton("选择目录…",563,161,94,34,Choose);
        detail=Caption(this,"正在查找游戏…",35,197,622,30,9,teal);
        install=ActionButton("一键安装",35,243,201,48,()=>Apply("install"),true);
        update=ActionButton("检查更新",246,243,201,48,()=>Apply("update"));
        repair=ActionButton("修复或迁移",457,243,200,48,()=>Apply("repair"));
        progress=new ProgressBar {Bounds=new Rectangle(36,317,620,7)};
        Controls.Add(progress);
        status=Caption(this,"首次安装将启用当前用户的登录值守。使用港口界面模组时建议选局外控制。",35,329,625,47,9.5f,navy);
        board=ActionButton("打开沙盘",35,398,135,37,()=>Process.Start("http://127.0.0.1:8766/"));
        replay=ActionButton("回放文件夹",181,398,135,37,OpenReplays);
        tasks=ActionButton("任务控制",327,398,135,37,OpenTasks);
        Caption(this,"Microsoft OneDrive",494,398,164,37,9,Color.SlateGray);
        Shown+=async (s,e)=>{
            try {
                string[] args=Environment.GetCommandLineArgs();
                string path=args.Length==2 && Setup.Client(args[1])>0 ? args[1] : await Task.Run(()=>Setup.Detect());
                if(location.Text=="") location.Text=path;
                RefreshInfo();
            } catch(Exception) {detail.Text="请手动选择游戏目录";}
        };
        FormClosing+=(s,e)=>{if(busy)e.Cancel=true;};
    }
    void RefreshInfo() {
        try {
            string game=location.Text.Trim();
            int version=Setup.Client(game);
            string local=Setup.Installed(game);
            detail.Text=version==0?"请选择包含 bin 的游戏目录":"客户端  "+version+"     ·     "+(local==""?"尚未安装":"已安装  v"+local);
            repair.Enabled=!busy && version>0;
            replay.Enabled=version>0;
            tasks.Enabled=!busy && version>0 && version==Setup.ActiveClient(game) && local!="";
            install.Enabled=!busy && version>0;
            update.Enabled=!busy && version>0;
        } catch(Exception) {tasks.Enabled=false;detail.Text="请检查目录权限和路径";}
    }
    void Choose() {
        using(var picker=new FolderBrowserDialog {Description="选择游戏根目录",ShowNewFolderButton=false}) {
            if(picker.ShowDialog()==DialogResult.OK) location.Text=picker.SelectedPath;
        }
    }
    void OpenTasks() {
        try {
            using(var dialog=new TaskPanel(Path.GetFullPath(location.Text.Trim()))) dialog.ShowDialog(this);
        } catch(Exception ex) { MessageBox.Show(this,ex.Message,"任务控制"); }
    }
    void OpenReplays() {
        var folder=Path.Combine(location.Text.Trim(),@"replays\WoWSAutopilot");
        if(Directory.Exists(folder)) Process.Start("explorer.exe","\""+folder+"\"");
        else status.Text="首场对局封存后将自动创建回放文件夹。";
    }
    async void Apply(string mode) {
        if(busy) return;
        busy=true;
        entry.Enabled=false;
        location.ReadOnly=true;
        browse.Enabled=false;
        RefreshInfo();
        progress.Value=1;
        string game=location.Text.Trim().TrimEnd('\\','/');
        string requested=entry.SelectedIndex==2?"external":entry.SelectedIndex==1?"internal":null;
        try {
            int target=Setup.Client(game), prior=Setup.ActiveClient(game);
            if(target>Channel.Build && target!=prior) {
                string source=(prior>0?prior:Channel.Build).ToString();
                string prompt="从客户端 "+source+" 迁移到 "+target+"？\n\n"+
                    "将检查本机的舰船、地图、按键和装备参数，并生成缺少的资料。首次检查可能需要几分钟。"+
                    "检查通过后才启用新版本，原有值守船池不变。";
                if(MessageBox.Show(this,prompt,"确认客户端迁移",MessageBoxButtons.YesNo,
                    MessageBoxIcon.Question,MessageBoxDefaultButton.Button2)!=DialogResult.Yes)
                    throw new OperationCanceledException("已取消迁移，原版本未变更。");
            }
            Environment.SetEnvironmentVariable("WOWS_INSTALL_TASK_PANEL",requested);
            status.Text=await Task.Run(()=>Setup.Apply(game,mode,(label,pct)=>BeginInvoke(
                new Action(()=>{status.Text=label;progress.Value=pct;})),target));
            if(TaskPanel.IsExternal(game))status.Text="当前使用局外控制。打开游戏后使用下方「任务控制」。";
            progress.Value=100;
        } catch(OperationCanceledException ex) {
            progress.Value=0;
            status.Text=ex.Message;
        } catch(Exception ex) {
            progress.Value=0;
            status.Text="操作未完成，请按提示处理后重试。";
            MessageBox.Show(this,ex.Message,"WoWS Autopilot",MessageBoxButtons.OK,MessageBoxIcon.Warning);
        } finally {
            Environment.SetEnvironmentVariable("WOWS_INSTALL_TASK_PANEL",null);
            entry.Enabled=true;
            busy=false;
            location.ReadOnly=false;
            browse.Enabled=true;
            RefreshInfo();
        }
    }
    [STAThread]
    static void Main() {
        var argv=Environment.GetCommandLineArgs();
        if(argv.Length>1 && argv[1]=="--prepare-folders") {
            Environment.ExitCode=Setup.Prepare(argv);
            return;
        }
        using(var single=new Mutex(false,@"Local\WoWSAutopilotDeployment")) {
            try {if(!single.WaitOne(0)) return;} catch(AbandonedMutexException) {}
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            Application.Run(new MainWindow());
        }
    }
}
