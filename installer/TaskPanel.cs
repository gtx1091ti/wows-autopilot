using System;
using System.Collections;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Linq;
using System.Text;
using System.Web.Script.Serialization;
using System.Windows.Forms;

internal sealed class TaskPanel : Form {
    readonly string root, folder, config;
    // Choice indices are persisted. All co-op-only hulls follow the surface roster.
    static readonly string[] ShipNames={"自动选择",
            "副炮战列舰 · X 施里芬","副炮战列舰 · X 冯·祖克霍夫","副炮战列舰 · X 自由",
            "副炮战列舰 · IX 安第斯","副炮战列舰 · IX 鲁普雷希特亲王",
            "副炮战列舰 · VIII 伊皮兰加","副炮战列舰 · VIII 齐滕","副炮战列舰 · VII 海因里希亲王","副炮战列舰 · VI 马肯森",
            "副炮巡洋舰 · X 那不勒斯","副炮巡洋舰 · X 那不勒斯B","副炮巡洋舰 · X 拉图什·特雷维尔",
            "副炮巡洋舰 · X 阿达尔伯特亲王","副炮巡洋舰 · IX 曼陀菲尔","副炮巡洋舰 · VIII 克尼塞伯克","副炮巡洋舰 · VII 舍尔","副炮巡洋舰 · VI 德意志",
            "公海火炮驱逐舰 · X 玛索","公海火炮驱逐舰 · X 阿诺","公海火炮驱逐舰 · X 哈巴罗夫斯克","公海火炮驱逐舰 · X 德尔尼",
            "刺刀驱逐舰 · X 克莱贝尔","刺刀驱逐舰 · X 克莱贝尔 炫彩","刺刀驱逐舰 · X 克莱贝尔 TE"};
    static int ShipCount(int mode){ return mode==2 ? Choices.Length : Array.IndexOf(Choices,8); }
    void ShipOptions(int selectedMode) {
        if(ship.Items.Count==ShipCount(selectedMode))return;
        ship.Items.Clear();
        for(int x=0;x<ShipCount(selectedMode);x++)ship.Items.Add(ShipNames[x]);
    }
    readonly Label mode, status, pace, log;
    readonly Button toggle, save, start, stop, again, earlier, later;
    readonly NumericUpDown count, cap, play, rest;
    readonly CheckBox capped, timed;
    readonly TabControl pages;
    readonly ListBox order;
    readonly ResearchPage research=new ResearchPage{Dock=DockStyle.Fill};
    Control page;
    // Position of the research part among the cards, and the last progress the service reported.
    int after, done;
    bool finished;
    // Ship choices that are not in port, and the battles passed over for them.
    HashSet<int> absent=new HashSet<int>(),bare=new HashSet<int>();
    Dictionary<string,object> skips;
    DateTime factsAt;
    Dictionary<string,object> facts;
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
    static readonly int[] Choices={0,1,2,3,10,17,9,16,15,24,4,5,6,14,13,12,11,25,20,21,22,23,8,18,19};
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
        item.Bounds=seats[item]=new Rectangle(x,y,w,h);
        (page ?? this).Controls.Add(item);
        return item;
    }
    readonly Dictionary<Control,Rectangle> seats=new Dictionary<Control,Rectangle>();
    internal static void Seat(Dictionary<Control,Rectangle> seats,float k) {
        foreach(var s in seats)
            s.Key.Bounds=Rectangle.Round(new RectangleF(s.Value.X*k,s.Value.Y*k,s.Value.Width*k,s.Value.Height*k));
    }
    TabPage Page(string title) {
        var tab=new TabPage(title){BackColor=BackColor,Padding=new Padding(0)};
        pages.TabPages.Add(tab);
        return tab;
    }
    CheckBox Limit(string text,int y,string unit,int low,int high,int by,int initial,out NumericUpDown value) {
        var box=Put(new CheckBox{Text=text},16,y,180,30);
        var number=value=Put(new NumericUpDown{Minimum=low,Maximum=high,Increment=by,Value=initial,Enabled=false,AccessibleName=text},210,y,90,30);
        Put(new Label{Text=unit,ForeColor=Color.SlateGray},308,y+4,60,24);
        box.CheckedChanged+=(s,e)=>number.Enabled=box.Enabled && box.Checked;
        return box;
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
        ClientSize=new Size(764,708);
        BackColor=Color.FromArgb(244,248,250);
        FormBorderStyle=FormBorderStyle.FixedDialog;
        StartPosition=FormStartPosition.CenterParent;
        AutoScaleDimensions=new SizeF(96,96);
        AutoScaleMode=AutoScaleMode.Dpi;
        AutoScroll=true;
        MinimizeBox=MaximizeBox=false;
        mode=Put(new Label{ForeColor=Color.FromArgb(15,36,56)},22,19,294,28);
        toggle=Put(new Button(),554,11,188,36);
        Put(new Label{Text="切换入口前请退出游戏。两种入口的计划独立保存。",
            ForeColor=Color.SlateGray},22,52,506,24);
        pages=Put(new TabControl(),10,80,744,552);
        page=Page("每日计划");
        Put(new Label{Text="执行顺序",ForeColor=Color.FromArgb(15,36,56)},12,16,105,28);
        earlier=Put(new Button{Text="上移"},580,9,70,32);
        later=Put(new Button{Text="下移"},654,9,70,32);
        order=Put(new ListBox{IntegralHeight=false,HorizontalScrollbar=true,AccessibleName="执行顺序"},12,48,712,300);
        Put(new Label{Text="实施情况",ForeColor=Color.FromArgb(15,36,56)},12,364,105,28);
        pace=Put(new Label{ForeColor=Color.SlateGray,TextAlign=ContentAlignment.TopRight},300,364,424,28);
        log=Put(new Label{ForeColor=Color.SlateGray},12,396,712,90);
        page=Page("自选任务");
        add=Put(new Button{Text="添加"},434,9,70,32);
        up=Put(new Button{Text="上移"},507,9,70,32);
        down=Put(new Button{Text="下移"},580,9,70,32);
        remove=Put(new Button{Text="移除"},653,9,71,32);
        queue=Put(new ListBox{IntegralHeight=false,HorizontalScrollbar=true,AccessibleName="自选任务"},12,48,712,372);
        Put(new Label{Text="战斗模式"},12,436,134,26);
        Put(new Label{Text="出战舰船"},186,436,180,26);
        Put(new Label{Text="值守局数"},619,436,106,26);
        battle=Put(new ComboBox{DropDownStyle=ComboBoxStyle.DropDownList},12,463,160,32);
        battle.Items.AddRange(new object[]{"非对称战斗","联合作战"});
        ship=Put(new ComboBox{DropDownStyle=ComboBoxStyle.DropDownList},186,463,419,32);
        ShipOptions(1);
        count=Put(new NumericUpDown{Minimum=1,Maximum=999,Value=1},619,463,105,32);
        page=Page("研发任务");
        page.Controls.Add(research);
        page=Page("基本设置");
        guard=Put(new CheckBox{Text="保持前台",Checked=true},16,16,240,30);
        login=Put(new CheckBox{Text="登录游戏后自动开始"},16,52,240,30);
        exit=Put(new CheckBox{Text="全部计划完成后退出游戏"},16,88,260,30);
        collect=Put(new CheckBox{Text="自动收集补给箱"},16,124,180,30);
        container=Put(new ComboBox{DropDownStyle=ComboBoxStyle.DropDownList,AccessibleName="每日补给箱种类"},210,124,155,31);
        capped=Limit("单日最大局数",176,"局",1,999,1,20,out cap);
        timed=Limit("单次游玩上限",212,"分钟",10,720,10,120,out play);
        Put(new Label{Text="休息时间"},33,252,160,26);
        rest=Put(new NumericUpDown{Minimum=5,Maximum=720,Increment=5,Value=30,Enabled=false,AccessibleName="休息时间"},210,248,90,30);
        Put(new Label{Text="分钟",ForeColor=Color.SlateGray},308,252,60,24);
        timed.CheckedChanged+=(s,e)=>rest.Enabled=timed.Enabled && timed.Checked;
        page=null;
        container.Items.AddRange(new object[]{"更多经济奖励","更多信号旗","更多煤炭","试试您的运气"});
        container.SelectedIndex=2;
        collect.CheckedChanged+=(s,e)=>container.Enabled=collect.Enabled && collect.Checked;
        status=Put(new Label{ForeColor=Color.FromArgb(0,98,97),TextAlign=ContentAlignment.MiddleLeft},16,636,400,62);
        Shown+=(s,e)=>{
            var area=Screen.FromControl(this).WorkingArea;
            if (Width>area.Width || Height>area.Height){
                Bounds=new Rectangle(area.Left+Math.Max(0,(area.Width-Width)/2),area.Top+Math.Max(0,(area.Height-Height)/2),
                                     Math.Min(area.Width,Width),Math.Min(area.Height,Height));
            }
        };
        save=Put(new Button{Text="保存设置"},424,646,78,42);
        again=Put(new Button{Text="从头开始"},506,646,78,42);
        start=Put(new Button{Text="开始任务",BackColor=Color.FromArgb(0,111,109),ForeColor=Color.White,FlatStyle=FlatStyle.Flat},588,646,82,42);
        stop=Put(new Button{Text="停止"},674,646,78,42);
        bool retired=false;
        Dictionary<string,object> duty=null;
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
            duty=Part(s,"research");
            var limits=Part(s,"pace");
            Apply(capped,cap,limits,"capped","cap");Apply(timed,play,limits,"timed","play");Apply(null,rest,limits,null,"rest");
            restart=(int)ResearchPage.Number(s,"restart");
            after=(int)Math.Max(0,Math.Min(plan.Count,ResearchPage.Number(s,"research_after",plan.Count)));
        } else {plan.Add(new Card{mode=1,ship_choice=0,count=1});after=1;}
        facts=Stock();
        research.Load(duty,Progress(),facts);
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
        earlier.Click+=(s,e)=>MoveRow(-1);
        later.Click+=(s,e)=>MoveRow(1);
        order.SelectedIndexChanged+=(s,e)=>EditState();
        research.save.Click+=(s,e)=>KeepResearch(true);
        research.drop.Click+=(s,e)=>KeepResearch(false);
        add.Click+=(s,e)=>AddCard();
        remove.Click+=(s,e)=>{
            int i=queue.SelectedIndex;if(i<0)return;
            plan.RemoveAt(i);if(i<after)after--;ShowPlan(Math.Min(i,plan.Count-1));
        };
        ShowPlan(plan.Count>0?0:-1);
        toggle.Click+=(s,e)=>ChangeMode();
        save.Click+=(s,e)=>Send("save");
        start.Click+=(s,e)=>Send("start");
        again.Click+=(s,e)=>{restart=restart%1000000+1;Send("start");};
        stop.Click+=(s,e)=>Send("stop");
        timer.Tick+=(s,e)=>RefreshState();
        FormClosed+=(s,e)=>timer.Dispose();
        RefreshState();
        ResumeLayout(true);
        // WinForms scales labels, lists and nested pages twice at a fractional
        // display DPI. Put every control back on the one scale of the window.
        Seat(seats,ClientSize.Width/764f);
        research.Seat(ClientSize.Width/764f);
        AutoScrollMinSize=new Size(stop.Right+pages.Left,stop.Bottom+pages.Left);
        timer.Start();
        if(retired)Shown+=(s,e)=>MessageBox.Show(this,
            "原计划包含已停用的舰船。面板已移除对应船卡并关闭登录自启，请确认其余船卡后重新保存。",
            "检查值守计划",MessageBoxButtons.OK,MessageBoxIcon.Information);
    }
    int restart;
    static Dictionary<string,object> Part(Dictionary<string,object> row,string key) {
        object value;
        return row!=null && row.TryGetValue(key,out value)?value as Dictionary<string,object>:null;
    }
    static void Apply(CheckBox box,NumericUpDown number,Dictionary<string,object> row,string flag,string key) {
        long value=ResearchPage.Number(row,key,(long)number.Value);
        if(value>=number.Minimum && value<=number.Maximum)number.Value=value;
        if(box!=null)box.Checked=ResearchPage.Number(row,flag)==1;
    }
    Dictionary<string,object> Stock() {
        // Written by the mod in port. The last one stays valid while the game is closed.
        string path=Path.Combine(folder,"research-facts.json");
        try {
            if(!File.Exists(path) || File.GetLastWriteTimeUtc(path)==factsAt)return facts;
            var stamp=File.GetLastWriteTimeUtc(path);
            var row=Read(path);factsAt=stamp;
            return row;
        } catch(Exception) {return facts;}
    }
    Dictionary<string,object> Progress() {
        try {return Part(Read(Path.Combine(folder,"auto-task.json")),"research");}
        catch(Exception) {return null;}
    }
    void Fleet() {
        try {
            object rows,idle;
            var port=Read(Path.Combine(folder,"auto-task.json"));
            // In battle nothing is known, and the last port view stays.
            if(!port.TryGetValue("absent",out rows) || !(rows is IEnumerable))return;
            port.TryGetValue("bare",out idle);
            var now=new HashSet<int>(((IEnumerable)rows).OfType<int>());
            var alone=new HashSet<int>(idle is IEnumerable?((IEnumerable)idle).OfType<int>():new int[0]);
            if(now.SetEquals(absent) && alone.SetEquals(bare))return;
            absent=now;bare=alone;
            filling=true;
            try{for(int i=0;i<plan.Count;i++)queue.Items[i]=Describe(i);}finally{filling=false;}
        } catch(Exception) {}
    }
    bool Gone(Card c) {
        return c.ship_choice>0?absent.Contains(c.ship_choice):Choices.Take(ShipCount(c.mode)).Skip(1).All(absent.Contains);
    }
    string Mark(Card c) {
        return Gone(c)?"不可用":bare.Contains(c.ship_choice)?"无舰长":"";
    }
    // ---- order of the whole plan -------------------------------------------
    // Rows are the cards in their order with the research part between them.
    string Row(int i,bool duty) {
        if(duty)return "  "+research.Standing();
        int before=0;
        for(int j=0;j<i;j++)before+=plan[j].count;
        int played=finished?plan[i].count:Math.Max(0,Math.Min(plan[i].count,done-before));
        played-=Math.Min(played,(int)ResearchPage.Number(skips,"m"+plan[i].mode+"s"+plan[i].ship_choice));
        return String.Format("  {0} · {1}      {2} / {3}{4}",battle.Items[plan[i].mode-1],ShipNames[ShipIndex(plan[i].ship_choice)],
                             played,plan[i].count,played==plan[i].count?"  已完成":Mark(plan[i])==""?"":"  "+Mark(plan[i]));
    }
    void ShowOrder() {
        int selected=order.SelectedIndex;
        bool duty=research.Saved;
        after=Math.Max(0,Math.Min(after,plan.Count));
        var rows=new List<string>();
        for(int i=0;i<=plan.Count;i++) {
            if(duty && i==after)rows.Add(Row(i,true));
            if(i<plan.Count)rows.Add(Row(i,false));
        }
        bool same=rows.Count==order.Items.Count;
        for(int i=0;same && i<rows.Count;i++)same=(string)order.Items[i]==rows[i];
        if(same)return;
        order.BeginUpdate();
        order.Items.Clear();
        foreach(string row in rows)order.Items.Add(row);
        order.SelectedIndex=Math.Min(selected,rows.Count-1);
        order.EndUpdate();
    }
    void MoveRow(int by) {
        int i=order.SelectedIndex,j=i+by;
        if(i<0 || j<0 || j>=order.Items.Count)return;
        int at=research.Saved?after:-1;
        if(i==at)after+=by;
        else if(j==at)after-=by;
        else {
            int a=at>=0 && i>at?i-1:i, b=at>=0 && j>at?j-1:j;
            var item=plan[a];plan[a]=plan[b];plan[b]=item;
            ShowPlan(queue.SelectedIndex);
        }
        ShowOrder();
        order.SelectedIndex=j;
    }
    void KeepResearch(bool keep) {
        try {
            if(!external)throw new InvalidOperationException("请先切换到局外控制");
            int minute=ResearchPage.Minute();
            var values=keep?research.Values(minute):null;
            var row=File.Exists(config)?Read(config):(Dictionary<string,object>)Settings("save",null,0);
            if(keep && !research.Saved && !row.ContainsKey("research_after"))after=plan.Count;
            row["research"]=values;
            row["research_after"]=Math.Min(after,((ICollection)row["daily_plan"]).Count);
            row["action"]="save";row["session"]=null;row["battle_seq"]=0;row["at"]=Now();
            // A new plan starts its own count of rounds. The game may be closed for hours before it reads it.
            if(keep && values["stamp"]==minute)
                Store(Path.Combine(folder,"research-record.json"),new {stamp=minute,line=values["line"],cycles=0,open=0,lost=0});
            Store(config,row);
            var saved=keep?Json.Deserialize<Dictionary<string,object>>(Json.Serialize(values)):null;
            research.Load(saved,keep?Progress():null,facts);
            ShowOrder();
            RefreshState();
        } catch(Exception ex) {MessageBox.Show(this,ex.Message,"研发任务");}
    }
    string Describe(int i){
        var c=plan[i];
        return String.Format("  {0:00}     {1}     ·     {2}    × {3}{4}",i+1,battle.Items[c.mode-1],ShipNames[ShipIndex(c.ship_choice)],c.count,Mark(c)==""?"":"     "+Mark(c));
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
        ShowOrder();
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
        earlier.Enabled=external && order.SelectedIndex>0;
        later.Enabled=external && order.SelectedIndex>=0 && order.SelectedIndex+1<order.Items.Count;
    }
    void EditCard(){
        int i=queue.SelectedIndex;
        if(filling || i<0 || ship.SelectedIndex<0 || battle.SelectedIndex<0)return;
        plan[i]=new Card{mode=battle.SelectedIndex+1,ship_choice=Choices[ship.SelectedIndex],count=(int)count.Value};
        filling=true;
        try{queue.Items[i]=Describe(i);queue.SelectedIndex=i;}finally{filling=false;}
        ShowOrder();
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
                if(after==plan.Count)after++;
                plan.Add(new Card{mode=next,ship_choice=choice,count=1});ShowPlan(plan.Count-1);return;
            }
        }
    }
    Dictionary<string,object> Live(out bool running,out string text) {
        Dictionary<string,object> card;
        return Live(out running,out text,out card);
    }
    Dictionary<string,object> Live(out bool running,out string text,out Dictionary<string,object> card) {
        var s=Read(Path.Combine(folder,"auto-task.json"));
        card=Read(Path.Combine(folder,"auto-task-daemon.json"));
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
        SetBasics(external);
        research.Enabled=external;
        facts=Stock();
        research.Observe(Progress(),facts);
        Fleet();
        start.Enabled=stop.Enabled=again.Enabled=false;
        if(!external){status.Text="当前通过港口的「自动任务」设置。两种入口的设置独立保存。";ShowOrder();EditState();return;}
        try{
            bool running; string text; Dictionary<string,object> card;
            var state=Live(out running,out text,out card);
            status.Text=text;stop.Enabled=running;save.Enabled=!running;
            SetBasics(!running);
            var duty=Part(card,"duty");
            done=(int)ResearchPage.Number(duty,"done");finished=ResearchPage.Number(duty,"finished")==1;
            skips=Part(duty,"skips");
            bool more=done>0 && !finished;
            start.Text=more?"继续任务":"开始任务";
            start.Enabled=(plan.Exists(c=>!Gone(c)) || research.Playable) && !running && !(bool)state["in_battle"];
            again.Enabled=start.Enabled && more;
            Report(duty);
        } catch(Exception){status.Text="等待游戏和任务服务就绪。可以先保存设置。";}
        ShowOrder();
        EditState();
    }
    void SetBasics(bool on) {
        collect.Enabled=capped.Enabled=timed.Enabled=on;
        container.Enabled=on && collect.Checked;
        cap.Enabled=on && capped.Checked;
        play.Enabled=rest.Enabled=on && timed.Checked;
    }
    void Report(Dictionary<string,object> duty) {
        long most=ResearchPage.Number(duty,"cap"),limit=ResearchPage.Number(duty,"play"),spent=ResearchPage.Number(duty,"played");
        pace.Text=(most>0?"今日 "+ResearchPage.Number(duty,"today")+" / "+most+" 局":"")+(most>0 && limit>0?" · ":"")
            +(limit>0?String.Format("本次 {0}:{1:00} / {2}:{3:00}",spent/60,spent%60,limit/60,limit%60):"");
        object rows;
        if(duty!=null && duty.TryGetValue("log",out rows) && rows is IEnumerable)
            log.Text=String.Join("\n",((IEnumerable)rows).OfType<string>().Take(3));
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
        object duty=null;
        try{if(File.Exists(config))duty=Part(Read(config),"research");}catch(Exception){}
        return new Dictionary<string,object>{{"schema",1},{"ship_choice",first.ship_choice},{"count",first.count},{"daily_plan",plan},
            {"guard",guard.Checked},{"collect_containers",collect.Checked},{"container_type",container.SelectedIndex+1},
            {"login_start",login.Checked && (plan.Count>0 || duty!=null)},{"exit_when_done",exit.Checked},
            {"research",duty},{"research_after",Math.Min(after,plan.Count)},{"restart",restart},
            {"pace",new {capped=capped.Checked?1:0,cap=(int)cap.Value,timed=timed.Checked?1:0,play=(int)play.Value,rest=(int)rest.Value}},
            {"action",action},{"session",session},{"battle_seq",serial},{"at",Now()}};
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
                if(action=="start" && plan.Count==0 && !research.Playable)throw new InvalidOperationException("请先添加船卡或保存研发任务");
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
