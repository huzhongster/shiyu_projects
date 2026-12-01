# -*- coding: utf-8 -*-
"""ui-spec 交付物机械校验：完整性、九节结构、操作项表格、禁用词、DS 引用。"""
import os, re, sys, io, json

ROOT = r'D:/workbuddy_workplace/黑湖小工单pdf识别/ui-spec'
PAGES = os.path.join(ROOT, 'pages')

EXPECT = {
 '00-壳与通用': ['SH-01','SH-02','SH-03','SH-04','SH-05'],
 '10-SYS系统配置': ['SYS-01','SYS-02','SYS-03','SYS-04','SYS-05','SYS-06','SYS-07','SYS-08'],
 '20-BAS基础数据': ['BAS-%02d' % i for i in range(1,14)],
 '30-WO生产工单': ['WO-%02d' % i for i in range(1,11)],
 '35-RPT报工': ['RPT-%02d' % i for i in range(1,6)],
 '40-INV库存': ['INV-%02d' % i for i in range(1,11)],
 '50-PS采销': ['PUR-01','PUR-02','SAL-01','SAL-02','SAL-03'],
 '60-QC质量': ['QC-%02d' % i for i in range(1,5)],
 '70-RS报表看板': ['RS-%02d' % i for i in range(1,12)],
 '80-CFG自定义配置': ['CFG-%02d' % i for i in range(1,10)],
 '90-MOB移动端': ['MOB-%02d' % i for i in range(1,7)],
 '95-KIO终端大屏': ['KIO-01','SCR-01'],
}
SECTIONS = ['## 1 页面定位','## 2 骨架与栅格','## 3 区块拆解','## 4 操作项逐条规格',
            '## 5 状态与反馈矩阵','## 6 空态、异常与边界','## 7 响应式与角色差异',
            '## 8 组件与令牌引用','## 9 验收清单']
BAD_WORDS = ['赋能','闭环','抓手','打法','适当','合理','美观','科技感','沉浸式','极致']
# 真 emoji（排除 ☐ ✓ ● ○ ◔ → ▲ 等排版符号）
EMOJI = re.compile('[\U0001F000-\U0001FAFF\u2699\u26a0\u2705\u274c\u2757\u2764'
                   '\u2728\u2b50\u25b6\ufe0f]')

def read(p):
    with io.open(p, encoding='utf-8') as f:
        return f.read()

def main():
    report = {'missing': [], 'thin': [], 'no_section': [], 'op_table_bad': [],
              'bad_words': [], 'emoji': [], 'ok': [], 'lines': {}}
    ds_valid = set()
    p00 = os.path.join(ROOT, '00_设计系统总纲.md')
    if os.path.exists(p00):
        ds_valid = set(re.findall(r'DS-(\d+\.\d+)', read(p00)))
    ds_bad = []

    for folder, codes in EXPECT.items():
        d = os.path.join(PAGES, folder)
        for code in codes:
            hits = []
            if os.path.isdir(d):
                for fn in os.listdir(d):
                    if fn.startswith(code) and fn.endswith('.md'):
                        hits.append(os.path.join(d, fn))
            if not hits:
                report['missing'].append('%s/%s' % (folder, code))
                continue
            path = hits[0]
            txt = read(path)
            n = txt.count('\n') + 1
            report['lines'][code] = n
            if n < 100:
                report['thin'].append('%s(%d)' % (code, n))
            miss = [s for s in SECTIONS if s not in txt]
            if miss:
                report['no_section'].append('%s 缺: %s' % (code, '、'.join(m[:6] for m in miss)))
            # 操作项表：至少 3 个本页编号的操作项
            ops = re.findall(r'\|\s*%s-A\d{2}\s*\|' % code, txt)
            if len(ops) < 3:
                report['op_table_bad'].append('%s(仅%d项)' % (code, len(ops)))
            # 编号连续性
            nums = sorted(set(int(x) for x in re.findall(r'%s-A(\d{2})' % code, txt)))
            if nums and nums != list(range(nums[0], nums[0]+len(nums))):
                report['op_table_bad'].append('%s(编号跳号 %s)' % (code, nums))
            for w in BAD_WORDS:
                if w in txt:
                    report['bad_words'].append('%s:%s' % (code, w))
            if EMOJI.search(txt):
                report['emoji'].append(code)
            for ref in set(re.findall(r'DS-(\d+\.\d+)', txt)):
                if ds_valid and ref not in ds_valid:
                    ds_bad.append('%s→DS-%s' % (code, ref))
            report['ok'].append(code)

    total = sum(len(v) for v in EXPECT.values())
    print('=' * 72)
    print('页面总数应为 %d，已就位 %d' % (total, len(report['ok'])))
    print('总行数 %d，平均 %.1f 行/页' % (sum(report['lines'].values()), sum(report['lines'].values())/max(1,len(report['lines']))))
    for k, title in [('missing','缺失文件'), ('thin','篇幅不足(<100行)'), ('no_section','缺章节'),
                     ('op_table_bad','操作项表异常'), ('bad_words','禁用词'), ('emoji','含 emoji')]:
        if report[k]:
            print('\n[%s] %d 处' % (title, len(report[k])))
            for it in report[k][:40]:
                print('  -', it)
        else:
            print('\n[%s] 无' % title)
    if ds_bad:
        print('\n[DS 引用越界] %d 处' % len(ds_bad))
        for it in ds_bad[:20]:
            print('  -', it)
    # 最长与最短
    if report['lines']:
        s = sorted(report['lines'].items(), key=lambda x: x[1])
        print('\n最短 5 页:', ', '.join('%s(%d)' % (a, b) for a, b in s[:5]))
        print('最长 5 页:', ', '.join('%s(%d)' % (a, b) for a, b in s[-5:]))
    print('=' * 72)

if __name__ == '__main__':
    main()
