import argparse
import json
from pathlib import Path

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch, Rectangle

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_OUTPUT = ROOT / 'docs/research/临沂货物适配_LY-CARGO-FIT-1.2/figures'


def main():
    parser = argparse.ArgumentParser(description='绘制时钟档案回顾误差图')
    parser.add_argument('batch', type=Path, help='包含 clock_mask.json 的附批目录')
    parser.add_argument('--output-dir', type=Path, default=DEFAULT_OUTPUT, help='图像输出目录')
    args = parser.parse_args()
    data = json.loads((args.batch / 'clock_mask.json').read_text(encoding='utf-8'))
    rows = [data['opening_only']] + [data['per_seed'][str(seed)] for seed in (101, 202, 303)]
    n = data['test']['tickets']
    if any(row['scored'] != n for row in rows):
        raise ValueError('各方法的计分分母不一致')
    med = [row['median_absolute_error_s'] for row in rows]
    p95 = [row['p95_absolute_error_s'] for row in rows]
    hits = [row['within_5min'] for row in rows]
    plt.rcParams.update({'font.sans-serif': ['Microsoft YaHei', 'SimHei', 'DejaVu Sans'],
                         'axes.unicode_minus': False, 'svg.fonttype': 'none'})
    navy, muted, teal, amber = '#193d61', '#62829d', '#1b7e7b', '#d18d38'
    fig = plt.figure(figsize=(18, 10), facecolor='white')
    ax = fig.add_axes([0, 0, 1, 1]); ax.set_xlim(0, 1800); ax.set_ylim(0, 1000); ax.axis('off')
    def txt(x, y, s, size=20, color=navy, weight='normal', **kw):
        ax.text(x, y, s, fontsize=size, color=color, fontweight=weight, va='center', **kw)
    txt(72, 945, '档案回顾中的入库时刻误差', 29, weight='bold')
    txt(72, 901, f'2025 年 7 月 21–27 日  ·  同一批 {n:,} 票  ·  按入库记录评分', 19, color=muted)
    ax.plot([72, 1728], [865, 865], color='#d7e3eb', lw=1.4)
    panels = [(365, '中位绝对误差', '秒  ·  越小越好', med, max(80, max(med)*1.12)),
              (825, 'P95 绝对误差', '秒  ·  越小越好', p95, max(p95)*1.15),
              (1285, '±5 分钟内命中', f'票 / {n}  ·  越多越好', hits, n)]
    for x, title, sub, values, limit in panels:
        txt(x, 818, title, 22, weight='bold')
        txt(x, 781, sub, 17, color=muted)
        for i, value in enumerate(values):
            y = 703 - i*105
            ax.add_patch(Rectangle((x, y-19), 310, 38, facecolor='#edf2f5', edgecolor='none'))
            ax.add_patch(Rectangle((x, y-19), 310*value/limit, 38,
                                   facecolor=muted if i == 0 else teal, edgecolor='none'))
            formatted = f'{value:,.0f}'
            txt(x+325, y, formatted, 19, weight='bold')
    for i, label in enumerate(['开单直接代理', '时钟 101', '时钟 202', '时钟 303']):
        txt(72, 703-i*105, label, 19, weight='bold' if i == 0 else 'normal')
    ax.add_patch(FancyBboxPatch((72, 125), 1656, 132, boxstyle='round,pad=0,rounding_size=14', facecolor='#f2f6f8', edgecolor='none'))
    txt(96, 220, '与开单直接代理相比，三个时钟的中位误差更小，但 P95 更大，±5 分钟内命中更少。', 18, weight='bold')
    txt(96, 179, '这是 2025 年档案回顾，按历史入库记录评分，非独立验证，也不是 2026 年企业真值。', 18, color=muted)
    args.output_dir.mkdir(parents=True, exist_ok=True)
    fig.savefig(args.output_dir / 'clock_mask.png', dpi=100, facecolor='white')
    fig.savefig(args.output_dir / 'clock_mask.svg', facecolor='white')
    plt.close(fig)


if __name__ == '__main__':
    main()
