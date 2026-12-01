# -*- coding: utf-8 -*-
"""统一 DS 引用：DS-6.0N → DS-6.N；非第 6 章的 DS-x.y → 00 册 §x.y。"""
import os, re, io

PAGES = r'D:/workbuddy_workplace/黑湖小工单pdf识别/ui-spec/pages'
pat = re.compile(r'DS-(\d+)\.(\d+)')

def fix(m):
    chap, sec = m.group(1), m.group(2)
    if chap == '6':
        sec_n = int(sec)
        return 'DS-6.%d' % sec_n          # 去掉前导零：DS-6.09 → DS-6.9
    return '00 册 §%s.%s' % (chap, sec)

changed = []
for root, _, files in os.walk(PAGES):
    for fn in files:
        if not fn.endswith('.md'):
            continue
        p = os.path.join(root, fn)
        txt = io.open(p, encoding='utf-8', errors='ignore').read()
        new = pat.sub(fix, txt)
        if new != txt:
            io.open(p, 'w', encoding='utf-8').write(new)
            n = sum(1 for a, b in zip(txt.split('DS-'), new.split('DS-')) if a != b)
            changed.append((fn, txt.count('DS-'), new.count('DS-')))

print('改写文件数：%d' % len(changed))
for fn, a, b in changed[:50]:
    print('  %s  (DS 引用 %d → %d)' % (fn, a, b))
