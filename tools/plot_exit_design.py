"""Render the recorded synthetic design experiment, without game access."""
import json,sys
from pathlib import Path
from math import hypot
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.font_manager import FontProperties
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.control_rollout import MotionParameters,MotionState,Controls,rollout
from wows_autopilot.enemy_hypotheses import EnemyBounds,predict,BRANCHES
report=json.loads((ROOT/'output/exit-design-evaluation.json').read_text())
font=FontProperties(fname='C:/Windows/Fonts/msyh.ttc')
fig,axes=plt.subplots(1,3,figsize=(13,4.8),sharey=True)
for ax,(distance,heading) in zip(axes,((10,0),(10,150),(20,0))):
    case=next(c for c in report['cases'] if c['summary']['initial_distance_km']==distance and c['summary']['initial_own_heading']==heading)
    best=next(a for a in case['alternatives'] if a['name']==case['summary']['best_tested_program'])
    trajectory=rollout(MotionState(**case['own_initial']),[(Controls(**s['controls']),s['seconds']) for s in best['program']],
                       MotionParameters(**report['own_parameters']),initial_controls=Controls(**report['own_initial_controls']))
    series=[]
    for branch in BRANCHES:
        predicted=predict(case['enemy'],trajectory,branch,EnemyBounds(**case['enemy_bounds']))
        series.append([hypot(own.x-enemy['x'],own.north-enemy['north']) for (_,own),enemy in zip(trajectory,predicted['path'])])
    times=[t for t,_ in trajectory];lower=[min(v) for v in zip(*series)];upper=[max(v) for v in zip(*series)]
    ax.fill_between(times,lower,upper,color='#b9d9f0',alpha=.7,label='六种敌方行动下的距离范围')
    ax.plot(times,lower,color='#125684',linewidth=2,label='最不利分支距离')
    ax.axhline(14,color='#43855c',linestyle='--',label='本示例的退出距离条件：14公里')
    ax.axvline(30,color='#777777',linestyle=':',label='短期30秒预测边界')
    title='预先摆好撤离姿态，直线加速' if heading==150 else '40秒转向后加速脱离' if distance==20 else '舰艏朝敌，测试中优先选择倒车'
    ax.set_title(f'起始距离 {distance} 公里\n'+title,fontproperties=font,fontsize=12)
    ax.set_xlabel('时间（秒）',fontproperties=font);ax.set_xlim(0,90);ax.set_ylim(0,30);ax.grid(alpha=.2)
axes[0].set_ylabel('敌我间距（公里）',fontproperties=font)
handles,labels=axes[-1].get_legend_handles_labels();fig.legend(handles,labels,loc='lower center',bbox_to_anchor=(.5,.055),ncol=2,prop=font,frameon=False)
fig.suptitle('离线设计示例：小侧面角度不等于长期退路安全',fontproperties=font,fontsize=16)
fig.text(.5,.015,'合成开阔海域；敌方能力上界为显式假设。曲线不是实测，也不是安全保证。',ha='center',fontproperties=font,fontsize=9)
fig.tight_layout(rect=(0,.24,1,.90));fig.savefig(ROOT/'output/exit-design-summary.png',dpi=160);plt.close(fig)
print(ROOT/'output/exit-design-summary.png')
