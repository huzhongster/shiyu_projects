#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""MySQL 自然语言 → 表/字段匹配脚本（LLM 驱动 + 规则兜底）。

根据用户问题，从目标数据库中找出最相关的表和字段。

用法示例：
    # LLM 驱动匹配
    python match_tables.py --db testdb --question "查询最近一周OEE六大损失的停机帕累托"

    # 纯规则匹配（跳过 LLM）
    python match_tables.py --db testdb --question "OEE 产能数据" --no-llm

    # 指定输出 JSON 文件
    python match_tables.py --db testdb --question "质量缺陷分布" --out data/match.json

输出 JSON 格式：
    {
      "database": "testdb",
      "question": "...",
      "mode": "llm",
      "tables": [
        {
          "table": "oee_downtime_events",
          "fields": ["event_id", "machine_id", "loss_category", "duration_min", ...],
          "reason": "停机事件记录，含六大损失分类与持续时间"
        },
        ...
      ]
    }
"""

import argparse
import json
import os
import re
import sys

from mysql_client import get_connection, get_config_info

# ── 项目根路径解析 ──
_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
_SKILL_DIR = os.path.dirname(_SCRIPT_DIR)       # mysql-skill/
_SKILLS_DIR = os.path.dirname(_SKILL_DIR)        # skills/
_PROJECT_ROOT = os.path.dirname(_SKILLS_DIR)     # deepagent_plc/
_CONFIG_DIR = os.path.join(_PROJECT_ROOT, "config")


def _load_llm_config() -> dict:
    """加载项目 LLM 配置（llm_config.json + 环境变量 LLM_* 覆盖）。"""
    config_path = os.path.join(_CONFIG_DIR, "llm_config.json")
    cfg: dict = {}
    if os.path.exists(config_path):
        with open(config_path, "r", encoding="utf-8") as f:
            cfg = json.load(f)

    # 环境变量覆盖
    _env_overrides = {
        "model": "LLM_MODEL",
        "base_url": "LLM_BASE_URL",
        "api_key": "LLM_API_KEY",
        "temperature": "LLM_TEMPERATURE",
        "max_tokens": "LLM_MAX_TOKENS",
    }
    for _key, _env in _env_overrides.items():
        _val = os.environ.get(_env)
        if not _val:
            continue
        if _key in ("temperature", "max_tokens"):
            try:
                cfg[_key] = float(_val) if _key == "temperature" else int(_val)
            except ValueError:
                print(f"LLM 环境变量 {_env} 值非法，忽略: {_val}", file=sys.stderr)
        else:
            cfg[_key] = _val
    return cfg


def _fetch_full_schema(db: str) -> dict:
    """拉取数据库完整 schema：所有表及其字段信息。

    Returns:
        {
          "database": "testdb",
          "tables": {
            "table_name": {
              "comment": "表注释",
              "columns": [
                {"name": "id", "type": "int", "key": "PRI", "comment": "主键"},
                ...
              ]
            },
            ...
          }
        }
    """
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            # 获取所有表
            cur.execute(
                "SELECT TABLE_NAME, TABLE_COMMENT "
                "FROM INFORMATION_SCHEMA.TABLES "
                "WHERE TABLE_SCHEMA = %s AND TABLE_TYPE = 'BASE TABLE' "
                "ORDER BY TABLE_NAME",
                (db,),
            )
            tables_raw = cur.fetchall()

            schema = {"database": db, "tables": {}}
            for table_name, table_comment in tables_raw:
                # 获取每张表的字段
                cur.execute(
                    "SELECT COLUMN_NAME, COLUMN_TYPE, COLUMN_KEY, COLUMN_COMMENT "
                    "FROM INFORMATION_SCHEMA.COLUMNS "
                    "WHERE TABLE_SCHEMA = %s AND TABLE_NAME = %s "
                    "ORDER BY ORDINAL_POSITION",
                    (db, table_name),
                )
                cols = [
                    {
                        "name": r[0],
                        "type": r[1],
                        "key": r[2] or "",
                        "comment": r[3] or "",
                    }
                    for r in cur.fetchall()
                ]
                schema["tables"][table_name] = {
                    "comment": table_comment or "",
                    "columns": cols,
                }
        return schema
    finally:
        conn.close()


def _build_schema_text(schema: dict) -> str:
    """将 schema dict 转为适合 LLM prompt 的文本格式。"""
    lines = [f"数据库: {schema['database']}\n"]
    for table_name, info in schema["tables"].items():
        comment_str = f"  -- {info['comment']}" if info["comment"] else ""
        lines.append(f"[{table_name}]{comment_str}")
        for col in info["columns"]:
            key_mark = f" [{col['key']}]" if col["key"] else ""
            col_comment = f"  -- {col['comment']}" if col["comment"] else ""
            lines.append(f"  {col['name']} ({col['type']}){key_mark}{col_comment}")
        lines.append("")
    return "\n".join(lines)


def _build_llm_prompt(db: str, question: str, schema_text: str) -> str:
    """构造 LLM prompt。"""
    return f"""你是一个数据库 schema 匹配专家。以下是数据库 `{db}` 的完整 schema：

{schema_text}

用户问题："{question}"

请从以上 schema 中选择与该问题最相关的表和字段，严格按以下 JSON 格式返回，
不要包含任何其他文字或解释：

{{"tables": [
  {{"table": "真实表名",
   "fields": ["字段1", "字段2", "字段3"],
   "reason": "简要说明为什么这张表与问题相关（中文，20字以内）"
  }}
]}}

规则：
1. table 和 fields 中的名称必须严格来自上述 schema，禁止编造或修改任何名称。
2. 每张表最多选 6 个最相关的字段，优先选含 PRI/主键和与问题语义最相关的字段。
3. 按相关度降序排列，最多返回 5 张表。不相关的表不要返回。
4. 如果所有表都不相关，返回 {{"tables": []}}。
5. reason 用中文简要说明该表与问题的关联（如"停机事件记录，含六大损失分类"）。"""


def _call_llm(prompt: str) -> str | None:
    """调用 LLM 获取匹配结果。

    Returns:
        LLM 返回的原始文本，或 None 表示调用失败。
    """
    llm_cfg = _load_llm_config()
    if not llm_cfg:
        print("[match_tables] 未找到 llm_config.json，回退到规则匹配", file=sys.stderr)
        return None

    api_key = llm_cfg.get("api_key", "")
    base_url = llm_cfg.get("base_url", "https://api.deepseek.com/v1")
    model = llm_cfg.get("model", "deepseek-v4-pro")
    temperature = llm_cfg.get("temperature", 0.1)
    max_tokens = llm_cfg.get("max_tokens", 4096)

    try:
        # 优先用 langchain-openai（项目依赖）
        from langchain_openai import ChatOpenAI

        llm = ChatOpenAI(
            model=model,
            api_key=api_key,
            base_url=base_url,
            temperature=temperature,
            max_tokens=max_tokens,
        )
        from langchain_core.messages import HumanMessage

        response = llm.invoke([HumanMessage(content=prompt)])
        return str(response.content) if hasattr(response, "content") else str(response)
    except ImportError:
        pass
    except Exception as exc:
        print(f"[match_tables] langchain-openai 调用失败: {exc}，尝试 openai 直连", file=sys.stderr)

    # Fallback: openai 直连
    try:
        from openai import OpenAI

        client = OpenAI(api_key=api_key, base_url=base_url)
        response = client.chat.completions.create(
            model=model,
            messages=[{"role": "user", "content": prompt}],
            temperature=temperature,
            max_tokens=max_tokens,
        )
        return response.choices[0].message.content
    except ImportError:
        pass
    except Exception as exc:
        print(f"[match_tables] openai 直连也失败: {exc}", file=sys.stderr)

    return None


def _parse_llm_response(raw: str) -> list[dict]:
    """从 LLM 原始返回中解析出 tables 列表。"""
    if not raw:
        return []
    raw = raw.strip()
    # 尝试直接解析 JSON
    try:
        result = json.loads(raw)
        if isinstance(result, dict) and "tables" in result:
            return result["tables"]
    except json.JSONDecodeError:
        pass
    # 尝试提取 JSON 代码块
    m = re.search(r'```(?:json)?\s*([\s\S]*?)```', raw)
    if m:
        try:
            return json.loads(m.group(1)).get("tables", [])
        except json.JSONDecodeError:
            pass
    # 尝试提取最外层 JSON 对象
    m = re.search(r'\{[\s\S]*\}', raw)
    if m:
        try:
            return json.loads(m.group(0)).get("tables", [])
        except json.JSONDecodeError:
            pass
    print(f"[match_tables] 无法解析 LLM 返回: {raw[:200]}...", file=sys.stderr)
    return []


def _validate_against_schema(tables: list[dict], schema: dict) -> list[dict]:
    """校验 LLM 返回的表名和字段名是否真实存在，过滤幻觉。"""
    real_tables = schema.get("tables", {})
    validated = []
    for t in tables:
        table_name = t.get("table", "")
        if table_name not in real_tables:
            print(f"[match_tables] ⚠️ LLM 幻觉表名 '{table_name}'，已过滤", file=sys.stderr)
            continue
        real_cols = {c["name"] for c in real_tables[table_name]["columns"]}
        fields = [f for f in t.get("fields", []) if f in real_cols]
        if not fields:
            # 如果所有字段都是幻觉，至少保留主键
            pk = [c["name"] for c in real_tables[table_name]["columns"] if c["key"] == "PRI"]
            fields = pk[:1] if pk else [real_tables[table_name]["columns"][0]["name"]]
        validated.append({
            "table": table_name,
            "fields": fields,
            "reason": t.get("reason", ""),
        })
    return validated


# ── 规则匹配 Fallback ──

def _keyword_match(question: str, schema: dict) -> list[dict]:
    """纯规则关键词匹配（LLM 不可用时的兜底方案）。

    匹配策略：
    1. 分词（按空格/标点/中英边界）
    2. 每个词在表名、字段名、表注释、字段注释中查找
    3. 按命中数 + 权重（表名命中 > 字段名命中）排序
    """
    # 中文简单分词：按中英边界、标点切割
    tokens = set()
    # 英文词
    for w in re.findall(r'[a-zA-Z_]\w+', question.lower()):
        tokens.add(w)
    # 中文：按常见分隔切
    zh_parts = re.split(r'[，。！？、；：\s]+', question)
    for part in zh_parts:
        part = part.strip()
        if part and len(part) >= 1:
            # 中文 2-gram
            for i in range(len(part)):
                tokens.add(part[i:i+1])
            for i in range(len(part) - 1):
                tokens.add(part[i:i+2])

    # 计算每张表的得分
    scores = []
    for table_name, info in schema["tables"].items():
        score = 0
        matched_fields: dict[str, int] = {}

        table_lower = table_name.lower()
        table_comment_lower = (info.get("comment") or "").lower()

        for token in tokens:
            token_lower = token.lower()
            # 表名命中 × 3
            if token_lower in table_lower:
                score += 3
            # 表注释命中 × 1
            if token_lower in table_comment_lower:
                score += 1

            # 字段名/注释命中 × 2
            for col in info["columns"]:
                col_name_lower = col["name"].lower()
                col_comment_lower = (col.get("comment") or "").lower()
                if token_lower in col_name_lower:
                    score += 2
                    matched_fields[col["name"]] = matched_fields.get(col["name"], 0) + 2
                if token_lower in col_comment_lower:
                    score += 1
                    matched_fields[col["name"]] = matched_fields.get(col["name"], 0) + 1

        if score > 0:
            # 取 top 6 字段
            sorted_fields = sorted(matched_fields.items(), key=lambda x: -x[1])
            top_fields = [f[0] for f in sorted_fields[:6]]
            scores.append({
                "table": table_name,
                "fields": top_fields,
                "reason": f"关键词匹配得分: {score}",
                "_score": score,
            })

    scores.sort(key=lambda x: -x["_score"])
    for s in scores:
        del s["_score"]
    return scores[:5]


# ── 主子命令 ──

def cmd_match(args):
    """执行匹配。"""
    db = args.db
    question = args.question.strip()
    use_llm = not args.no_llm

    if not question:
        print("❌ --question 不能为空", file=sys.stderr)
        sys.exit(1)

    # 1. 拉取 schema
    schema = _fetch_full_schema(db)
    if not schema["tables"]:
        result = {"database": db, "question": question, "mode": "none", "tables": []}
        _output(result, args)
        return

    # 2. LLM 匹配 或 规则匹配
    tables = []
    mode = "keyword"

    if use_llm:
        schema_text = _build_schema_text(schema)
        prompt = _build_llm_prompt(db, question, schema_text)
        raw = _call_llm(prompt)
        if raw:
            tables = _parse_llm_response(raw)
            tables = _validate_against_schema(tables, schema)
            mode = "llm"

    if not tables:
        # LLM 不可用或解析失败，回退到规则匹配
        tables = _keyword_match(question, schema)
        if mode == "llm":
            mode = "llm_fallback_keyword"

    result = {
        "database": db,
        "question": question,
        "mode": mode,
        "tables": tables,
    }
    _output(result, args)


def _output(result: dict, args):
    """输出结果。"""
    json_str = json.dumps(result, ensure_ascii=False, indent=2)
    if args.out:
        out_path = args.out
        os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
        with open(out_path, "w", encoding="utf-8") as f:
            f.write(json_str)
        print(f"✅ 匹配结果已写入 {out_path}")
    else:
        print(json_str)


# ── CLI ──

def build_parser():
    parser = argparse.ArgumentParser(description="MySQL 自然语言 → 表/字段匹配")
    sub = parser.add_subparsers(dest="action", required=True)

    p_match = sub.add_parser("match", help="匹配相关表与字段（默认子命令，可省略）")
    p_match.add_argument("--db", required=True, help="目标数据库名")
    p_match.add_argument("--question", required=True, help="用户自然语言问题")
    p_match.add_argument("--no-llm", action="store_true", help="跳过 LLM，仅用关键词规则匹配")
    p_match.add_argument("--out", default="", help="输出 JSON 文件路径（默认输出到 stdout）")

    return parser


def main():
    # 允许省略子命令 "match"
    if len(sys.argv) >= 2 and sys.argv[1] not in ("match", "-h", "--help"):
        sys.argv.insert(1, "match")

    parser = build_parser()
    args = parser.parse_args()

    try:
        cmd_match(args)
    except Exception as exc:
        print(f"❌ 匹配失败: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
