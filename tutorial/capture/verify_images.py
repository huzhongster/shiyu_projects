"""抽查截图：尺寸、体积、红色标注像素占比（标注是否真的画上去）。"""

from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image

ROOT = Path("tutorial/images")
bad = 0
for path in sorted(ROOT.rglob("*.png")):
    img = Image.open(path).convert("RGB")
    w, h = img.size
    px = img.load()
    red = 0
    for y in range(0, h, 3):
        for x in range(0, w, 3):
            r, g, b = px[x, y]
            if r > 180 and g < 90 and b < 90:
                red += 1
    total = (w // 3 + 1) * (h // 3 + 1)
    ratio = red / total * 100
    kb = path.stat().st_size / 1024
    flag = "" if (w == 1440 and kb > 5 and ratio > 0.05) else "  <== 检查"
    if flag:
        bad += 1
    print(f"{path.relative_to(ROOT)}  {w}x{h}  {kb:6.1f}KB  red {ratio:5.2f}%{flag}")

print(f"\n共 {len(list(ROOT.rglob('*.png')))} 张，异常 {bad} 张")
sys.exit(1 if bad else 0)
