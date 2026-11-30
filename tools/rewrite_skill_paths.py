# -*- coding: utf-8 -*-
"""一次性维护脚本：把 SKILL.md 里的 Windows 绝对路径改写成仓库相对路径。

它只做文本替换、不做任何语义判断，目的是让技能文档在 Linux 容器 / CI 里也能
照着抄命令跑通。跑完可以保留（幂等），也可以删掉。
"""
from __future__ import annotations

import pathlib
import sys

RULES = [
    ("PY=C:/Users/74755/.workbuddy/binaries/python/versions/3.13.12/python.exe", "PY=python3"),
    ("C:/Users/74755/.workbuddy/binaries/python/versions/3.13.12/python.exe", "python3"),
    (".workbuddy/skills/fmg-mes-dict/assets/data_dict.json", "skills/fmg-mes-dict/assets/data_dict.json"),
    (".workbuddy/skills/", "skills/"),
    (".workbuddy/", ""),
]

BAD_TOKENS = ("74755", ".workbuddy", "C:/Users")


def main(root: pathlib.Path) -> int:
    rewritten = 0
    for path in sorted(root.glob("*/SKILL.md")):
        text = path.read_text(encoding="utf-8")
        new = text
        for old, replacement in RULES:
            new = new.replace(old, replacement)
        if new != text:
            path.write_text(new, encoding="utf-8")
            rewritten += 1
    residual = [
        (str(path), token)
        for path in sorted(root.glob("*/SKILL.md"))
        for token in BAD_TOKENS
        if token in path.read_text(encoding="utf-8")
    ]
    print(f"rewritten={rewritten} residual={len(residual)}")
    for item in residual[:10]:
        print("  ", item)
    return 0 if not residual else 1


if __name__ == "__main__":
    sys.exit(main(pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "skills")))
