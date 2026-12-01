# -*- coding: utf-8 -*-
"""jac_cli —— 技能脚本的统一命令行外壳。

每个技能脚本只需实现 ``run(args) -> dict``，剩下的都交给这里：

* 统一的 JSON 信封 ``{"ok": true, "data": {...}}`` / ``{"ok": false, "error": ...}``
* 统一的人类可读输出（``--json`` 之外的默认模式）
* 统一异常处理 —— 技能**永不**打印裸 traceback 给模型看，
  而是回一条结构化错误，让 agent 知道该怎么改参数

技能脚本结尾的标准写法::

    def run(args) -> dict: ...
    if __name__ == "__main__":
        raise SystemExit(jac_cli.main(run, description="拧紧点查询"))

为什么错误也要 JSON
    模型读 traceback 会去猜；读
    ``{"ok": false, "error": "未知点号 RR-99，有效范围 LH/RH/LR/RR 的 01-14"}``
    则能直接改参数重试。**错误信息是给模型的输入**，值得设计。
"""
from __future__ import annotations

import argparse
import json
import sys
import traceback
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Callable

__all__ = ["main", "build_parser", "common_parent", "to_jsonable", "ok", "fail",
           "attach_common"]

VERSION = "1.0"


def to_jsonable(obj: Any) -> Any:
    """把 Decimal/datetime/date/set 转成可 JSON 序列化的类型。"""
    if isinstance(obj, Decimal):
        return float(obj)
    if isinstance(obj, datetime):
        return obj.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(obj, date):
        return obj.isoformat()
    if isinstance(obj, (set, frozenset)):
        return sorted(obj)
    if isinstance(obj, (list, tuple)):
        return [to_jsonable(x) for x in obj]
    if isinstance(obj, dict):
        return {str(k): to_jsonable(v) for k, v in obj.items()}
    return obj


def ok(data: Any, **extra: Any) -> dict[str, Any]:
    """构造成功信封。"""
    return {"ok": True, "data": to_jsonable(data), **extra}


def fail(error: str, *, kind: str = "error", hint: str = "",
         **extra: Any) -> dict[str, Any]:
    """构造失败信封。``hint`` 是给模型的下一步建议。"""
    payload = {"ok": False, "kind": kind, "error": error}
    if hint:
        payload["hint"] = hint
    payload.update(extra)
    return to_jsonable(payload)


def build_parser(description: str, *, with_common: bool = True) -> argparse.ArgumentParser:
    """建一个带通用参数的 parser。

    Args:
        description: ``--help`` 里的一句话说明。
        with_common: 是否挂通用参数。带子命令的技能传 ``False``，再给每个
            子命令挂 :func:`common_parent`，否则 ``--json`` 只能写在子命令前面。
    """
    ap = argparse.ArgumentParser(description=description)
    if with_common:
        ap.add_argument("--json", action="store_true",
                        help="输出机器可读 JSON（agent 调用时建议开启）")
        ap.add_argument("--limit", type=int, default=50,
                        help="结果条数上限（默认 50，避免把大表倒进对话）")
        ap.add_argument("--days", type=int, default=0,
                        help="回溯天数；0 表示不限制")
        ap.add_argument("--verbose", action="store_true", help="打印额外诊断信息")
    return ap


def common_parent() -> argparse.ArgumentParser:
    """通用参数的 ``add_help=False`` 父 parser，供子命令 ``parents=[...]``。

    这样 ``script.py nok --days 30 --json`` 和
    ``script.py --json nok --days 30`` 两种写法都能用——模型经常把全局
    参数写在子命令后面，argparse 默认会直接报错。

    ⚠ **每个子命令都必须独立调用一次本函数**，不要 ``common = common_parent()``
    之后复用同一个实例：argparse 的 ``set_defaults()`` 会直接改写**共享 action
    对象的 default**，复用会让所有子命令的 ``--days`` 都变成最后一次设置的值
    （实测 matrix 想要 90 却拿到 30）。正确写法 ``parents=[jac_cli.common_parent()]``。
    """
    p = argparse.ArgumentParser(add_help=False)
    p.add_argument("--json", action="store_true", default=argparse.SUPPRESS,
                   help="输出机器可读 JSON")
    p.add_argument("--limit", type=int, default=argparse.SUPPRESS,
                   help="结果条数上限（默认 50）")
    p.add_argument("--days", type=int, default=argparse.SUPPRESS,
                   help="回溯天数；0 表示不限制")
    p.add_argument("--verbose", action="store_true", default=argparse.SUPPRESS,
                   help="打印额外诊断信息")
    return p


def attach_common(ap: argparse.ArgumentParser, **defaults: Any) -> None:
    """给已有 parser 补默认值（子命令共享通用参数时用）。"""
    ap.set_defaults(**defaults)


def _humanize(payload: dict[str, Any]) -> str:
    """把信封渲染成人读文本。仅用于本地调试，agent 一律走 --json。"""
    if payload.get("ok"):
        body = payload.get("data")
        if isinstance(body, (dict, list)):
            return json.dumps(to_jsonable(body), ensure_ascii=False, indent=2)
        return str(body)
    lines = [f"错误[{payload.get('kind', 'error')}]: {payload.get('error')}"]
    if payload.get("hint"):
        lines.append(f"建议: {payload['hint']}")
    return "\n".join(lines)


def main(
    run: Callable[[argparse.Namespace], dict[str, Any]],
    *,
    description: str = "",
    argv: list[str] | None = None,
    parser: argparse.ArgumentParser | None = None,
) -> int:
    """执行技能主函数并统一收口。

    Args:
        run: 技能实现，收一个 ``argparse.Namespace``，回一个信封。
        description: 传给默认 parser 的说明。
        argv: 覆盖 ``sys.argv[1:]``（测试用）。
        parser: 自带 parser（带子命令的技能用），给了就不再建默认的。

    Returns:
        进程退出码：0 成功、1 业务错误、2 参数错误。
    """
    try:  # 包内相对导入（server 侧）
        from . import jac_env  # type: ignore[import-not-found]
    except ImportError:  # 技能脚本平铺导入
        import jac_env  # type: ignore[no-redef]

    jac_env.load_dotenv()

    ap = parser or build_parser(description or run.__doc__ or "技能脚本")
    try:
        args = ap.parse_args(argv)
    except SystemExit as exc:  # argparse 自己会打 usage
        return int(exc.code or 2)

    # 未传 parse 到的默认值时用统一默认，避免 SUPPRESS 留下缺失属性
    args.json = bool(getattr(args, "json", False))
    args.limit = int(getattr(args, "limit", 50))
    args.days = int(getattr(args, "days", 0))
    args.verbose = bool(getattr(args, "verbose", False))

    try:
        payload = run(args)
    except FileNotFoundError as exc:
        payload = fail(str(exc), kind="missing_artifact",
                       hint="运行 python tools/gen_dictionary.py 生成元数据字典")
    except RuntimeError as exc:  # jac_env.require 抛的
        payload = fail(str(exc), kind="config", hint="检查 .env 配置")
    except PermissionError as exc:
        # 必须排在 ValueError 之前的老大哥位置：写操作被 jac_db / 技能自身的
        # 只读闸拦下属于"模型给的参数不对"，不是脚本内部 bug，
        # 否则模型会以为换个问法就行。
        payload = fail(str(exc), kind="forbidden_write",
                       hint="本技能只读。改写成只读查询再试"
                            "（SQL: SELECT/WITH；Flux: from() 起的读取管道）；"
                            "改数据请走独立运维流程")
    except (ValueError, KeyError) as exc:
        payload = fail(f"{type(exc).__name__}: {exc}", kind="bad_input",
                       hint="检查参数取值是否在字典允许范围内")
    except Exception as exc:  # noqa: BLE001 —— 兜底，绝不让 traceback 泄给模型
        detail = traceback.format_exc(limit=6) if getattr(args, "verbose", False) else ""
        payload = fail(f"{type(exc).__name__}: {exc}", kind="internal", detail=detail,
                       hint="这是脚本内部错误；换一种问法或先跑 check_skills.py 自检")

    if getattr(args, "json", False):
        print(json.dumps(to_jsonable(payload), ensure_ascii=False, indent=2))
    else:
        print(_humanize(payload))
    return 0 if payload.get("ok") else 1
