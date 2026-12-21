# -*- coding: utf-8 -*-
"""
迈思特 CV 大模型（物体检测）推理脚本 —— 纯单脚本，无项目依赖。

用法：
  python master_infer.py                              # 默认测试脚本所在目录下的 NG/OK 子目录
  python master_infer.py 图片.jpg                     # 单图推理
  python master_infer.py 图片1.jpg 图片2.jpg          # 多图推理
  python master_infer.py 某个目录/                    # 目录下全部图片
  python master_infer.py 图片.jpg --threshold 0.3     # 指定阈值
  python master_infer.py 图片.jpg --save 结果.json    # 结果存 JSON
  python master_infer.py 图片.jpg --draw out.jpg      # 画框保存
  python master_infer.py 目录/ --draw 画框目录/       # 目录批量画框

API 地址可用 --api 覆盖，默认值见 DEFAULT_API。
仅依赖 Python 标准库（画框功能需要 Pillow，未安装则自动跳过）。
"""
import argparse
import base64
import json
import os
import sys
import time
import urllib.request

DEFAULT_API = "http://192.168.186.13:31003/82056bf6-415e-47b5-80ca-7a27fa7c0b60/"
IMG_EXTS = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}
# 脚本所在目录（默认测试路径以此为基准，与运行时工作目录无关）
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
# 默认测试目录：脚本所在目录下的 NG、OK 子目录
DEFAULT_TEST_DIRS = [
    os.path.join(SCRIPT_DIR, "NG"),
    os.path.join(SCRIPT_DIR, "OK"),
]


def infer(api, image_path, threshold=""):
    """单图推理，返回（检测框列表, 耗时秒）。"""
    with open(image_path, "rb") as f:
        data = base64.b64encode(f.read()).decode()
    payload = {"images": data}
    if threshold:
        payload["threshold"] = str(threshold)
    req = urllib.request.Request(
        api,
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
    )
    t0 = time.time()
    with urllib.request.urlopen(req, timeout=120) as resp:
        body = json.loads(resp.read().decode("utf-8", "replace"))
    cost = time.time() - t0

    result = body.get("result", body)
    boxes = []
    if isinstance(result, list):
        for x in result:
            if isinstance(x, dict) and "Box" in x:
                b = x["Box"]
                boxes.append({
                    "label": x.get("label", ""),
                    "score": round(float(x.get("Score", 0)), 4),
                    "x": int(b.get("X", 0)),
                    "y": int(b.get("Y", 0)),
                    "w": int(b.get("Width", 0)),
                    "h": int(b.get("Height", 0)),
                    "angle": float(b.get("Angle", 0)),
                })
    return boxes, cost


def draw_boxes(image_path, boxes, out_path):
    """用 Pillow 画框，未安装 Pillow 时静默跳过。"""
    try:
        from PIL import Image, ImageDraw
    except ImportError:
        print("  [提示] 未安装 Pillow，跳过画框（pip install pillow）")
        return False
    img = Image.open(image_path).convert("RGB")
    dr = ImageDraw.Draw(img)
    for b in boxes:
        x0, y0 = b["x"], b["y"]
        x1, y1 = x0 + b["w"], y0 + b["h"]
        dr.rectangle([x0, y0, x1, y1], outline=(255, 0, 0), width=4)
        dr.text((x0 + 2, max(0, y0 - 16)), f"{b['label']} {b['score']}", fill=(255, 0, 0))
    img.save(out_path)
    return True


def collect_images(paths):
    out = []
    for p in paths:
        if os.path.isdir(p):
            for name in sorted(os.listdir(p)):
                if os.path.splitext(name)[1].lower() in IMG_EXTS:
                    out.append(os.path.join(p, name))
        elif os.path.isfile(p):
            out.append(p)
        else:
            print(f"[警告] 路径不存在：{p}")
    return out


def main():
    ap = argparse.ArgumentParser(description="迈思特 CV 大模型推理脚本")
    ap.add_argument(
        "images", nargs="*",
        help="图片文件或目录（可多个）；不传时默认测试脚本所在目录的 NG/OK 子目录",
    )
    ap.add_argument("--api", default=DEFAULT_API, help=f"API 地址（默认 {DEFAULT_API}）")
    ap.add_argument("--threshold", default="0.5", help="置信度阈值（默认 0.5）")
    ap.add_argument("--save", default="", help="结果保存为 JSON 文件")
    ap.add_argument("--draw", default="", help="画框结果保存路径（文件或目录）")
    args = ap.parse_args()

    paths = args.images if args.images else DEFAULT_TEST_DIRS
    images = collect_images(paths)
    if not images:
        print("没有找到图片")
        sys.exit(1)

    results = {}
    total_boxes = 0
    for i, img in enumerate(images, 1):
        name = os.path.basename(img)
        print(f"[{i}/{len(images)}] {name} ...", flush=True)
        try:
            boxes, cost = infer(args.api, img, args.threshold)
        except Exception as e:
            print(f"  失败：{type(e).__name__}: {e}")
            results[name] = {"error": str(e)}
            continue
        total_boxes += len(boxes)
        results[name] = {"boxes": boxes, "cost_sec": round(cost, 2)}
        print(f"  {len(boxes)} 个目标，{cost:.2f}s")
        for b in boxes:
            print(f"    {b['label']}  score={b['score']}  box=({b['x']},{b['y']},{b['w']},{b['h']})")
        if args.draw:
            out = args.draw
            if os.path.isdir(args.draw) or args.draw.endswith(("/", "\\")) or len(images) > 1:
                os.makedirs(args.draw, exist_ok=True)
                out = os.path.join(args.draw, name)
            if draw_boxes(img, boxes, out):
                print(f"  画框已保存：{out}")

    if args.save:
        with open(args.save, "w", encoding="utf-8") as f:
            json.dump(results, f, ensure_ascii=False, indent=2)
        print(f"\n结果已保存：{args.save}")
    print(f"\n完成：{len(images)} 张图，共 {total_boxes} 个目标")


if __name__ == "__main__":
    main()
