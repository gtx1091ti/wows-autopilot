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
    Label detail, status;
    ProgressBar progress;
    Button install,update,repair,browse,board,replay;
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
        Caption(this,"游戏安装目录",34,122,330,32,11,navy,true);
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
        status=Caption(this,"首次安装将启用当前用户的登录值守，完成后可直接在港口开启任务。",35,329,625,47,9.5f,navy);
        board=ActionButton("打开沙盘",35,398,135,37,()=>Process.Start("http://127.0.0.1:8766/"));
        replay=ActionButton("回放文件夹",181,398,135,37,OpenReplays);
        Caption(this,"更新来源    Microsoft OneDrive",439,398,222,37,9,Color.SlateGray);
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
            install.Enabled=!busy && version>0;
            update.Enabled=!busy && version>0;
        } catch(Exception) {detail.Text="请检查目录权限和路径";}
    }
    void Choose() {
        using(var picker=new FolderBrowserDialog {Description="选择游戏根目录",ShowNewFolderButton=false}) {
            if(picker.ShowDialog()==DialogResult.OK) location.Text=picker.SelectedPath;
        }
    }
    void OpenReplays() {
        var folder=Path.Combine(location.Text.Trim(),@"replays\WoWSAutopilot");
        if(Directory.Exists(folder)) Process.Start("explorer.exe","\""+folder+"\"");
        else status.Text="首场对局封存后将自动创建回放文件夹。";
    }
    async void Apply(string mode) {
        if(busy) return;
        busy=true;
        location.ReadOnly=true;
        browse.Enabled=false;
        RefreshInfo();
        progress.Value=1;
        string game=location.Text.Trim().TrimEnd('\\','/');
        try {
            status.Text=await Task.Run(()=>Setup.Apply(game,mode,(label,pct)=>BeginInvoke(
                new Action(()=>{status.Text=label;progress.Value=pct;}))));
            progress.Value=100;
        } catch(Exception ex) {
            progress.Value=0;
            status.Text="操作未完成，请按提示处理后重试。";
            MessageBox.Show(this,ex.Message,"WoWS Autopilot",MessageBoxButtons.OK,MessageBoxIcon.Warning);
        } finally {
            busy=false;
            location.ReadOnly=false;
            browse.Enabled=true;
            RefreshInfo();
        }
    }
    [STAThread]
    static void Main() {
        using(var single=new Mutex(false,@"Local\WoWSAutopilotDeployment")) {
            try {if(!single.WaitOne(0)) return;} catch(AbandonedMutexException) {}
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            Application.Run(new MainWindow());
        }
    }
}
