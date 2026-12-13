"""Write a paired, auditable non-interactive summary and flat CSV from the local experiment."""
import csv,json
from pathlib import Path
import numpy as np

BASE=Path(__file__).resolve().parents[1]/'output/wp-reports'
def read(name):return json.loads((BASE/name).read_bytes())
def pair(values):
    x,y=np.percentile(values,[50,95])
    return f'{x:.2f} / {y:.2f}'


def main():
    old=read('two-second-result.json')
    new=read('two-second-bounded.json')
    cold=read('trajectory-cold-bounded.json')['summary']
    rows=[]
    for a,b in zip(old['windows'],new['windows'],strict=True):
        keys=('capture','target','parameter_id','t','h','part','span','samples','speed_band','change','rotation')
        if any(a[k]!=b[k] for k in keys):raise ValueError('unpaired observations')
        d=a['diagnostic']
        rows.append(dict({k:a[k] for k in keys},old_m=a['short'],preaim_m=b['short'],final_m=b['short_final'],
            along_m=d['new_along'],cross_m=d['new_cross'],future_direction_gap_deg_s=abs(d['yaw_new']-d['yaw_future']),
            future_chord_gap_kn=abs(d['v_new']-d['future_chord_kn']),fit_residual_m=d['residual_m']))
    worst=max(abs(r['final_m']-r['old_m']) for r in rows)
    if max(r['span'] for r in rows)>2 or worst>10.0001:raise ValueError('exceeded observation or offset bound')
    with (BASE/'trajectory-pairs.csv').open('w',newline='',encoding='utf-8-sig') as f:
        writer=csv.DictWriter(f,fieldnames=list(rows[0]));writer.writeheader();writer.writerows(rows)
    share=sum(r['along_m']**2 for r in rows)/sum(r['old_m']**2 for r in rows)
    tail=sorted(rows,key=lambda r:-r['old_m'])[:int(np.ceil(.05*len(rows)))]
    change=[r for r in rows if r['future_direction_gap_deg_s']>=1]
    stable=[r for r in rows if r['future_direction_gap_deg_s']<1]
    lines=['# 两秒观测的剩余误差与修正','',
        '复核对象为上一版两秒模型。全局观察仍用于选敌，火控拟合只使用所选目标最近两秒内的有效位置和舰艏方向。没有增加等待时间或读取对手操作。','',
        '## 误差来自哪里','',
        f"- 以目标未来实际净位移方向为纵轴，沿该轴的平方误差占 {share:.1%}。纵向绝对误差中位数和 95 分位为 {pair([abs(r['along_m']) for r in rows])} 米，横向为 {pair([abs(r['cross_m']) for r in rows])} 米。",
        f"- 最大的 {len(tail)} 个误差中，有 {sum(r['future_chord_gap_kn']>3 for r in tail)} 个窗口的当前估速与后续净位移折算速度相差超过 3 节，有 {sum(r['future_direction_gap_deg_s']>1 for r in tail)} 个窗口的转向率与后续平均转向率相差超过 1°/秒。这两类会重叠。净位移速度也会受弯曲航迹影响，不能据此认定对方改变了船钟。",
        f"- 当前与后续平均转向率相差至少 1°/秒的 {len(change)} 个窗口，原误差为 {pair([r['old_m'] for r in change])} 米，其余 {len(stable)} 个窗口为 {pair([r['old_m'] for r in stable])} 米。未来数据只用于复盘，不能证明每次都是突发改令。",'',
        '## 具体改动','',
        '1. 用最近两秒的拟合终点平滑最后一个观测点的抖动。保留原始位置和时间戳，避免重复补偿。',
        '2. 最终确认阶段才考虑延续短时速度变化。要求前后半段速度趋势同向，且纵向变化超过拟合噪声的三倍。速度变化以一秒为时间常数衰减，受速度上界约束。',
        '3. 起点与速度两项新增修正共享 10 米的幅度上限。它约束的是相对上一版的偏移，不是实际误差上限。新数据不完整时不向两秒之前借样本。','',
        '## 同一窗口的对照','',
        '扫描 39 份记录，24 局、59 个局内目标、36 种舰船参数提供了 2,091 个可配对窗口。每格是水平误差的中位数 / 95 分位，单位为游戏内米。预瞄不延续加速度，最终估计才应用有证据的速度变化。','',
        '|分组|窗口|上一版两秒|新预瞄|新最终估计|','|---|---:|---:|---:|---:|']
    groups={'全部':rows}
    for k,l,h in [('飞行 < 3 秒',0,3),('3 至不足 5 秒',3,5),('5 至不足 7 秒',5,7),('至少 7 秒',7,20)]:
        groups[k]=[r for r in rows if l<=r['h']<h]
    for k,name in [('0-10','低于 10 节'),('10-20','10 至不足 20 节'),('20-30','20 至不足 30 节'),('30+','30 节及以上'),
                   ('steady','近似匀速'),('accelerating','加速'),('decelerating','减速'),('straight','直航'),('turn','一般转向'),('hard_turn','快速转向')]:
        groups[name]=[r for r in rows if k in (r['rotation'],r['change'],r['speed_band'])]
    groups['虚拟机子集']=[r for r in rows if '20261212T' in r['capture']]
    for k,values in groups.items():
        lines.append('|'+k+'|'+str(len(values))+'|'+'|'.join(pair([r[key] for r in values]) for key in ('old_m','preaim_m','final_m'))+'|')
    lines.extend(['','## 新目标与局限',''])
    for key,label in [('all','此前未纳入长历史配对的新接触片段'),('first_two_seconds','其中，首次观测后 2 秒内的片段')]:
        data=cold[key]
        lines.append(f"- {label}共有 {data['n']} 个窗口。中位数从 {data['original'][0]:.2f} 米变为 {data['final'][0]:.2f} 米，95 分位从 {data['original'][1]:.2f} 米变为 {data['final'][1]:.2f} 米。")
    lines+=['','同一目标的窗口可能重叠，新接触片段也来自同一批历史档案。各分组不能相加。以上是轨迹误差，不是实际命中率。对手在观测结束后的突然转向、减速，以及小样本高速与低速场景仍需新录像验证。','',
        '[逐窗口数据](trajectory-pairs.csv) · [修正后原始结果](two-second-bounded.json) · [误差分解](trajectory-residuals.json) · [新接触片段复核](trajectory-cold-bounded.json) · [开镜缺样试验](trajectory-zoom-gaps.json)']
    (BASE/'trajectory-residual-review.md').write_text('\n'.join(lines),encoding='utf8')


if __name__=='__main__':main()

