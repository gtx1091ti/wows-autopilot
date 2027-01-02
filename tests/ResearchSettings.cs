using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Text;
using System.Web.Script.Serialization;
using System.Windows.Forms;

// The external entry decides like the service: same cases, same answers. Entirely offline.
internal static class ResearchSettings {
    static readonly JavaScriptSerializer Json=new JavaScriptSerializer{MaxJsonLength=1<<24};
    static Dictionary<string,object> Part(Dictionary<string,object> row,string key) {object v;return row.TryGetValue(key,out v)?v as Dictionary<string,object>:null;}
    static object Call(object on,string name,params object[] with) {
        return on.GetType().GetMethod(name,BindingFlags.NonPublic|BindingFlags.Instance).Invoke(on,with);
    }
    static T Field<T>(object on,string name) {
        var field=on.GetType().GetField(name,BindingFlags.NonPublic|BindingFlags.Instance);
        return (T)(field!=null?field.GetValue(on):on.GetType().GetProperty(name,BindingFlags.NonPublic|BindingFlags.Instance).GetValue(on,null));
    }
    static int failed;
    static void Same(object want,object got,string what) {
        if(Object.Equals(want,got))return;
        failed++;Console.Error.WriteLine("{0}: expected {1}, got {2}",what,want,got);
    }
    static bool Shown(ResearchPage page,int row) {return row<=Field<IEnumerable<int>>(page,"Sailing").Count();}
    static ComboBox Box(Control page,string name) {return page.Controls.OfType<ComboBox>().Single(c=>c.AccessibleName==name);}
    static Dictionary<string,object> Read(string file) {return Json.Deserialize<Dictionary<string,object>>(File.ReadAllText(file,Encoding.UTF8));}

    [STAThread]
    static int Main(string[] args) {
        Application.EnableVisualStyles();
        var input=Json.Deserialize<Dictionary<string,object>>(File.ReadAllText(args[1],Encoding.UTF8));
        using(var page=new ResearchPage()) {
            // A wide caption once hid the box beside it.
            foreach(var tick in page.Controls.OfType<CheckBox>())
                foreach(Control other in page.Controls)
                    if(other!=tick)Same(false,other.Bounds.IntersectsWith(tick.Bounds),tick.Text+" under "+other.Text);
            foreach(var c in ((System.Collections.ArrayList)input["cases"]).Cast<Dictionary<string,object>>()) {
                string label=Json.Serialize(c["label"]);
                var run=Part(c,"run");
                page.Load(Part(c,"saved"),run,Part(c,"facts"));
                Same(c["ahead"],page.Ahead,label+" resets");
                Same(c["battles"],page.Battles,label+" battles");
                Same(c["crew"],Enumerable.Range(1,4).Count(i=>Box(page,"舰长 "+i).Items.Count>0 && Box(page,"舰长 "+i).SelectedItem!=null && Shown(page,i)),label+" commanders");
                Same(c["consent"],page.Gaps.Contains("同意自动重置"),label+" consent");
                Same(c["ready"],page.Gaps=="",label+" complete "+page.Gaps);
                var values=page.Values(2000);
                Same(c["stamp"],values["stamp"],label+" stamp");
                Same(ResearchPage.Keys.Length,values.Count,label+" keys");
                if(page.Gaps=="")Same((int)c["ahead"]>0?1:0,values["agree"],label+" stored consent");
                if((bool)c["ready"])Same(!(bool)run["done"],page.Unchanged,label+" unchanged");
            }
            // By hand, from nothing.
            page.Load(null,null,Part(input,"facts"));
            Same(false,page.Saved,"saved");
            Box(page,"线路").SelectedIndex=1;
            Same(true,page.Gaps.StartsWith("起点") && page.Gaps.Contains("配件") && page.Gaps.Contains("舰长"),"gaps "+page.Gaps);
            for(int i=1;i<=6;i++)Box(page,"槽位 "+i).SelectedIndex=0;
            page.Controls.OfType<CheckBox>().Single(c=>c.Text=="不携带信号旗").Checked=true;
            page.Controls.OfType<CheckBox>().Single(c=>c.Text=="不携带加成").Checked=true;
            Box(page,"舰长 1").SelectedIndex=0;
            page.Controls.OfType<CheckBox>().Single(c=>c.Text=="将该舰长应用到全部舰船").Checked=true;
            Same("起点、重新训练方式",page.Gaps,"one commander for all");Same(false,page.save.Enabled,"no saving without a start");
            Box(page,"起点").SelectedIndex=0;
            Same("重新训练方式",page.Gaps,"start chosen");
            Box(page,"重新训练方式").SelectedIndex=2;
            Same("",page.Gaps,"complete");
            var made=page.Values(5);
            Same(made["c1"],made["c2"],"same commander");Same(0,made["c3"],"no third ship");Same(1,made["noflags"],"no flags");Same(9,made["b4"],"no bonus");
            var flags=page.Controls.OfType<CheckedListBox>().Single();
            for(int i=0;i<flags.Items.Count;i++)flags.SetItemChecked(i,true);
            page.Show();
            Same(8,flags.CheckedItems.Count,"at most eight");Same(0,page.Values(5)["noflags"],"a flag ends carrying none");
            page.Controls.OfType<NumericUpDown>().Single().Value=2;
            Same("同意自动重置",page.Gaps,"two rounds need consent");
            Box(page,"线路").SelectedIndex=0;
            Same(1,page.Values(5)["rounds"],"another line starts with one round");
            // The first ship of every round. A plan from before the choice keeps its own, with its commanders in their places.
            var seven=((System.Collections.ArrayList)input["cases"]).Cast<Dictionary<string,object>>().First(c=>Json.Serialize(c["label"])=="[1,7,1,1,0,-1,0]");
            var early=new Dictionary<string,object>(Part(seven,"saved"));early.Remove("start");early.Remove("c4");
            page.Load(early,Part(seven,"run"),Part(seven,"facts"));
            Same("",page.Gaps,"older plan is complete");Same(true,page.Unchanged,"older plan is saved");Same(7,page.Values(5)["start"],"older start");
            Box(page,"起点").SelectedIndex=0;
            Same("舰长",page.Gaps,"the ship below needs its own commander");Same(false,page.Unchanged,"another start to save");
            Box(page,"舰长 1").SelectedIndex=0;
            Same("",page.Gaps,"complete again");Same(5,page.Values(5)["c4"],"its own key");Same(5,page.Values(5)["c1"],"the others stay");
            Box(page,"起点").SelectedIndex=3;
            Same(9,page.Values(5)["start"],"tier nine");Same("",page.Gaps,"one commander");
            Box(page,"线路").SelectedIndex=1;
            Same(0,page.Values(5)["start"],"the start of another line is for the player to choose");Same(0,page.Values(5)["c4"],"without commanders");
            // A line with a choice of consumables starts with the client's own; an older plan means the same.
            var supply=Box(page,"消耗品");
            var third=((System.Collections.ArrayList)input["cases"]).Cast<Dictionary<string,object>>().First(c=>Json.Serialize(c["label"])=="[3,6,1,1,0,-1,0]");
            var plain=new Dictionary<string,object>(Part(third,"saved"));plain.Remove("item");
            page.Load(plain,Part(third,"run"),Part(third,"facts"));
            Same(16,page.Values(5)["item"],"the client's own");Same(true,page.Unchanged,"older plan is saved");Same("",page.Gaps,"nothing missing");
            supply.SelectedIndex=1;
            Same(87,page.Values(5)["item"],"the other one");Same(false,page.Unchanged,"another consumable to save");
            Box(page,"线路").SelectedIndex=0;
            Same(0,page.Values(5)["item"],"nothing to choose");
            // The top hull. A plan saved before the choice existed buys it and has nothing new to save.
            var full=page.Controls.OfType<CheckBox>().Single(c=>c.Text=="购买完全体");
            var older=((System.Collections.ArrayList)input["cases"]).Cast<Dictionary<string,object>>().First(c=>(bool)c["ready"] && !(bool)Part(c,"run")["done"] && (int)Part(c,"saved")["stock"]==0);
            var plan=new Dictionary<string,object>(Part(older,"saved"));plan.Remove("stock");
            page.Load(plan,Part(older,"run"),Part(older,"facts"));
            Same(true,full.Checked,"bought unless told otherwise");Same(true,page.Unchanged,"older plan is saved");
            full.Checked=false;
            Same(1,page.Values(5)["stock"],"stock hull");Same(false,page.Unchanged,"a change to save");Same(older["stamp"],page.Values(5)["stamp"],"the rounds go on");
            full.Checked=true;
            Same(0,page.Values(5)["stock"],"top hull again");Same(true,page.Unchanged,"back as saved");
        }
        // The whole window on a temporary install.
        var game=Path.GetFullPath(args[0]);
        string build=Path.Combine(game,"bin",Channel.Build.ToString()),task=Path.Combine(build,"res_mods","PnFMods","AutoTask");
        foreach(string d in new[]{task,Path.Combine(build,"bin64"),Path.Combine(game,"WoWSAutopilot")})Directory.CreateDirectory(d);
        File.WriteAllText(Path.Combine(build,"bin64","WorldOfWarships64.exe"),"");
        File.WriteAllText(Path.Combine(game,"WoWSAutopilot","solver.py"),"# --control-mode");
        string config=Path.Combine(task,"external-task.json");
        TaskPanel.Store(Path.Combine(task,"control-mode.json"),new {schema=1,mode="external"});
        TaskPanel.Store(Path.Combine(task,"research-facts.json"),input["facts"]);
        TaskPanel.Store(config,new {schema=1,login_start=false,exit_when_done=false,guard=true,ship_choice=3,count=4,
            daily_plan=new[]{new {mode=1,ship_choice=3,count=4},new {mode=2,ship_choice=6,count=2}}});
        var first=((System.Collections.ArrayList)input["cases"]).Cast<Dictionary<string,object>>().First(c=>(bool)c["ready"] && !(bool)Part(c,"run")["done"]);
        using(var form=new TaskPanel(game)) {
            var research=Field<ResearchPage>(form,"research");
            var order=Field<ListBox>(form,"order");
            Same(2,order.Items.Count,"cards only");
            research.Load(Part(first,"saved"),null,Part(first,"facts"));
            Call(form,"KeepResearch",true);
            var row=Read(config);
            Same(2,(int)row["research_after"],"the research comes last");
            Same(Json.Serialize(Part(first,"saved")["m6"]),Json.Serialize(Part(row,"research")["m6"]),"stored");
            Same(ResearchPage.Keys.Length,Part(row,"research").Count,"stored keys");
            Same("save",row["action"],"no start by saving");
            var record=Read(Path.Combine(task,"research-record.json"));
            Same(Part(row,"research")["stamp"],record["stamp"],"record of the new plan");Same(0,record["lost"],"record is known");
            Same(3,order.Items.Count,"research row");
            order.SelectedIndex=2;Call(form,"MoveRow",-1);Call(form,"MoveRow",-1);
            Same(0,order.SelectedIndex,"moved up");
            order.SelectedIndex=1;Call(form,"MoveRow",1);
            var again=(Dictionary<string,object>)form.Settings("save",null,0);
            Same(0,again["research_after"],"research first");
            var cards=(List<TaskPanel.Card>)again["daily_plan"];
            Same("6,3",String.Join(",",cards.Select(c=>c.ship_choice)),"cards change places around it");
            Same(Part(row,"research")["stamp"],((Dictionary<string,object>)again["research"])["stamp"],"the other save keeps it");
            string text=Json.Serialize(again);
            Same(true,text.Contains("\"pace\":{\"capped\":0,\"cap\":20,\"timed\":0,\"play\":120,\"rest\":30}"),"pace "+text);
            Same(true,Encoding.UTF8.GetByteCount(text)<4096,"size");
            // A ship that left the port stays in the plan, marked in both lists. In battle the last view holds.
            string live=Path.Combine(task,"auto-task.json");
            var queue=Field<ListBox>(form,"queue");
            TaskPanel.Store(live,new {absent=new[]{1,3}});
            Call(form,"RefreshState");
            Same("False,True",String.Join(",",queue.Items.Cast<string>().Select(t=>t.Contains("不可用"))),"marked card");
            Same("False,False,True",String.Join(",",order.Items.Cast<string>().Select(t=>t.Contains("不可用"))),"marked row");
            TaskPanel.Store(live,new {absent=(int[])null});
            Call(form,"RefreshState");
            Same(true,((string)queue.Items[1]).Contains("不可用"),"unknown keeps the last view");
            Same(Json.Serialize(again["daily_plan"]),Json.Serialize(((Dictionary<string,object>)form.Settings("save",null,0))["daily_plan"]),"the plan itself is untouched");
            TaskPanel.Store(live,new {absent=new[]{6},bare=new[]{6,3}});
            Call(form,"RefreshState");
            Same("1,1",queue.Items.Cast<string>().Count(t=>t.Contains("无舰长"))+","+queue.Items.Cast<string>().Count(t=>t.Contains("不可用")),"no commander aboard");
            TaskPanel.Store(live,new {absent=new int[0]});
            Call(form,"RefreshState");
            Same(false,queue.Items.Cast<string>().Any(t=>t.Contains("不可用")),"back in port");
            if(args.Length>2){
                TaskPanel.Store(live,new {research=Part(first,"run"),absent=new[]{3}});
                Call(form,"RefreshState");
                ContainerSettings.Draw(form,args[2]);
            }
            Call(form,"KeepResearch",false);
            Same(null,Part(Read(config),"research"),"removed");
            Same(2,order.Items.Count,"cards stay");
        }
        return failed==0?0:1;
    }
}
