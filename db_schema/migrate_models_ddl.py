#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""migrate_models_ddl.py — 把 models 文件的内联 DDL 常量切换为 db_schema 委托

模式（三引号 DDL 均从 NAME = 到结尾三引号整体替换）：
  CREATE_USERS_TABLE = <三引号>CREATE TABLE IF NOT EXISTS users (...);<三引号>
→
  CREATE_USERS_TABLE = _gtd("users")

安全网：替换前逐一校验 get_table_ddl(t) 与原常量 strip 后逐字节相等，
不等则跳过该常量并报告（零风险迁移）。

用法：
  python db_schema/migrate_models_ddl.py --dry   # 预览
  python db_schema/migrate_models_ddl.py --apply # 执行
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "skills" / "_shared"))
from db_schema import get_table_ddl  # noqa: E402

TARGETS = [
    "auth/models.py",
    "auth/menu_models.py",
    "auth/permission_models.py",
    "core/usage_store.py",
    "db_archive.py",
    "device_alarm/threshold_models.py",
    "ontology_control/ontology_models.py",
    "production_scm/models.py",
    "quality_control/quality_models.py",
    "skills/_shared/import_seat_devices.py",
    "tools/daily_alarm_stats.py",
]

# 常量块：NAME = """ DDL """（允许 f-string 前缀）
CONST_RE = re.compile(
    r'^(?P<name>CREATE_[A-Z0-9_]+)\s*=\s*(?P<prefix>f?)"""\n(?P<body>.*?)\n"""\s*$',
    re.M | re.S,
)
TABLE_RE = re.compile(
    r"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?`?(\w+)`?", re.I
)

IMPORT_BLOCK = '''# DDL 真相源已迁移至 skills/mysql-skill/schema/*.json（改表结构 → 改本文件后
# 运行 extract_mysql_ddl.py 重新提取；运行时通过 db_schema.get_table_ddl 取用）
import sys as _sys  # noqa: E402
from pathlib import Path as _Path  # noqa: E402
for _d in _Path(__file__).resolve().parents:
    if (_d / "skills" / "_shared" / "db_schema").is_dir():
        if str(_d / "skills" / "_shared") not in _sys.path:
            _sys.path.insert(0, str(_d / "skills" / "_shared"))
        break
from db_schema import get_table_ddl as _gtd  # noqa: E402'''


def migrate(rel: str, apply: bool) -> None:
    path = PROJECT_ROOT / rel
    text = path.read_text(encoding="utf-8")
    src = text
    n_ok = n_skip = 0

    def _sub(m: re.Match) -> str:
        nonlocal n_ok, n_skip
        name, prefix, body = m.group("name"), m.group("prefix"), m.group("body")
        tm = TABLE_RE.search(body)
        if not tm:
            n_skip += 1
            print(f"  ✗ {rel}:{name}: DDL 中找不到表名，跳过")
            return m.group(0)
        table = tm.group(1)
        # f-string 占位符：回代后比较（schema JSON 里存的就是回代后文本）
        original = body
        if prefix == "f" and "{TABLE_NAME}" in original:
            original = original.replace("{TABLE_NAME}", table)
        canonical = get_table_ddl(table)
        _a, _b = original.strip().rstrip(";"), canonical.strip().rstrip(";")
        if _a != _b:
            n_skip += 1
            print(f"  ✗ {rel}:{name}: 与 schema JSON 不一致，跳过（先跑 extract_mysql_ddl.py）")
            return m.group(0)
        n_ok += 1
        return f'{name} = _gtd("{table}")'

    text = CONST_RE.sub(_sub, text)
    if n_ok == 0:
        print(f"= {rel}: 无可迁移常量")
        return
    # 注入 import（幂等）：放在第一个被替换常量的定义行之前
    if "from db_schema import get_table_ddl as _gtd" not in text:
        first = re.search(r'^CREATE_[A-Z0-9_]+\s*=\s*_gtd\(', text, re.M)
        assert first, "内部错误：替换后找不到常量行"
        text = text[:first.start()] + IMPORT_BLOCK + "\n\n\n" + text[first.start():]
    print(f"= {rel}: 迁移 {n_ok} 个常量" + (f"，跳过 {n_skip} 个" if n_skip else ""))
    if apply:
        path.write_text(text, encoding="utf-8")
    else:
        diff_lines = [l for l in text.splitlines() if l != src.splitlines()[
            text.splitlines().index(l)] if l in text]  # 粗略预览
        print(f"  [dry] 将写入 {len(text.splitlines())} 行（原 {len(src.splitlines())} 行）")


def main() -> int:
    mode = sys.argv[1] if len(sys.argv) > 1 else "--dry"
    apply = mode == "--apply"
    if not apply and mode != "--dry":
        print("用法: --dry | --apply")
        return 2
    for rel in TARGETS:
        migrate(rel, apply)
    print("\n完成。记得 py_compile 验证 + 跑 validate_schema.py")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
