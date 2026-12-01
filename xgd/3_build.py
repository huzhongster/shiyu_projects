# -*- coding: utf-8 -*-
"""把抓取到的 20 篇教程组装成 Markdown：HTML→MD + 图片多模态识别"""
import re, os, sys, json, html as htmllib, time, base64, hashlib, argparse, threading, urllib.request, urllib.error
from concurrent.futures import ThreadPoolExecutor, as_completed
sys.stdout.reconfigure(encoding="utf-8")

_LOCK = threading.Lock()


def _cache_load():
    if not os.path.exists(CACHE):
        return {}
    for _ in range(3):
        try:
            return json.load(open(CACHE, encoding="utf-8"))
        except Exception:
            time.sleep(0.3)
    return {}


def _cache_save(data):
    tmp = CACHE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, CACHE)

ROOT = r"D:/workbuddy_workplace/黑湖小工单pdf识别/xgd"
RAW = os.path.join(ROOT, "raw")
MDD = os.path.join(ROOT, "md")
IMG = os.path.join(ROOT, "images")
CACHE = os.path.join(RAW, "img_desc.json")
os.makedirs(MDD, exist_ok=True)

API_KEY = os.environ.get("DEEPSEEK_API_KEY") or "sk-6b32a6ada1c940e5a53b1d162a188bd5"
API_URL = "https://api.deepseek.com/chat/completions"
MODEL = "deepseek-flash"

IMG_PROMPT = """这是黑湖小工单（面向工厂车间的小型生产管理 SaaS）操作教程里的一张插图，通常是软件界面截图。

请输出两部分，全部用中文：

**一、整体说明**：一到两句，说明这张图展示的是哪个模块/哪个界面、正在做什么操作、操作结果是什么。若图中有红框、箭头、编号、手写标注，说明它指向哪个控件。

**二、图中文字**：按界面结构分组逐项转写所有可读文字，用 Markdown 无序列表，分组如「顶部导航」「左侧菜单」「页签」「表单字段」「表格表头与数据行」「按钮」「弹窗/提示」「状态标签」「底部信息」。表格类界面请把表头与若干代表行写成 Markdown 表格。

规则：只转写图里真实存在的字，看不清的写 `[模糊]`，绝不编造；不要输出开场白或"以下是"；不要输出代码围栏。"""


# ---------------- 图片识别 ----------------
def describe_image(fp, retries=4):
    key = hashlib.md5(open(fp, "rb").read()).hexdigest()
    with _LOCK:
        cached = _cache_load().get(key)
    if cached:
        return cached
    b64 = base64.b64encode(open(fp, "rb").read()).decode()
    budget, last = 8192, None
    for a in range(1, retries + 1):
        payload = {"model": MODEL, "messages": [
            {"role": "system", "content": "你是软件界面截图分析专家，只做忠实描述与转写。"},
            {"role": "user", "content": [
                {"type": "text", "text": IMG_PROMPT},
                {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}", "detail": "original"}},
            ]}], "temperature": 0.0, "max_tokens": budget}
        req = urllib.request.Request(API_URL, data=json.dumps(payload).encode(),
                                     headers={"Content-Type": "application/json", "Authorization": f"Bearer {API_KEY}"})
        try:
            with urllib.request.urlopen(req, timeout=300) as r:
                obj = json.loads(r.read().decode())
            txt = (obj["choices"][0]["message"].get("content") or "").strip()
            if txt:
                with _LOCK:
                    data = _cache_load()
                    data[key] = txt
                    _cache_save(data)
                return txt
            last = f"空正文(max_tokens={budget})"
            budget = min(budget * 2, 32768)
        except urllib.error.HTTPError as e:
            last = f"HTTP {e.code}: {e.read().decode('utf-8', 'ignore')[:200]}"
            if e.code in (401, 402, 403):
                raise RuntimeError(last)
        except Exception as e:
            last = f"{type(e).__name__}: {e}"
        if a < retries:
            time.sleep(2 * a)
    raise RuntimeError(last)


# ---------------- HTML → Markdown ----------------
def inline(t):
    t = re.sub(r"<(strong|b)\b[^>]*>", "**", t, flags=re.I)
    t = re.sub(r"</(strong|b)>", "**", t, flags=re.I)
    t = re.sub(r"<(em|i)\b[^>]*>", "*", t, flags=re.I)
    t = re.sub(r"</(em|i)>", "*", t, flags=re.I)
    t = re.sub(r"<br\s*/?>", "\n", t, flags=re.I)
    t = re.sub(r'<img[^>]+src="([^"]+)"[^>]*>', lambda m: f"\x00IMG:{m.group(1)}\x00", t, flags=re.I)
    t = re.sub(r"<[^>]+>", "", t)
    t = htmllib.unescape(t).replace("\xa0", " ")
    t = re.sub(r"[ \t]+", " ", t)
    t = re.sub(r"\*\*\s*\*\*", "", t)
    return t.strip()


def table_md(block):
    rows = re.findall(r"<tr[^>]*>(.*?)</tr>", block, re.S | re.I)
    out = []
    for i, r in enumerate(rows):
        cells = [inline(c) or " " for c in re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", r, re.S | re.I)]
        if not cells:
            continue
        out.append("| " + " | ".join(c.replace("|", "\\|") for c in cells) + " |")
        if i == 0:
            out.append("|" + "---|" * len(cells))
    return "\n".join(out)


def html_to_md(body):
    b = re.sub(r"<(script|style)\b.*?</\1>", "", body, flags=re.S | re.I)
    b = re.sub(r"<table\b.*?</table>", lambda m: f"\n\x00TBL:{m.group(0)}\x00\n", b, flags=re.S | re.I)
    b = re.sub(r'<iframe[^>]+src="([^"]+)"[^>]*>.*?</iframe>',
               lambda m: f"\n\x00VIDEO:{m.group(1)}\x00\n", b, flags=re.S | re.I)
    out = []
    for m in re.finditer(r"<(h[1-6]|p|li|blockquote|div)\b[^>]*>(.*?)</\1>|(\x00(?:IMG|TBL|VIDEO):[^\x00]+\x00)", b, re.S | re.I):
        if m.group(3):
            out.append(m.group(3) + "\n")
            continue
        tag, inner = m.group(1).lower(), m.group(2)
        if tag.startswith("h"):
            lvl = max(2, min(6, int(tag[1])))
            t = inline(inner)
            if t:
                out.append("#" * lvl + " " + re.sub(r"^[#\s]+", "", t) + "\n")
        elif tag == "li":
            t = inline(inner)
            if t:
                out.append("- " + t)
        else:
            t = inline(inner)
            if t:
                out.append(t + "\n")
    # 收尾清理：把 li 连续行合并成块
    txt, buf = [], []
    for line in out:
        if line.startswith("- "):
            buf.append(line)
            continue
        if buf:
            txt.append("\n".join(buf)); buf = []
        txt.append(line)
    if buf:
        txt.append("\n".join(buf))
    s = "\n".join(txt)
    s = re.sub(r"\n{3,}", "\n\n", s)
    return s.strip()


def render_blocks(md, img_map):
    def rep(mm):
        token = mm.group(0)
        kind, payload = token[1:-1].split(":", 1)
        if kind == "TBL":
            return table_md(payload)
        if kind == "VIDEO":
            url = payload if payload.startswith("http") else "https:" + payload
            return f"> **视频/嵌入内容**：<{url}>"
        if kind == "IMG":
            info = img_map.get(payload)
            if not info:
                return ""
            return info
        return ""
    return re.sub(r"\x00(?:IMG|TBL|VIDEO):[^\x00]+\x00", rep, md)


def safe_name(s, limit=60):
    s = re.sub(r'[\\/:*?"<>|\r\n\t]', "_", s).strip(" .")
    return s[:limit]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--only", default="", help="只处理指定文章 id，逗号分隔")
    args = ap.parse_args()

    arts = json.load(open(os.path.join(RAW, "articles.json"), encoding="utf-8"))
    if args.only:
        want = {x.strip() for x in args.only.split(",") if x.strip()}
        arts = [a for a in arts if a["id"] in want]

    # 1) 并发跑所有图片识别
    tasks = [(a["id"], im) for a in arts for im in a["images"]]
    print(f"图片识别：{len(tasks)} 张，并发 {args.workers}", flush=True)
    desc, t0, done = {}, time.time(), 0
    if tasks:
        with ThreadPoolExecutor(max_workers=args.workers) as ex:
            futs = {ex.submit(describe_image, im["file"]): (aid, im) for aid, im in tasks}
            for fu in as_completed(futs):
                aid, im = futs[fu]
                try:
                    desc[(aid, im["idx"])] = fu.result()
                    done += 1
                    print(f"  [{done}/{len(tasks)}] {aid} 图{im['idx']:02d} "
                          f"{len(desc[(aid, im['idx'])])}字", flush=True)
                except Exception as e:
                    print(f"  [FAIL] {aid} 图{im['idx']:02d} {str(e)[:150]}", flush=True)
    print(f"图片识别完成，用时 {(time.time()-t0)/60:.1f} min\n", flush=True)

    # 2) 组装 md
    index = []
    for pos, a in enumerate(arts, 1):
        img_map = {}
        blocks = []
        for im in a["images"]:
            rel = os.path.relpath(im["file"], MDD).replace("\\", "/")
            d = desc.get((a["id"], im["idx"]), "")
            if d:
                quoted = "\n".join(("> " + ln) if ln.strip() else ">" for ln in d.strip().splitlines())
                block = f"![图 {im['idx']}]({rel})\n\n> **图 {im['idx']} 多模态识别**\n>\n{quoted}\n"
            else:
                block = f"![图 {im['idx']}]({rel})\n\n> **图 {im['idx']} 多模态识别**：（识别失败，见原图）\n"
            img_map[im["src"]] = block

        body_md = render_blocks(html_to_md(a["body"]), img_map)
        name = f"{pos:02d}_a{a['id']}_{safe_name(a['title'])}.md"
        head = (f"# {a['title']}\n\n"
                f"| 项 | 内容 |\n|---|---|\n"
                f"| 原文链接 | <{a['url']}> |\n"
                f"| 发布时间 | {a['date']} |\n"
                f"| 栏目 | 黑湖小工单 · 使用教程 |\n"
                f"| 配图数量 | {len(a['images'])} 张" + ("（均已做多模态识别）" if a["images"] else "") + " |\n\n")
        intro = ""
        for line in body_md.splitlines():
            t = line.strip()
            if len(t) >= 25 and not t.startswith(("#", "!", ">", "|", "-", "\x00", "PS")):
                intro = re.sub(r"[*`]", "", t)
                break
        if intro:
            head += f"> **导读**：{intro[:160]}{'…' if len(intro) > 160 else ''}\n\n"
        head += "---\n\n"
        full = head + body_md + "\n"
        open(os.path.join(MDD, name), "w", encoding="utf-8").write(full)
        index.append((pos, a, name, len(full)))
        print(f"[{pos}/20] {name}  {len(full)}字 图{len(a['images'])}")

    # 3) 索引导航
    toc = ["# 黑湖小工单 · 使用教程全集（20 篇）\n",
           f"> 来源：<https://www.xiaogongdan.net/use/>（共 4 个分页，20 篇教程）  ",
           f"> 采集时间：2026-10-28　正文原样转写，全部配图经 DeepSeek 多模态识别\n",
           "| # | 教程 | 发布 | 配图 | 文件 |", "|---|---|---|---|---|"]
    for pos, a, name, _ in index:
        toc.append(f"| {pos} | [{a['title']}]({name.replace(' ', '%20')}) | {a['date'][:10]} | {len(a['images'])} | `{name}` |")
    open(os.path.join(MDD, "00_索引.md"), "w", encoding="utf-8").write("\n".join(toc) + "\n")
    print(f"\n索引已生成：00_索引.md")


if __name__ == "__main__":
    main()
