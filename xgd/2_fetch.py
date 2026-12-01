# -*- coding: utf-8 -*-
"""抓取 20 篇教程详情页：正文 HTML + 图片下载"""
import re, os, sys, json, time, urllib.request, urllib.error, hashlib
sys.stdout.reconfigure(encoding="utf-8")

ROOT = r"D:/workbuddy_workplace/黑湖小工单pdf识别/xgd"
RAW = os.path.join(ROOT, "raw")
IMG = os.path.join(ROOT, "images")
BASE = "https://www.xiaogongdan.net"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"

items = json.load(open(os.path.join(RAW, "items.json"), encoding="utf-8"))


def get(url, binary=False, retries=3):
    for a in range(1, retries + 1):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Referer": BASE})
            with urllib.request.urlopen(req, timeout=60) as r:
                data = r.read()
            return data if binary else data.decode("utf-8", "ignore")
        except Exception as e:
            if a == retries:
                raise
            time.sleep(1.5 * a)


def cut_div(html, start_idx):
    """从 <div class="content"> 起做标签配平，返回内部 HTML"""
    i = html.find(">", start_idx) + 1
    depth = 1
    pos = i
    for m in re.finditer(r"<(/?)div\b[^>]*>", html[i:], re.I):
        depth += -1 if m.group(1) else 1
        if depth == 0:
            pos = i + m.start()
            break
    return html[i:pos]


out = []
for idx, it in enumerate(items, 1):
    aid = it["path"].strip("/").replace(".html", "")
    page = os.path.join(RAW, f"a{aid}.html")
    if not (os.path.exists(page) and os.path.getsize(page) > 5000):
        html = get(it["url"])
        open(page, "w", encoding="utf-8").write(html)
        time.sleep(0.6)
    else:
        html = open(page, encoding="utf-8").read()

    # 文章标题在第二个 h1（第一个是栏目名"使用教程"）
    m = re.search(r'<h1[^>]*class="[^"]*fs-sm-28[^"]*"[^>]*>(.*?)</h1>', html, re.S)
    if not m:
        h1s = re.findall(r'<h1[^>]*>(.*?)</h1>', html, re.S)
        m = None
        title = it["title"]
    if m:
        title = re.sub(r"<[^>]+>", "", m.group(1)).strip()
    dm = re.search(r"(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})", html)
    date = dm.group(1) if dm else it["date"]

    ci = html.find('<div class="content">')
    body = cut_div(html, ci) if ci > 0 else ""
    # 去掉尾部无关块
    for junk in ['<div class="news_wxewm', '<div class="hsnews_share']:
        k = body.find(junk)
        if k > 0:
            body = body[:k]

    # 图片落盘
    idir = os.path.join(IMG, aid)
    os.makedirs(idir, exist_ok=True)
    imgs = []
    for n, src in enumerate(re.findall(r'<img[^>]+src="([^"]+)"', body), 1):
        if src.startswith("data:"):
            continue
        full = src if src.startswith("http") else BASE + src
        ext = os.path.splitext(full.split("?")[0])[1].lower() or ".png"
        if ext not in (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"):
            ext = ".png"
        fn = f"{n:02d}_{hashlib.md5(full.encode()).hexdigest()[:8]}{ext}"
        fp = os.path.join(idir, fn)
        if not (os.path.exists(fp) and os.path.getsize(fp) > 500):
            try:
                open(fp, "wb").write(get(full, binary=True))
            except Exception as e:
                print("  img fail", full, e)
                continue
        imgs.append({"src": src, "file": fp, "idx": n})

    out.append({"id": aid, "url": it["url"], "title": title, "date": date,
                "summary": it.get("summary", ""), "body": body, "images": imgs})
    print(f"[{idx}/{len(items)}] {aid} 正文{len(body)}字符 图{len(imgs)}张  {title[:30]}")

json.dump(out, open(os.path.join(RAW, "articles.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
total_img = sum(len(a["images"]) for a in out)
print(f"\n完成 {len(out)} 篇，图片 {total_img} 张")
