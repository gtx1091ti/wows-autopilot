using System;
using System.Collections;
using System.Collections.Generic;
using System.Drawing;
using System.Linq;
using System.Windows.Forms;

// The five steps of the research duty on one page. Rules and numbers are those of
// sandbox/AutoTask/AutoTaskResearch.py and are compared with it by the tests.
internal sealed class ResearchPage : Panel {
    internal static readonly string[] Keys={"line","mode","rounds","agree","stamp","swap","flags","noflags","flagbuy","boostbuy","all",
        "retrain","at","m1","m2","m3","m4","m5","m6","b1","b2","b3","b4","c1","c2","c3"};
    internal static readonly string[] Lines={"","施里芬线","自由线","德国大巡线"};
    static readonly string[] Tiers={"","I","II","III","IV","V","VI","VII","VIII","IX","X"};
    static readonly int[][] Levels={null,new[]{7,8,9,10},new[]{8,9,10},new[]{7,8,9,10}};
    static readonly long[][] Ships={null,new long[]{4077860656,4076812080,4075763504,4074714928},new long[]{4276041040,4274992464,4284429648},
        new long[]{4277057328,4276008752,4274960176,4284397360}};
    static readonly string[][] Names={null,new[]{"海因里希亲王","齐滕","鲁普雷希特亲王","施里芬"},new[]{"伊皮兰加","安第斯","自由"},
        new[]{"舍尔","克尼塞伯克","曼陀菲尔","阿达尔伯特亲王"}};
    static readonly int[][] Needs={null,new[]{167000,225000,315000},new[]{232000,309000},new[]{135500,194000,283000}};
    static readonly double[] Factors={2,3,9,17,25};
    // number, slot, a bit for each line it fits or 0 for all, armory, recommended
    static readonly int[,] Mods={{30,0,0,0,1},{31,0,0,0,0},{39,0,0,1,0},{20,1,0,0,1},{69,1,0,0,0},{41,1,10,1,0},{12,2,0,0,1},{6,2,0,0,0},{33,2,0,0,0},
        {18,2,0,0,0},{70,2,10,0,0},{23,3,0,0,1},{24,3,10,0,0},{25,3,0,0,0},{87,3,0,0,0},{27,4,0,0,1},{26,4,0,0,0},{72,4,0,0,0},{74,5,0,0,1},{13,5,0,0,0},
        {15,5,0,0,0},{14,5,10,0,0},{35,4,8,0,0}};
    static readonly string[] ModNames={"主要武器修改型1","辅助武器修改型1","伤害控制小组修改型1","伤害控制系统修改型1","机舱防护","对海搜索修改型1","副炮组修改型1",
        "主炮组修改型2","瞄准系统修改型1","防空炮修改型1","鱼雷发射管修改型1","伤害控制系统修改型2","推进系统修改型1","操舵装置修改型1","空袭修改型1","隐蔽系统修改型1",
        "鱼雷监控系统","战舰消耗品修改型1","辅助武器修改型2","主炮组修改型3","舰炮火控系统修改型2","鱼雷发射管修改型2","操舵装置修改型2"};
    static readonly string[] FlagNames={"战舰生命值 +5%","灭火时间 −20%","进水恢复时间 −20%","造成撞击伤害 +50%","进水几率 +4%，大口径起火几率 +1%",
        "小口径起火几率 +0.5%，大口径 +1%","造成进水几率 +15%","副炮装填 −5%，射程 +5%","防空伤害 +5%","战舰航速 +5%","消耗品冷却时间 −5%",
        "每秒生命值 +20%","消耗品作用时间 +10%","水听器冷却时间 −10%"};
    static readonly int[][] Useless={null,new[]{12},new[]{6,12,13},new[]{12}};
    static readonly string[] BoostNames={"银币","战舰经验","指挥官经验","全局经验"}, Grades={"普通","罕见","稀有","史诗","传奇"};
    static readonly string[] Bonus={"20 40 160 320 480","100 200 800 1600 2400","100 200 800 1600 2400","300 600 2400 4800 7200"};
    const int None=9, Sell=8, Dismount=2;
    sealed class Row {
        internal int value; internal string text;
        public override string ToString(){return text;}
    }

    readonly ComboBox line,mode,swap,retrain;
    readonly ComboBox[] mods=new ComboBox[6], boosts=new ComboBox[4], crew=new ComboBox[3];
    readonly Label[] berths=new Label[3];
    readonly NumericUpDown rounds;
    readonly CheckBox agree,noflags,flagbuy,boostbuy,noboost,all;
    readonly CheckedListBox flags;
    readonly Label state,gap,outlook;
    internal readonly Button save,drop;
    readonly Dictionary<string,int> draft=new Dictionary<string,int>();
    Dictionary<string,object> stored,run,facts;
    bool filling,spent,open;
    int ahead,from,here,cycles;

    internal static long Number(IDictionary<string,object> row,string key,long otherwise=0) {
        object value;
        if(row==null || !row.TryGetValue(key,out value) || value==null)return otherwise;
        return value is bool?((bool)value?1:0):Convert.ToInt64(value);
    }
    internal static int Minute() {return (int)Math.Floor((DateTime.UtcNow-new DateTime(2025,1,1)).TotalMinutes);}
    T Put<T>(T item,int x,int y,int w,int h) where T:Control {
        item.Bounds=seats[item]=new Rectangle(x,y,w,h);
        Controls.Add(item);
        return item;
    }
    readonly Dictionary<Control,Rectangle> seats=new Dictionary<Control,Rectangle>();
    internal void Seat(float k) {TaskPanel.Seat(seats,k);}
    void Title(string text,int x,int y) {
        Put(new Label{Text=text,ForeColor=Color.FromArgb(0,98,97),Font=new Font("Microsoft YaHei UI",10,FontStyle.Bold)},x,y,66,24);
    }
    ComboBox Choice(string caption,int x,int y,int w,Action<int> chosen,int label=74) {
        Put(new Label{Text=caption,TextAlign=ContentAlignment.MiddleLeft},x,y,label,25);
        var box=Put(new ComboBox{DropDownStyle=ComboBoxStyle.DropDownList,AccessibleName=caption},x+label,y,w-label,28);
        box.SelectedIndexChanged+=(s,e)=>{if(!filling && box.SelectedItem!=null){chosen(((Row)box.SelectedItem).value);Show();}};
        return box;
    }
    CheckBox Tick(string caption,int x,int y,int w,Action<bool> changed) {
        var box=Put(new CheckBox{Text=caption},x,y,w,28);
        box.CheckedChanged+=(s,e)=>{if(!filling){changed(box.Checked);Show();}};
        return box;
    }

    internal ResearchPage() {
        const int w=352, r=376;
        line=Choice("线路",8,8,200,Line,48);
        state=Put(new Label{TextAlign=ContentAlignment.MiddleLeft,ForeColor=Color.SlateGray},216,8,144,25);
        mode=Choice("战斗模式",8,40,200,v=>draft["mode"]=v);
        Put(new Label{Text="重置次数",TextAlign=ContentAlignment.MiddleLeft},216,40,72,25);
        rounds=Put(new NumericUpDown{Minimum=1,Maximum=5,AccessibleName="重置次数"},290,40,70,28);
        rounds.ValueChanged+=(s,e)=>{if(!filling){draft["rounds"]=(int)rounds.Value;Show();}};
        agree=Tick("同意自动重置（不可撤销）",8,71,220,v=>draft["agree"]=v?1:0);
        outlook=Put(new Label{TextAlign=ContentAlignment.MiddleRight,ForeColor=Color.SlateGray},228,71,132,28);
        Title("配件",8,102);
        var advise=Put(new Button{Text="安装推荐"},272,98,88,30);
        advise.Click+=(s,e)=>{for(int i=0;i<Mods.GetLength(0);i++)if(Mods[i,4]==1)draft["m"+(Mods[i,1]+1)]=Mods[i,0];Show();};
        for(int i=0;i<6;i++){int k=i;mods[i]=Choice("槽位 "+(i+1),8,132+31*i,w,v=>draft["m"+(k+1)]=v);}
        swap=Choice("中途更换配件",8,318,w,v=>draft["swap"]=v,110);
        Title("加成",8,352);
        boostbuy=Tick("自动购买（达布隆）",78,348,168,v=>draft["boostbuy"]=v?1:0);
        noboost=Tick("不携带加成",250,348,110,v=>{for(int i=1;i<=4;i++)draft["b"+i]=v?None:0;});
        for(int i=0;i<4;i++){int k=i;boosts[i]=Choice(BoostNames[i],8,380+31*i,w,v=>draft["b"+(k+1)]=v,84);}
        Title("信号旗",r,8);
        flagbuy=Tick("自动购买",r+90,4,92,v=>draft["flagbuy"]=v?1:0);
        noflags=Tick("不携带信号旗",r+214,4,130,v=>{draft["noflags"]=v?1:0;if(v)draft["flags"]=0;});
        flags=Put(new CheckedListBox{CheckOnClick=true,IntegralHeight=false,AccessibleName="信号旗"},r,34,w,258);
        flags.ItemCheck+=(s,e)=>{
            if(filling)return;
            int bit=1<<((Row)flags.Items[e.Index]).value;
            if(e.NewValue==CheckState.Checked && Count(draft["flags"])>=8){e.NewValue=e.CurrentValue;return;}
            draft["flags"]=e.NewValue==CheckState.Checked?draft["flags"]|bit:draft["flags"]&~bit;
            draft["noflags"]=0;
            if(IsHandleCreated)BeginInvoke((Action)Show);else Pending=true;
        };
        Title("舰长",r,302);
        all=Tick("将该舰长应用到全部舰船",r+130,298,222,Everyone);
        for(int i=0;i<3;i++){
            int k=i;
            crew[i]=Choice("",r,332+31*i,w,v=>{
                if(draft["all"]==1)for(int j=1;j<=3;j++)draft["c"+j]=Sailing(j)?v:0;else draft["c"+(k+1)]=v;
            },134);
            crew[i].AccessibleName="舰长 "+(i+1);
            crew[i].Enter+=(s,e)=>seat=k+1;
            berths[i]=Controls.OfType<Label>().Last();
        }
        retrain=Choice("重新训练方式",r,425,w,v=>draft["retrain"]=v,134);
        gap=Put(new Label{ForeColor=Color.FromArgb(176,92,0),TextAlign=ContentAlignment.MiddleLeft},r,456,w,24);
        drop=Put(new Button{Text="移除"},r+112,482,92,32);
        save=Put(new Button{Text="保存研发任务",BackColor=Color.FromArgb(0,111,109),ForeColor=Color.White,FlatStyle=FlatStyle.Flat},r+214,482,138,32);
        filling=true;
        Fill(line,-1,Enumerable.Range(1,Lines.Length-1).ToArray(),Lines.Skip(1).ToArray());
        Fill(mode,1,new[]{1,2},new[]{"非对称战斗","联合作战"});
        Fill(swap,Sell,new[]{Sell,Dismount},new[]{"使用银币","使用达布隆"});
        Fill(retrain,0,new[]{1,2,3},new[]{"免费重新训练","使用达布隆","使用精英指挥官经验"});
        filling=false;
        Load(null,null,null);
    }
    int seat=1;
    internal bool Pending;
    static bool Fits(int mod,int line) {return Mods[mod,2]==0 || (Mods[mod,2]>>line&1)==1;}
    static int Count(int mask) {int n=0;for(;mask>0;mask>>=1)n+=mask&1;return n;}
    static void Fill(ComboBox box,int selected,IList<int> values,IList<string> texts) {
        box.BeginUpdate();
        box.Items.Clear();
        for(int i=0;i<values.Count;i++)box.Items.Add(new Row{value=values[i],text=texts[i]});
        box.SelectedIndex=values.IndexOf(selected);
        box.EndUpdate();
    }

    // ---- state -------------------------------------------------------------
    internal void Load(Dictionary<string,object> saved,Dictionary<string,object> progress,Dictionary<string,object> stock) {
        stored=saved;run=progress;facts=stock;
        foreach(string key in Keys)draft[key]=(int)Number(saved,key,key=="mode" || key=="rounds" || key=="flagbuy"?1:key=="swap"?Sell:key=="at"?3:0);
        if(draft["rounds"]<1 || draft["rounds"]>5)draft["rounds"]=1;
        if(draft["line"]<0 || draft["line"]>=Lines.Length)draft["line"]=0;
        spent=false;
        Observe(progress,stock);
    }
    internal void Observe(Dictionary<string,object> progress,Dictionary<string,object> stock) {
        run=progress;facts=stock;
        bool over=Number(run,"done")!=0 || Number(run,"lost")!=0;
        if(over && !spent)draft["agree"]=0;       // consent ends with its plan
        spent=over;
        Show();
    }
    bool Continues(int k) {return Saved && Number(stored,"line")==k && Number(run,"line")==k && !spent;}
    internal bool Saved {get{return Number(stored,"line")>0;}}
    bool Sailing(int berth) {int k=draft["line"];return k>0 && berth>from && berth<Levels[k].Length;}
    void Line(int k) {
        if(k==draft["line"])return;
        draft["line"]=k;draft["all"]=0;
        bool back=Continues(k);
        draft["rounds"]=back?(int)Number(run,"rounds",1):1;
        draft["agree"]=back?(int)Number(stored,"agree"):0;
        for(int i=1;i<=3;i++)draft["c"+i]=back?(int)Number(stored,"c"+i):0;
        foreach(int i in Useless[k])draft["flags"]&=~(1<<i);
        for(int i=0;i<Mods.GetLength(0);i++)
            if(!Fits(i,k) && draft["m"+(Mods[i,1]+1)]==Mods[i,0])draft["m"+(Mods[i,1]+1)]=0;
    }
    void Everyone(bool on) {
        int man=draft["c"+seat];
        if(on && man==0)for(int i=1;i<=3 && man==0;i++)man=draft["c"+i];
        draft["all"]=on && man>0?1:0;
        if(draft["all"]==1)for(int i=1;i<=3;i++)draft["c"+i]=Sailing(i)?man:0;
    }
    Dictionary<string,object> Man(int id) {
        object list;
        int k=draft["line"];
        if(id<=0 || k==0 || facts==null || !facts.TryGetValue("crew"+k,out list) || !(list is IEnumerable))return null;
        return ((IEnumerable)list).OfType<Dictionary<string,object>>().FirstOrDefault(m=>Number(m,"id")==id);
    }
    internal int Ahead {get{return ahead;}}
    internal int Battles {get;private set;}
    internal string Gaps {get;private set;}
    internal bool Known {get{return here!=-2;}}
    void Work() {
        int k=draft["line"];
        here=k==0?-2:(int)Number(facts,"line"+k,-2);
        bool going=k>0 && Continues(k);
        cycles=going?(int)Number(run,"cycles"):0;
        open=going?Number(run,"open")==1:here>=-1 && Number(facts,"full"+k)==0;
        ahead=Known && draft["rounds"]>cycles?draft["rounds"]-cycles-(open?1:0):0;
        from=ahead>0?0:Math.Max(0,here);
        double per=12350*(.55+(draft["b2"]>=1 && draft["b2"]<=5?Factors[draft["b2"]-1]:1))/9.55;
        Battles=0;
        if(k>0)for(int i=0;i<Needs[k].Length;i++){
            Battles+=ahead*(int)Math.Ceiling(Needs[k][i]/per);
            if(open && i>=Math.Max(0,here))
                Battles+=(int)Math.Ceiling(Math.Max(0,Needs[k][i]-(i==Math.Max(0,here)?Number(facts,"xp"+k):0))/per);
        }
        var gaps=new List<string>();
        if(k==0)gaps.Add("线路");
        else if(!Known)gaps.Add("舰船状态");
        if(ahead>0 && draft["agree"]==0)gaps.Add("同意自动重置");
        if(Enumerable.Range(1,6).Any(i=>draft["m"+i]==0))gaps.Add("配件");
        if(draft["flags"]==0 && draft["noflags"]==0)gaps.Add("信号旗");
        if(Enumerable.Range(1,4).Any(i=>draft["b"+i]==0))gaps.Add("加成");
        bool manned=k>0 && Enumerable.Range(1,3).All(i=>!Sailing(i) || Man(draft["c"+i])!=null);
        if(!manned)gaps.Add("舰长");
        else if(draft["retrain"]==0 && Enumerable.Range(1,3).Any(i=>Sailing(i) && Number(Man(draft["c"+i]),"spec")!=Ships[k][i-1]))gaps.Add("重新训练方式");
        Gaps=String.Join("、",gaps);
    }
    internal Dictionary<string,int> Values(int minute) {
        var row=new Dictionary<string,int>(draft);
        row["agree"]=ahead>0?draft["agree"]:0;
        row["stamp"]=draft["line"]>0 && Continues(draft["line"])?(int)Number(stored,"stamp"):minute;
        return row;
    }
    internal bool Unchanged {get{
        if(!Saved || spent)return false;
        var row=Values(0);
        return Keys.All(key=>key=="stamp" || key=="agree" && ahead==0 || row[key]==Number(stored,key,key=="flagbuy"?1:key=="at"?3:0));
    }}
    internal string Standing() {
        // One line for the plan page.
        if(!Saved)return null;
        int k=(int)Number(stored,"line");
        string text="研发任务 · "+Lines[k]+(Number(stored,"mode")==2?" · 联合":" · 非对称");
        if(run==null || Number(run,"line")!=k)return text;
        if(Number(run,"done")!=0)return text+" · 已完成";
        if(Number(run,"lost")!=0)return text+" · 需重新保存";
        if(Number(run,"rounds",1)>1)text+=" · 第 "+(Number(run,"cycles")+1)+" / "+Number(run,"rounds")+" 次";
        int at=(int)Number(run,"at",-1);
        if(at>=0 && at<Needs[k].Length && Number(run,"open")==1)
            text+=String.Format(" · {0} {1} · {2:N0} / {3:N0}",Tiers[Levels[k][at]],Names[k][at],Number(run,"xp"),Number(run,"need"));
        return text+" · 剩余约 "+Number(run,"left")+" 局";
    }
    internal bool Playable {get{
        object missing;
        return Saved && run!=null && Number(run,"line")==Number(stored,"line") && !spent
            && (!run.TryGetValue("missing",out missing) || !(missing is IList) || ((IList)missing).Count==0);
    }}

    // ---- view --------------------------------------------------------------
    internal new void Show() {
        Pending=false;
        Work();
        int k=draft["line"];
        if(draft["rounds"]<=cycles){draft["rounds"]=Math.Min(5,cycles+1);Work();}
        filling=true;
        try{
            Select(line,k);Select(mode,draft["mode"]);Select(swap,draft["swap"]);Select(retrain,draft["retrain"]);
            state.Text=k==0?"":here==-3?"需重置":here==-2?"请先进入一次港口":here==-1?"未开始":"当前 "+Tiers[Levels[k][here]]+" 级";
            outlook.Text=k>0 && Known?"预计约 "+Battles+" 局":"";
            rounds.Value=draft["rounds"];
            agree.Visible=ahead>0;agree.Checked=draft["agree"]==1;
            for(int s=0;s<6;s++){
                var values=new List<int>();var texts=new List<string>();
                for(int i=0;i<Mods.GetLength(0);i++){
                    long stock=Number(facts,"mod"+Mods[i,0]);
                    bool mine=draft["m"+(s+1)]==Mods[i,0];
                    if(Mods[i,1]!=s || !Fits(i,k) || Mods[i,3]==1 && stock<=0 && !mine)continue;
                    values.Add(Mods[i,0]);texts.Add(ModNames[i]+(Mods[i,4]==1?"（推荐）":"")+(stock>0?" · 库存 "+stock:Mods[i,3]==1?" · 兵工厂":""));
                }
                Refill(mods[s],draft["m"+(s+1)],values,texts);
            }
            for(int b=0;b<4;b++){
                var values=new List<int>{None};var texts=new List<string>{"不使用"};
                for(int g=1;g<=5;g++){
                    values.Add(g);
                    texts.Add(String.Format("{0} +{1}%{2}",Grades[g-1],Bonus[b].Split(' ')[g-1],facts==null?"":" · 库存 "+Number(facts,"boost"+(b+1)+g)));
                }
                Refill(boosts[b],draft["b"+(b+1)],values,texts);
            }
            noboost.Checked=Enumerable.Range(1,4).All(i=>draft["b"+i]==None);
            boostbuy.Checked=draft["boostbuy"]==1;flagbuy.Checked=draft["flagbuy"]==1;noflags.Checked=draft["noflags"]==1;
            var shown=Enumerable.Range(0,FlagNames.Length).Where(i=>k==0 || !Useless[k].Contains(i)).ToArray();
            var rows=shown.Select(i=>FlagNames[i]+(facts==null?"":" · 库存 "+Number(facts,"flag"+i))).ToArray();
            if(!rows.SequenceEqual(flags.Items.Cast<Row>().Select(x=>x.text))){
                flags.Items.Clear();
                for(int i=0;i<shown.Length;i++)flags.Items.Add(new Row{value=shown[i],text=rows[i]});
            }
            for(int i=0;i<shown.Length;i++)flags.SetItemChecked(i,(draft["flags"]>>shown[i]&1)==1);
            for(int i=0;i<3;i++){
                bool on=Sailing(i+1);
                berths[i].Visible=crew[i].Visible=on;
                if(!on)continue;
                berths[i].Text=Tiers[Levels[k][i]]+" "+Names[k][i];
                var values=new List<int>();var texts=new List<string>();
                object list;
                if(facts!=null && facts.TryGetValue("crew"+k,out list) && list is IEnumerable)
                    foreach(var man in ((IEnumerable)list).OfType<Dictionary<string,object>>()){
                        values.Add((int)Number(man,"id"));
                        texts.Add(man["name"]+" · "+Number(man,"points")+(Number(man,"spec")!=Ships[k][i]?" · 需重新训练":""));
                    }
                Refill(crew[i],draft["c"+(i+1)],values,texts);
            }
            int seats=Enumerable.Range(1,3).Count(Sailing);
            all.Enabled=seats>1 && Enumerable.Range(1,3).Any(i=>Sailing(i) && Man(draft["c"+i])!=null);
            all.Checked=draft["all"]==1;
            bool same=Unchanged;
            gap.Text=Gaps!=""?"还未设置："+Gaps:same?"已保存":Saved?"未保存":"";
            save.Enabled=Enabled && Gaps=="" && !same;
            drop.Enabled=Enabled && Saved;
        }finally{filling=false;}
    }
    static void Select(ComboBox box,int value) {
        box.SelectedIndex=box.Items.Cast<Row>().ToList().FindIndex(x=>x.value==value);
    }
    static void Refill(ComboBox box,int value,List<int> values,List<string> texts) {
        // An open list is not rebuilt under the pointer.
        if(box.DroppedDown)return;
        if(!texts.SequenceEqual(box.Items.Cast<Row>().Select(x=>x.text)))Fill(box,value,values,texts);
        else Select(box,value);
        box.DropDownWidth=Math.Max(box.Width,texts.Count==0?0:texts.Max(t=>TextRenderer.MeasureText(t,box.Font).Width)+24);
    }
}
