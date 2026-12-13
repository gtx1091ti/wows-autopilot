"""Render the offline game-motion comparison and export its paired observations."""
import csv,json,statistics
from pathlib import Path
from collections import defaultdict
import numpy as np

REPORTS=Path(__file__).resolve().parents[1]/'output/wp-reports'
def load(name):return json.loads((REPORTS/name).read_bytes())
def percentile(rows):return np.percentile(rows,[50,95])
def fmt(v):return f'{v[0]:.2f} / {v[1]:.2f}'


def main():
    result=load('two-second-result.json')
    cold=result['cold'];groups=result['groups']['all'];data=result['windows']
    before=load('two-second-yaw-only.json')
    assert [(r['capture'],r['target'],r['t']) for r in data]==[(r['capture'],r['target'],r['t']) for r in before['windows']]
    labels={'all':'全部','0-10':'低于 10 节','10-20':'10 至不足 20 节','20-30':'20 至不足 30 节','30+':'30 节及以上',
            'steady':'近似匀速','accelerating':'加速','decelerating':'减速','straight':'近似直航','turn':'一般转向',
            'hard_turn':'快速转向','turn_accelerating':'转向并加速','turn_decelerating':'转向并减速'}
    report=['# 两秒观测与预瞄误差 · 离线配对回放','',
        '## 结果','',
        f"扫描 {len(result['captures'])} 份非对称战斗记录。能配对的有 {groups['all']['battles']} 局、{groups['all']['subjects']} 个局内目标、{len(set(r['parameter_id'] for r in data))} 种舰船参数，共 {len(data):,} 个窗口。窗口存在重叠，不能视为独立试验。",'',
        '下表为游戏内水平误差，单位为米。每格为中位数 / 95 分位，数值越小越好。各分组分别统计，不能相加。原模型使用同一时刻记录的完整运动状态，历史至少 4.5 秒。最后两列对比不假设知道真实舵令。','',
        '|状态|窗口|局内目标|原模型预瞄|两秒预瞄|','|---|---:|---:|---:|---:|']
    for key,name in labels.items():
        v=groups[key]
        report.append(f"|{name}|{v['n']}|{v['subjects']}|{fmt(v['original'])}|{fmt(v['short'])}|")
    report+=['','## 按记录来源复查','','|来源|窗口|原模型预瞄|两秒预瞄|','|---|---:|---:|---:|']
    for key,name in [('older','12 月 10 日前'),('host','12 月 10 日本机'),('vm','12 月 12 日虚拟机')]:
        v=result['groups'][key]['all']
        report.append(f"|{name}|{v['n']}|{fmt(v['original'])}|{fmt(v['short'])}|")
    report+=['','## 首次取得预测的时间','',
        f"在 {cold['spans']} 个连续观测至少 2 秒的片段中，{cold['within_two_seconds']} 个在首个有效样本后两秒内可计算。成功片段中位用时 {cold['median_s']:.2f} 秒，95 分位 {cold['p95_s']:.2f} 秒。其余片段中，{cold['misses']['gap']} 个有大于 0.5 秒的空洞，{cold['misses']['too_few_samples']} 个不足 10 个样本，{cold['misses']['insufficient_time_span']} 个时间跨度不足。未把缺失时刻插值成输入。",'',
        '以上计时从第一份可用的瞄准观测开始。没有包含目标出现到第一次投影、炮塔转动、换弹、装填或输入确认。它衡量能否获得运动解，不代表一定能在两秒内发射。','',
        '## 航迹与体位','',
        '用观察到的船体中心位置拟合航迹，用舰艏方位拟合旋转。两秒内轨迹弯曲量小，横向噪声会放大。新版用横向残差给航迹方向修正加权，不求解敌舰船钟或舵令。中心运动的后续转向仍以近期舰艏转速为参考，无法预知突然反舵。','',
        f"航速至少 30 节时，直接用舰艏转速修正航迹的误差是 {fmt(before['groups']['all']['30+']['short'])} 米，加入位置轨迹约束后是 {fmt(groups['30+']['short'])} 米。高速组中位数仍略逊于旧模型。低于 10 节的组只有 5 个目标，尾部误差仍偏大。",'',
        '在 20261210T102804821409Z 第 332.18 至 333.13 秒，目标 40059 的舰艏向右转约 5.86°，中心仍向左移动约 16.25 米。按舰长还原，船头向左约 2.67 米，船尾向左约 29.82 米。端点为几何推算，不能证明内部物理求解顺序。','',
        '## 可复核口径','',
        '- 以原记录同一目标、同一时刻、同一飞行时间、同一船体部位重算水平位置。用后续同目标、时间间隔不超过 0.35 秒的相邻校准位置及方位做参考。未来观测只用于评分。原模型和新模型使用相同部位，排除选择变化的影响。',
        '- 速度按过去 4.5 秒后半段的位置斜率分组。加减速按前后半段的速率变化估计，阈值为 ±0.3 节/秒。转向按舰艏角变化率绝对值分组，低于 0.5°/秒为近似直航，达到 2°/秒为快速转向。这些是分析分组，不是实际档位。两秒估计本身不读取分组信息。',
        '- 比较用的两秒窗口有 12 至 20 个实测点，中位数 19 个。重置边界包含目标切换和已插入的射击输入。丢失视野、未来位置缺失、时间断层等不可评分情况单独排除。持续可见目标更容易被纳入。未用本舰 60 Hz 采样代替敌舰数据。',
        '- 战斗模式中，宽视野跟随与火控观测分离。至少一座可用或接近装好且朝向目标附近的炮塔才启动。长装填时只跟随，大致在准备开镜前两秒开始采样。目标切换或射击后清除历史。历史积累足够后允许使用更长窗口，保留姿态、锁定、遮挡、装填和新鲜度复核。',
        '- 这是冷启动算法和旧模型的回放对比，使用了旧录像原有采样时间。没有模拟整局胜率或证明实际开火延迟，不保证不同战局同样改善。候选方案在这批记录上比较过，尚缺独立实机验证。','',
        '[重放工具](../../tools/replay_two_second_motion.py) · [逐窗口 JSON](two-second-result.json) · [逐窗口 CSV](two-second-pairs.csv) · [窗口资格复核](two-second-gate.json)']
    (REPORTS/'two-second-motion-review.md').write_text('\n'.join(report)+'\n',encoding='utf8')
    rows=[{**{k:v for k,v in r.items() if k!='diagnostic'},**r['diagnostic']} for r in data]
    with (REPORTS/'two-second-pairs.csv').open('w',newline='',encoding='utf-8-sig') as f:
        writer=csv.DictWriter(f,fieldnames=list(rows[0]));writer.writeheader();writer.writerows(rows)


if __name__=='__main__':main()

