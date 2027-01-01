using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Text;
using System.Web.Script.Serialization;
using System.Windows.Forms;

internal sealed class TaskPanel : Form {
    readonly string root, folder, config;
    // Choice indices are persisted. All co-op-only hulls follow the surface roster.
    static readonly string[] ShipNames={"自动选择",
            "副炮战列舰 · X 施里芬","副炮战列舰 · X 冯·祖克霍夫","副炮战列舰 · X 自由",
            "副炮战列舰 · IX 安第斯","副炮战列舰 · IX 鲁普雷希特亲王",
            "副炮战列舰 · VIII 伊皮兰加","副炮战列舰 · VIII 齐滕","副炮战列舰 · VII 海因里希亲王",
            "副炮巡洋舰 · X 那不勒斯","副炮巡洋舰 · X 那不勒斯B","副炮巡洋舰 · X 拉图什·特雷维尔",
            "副炮巡洋舰 · X 阿达尔伯特亲王","副炮巡洋舰 · IX 曼陀菲尔","副炮巡洋舰 · VIII 克尼塞伯克","副炮巡洋舰 · VII 舍尔",
            "公海火炮驱逐舰 · X 玛索","公海火炮驱逐舰 · X 阿诺","公海火炮驱逐舰 · X 哈巴罗夫斯克","公海火炮驱逐舰 · X 德尔尼",
            "刺刀驱逐舰 · X 克莱贝尔","刺刀驱逐舰 · X 克莱贝尔 炫彩","刺刀驱逐舰 · X 克莱贝尔 TE"};
    static int ShipCount(int mode){ return mode==2 ? Choices.Length : Array.IndexOf(Choices,8); }
    void ShipOptions(int selectedMode) {
        if(ship.Items.Count==ShipCount(selectedMode))return;
        ship.Items.Clear();
        for(int x=0;x<ShipCount(selectedMode);x++)ship.Items.Add(ShipNames[x]);
    }
    readonly Label mode, status;
    readonly Button toggle, save, start, stop;
    readonly NumericUpDown count;
    readonly ComboBox ship, battle, container;
    readonly ListBox queue;
    readonly Button add, up, down, remove;
    internal sealed class Card {
        public int mode {get;set;}
        public int ship_choice {get;set;}
        public int count {get;set;}
    }
    readonly List<Card> plan=new List<Card>();
    // Keep the retired choice 7 unassigned. The co-op family is the final group.
    static readonly int[] Choices={0,1,2,3,10,17,9,16,15,4,5,6,14,13,12,11,20,21,22,23,8,18,19};
    static int ShipIndex(int choice) {
        int index=Array.IndexOf(Choices,choice);
        if(index<0)throw new InvalidDataException("当前版本不支持这张舰船卡，请重新设置值守计划。");
        return index;
    }
    bool filling;
    readonly CheckBox login, guard, exit, collect;
    readonly Timer timer = new Timer {Interval=800};
    bool external;
    static readonly JavaScriptSerializer Json=new JavaScriptSerializer {MaxJsonLength=65536};
    static double Now() {return (DateTime.UtcNow-new DateTime(1970,1,1)).TotalSeconds;}
    static Dictionary<string,object> Read(string path) {
        using(var f=new FileStream(path,FileMode.Open,FileAccess.Read,FileShare.ReadWrite|FileShare.Delete)){
            if(f.Length>65536)throw new InvalidDataException("控制文件过大");
            using(var reader=new StreamReader(f,Encoding.UTF8))
                return Json.Deserialize<Dictionary<string,object>>(reader.ReadToEnd());
        }
    }
    internal static void Store(string file,object value) {
        string temp=file+"."+Guid.NewGuid().ToString("N")+".tmp";
        try {
            File.WriteAllText(temp,Json.Serialize(value),new UTF8Encoding(false));
            if(File.Exists(file))File.Replace(temp,file,null);
            else File.Move(temp,file);
        } finally {if(File.Exists(temp))File.Delete(temp);}
    }
    T Put<T>(T item,int x,int y,int w,int h) where T:Control {
        item.Bounds=new Rectangle(x,y,w,h);
        Controls.Add(item);
        return item;
    }
    internal static bool IsExternal(string game) {
        string path=Path.Combine(game,"bin",Setup.ActiveClient(game).ToString(),@"res_mods\PnFMods\AutoTask\control-mode.json");
        return File.Exists(path) && (string)Read(path)["mode"]=="external";
    }
    internal TaskPanel(string game) {
        int client=Setup.ActiveClient(game);
        if(client<=0 || Setup.Client(game)!=client)throw new IOException("请先完成客户端迁移");
        root=Path.Combine(game,"WoWSAutopilot");
        folder=Path.Combine(game,"bin",client.ToString(),@"res_mods\PnFMods\AutoTask");
        config=Path.Combine(folder,"external-task.json");
        if(!File.Exists(Path.Combine(root,"solver.py")) ||
           !File.ReadAllText(Path.Combine(root,"solver.py")).Contains("--control-mode"))
            throw new IOException("请先安装支持局外控制的版本。");
        external=IsExternal(game);
        // Scale the form and its controls in one layout pass. Applying a DPI
        // pass to an empty form can leave all children at 96-dpi positions.
        SuspendLayout();
        Text="WoWS Autopilot  ·  任务控制";
        Font=new Font("Microsoft YaHei UI",10);
        ClientSize=new Size(550,610);
        BackColor=Color.FromArgb(244,248,250);
        FormBorderStyle=FormBorderStyle.FixedDialog;
        StartPosition=FormStartPosition.CenterParent;
        AutoScaleDimensions=new SizeF(96,96);
        AutoScaleMode=AutoScaleMode.Dpi;
        AutoScroll=true;
        MinimizeBox=MaximizeBox=false;
        mode=Put(new Label{ForeColor=Color.FromArgb(15,36,56)},22,19,294,28);
        toggle=Put(new Button(),340,11,188,36);
        Put(new Label{Text="切换入口前请退出游戏。两种入口的计划独立保存。",
            ForeColor=Color.SlateGray},22,54,506,28);
        Put(new Label{Text="每日计划",ForeColor=Color.FromArgb(15,36,56)},22,90,105,28);
        add=Put(new Button{Text="添加"},238,83,70,32);
        up=Put(new Button{Text="上移"},311,83,70,32);
        down=Put(new Button{Text="下移"},384,83,70,32);
        remove=Put(new Button{Text="移除"},457,83,71,32);
        queue=Put(new ListBox{IntegralHeight=false,HorizontalScrollbar=true},22,122,506,137);
        var modeLabel=Put(new Label{Text="战斗模式"},22,272,134,26);
        Put(new Label{Text="出战舰船"},176,272,180,26);
        Put(new Label{Text="值守局数"},423,272,106,26);
        battle=Put(new ComboBox{DropDownStyle=ComboBoxStyle.DropDownList},22,299,144,32);
        battle.Items.AddRange(new object[]{"非对称战斗","联合作战"});
        ship=Put(new ComboBox{DropDownStyle=ComboBoxStyle.DropDownList},176,299,237,32);
        ShipOptions(1);
        ship.DropDownWidth=Math.Max(ship.Width,320);
        count=Put(new NumericUpDown{Minimum=1,Maximum=999,Value=1},423,299,105,32);
        Put(new Label{Text="基本设置",ForeColor=Color.FromArgb(15,36,56)},22,342,125,25);
        guard=Put(new CheckBox{Text="保持前台",Checked=true},22,370,123,30);
        login=Put(new CheckBox{Text="登录游戏后自动开始"},149,370,194,30);
        exit=Put(new CheckBox{Text="完成后退出游戏"},348,370,184,30);
        collect=Put(new CheckBox{Text="自动收集补给箱"},22,408,157,30);
        container=Put(new ComboBox{DropDownStyle=ComboBoxStyle.DropDownList,AccessibleName="每日补给箱种类"},185,407,155,31);
        container.Items.AddRange(new object[]{"更多经济奖励","更多信号旗","更多煤炭","试试您的运气"});
        container.SelectedIndex=2;
        collect.CheckedChanged+=(s,e)=>container.Enabled=collect.Enabled && collect.Checked;
        Put(new Label{Text="仅在最终回港后领取",ForeColor=Color.SlateGray},352,414,183,25);
        status=Put(new Label{ForeColor=Color.FromArgb(0,98,97)},22,458,506,77);
        Shown+=(s,e)=>{
            var area=Screen.FromControl(this).WorkingArea;
            if (Width>area.Width || Height>area.Height){
                Bounds=new Rectangle(area.Left+Math.Max(0,(area.Width-Width)/2),area.Top+Math.Max(0,(area.Height-Height)/2),
                                     Math.Min(area.Width,Width),Math.Min(area.Height,Height));
            }
        };
        save=Put(new Button{Text="保存设置"},22,546,152,42);
        start=Put(new Button{Text="开始任务",BackColor=Color.FromArgb(0,111,109),ForeColor=Color.White,FlatStyle=FlatStyle.Flat},198,546,154,42);
        stop=Put(new Button{Text="停止任务"},376,546,152,42);
        bool retired=false;
        if(File.Exists(config)){
            var s=Read(config);
            guard.Checked=(bool)s["guard"];
            login.Checked=(bool)s["login_start"];exit.Checked=(bool)s["exit_when_done"];
            object kind;
            if(s.TryGetValue("container_type",out kind) && kind is int && (int)kind>=1 && (int)kind<=4){
                container.SelectedIndex=(int)kind-1;
                collect.Checked=s.ContainsKey("collect_containers") && Object.Equals(s["collect_containers"],true);
            }
            if(s.ContainsKey("daily_plan")){
                var cards=Json.Deserialize<Card[]>(Json.Serialize(s["daily_plan"]));
                if(cards==null || cards.Length>ShipCount(1)+ShipCount(2))throw new InvalidDataException("值守计划无效");
                foreach(var c in cards){
                    if(c!=null && c.ship_choice==7){retired=true;continue;}
                    if(c==null || c.mode<1 || c.mode>2 || Array.IndexOf(Choices,c.ship_choice)<0 || ShipIndex(c.ship_choice)>=ShipCount(c.mode) ||
                       c.count<1 || c.count>999)throw new InvalidDataException("值守船卡无效");
                    plan.Add(c);
                }
            } else {
                int preferred=s.ContainsKey("ship_choice")?Convert.ToInt32(s["ship_choice"]):0;
                if(preferred==7)retired=true;
                else if(ShipIndex(preferred)>=ShipCount(1))throw new InvalidDataException("旧计划的舰船不能用于非对称战斗");
                else plan.Add(new Card{mode=1,ship_choice=preferred,count=Math.Max(1,Convert.ToInt32(s["count"]))});
            }
            if(retired)login.Checked=false;
        } else plan.Add(new Card{mode=1,ship_choice=0,count=1});
        queue.SelectedIndexChanged+=(s,e)=>LoadCard();
        battle.SelectedIndexChanged+=(s,e)=>{
            if(filling || battle.SelectedIndex<0)return;
            int selected=ship.SelectedIndex;
            // Do not silently turn a Kleber card into an arbitrary ship.
            if(selected>=ShipCount(battle.SelectedIndex+1)){
                filling=true;
                try{battle.SelectedIndex=1;}finally{filling=false;}
                status.Text="克莱贝尔及其变体仅限联合作战，请先更换舰船。";
                return;
            }
            filling=true;
            try{ShipOptions(battle.SelectedIndex+1);ship.SelectedIndex=selected;}finally{filling=false;}
            EditCard();
        };
        ship.SelectedIndexChanged+=(s,e)=>EditCard();
        count.ValueChanged+=(s,e)=>EditCard();
        up.Click+=(s,e)=>MoveCard(-1);
        down.Click+=(s,e)=>MoveCard(1);
        add.Click+=(s,e)=>AddCard();
        remove.Click+=(s,e)=>{
            int i=queue.SelectedIndex;if(i<0)return;
            plan.RemoveAt(i);ShowPlan(Math.Min(i,plan.Count-1));
        };
        ShowPlan(plan.Count>0?0:-1);
        toggle.Click+=(s,e)=>ChangeMode();
        save.Click+=(s,e)=>Send("save");
        start.Click+=(s,e)=>Send("start");
        stop.Click+=(s,e)=>Send("stop");
        timer.Tick+=(s,e)=>RefreshState();
        FormClosed+=(s,e)=>timer.Dispose();
        RefreshState();
        ResumeLayout(true);
        // WinForms ListBox can independently scale its preferred height.
        // Keep the next control row clear even at fractional display DPI.
        queue.Height=modeLabel.Top-queue.Top-Math.Max(6,modeLabel.Height/2);
        AutoScrollMinSize=new Size(stop.Right+queue.Left,stop.Bottom+queue.Left);
        timer.Start();
        if(retired)Shown+=(s,e)=>MessageBox.Show(this,
            "原计划包含已停用的舰船。面板已移除对应船卡并关闭登录自启，请确认其余船卡后重新保存。",
            "检查值守计划",MessageBoxButtons.OK,MessageBoxIcon.Information);
    }
    string Describe(int i){
        var c=plan[i];
        return String.Format("  {0:00}     {1}     ·     {2}    × {3}",i+1,battle.Items[c.mode-1],ShipNames[ShipIndex(c.ship_choice)],c.count);
    }
    void ShowPlan(int i){
        filling=true;
        queue.BeginUpdate();
        try{
            queue.Items.Clear();
            for(int j=0;j<plan.Count;j++)queue.Items.Add(Describe(j));
            queue.SelectedIndex=i;
        }finally{queue.EndUpdate();filling=false;}
        LoadCard();
    }
    void LoadCard(){
        if(filling)return;
        int i=queue.SelectedIndex;
        filling=true;
        try{
            battle.SelectedIndex=i<0?-1:plan[i].mode-1;
            ShipOptions(battle.SelectedIndex+1);
            ship.SelectedIndex=i<0?-1:ShipIndex(plan[i].ship_choice);
            count.Value=i<0?1:plan[i].count;
        }finally{filling=false;}
        EditState();
    }
    void EditState(){
        int i=queue.SelectedIndex;
        add.Enabled=external && plan.Count<ShipCount(1)+ShipCount(2);
        remove.Enabled=battle.Enabled=ship.Enabled=count.Enabled=external && i>=0;
        up.Enabled=external && i>0;
        down.Enabled=external && i>=0 && i+1<plan.Count;
    }
    void EditCard(){
        int i=queue.SelectedIndex;
        if(filling || i<0 || ship.SelectedIndex<0 || battle.SelectedIndex<0)return;
        plan[i]=new Card{mode=battle.SelectedIndex+1,ship_choice=Choices[ship.SelectedIndex],count=(int)count.Value};
        filling=true;
        try{queue.Items[i]=Describe(i);queue.SelectedIndex=i;}finally{filling=false;}
    }
    void MoveCard(int by){
        int i=queue.SelectedIndex,j=i+by;
        if(i<0 || j<0 || j>=plan.Count)return;
        var item=plan[i];plan[i]=plan[j];plan[j]=item;ShowPlan(j);
    }
    void AddCard(){
        int current=Math.Max(0,battle.SelectedIndex);
        for(int offset=0;offset<2;offset++){
            int next=1+(current+offset)%2;
            for(int i=0;i<ShipCount(next);i++){
                int choice=Choices[i];
                if(plan.Exists(c=>c.mode==next && c.ship_choice==choice))continue;
                plan.Add(new Card{mode=next,ship_choice=choice,count=1});ShowPlan(plan.Count-1);return;
            }
        }
    }
    Dictionary<string,object> Live(out bool running,out string text) {
        var s=Read(Path.Combine(folder,"auto-task.json"));
        var card=Read(Path.Combine(folder,"auto-task-daemon.json"));
        ValidateReceipt(s,card,Now());
        using(var here=Process.GetCurrentProcess())
        using(var daemon=Process.GetProcessById((int)card["daemon_pid"]))
        using(var game=Process.GetProcessById((int)card["game_pid"])) {
            if(daemon.SessionId!=here.SessionId || game.SessionId!=here.SessionId ||
               !game.ProcessName.Equals("WorldOfWarships64",StringComparison.OrdinalIgnoreCase))
                throw new InvalidOperationException("游戏和任务服务需位于当前 Windows 会话");
        }
        running=(bool)card["running"] || (bool)card["pending"]; text=card["status"] as string;
        if((bool)card["pending"])text="已收到开始请求，等待游戏就绪";
        return s;
    }
    internal static void ValidateReceipt(Dictionary<string,object> s,Dictionary<string,object> card,double at) {
        if((int)s["schema"]!=3 || (string)s["control_mode"]!="external" ||
           String.IsNullOrEmpty(s["session"] as string) || Math.Abs(at-Convert.ToDouble(s["at"]))>6 ||
           Math.Abs(at-Convert.ToDouble(card["at"]))>6 ||
           !Object.Equals(s["session"],card["session"]) || !Object.Equals(s["battle_seq"],card["battle_seq"]) ||
           !Object.Equals(s["run_token"],card["run_token"]) || !Object.Equals(s["halt_token"],card["halt_token"]) ||
           (int)card["daemon_pid"]<=0 || (int)card["game_pid"]<=0)
            throw new InvalidOperationException("游戏状态尚未更新");
    }
    void RefreshState() {
        mode.Text=external?"当前入口    局外控制":"当前入口    游戏内控制";
        toggle.Text=external?"切换到游戏内":"切换到局外";
        queue.Enabled=guard.Enabled=login.Enabled=exit.Enabled=save.Enabled=external;
        collect.Enabled=external;
        container.Enabled=external && collect.Checked;
        EditState();
        start.Enabled=stop.Enabled=false;
        if(!external){status.Text="当前通过港口的「自动任务」设置。两种入口的设置独立保存。";return;}
        try{
            bool running; string text;
            var state=Live(out running,out text);
            status.Text=text;stop.Enabled=running;save.Enabled=!running;
            collect.Enabled=!running;
            container.Enabled=!running && collect.Checked;
            start.Enabled=plan.Count>0 && !running && !(bool)state["in_battle"];
        } catch(Exception){status.Text="等待游戏和任务服务就绪。可以先保存设置。";}
    }
    void ChangeMode() {
        try {
            if(Process.GetProcessesByName("WorldOfWarships64").Length>0)
                throw new InvalidOperationException("请先退出游戏，切换入口后再打开游戏。");
            string next=external?"internal":"external";
            var info=new ProcessStartInfo(Path.Combine(root,@".venv-runtime\Scripts\python.exe"),
                                           "-B solver.py --control-mode "+next);
            info.UseShellExecute=false;info.CreateNoWindow=true;info.WorkingDirectory=root;
            using(var p=Process.Start(info)){
                p.WaitForExit();
                if(p.ExitCode!=0 || (string)Read(Path.Combine(folder,"control-mode.json"))["mode"]!=next)
                    throw new IOException("入口切换失败，请检查安装和港口配置文件。");
            }
            external=!external;
            RefreshState();
        } catch(Exception ex){MessageBox.Show(this,ex.Message,"切换入口");}
    }
    void StartReceipt(string stage, string reason = null) {
        try {
            Store(Path.Combine(folder, "external-start.json"), new {
                at=Now(), stage, reason, cards=plan.Count
            });
        } catch (Exception) { /* A diagnostic failure must not prevent a stop or start. */ }
    }
    internal object Settings(string action, string session, int serial) {
        var first=plan.Count==0?new Card{count=1}:plan[0];
        return new {schema=1,ship_choice=first.ship_choice,count=first.count,daily_plan=plan,guard=guard.Checked,
            collect_containers=collect.Checked,container_type=container.SelectedIndex+1,
            login_start=login.Checked && plan.Count>0,exit_when_done=exit.Checked,action,session,battle_seq=serial,at=Now()};
    }
    void Send(string action) {
        if(action=="start") StartReceipt("clicked");
        try{
            if(!external || (string)Read(Path.Combine(folder,"control-mode.json"))["mode"]!="external")
                throw new InvalidOperationException("请先切换到局外控制");
            string session=null;int seq=0;
            if(action!="save"){
                bool active;string text;
                var state=Live(out active,out text);
                if(action=="start" && (active || (bool)state["in_battle"]))
                    throw new InvalidOperationException("请在任务空闲、游戏位于港口时开始");
                session=(string)state["session"];seq=(int)state["battle_seq"];
            }
            if(action=="stop" && File.Exists(config)){
                // Stop remains usable even during an unfinished edit.
                var live=Read(config);live["action"]=action;live["session"]=session;
                live["battle_seq"]=seq;live["at"]=Now();Store(config,live);
            }else{
                EditCard();
                if(action=="start" && plan.Count==0)throw new InvalidOperationException("请先添加船卡");
                var seen=new HashSet<int>();
                foreach(var c in plan)if(!seen.Add(c.mode*100+c.ship_choice))
                    throw new InvalidOperationException("同一模式的同一舰船只需一张船卡，请合并局数。");
                Store(config,Settings(action,session,seq));
            }
            if(action=="start"){
                StartReceipt("request_saved");
                var owner=Owner;Close();
                if(owner!=null)owner.WindowState=FormWindowState.Minimized;
            } else if(action=="save")MessageBox.Show(this,"局外设置已保存。","任务控制");
        }catch(Exception ex){
            if(action=="start") StartReceipt("rejected",ex.GetType().Name);
            MessageBox.Show(this,ex.Message,"任务控制");
        }
    }
}
