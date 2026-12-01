# -*- coding: utf-8 -*-
"""从 /use/ 及其分页列表页中抽取全部教程详情页链接"""
import re, os, sys, json
sys.stdout.reconfigure(encoding="utf-8")

RAW = r"D:/workbuddy_workplace/黑湖小工单pdf识别/xgd/raw"
BASE = "https://www.xiaogongdan.net"

items, seen = [], set()
for f in ["list.html", "list_2.html", "list_3.html", "list_4.html"]:
    p = os.path.join(RAW, f)
    if not os.path.exists(p):
        print("缺失", f); continue
    h = open(p, encoding="utf-8", errors="ignore").read()
    # 每条：<q class="title">标题</q> ... href="/123.html"
    for m in re.finditer(r'<a href="(/\d+\.html)"><q class="title">(.*?)</q></a>', h, re.S):
        url, title = m.group(1), re.sub(r"<[^>]+>", "", m.group(2)).strip()
        if url in seen:
            continue
        seen.add(url)
        # 时间：该条目后面最近的日期
        tail = h[m.end(): m.end() + 1200]
        dm = re.search(r"<span>(\d{4}-\d{2}-\d{2})</span>", tail)
        sm = re.search(r'<q class="text-secondary lh-2 subtitle">(.*?)</q>', h[max(0, m.start()-600):m.start()], re.S)
        items.append({"url": BASE + url, "path": url, "title": title,
                      "date": dm.group(1) if dm else "",
                      "summary": re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", sm.group(1))).strip() if sm else ""})

print(f"共 {len(items)} 条")
for it in items:
    print(f"  {it['path']:12s} {it['date']}  {it['title'][:40]}")
json.dump(items, open(os.path.join(RAW, "items.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
