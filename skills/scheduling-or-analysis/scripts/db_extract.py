# -*- coding: utf-8 -*-
"""
通用数据库表提取脚本（排产分析第一步，数据源为数据库时使用）
用法:
  python db_extract.py sqlite "<db文件路径>" [表名1,表名2,...] [输出txt]
  其他数据库: 修改 connect() 即可（需自行 pip install 对应驱动到 venv）

输出: 每张表的字段列表 + 全部行（≤2000 行，超出截断并提示）
"""
import sys, io
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

MAX_ROWS = 2000

def connect(dbtype, dsn):
    if dbtype == "sqlite":
        import sqlite3
        return sqlite3.connect(dsn)
    # 其他数据库按需扩展，例如:
    # import pymysql;  return pymysql.connect(host=..., user=..., password=..., database=...)
    # import pyodbc;   return pyodbc.connect(dsn)   # SQL Server
    raise ValueError(f"未支持的数据库类型: {dbtype}，请在 connect() 中扩展")

def extract(dbtype, dsn, tables=None, out=None):
    conn = connect(dbtype, dsn)
    cur = conn.cursor()
    if not tables:
        cur.execute("SELECT name FROM sqlite_master WHERE type='table'")
        tables = [r[0] for r in cur.fetchall()]
    lines = [f"数据库共 {len(tables)} 张表: {tables}\n"]
    for t in tables:
        cur.execute(f"SELECT * FROM [{t}] LIMIT {MAX_ROWS + 1}")
        cols = [d[0] for d in cur.description]
        rows = cur.fetchall()
        truncated = len(rows) > MAX_ROWS
        rows = rows[:MAX_ROWS]
        lines.append("=" * 80)
        lines.append(f"【Table: {t}】 {len(rows)}{'+' if truncated else ''} 行 x {len(cols)} 列")
        lines.append("=" * 80)
        lines.append(" | ".join(cols))
        for r in rows:
            lines.append(" | ".join("" if v is None else str(v) for v in r))
        if truncated:
            lines.append(f"... 已截断（仅显示前 {MAX_ROWS} 行）")
        lines.append("")
    conn.close()
    text = "\n".join(lines)
    if out:
        with open(out, "w", encoding="utf-8") as f:
            f.write(text)
        print(f"已写出: {out}")
    else:
        print(text)

if __name__ == "__main__":
    dbtype, dsn = sys.argv[1], sys.argv[2]
    tables = sys.argv[3].split(",") if len(sys.argv) > 3 else None
    out = sys.argv[4] if len(sys.argv) > 4 else None
    extract(dbtype, dsn, tables, out)
