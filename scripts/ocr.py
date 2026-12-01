# -*- coding: utf-8 -*-
"""调用 DeepSeek 多模态（deepseek-flash）把每页图片识别成 Markdown。

用法：
  python ocr.py --only 1,20        # 只跑指定页（调试）
  python ocr.py                    # 跑全部未完成的页
  python ocr.py --workers 4 --merge
"""
import os, sys, json, time, base64, argparse, urllib.request, urllib.error
from concurrent.futures import ThreadPoolExecutor, as_completed
sys.stdout.reconfigure(encoding="utf-8")

ROOT = r"D:/workbuddy_workplace/黑湖小工单pdf识别"
PAGES_DIR = os.path.join(ROOT, "pages")
OUT_DIR = os.path.join(ROOT, "pages_md")
os.makedirs(OUT_DIR, exist_ok=True)

API_KEY = os.environ.get("DEEPSEEK_API_KEY") or "sk-6b32a6ada1c940e5a53b1d162a188bd5"
BASE_URL = "https://api.deepseek.com/chat/completions"
MODEL = "deepseek-flash"

SYSTEM_PROMPT = "你是一名高精度的文档转写引擎，只做忠实转写，不做总结、不做解释、不做评论。"

USER_PROMPT = """这是一份企业产品案例 PPT 的第 {page} 页（共 {total} 页）的截图。请把它转写成 Markdown。

要求：
1. 忠实逐字转写页面上所有可见文字，包括标题、正文、表格、图注、页脚、页码、标注、按钮文字、坐标轴/图例文字。不要遗漏，不要改写，不要翻译，不要补充你自己的解释。
2. 用 Markdown 结构还原版式：页面主标题用 `## `，次级标题用 `### `；并列要点用无序列表；有编号用有序列表；数据表格用标准 Markdown 表格（含表头分隔行）。
3. 页面含流程图/架构图时，用有序列表按"步骤/模块"顺序写出图中的文字与层级关系；页面含现场照片/界面截图时，只转写照片里清晰可读的文字（如标签、表单、界面文案），不要臆测看不清的手写或小字。
4. 不要对照片画面做文学化描述，也不要用"图一/图二"逐个描述场景；仅在页面确有配图时，末尾补一行 `> 图注：共 N 张配图，内容为 …（≤20字概括）`。
5. 若某处文字模糊无法确认，写成 `[模糊: 猜测内容]`，不要直接跳过。
5. 只输出 Markdown 正文本身，不要输出 ``` 代码围栏，不要输出"以下是""本页内容为"这类开场白，也不要输出页码标注。"""


def ocr_one(png_path, page_no, total, retries=4):
    with open(png_path, "rb") as f:
        b64 = base64.b64encode(f.read()).decode()
    last_err = None
    budget = 8192
    for attempt in range(1, retries + 1):
        payload = {
            "model": MODEL,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": [
                    {"type": "text", "text": USER_PROMPT.format(page=page_no, total=total)},
                    {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}", "detail": "original"}},
                ]},
            ],
            "temperature": 0.0,
            "max_tokens": budget,
            "stream": False,
        }
        req = urllib.request.Request(
            BASE_URL, data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {API_KEY}"},
        )
        try:
            with urllib.request.urlopen(req, timeout=300) as resp:
                obj = json.loads(resp.read().decode())
            text = (obj["choices"][0]["message"].get("content") or "").strip()
            usage = obj.get("usage", {})
            if text:
                return text, usage
            # 正文为空：思维链吃满预算，加倍后重试
            last_err = f"正文为空(finish={obj['choices'][0].get('finish_reason')}, max_tokens={budget})"
            budget = min(budget * 2, 32768)
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", "ignore")[:400]
            last_err = f"HTTP {e.code}: {body}"
            if e.code in (401, 402, 403):
                raise RuntimeError(last_err)
        except Exception as e:
            last_err = f"{type(e).__name__}: {e}"
        if attempt < retries:
            time.sleep(2 * attempt)
    raise RuntimeError(last_err)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--merge", action="store_true")
    args = ap.parse_args()

    files = sorted(f for f in os.listdir(PAGES_DIR) if f.endswith(".png"))
    total = len(files)
    if total == 0:
        sys.exit("pages/ 下没有图片，请先运行 render.py")

    if args.only:
        want = {int(x) for x in args.only.split(",") if x.strip()}
    else:
        want = set()
        for f in files:
            n = int(f.split("_")[1].split(".")[0])
            out = os.path.join(OUT_DIR, f"page_{n:03d}.md")
            if not (os.path.exists(out) and os.path.getsize(out) > 20):
                want.add(n)

    todo = [n for n in range(1, total + 1) if n in want]
    print(f"待处理 {len(todo)} 页，并发 {args.workers}", flush=True)
    t0 = time.time()
    done = 0
    tok_in = tok_out = 0
    fails = []

    def work(n):
        png = os.path.join(PAGES_DIR, f"page_{n:03d}.png")
        text, usage = ocr_one(png, n, total)
        with open(os.path.join(OUT_DIR, f"page_{n:03d}.md"), "w", encoding="utf-8") as f:
            f.write(text.rstrip() + "\n")
        return n, text, usage

    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        futs = {ex.submit(work, n): n for n in todo}
        for fu in as_completed(futs):
            n = futs[fu]
            try:
                _, text, usage = fu.result()
                done += 1
                tok_in += usage.get("prompt_tokens", 0)
                tok_out += usage.get("completion_tokens", 0)
                el = time.time() - t0
                eta = el / done * (len(todo) - done)
                print(f"[{done}/{len(todo)}] p{n:03d} {len(text)}字  "
                      f"累计tok in/out={tok_in}/{tok_out}  ETA {eta/60:.1f}min", flush=True)
            except Exception as e:
                fails.append((n, str(e)[:200]))
                print(f"[FAIL] p{n:03d} {str(e)[:200]}", flush=True)

    print(f"\n完成 {done} 页，失败 {len(fails)} 页，耗时 {(time.time()-t0)/60:.1f} min", flush=True)
    if fails:
        print("失败页:", [n for n, _ in fails])
    if args.merge:
        merge(total)


def merge(total):
    parts = []
    for n in range(1, total + 1):
        p = os.path.join(OUT_DIR, f"page_{n:03d}.md")
        if not (os.path.exists(p) and os.path.getsize(p) > 0):
            parts.append(f"<!-- 第 {n} 页：识别缺失 -->\n")
            continue
        with open(p, encoding="utf-8") as f:
            body = f.read().strip()
        parts.append(f"<!-- ===== 第 {n} 页 / 共 {total} 页 ===== -->\n\n{body}\n")
    md = "# 黑湖小工单案例（PDF 全页多模态识别转写）\n\n"
    md += f"> 源文件：黑湖小工单案例.pdf　页数：{total}　识别模型：DeepSeek {MODEL}\n\n---\n\n"
    md += "\n---\n\n".join(parts)
    out = os.path.join(ROOT, "黑湖小工单案例.md")
    with open(out, "w", encoding="utf-8") as f:
        f.write(md)
    print(f"已合并 -> {out}  ({len(md)} 字)")


if __name__ == "__main__":
    main()
