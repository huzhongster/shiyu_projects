# -*- coding: utf-8 -*-
"""扫描 pages/**/*.md 的头部元信息表，生成 ui-spec/README.md 索引。"""
import os, re, io

ROOT = r'D:/workbuddy_workplace/黑湖小工单pdf识别/ui-spec'
PAGES = os.path.join(ROOT, 'pages')

ORDER = ['00-壳与通用', '10-SYS系统配置', '20-BAS基础数据', '30-WO生产工单', '35-RPT报工',
         '40-INV库存', '50-PS采销', '60-QC质量', '70-RS报表看板', '80-CFG自定义配置',
         '90-MOB移动端', '95-KIO终端大屏']
TITLE = {
 '00-壳与通用': '全局壳与通用', '10-SYS系统配置': '系统配置 SYS', '20-BAS基础数据': '基础数据 BAS',
 '30-WO生产工单': '生产工单 WO', '35-RPT报工': '报工与工资 RPT', '40-INV库存': '库存管理 INV',
 '50-PS采销': '采购与销售 PUR/SAL', '60-QC质量': '质量与追溯 QC', '70-RS报表看板': '报表看板 RS',
 '80-CFG自定义配置': '自定义配置 CFG', '90-MOB移动端': '移动端 MOB', '95-KIO终端大屏': '终端与大屏 KIO/SCR',
}

def meta(txt):
    def get(k):
        m = re.search(r'\|\s*%s\s*\|\s*([^|\n]+)\|' % re.escape(k), txt)
        return m.group(1).strip() if m else '—'
    name = txt.split('\n', 1)[0].lstrip('# ').strip()
    code = name.split(' ', 1)[0]
    return {
        'code': code,
        'name': name[len(code):].strip(),
        'type': get('页面类型'),
        'entry': get('入口路径'),
        'req': get('对应需求'),
        'prio_icon': get('所属端'),
        'lines': txt.count('\n') + 1,
    }

rows_total = 0
lines_total = 0
out = []
out.append('# 黑湖小工单复刻版 · 前端界面描述文档集\n')
out.append('> 一套可直接交给设计与前端开工的界面规格：设计系统 → 信息架构 → 骨架与状态 → 组件落地 → 88 份逐页面文档。\n')
out.append('图例：类型 `L` 列表 / `F` 表单 / `D` 详情 / `C` 配置 / `B` 看板 / `R` 报表 / `M` 移动。\n')
out.append('\n## 阅读顺序\n')
out.append('| 序号 | 文档 | 作用 |')
out.append('|---|---|---|')
out.append('| 1 | [00 设计系统总纲](00_设计系统总纲.md) | 颜色/字号/间距/组件视觉，令牌唯一事实源（DS-x.y） |')
out.append('| 2 | [01 信息架构与导航](01_信息架构与导航.md) | 端形态、菜单树、88 页编号、跳转动线 |')
out.append('| 3 | [02 页面骨架与状态规范](02_页面骨架与状态规范.md) | 七类骨架、空态文案库、确认分级、断点、权限表现 |')
out.append('| 4 | [03 组件与布局落地规范](03_组件与布局落地规范.md) | DOM/CSS 结构、z-index、虚拟滚动、拖拽阈值、性能预算 |')
out.append('| 5 | [_页面文档模板](_页面文档模板.md) | 新增页面时的九节排版契约 |')
out.append('| 6 | `pages/**` 88 份 | 逐 tab、逐操作项的界面规格 |')

summary = []
for folder in ORDER:
    d = os.path.join(PAGES, folder)
    if not os.path.isdir(d):
        continue
    files = sorted(f for f in os.listdir(d) if f.endswith('.md'))
    if not files:
        continue
    out.append('\n## %s\n' % TITLE.get(folder, folder))
    out.append('| 编号 | 页面 | 类型 | 端 | 入口 | 对应需求 | 行数 |')
    out.append('|---|---|---|---|---|---|---|')
    n = 0
    for f in files:
        p = os.path.join(d, f)
        txt = io.open(p, encoding='utf-8').read()
        m = meta(txt)
        out.append('| [%s](pages/%s/%s) | %s | %s | %s | %s | %s | %d |' % (
            m['code'], folder, f.replace(' ', '%20'), m['name'], m['type'], m['prio_icon'],
            m['entry'], m['req'], m['lines']))
        n += 1
        lines_total += m['lines']
    rows_total += n
    summary.append((TITLE.get(folder, folder), n))

out.append('\n## 规模统计\n')
out.append('| 模块 | 页数 |')
out.append('|---|---|')
for name, n in summary:
    out.append('| %s | %d |' % (name, n))
out.append('| **合计** | **%d** |' % rows_total)
out.append('\n总行数约 %d 行，平均 %.0f 行/页。\n' % (lines_total, lines_total / max(1, rows_total)))

io.open(os.path.join(ROOT, 'README.md'), 'w', encoding='utf-8').write('\n'.join(out))
print('README.md 生成完成：%d 份页面文档，%d 行' % (rows_total, lines_total))
