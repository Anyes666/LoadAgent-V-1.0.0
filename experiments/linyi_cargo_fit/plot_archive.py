import argparse
import json
from pathlib import Path

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle, FancyBboxPatch

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / 'docs/research/临沂货物适配_LY-CARGO-FIT-1.2/figures'


def main():
    parser = argparse.ArgumentParser(description='绘制企业档案两层证据分布')
    parser.add_argument('batch', type=Path, help='包含 summary.json 的批次目录')
    args = parser.parse_args()
    data = json.loads((args.batch / 'summary.json').read_text(encoding='utf-8'))
    hist = data['files']['history']
    counts = hist['status_counts']
    archive = data['files']['archive']['matched']
    geo = archive['geometry']
    total = hist['cohort_waybills']
    first = [counts['IN_RANGE_BOTH'], counts['OUTSIDE_EITHER'], counts['LOW_SUPPORT'], counts['NO_REFERENCE']]
    second = [geo['UNRESOLVED_NAME'], geo['GENERATED_SYNTHETIC'], geo['GENERATED_REVIEW_REQUIRED']]
    if counts['INVALID_CURRENT'] != 0 or sum(first) != total or sum(second) != total or archive['tickets'] != total:
        raise ValueError('批次类别或分母不符合本图的数据契约')

    plt.rcParams.update({'font.sans-serif': ['Microsoft YaHei', 'SimHei', 'DejaVu Sans'],
                         'axes.unicode_minus': False, 'svg.fonttype': 'none'})
    navy, muted, teal, amber = '#193d61', '#62829d', '#1b7e7b', '#d18d38'
    fig = plt.figure(figsize=(18, 10), facecolor='white')
    ax = fig.add_axes([0, 0, 1, 1]); ax.set_xlim(0, 1800); ax.set_ylim(0, 1000); ax.axis('off')
    def txt(x, y, s, size=20, color=navy, weight='normal', **kw):
        ax.text(x, y, s, fontsize=size, color=color, fontweight=weight, va='center', **kw)
    def bar(y, values, colors):
        x = 72
        width = 1656
        for n, c in zip(values, colors):
            w = width * n / total
            ax.add_patch(Rectangle((x, y), w, 67, facecolor=c, edgecolor='white', linewidth=2))
            x += w
    def legend(x, y, color, label, value):
        ax.add_patch(Rectangle((x, y-7), 14, 14, facecolor=color))
        txt(x+23, y, f'{label}  {value:,} 票', 17)
    txt(72, 945, '企业样本的两层档案证据', 29, weight='bold')
    txt(72, 902, f'同一批 {total:,} 票的历史申报对照与旧几何状态', 19, color=muted)
    ax.plot([72, 1728], [865, 865], color='#d7e3eb', lw=1.4)

    txt(72, 824, '历史同名对照', 24, weight='bold')
    txt(72, 787, f"2025 年 7 月历史申报  ·  可比 {first[0]+first[1]:,} / {total:,} 票", 18, color=muted)
    bar(688, first, [teal, amber, '#aebfcc', '#dce5eb'])
    txt(72+1656*first[0]/total/2, 721, f'{first[0]:,}', 23, 'white', 'bold', ha='center')
    txt(72+1656*(first[0]+first[1]/2)/total, 721, str(first[1]), 20, 'white', 'bold', ha='center')
    legend(72, 651, teal, '双项区间内', first[0])
    legend(430, 651, amber, '至少一项在区间外', first[1])
    legend(940, 651, '#aebfcc', '有效同名不足 20', first[2])
    legend(1390, 651, '#dce5eb', '无可用同名', first[3])
    txt(72, 611, '按单件申报重量与体积对照同名历史 5%–95% 区间，区间边界含在内', 17, color=muted)

    ax.plot([72, 1728], [575, 575], color='#d7e3eb', lw=1.2)
    txt(72, 535, '同源旧几何状态', 24, weight='bold')
    txt(72, 498, f'同一批样本的旧几何记录  ·  分母 {total:,} 票', 18, color=muted)
    bar(399, second, ['#66839a', '#51a29b', '#dcad68'])
    txt(72+1656*second[0]/total/2, 432, f'{second[0]:,}', 23, 'white', 'bold', ha='center')
    txt(72+1656*(second[0]+second[1]/2)/total, 432, str(second[1]), 20, 'white', 'bold', ha='center')
    legend(72, 361, '#66839a', '外形未明', second[0])
    legend(430, 361, '#51a29b', '合成', second[1])
    legend(790, 361, '#dcad68', '合成带复核标记', second[2])
    txt(1370, 361, f"实测几何  {archive['measured']} 票", 17, weight='bold')

    ax.add_patch(FancyBboxPatch((72, 132), 1656, 165, boxstyle='round,pad=0,rounding_size=14', facecolor='#f2f6f8', edgecolor='none'))
    txt(96, 260, '两层均以同一批 1,399 票为分母，分别描述不同证据，不是漏斗，也不能假定相互独立。', 18, weight='bold')
    txt(96, 218, '同名历史区间仅描述申报分布，同名可能包含不同货物与包装，不能作为包装真值。', 18)
    txt(96, 176, '旧几何为同源模型记录，合成不等于实测，不能据此确认真实外形或设备适配。', 18, color=muted)
    OUT.mkdir(parents=True, exist_ok=True)
    fig.savefig(OUT / 'archive.png', dpi=100, facecolor='white')
    fig.savefig(OUT / 'archive.svg', facecolor='white')
    plt.close(fig)


if __name__ == '__main__':
    main()
