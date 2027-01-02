using System;
using System.IO;
using System.Linq;
using System.Drawing;
using System.Drawing.Imaging;
using System.Windows.Forms;
using System.Web.Script.Serialization;

// Exercise the actual TaskPanel on a temporary, entirely offline install.
internal static class ContainerSettings {
    static System.Collections.Generic.IEnumerable<Control> All(Control at) {
        foreach(Control c in at.Controls){yield return c;foreach(var inner in All(c))yield return inner;}
    }
    internal static void Draw(TaskPanel form,string file) {
        // Draw the real controls without showing or activating a
        // desktop window. Hidden top-level forms omit children.
        using(var sheet=new Panel{Size=form.ClientSize,BackColor=form.BackColor,Font=form.Font}) {
            var controls=form.Controls.Cast<Control>().ToArray();
            sheet.Controls.AddRange(controls);
            sheet.CreateControl();
            var tabs=controls.OfType<TabControl>().Single();
            for(int n=0;n<tabs.TabCount;n++) {
                tabs.SelectedIndex=n;
                using(var image=new Bitmap(sheet.Width,sheet.Height)) {
                    sheet.DrawToBitmap(image,new Rectangle(Point.Empty,image.Size));
                    image.Save(n==0?file:file.Replace(".png","-"+n+".png"),ImageFormat.Png);
                }
            }
            form.Controls.AddRange(controls);
        }
    }
    [STAThread]
    static int Main(string[] args) {
        Application.EnableVisualStyles();
        var game=Path.GetFullPath(args[0]);
        var build=Path.Combine(game,"bin",Channel.Build.ToString());
        string task=Path.Combine(build,"res_mods","PnFMods","AutoTask");
        Directory.CreateDirectory(task);
        Directory.CreateDirectory(Path.Combine(build,"bin64"));
        Directory.CreateDirectory(Path.Combine(game,"WoWSAutopilot"));
        File.WriteAllText(Path.Combine(build,"bin64","WorldOfWarships64.exe"),"");
        File.WriteAllText(Path.Combine(game,"WoWSAutopilot","solver.py"),"# --control-mode");
        string mode=Path.Combine(task,"control-mode.json");
        TaskPanel.Store(mode,new {schema=1,mode="external"});
        string path=Path.Combine(task,"external-task.json");
        TaskPanel.Store(path,new {schema=1,login_start=false,exit_when_done=false,guard=true,
            ship_choice=3,count=4,daily_plan=new[]{new {mode=1,ship_choice=3,count=4},new {mode=2,ship_choice=6,count=2}}});
        var serializer=new JavaScriptSerializer();
        for(int i=0;i<=4;i++) {
            using(var form=new TaskPanel(game)) {
                var on=All(form).OfType<CheckBox>().Single(c=>c.Text=="自动收集补给箱");
                var type=All(form).OfType<ComboBox>().Single(c=>c.AccessibleName=="每日补给箱种类");
                if(!on.Enabled || type.Items.Count!=4 || type.DropDownStyle!=ComboBoxStyle.DropDownList)return 1;
                if(type.Text!=new[]{"更多煤炭","更多经济奖励","更多信号旗","更多煤炭","试试您的运气"}[i])return 10;
                var cards=All(form).OfType<ListBox>().Single(c=>c.AccessibleName=="自选任务");
                if(cards.Bottom>=cards.Parent.Controls.OfType<Label>().Single(c=>c.Text=="战斗模式").Top)return 11;
                foreach(var control in All(form).OfType<CheckBox>())
                    if(control.Width<TextRenderer.MeasureText(control.Text, control.Font).Width+18){Console.WriteLine(control.Text);return 12;}
                if(i==0 && (on.Checked || type.Enabled || type.SelectedIndex!=2))return 2;
                if(i>0 && (!on.Checked || !type.Enabled || type.SelectedIndex!=i-1))return 3;
                if(i==2 && args.Length>1){

                    Draw(form,args[1]);
                }
                on.Checked=false;
                if(type.Enabled)return 4;
                on.Checked=true;
                if(!type.Enabled)return 5;
                type.SelectedIndex=i%4;
                foreach(string act in new[]{"start","save"}){
                    var obj=form.Settings(act,null,0);
                    string data=serializer.Serialize(obj);
                    if(!data.Contains("\"collect_containers\":true") || !data.Contains("\"container_type\":"+(i%4+1))
                         || !data.Contains("\"mode\":2") || !data.Contains("\"count\":4"))return 6;
                    if(act=="save")TaskPanel.Store(path,obj);
                }
                foreach(float factor in new[]{1f,1.25f,1.6f}){
                    if(factor>1)form.Scale(new SizeF(factor,factor));
                    if(on.Bounds.IntersectsWith(type.Bounds) || type.Right>form.ClientSize.Width)return 7;
                }
            }
        }
        TaskPanel.Store(mode,new {schema=1,mode="internal"});
        using(var form=new TaskPanel(game)){
            if(All(form).OfType<CheckBox>().Any(c=>c.Enabled))return 8;
            if(All(form).OfType<ComboBox>().Any(c=>c.Enabled))return 9;
        }
        return 0;
    }
}
