# -*- coding: utf-8 -*-
"""routes.api_v1.envelope —— 统一响应包络 / 时间口径 / 分页 / 类型清洗。

``/api/v1`` 下所有端点都从这里出包，保证前端 ``src/api/http.js`` 的拆包逻辑
（``if ('code' in payload && 'data' in payload)``）永远走得通。

## 响应形状

成功 ::

    {
      "code": 0,
      "data": <payload>,
      "message": "",
      "meta": {
        "query_ms": 12.3, "ts": "2026-11-12 22:30:00",
        "trace_id": "c3f1a9...", "cached": false,
        "timezone": "Asia/Shanghai",
        "page": 1, "page_size": 50, "total": 128, "pages": 3      # 仅分页接口
      }
    }

失败（HTTP 4xx/5xx）::

    {
      "code": 40003,
      "data": null,
      "message": "point 不在 56 点清单内",
      "error": {"code":40003,"symbol":"UNKNOWN_POINT","message":"...","hint":"...","detail":...}
    }

**``data`` 键成功失败都必须存在**（失败为 ``null``）——前端靠 ``'data' in payload``
判断这是不是标准包络；缺键会退化成「把错误对象当数据返回」。

## 时间口径（三个必须区分的时区）

| 层 | 口径 | 例子 |
|---|---|---|
| 前端展示 / API 出参 | **Asia/Shanghai 本地时间** | ``2026-11-03 14:05:00`` |
| MySQL ``DATETIME`` | **本地时间**（无时区） | ``2026-11-03 14:05:00`` |
| InfluxDB ``_time`` | **UTC** | ``2026-11-03T06:05:00Z`` |

差值恒为 8 小时。Influx 的 ``range(start:)`` **必须**传 RFC3339 字符串
（整数纳秒会静默返回 0 行，见 ``jac_ts.to_rfc3339``）。本模块的
``parse_time`` / ``to_utc_rfc3339`` 是这条转换的唯一入口。

## NULL 口径

前端 mock 用**字面量 ``"\\N"``（反斜杠+N）**表示 NULL（``Spc.vue``、``Rectify.vue``）。
本服务一律返回真正的 ``null``；``nn()`` 负责把历史数据里残留的 ``"\\N"`` /
``"NULL"`` / 空串清洗成 ``None``。**禁止**在任何响应里输出 ``"\\N"``。
"""
from __future__ import annotations

import math
import time
import uuid
from dataclasses import dataclass
from datetime import date, datetime, time as dtime, timedelta, timezone
from typing import Any, Iterable, Iterator, Mapping, Sequence

from fastapi import Request
from fastapi.responses import JSONResponse

from core.api_errors import ApiError, ErrorCode, bad_time_range, default_hint
from core.locale import get_current_lang

__all__ = [
    "TZ_NAME",
    "TZ",
    "DEFAULT_PAGE_SIZE",
    "MAX_PAGE_SIZE",
    "CACHE_TTL",
    "TimeWindow",
    "Timer",
    "new_trace_id",
    "now",
    "fmt_time",
    "parse_time",
    "to_utc_rfc3339",
    "today",
    "resolve_window",
    "flag",
    "clamp_int",
    "as_float",
    "round_or_none",
    "nn",
    "nn_rows",
    "clean_rows",
    "normalize_page",
    "page_meta",
    "meta_of",
    "ok",
    "ok_page",
    "fail",
    "error_response",
    "nyi",
    "drop_cache",
]

# ============================================================
# 时区
# ============================================================
TZ_NAME = "Asia/Shanghai"
try:  # 优先用系统 tzdata（正确处理历史夏令时；本项目数据在 2026 年，无夏令时）
    from zoneinfo import ZoneInfo

    TZ = ZoneInfo(TZ_NAME)
except Exception:  # noqa: BLE001 - 容器缺 tzdata 时退化为固定 +08:00
    TZ = timezone(timedelta(hours=8), TZ_NAME)

UTC = timezone.utc

#: 分页默认值与上限（超过上限按上限截断，不报错——前端不会因为 page_size 被拒）
DEFAULT_PAGE_SIZE = 50
MAX_PAGE_SIZE = 500

#: 各域缓存 TTL（秒）。``0`` = 不缓存。前端 ``?refresh=1`` 绕过。
CACHE_TTL: dict[str, int] = {
    "overview": 60,
    "supplier": 300,
    "equipment": 300,
    "knowledge": 300,
    "datahub": 300,
    "iqc": 300,
    "trace": 120,
    "alarm": 60,
    "rectify": 30,
    "spc": 0,
}

#: 可接受的入参时间格式（本地时间，无时区后缀）
_LOCAL_FORMATS: tuple[str, ...] = (
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%d %H:%M",
    "%Y-%m-%dT%H:%M:%S",
    "%Y-%m-%d",
    "%Y/%m/%d %H:%M:%S",
    "%Y/%m/%d",
)

_NULL_TOKENS = frozenset({"\\N", "NULL", "null", "None", "none", "-"})


# ============================================================
# 时间工具
# ============================================================
def now() -> datetime:
    """当前本地时间（Asia/Shanghai，naive）。"""
    return datetime.now(TZ).replace(tzinfo=None)


def new_trace_id() -> str:
    """短 trace id（12 位十六进制），只用于串联日志与响应。"""
    return uuid.uuid4().hex[:12]


def fmt_time(value: Any, *, default: str | None = None) -> str | None:
    """把 ``datetime`` / ``date`` / 数字（epoch 秒或毫秒）/ 字符串统一成 ``YYYY-MM-DD HH:mm:ss``。

    前端 ``Spc.vue`` 用 ``x[0].slice(5,16)`` 取 ``MM-DD HH:mm``、
    ``Overview.vue`` 用 ``x.date.slice(5)`` 取 ``MM-DD`` —— 两者都要求
    **``YYYY-MM-DD HH:mm:ss`` 且长度 ≥ 17**，ISO ``T`` 分隔符会让 x 轴错位。
    """
    if value is None:
        return default
    if isinstance(value, datetime):
        dt = value.astimezone(TZ).replace(tzinfo=None) if value.tzinfo else value
        return dt.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(value, date):
        return datetime.combine(value, dtime.min).strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        secs = float(value)
        if secs > 1e11:  # 毫秒
            secs /= 1000.0
        return datetime.fromtimestamp(secs, TZ).strftime("%Y-%m-%d %H:%M:%S")
    text = str(value).strip()
    if not text or text in _NULL_TOKENS:
        return default
    dt = parse_time(text)
    return dt.strftime("%Y-%m-%d %H:%M:%S") if dt else default


def parse_time(value: Any, *, default: datetime | None = None, end_of_day: bool = False) -> datetime | None:
    """解析入参时间，返回**本地 naive datetime**。

    支持 ``YYYY-MM-DD`` / ``YYYY-MM-DD HH:mm(:ss)`` / ``YYYY/MM/DD`` /
    RFC3339（带 ``Z`` 或偏移量，会转成本地时间）/ epoch 秒或毫秒。
    ``end_of_day=True`` 时把纯日期补成 ``23:59:59``（用于 ``end=2026-11-12``）。
    """
    if value is None or value == "":
        return default
    if isinstance(value, datetime):
        return value.astimezone(TZ).replace(tzinfo=None) if value.tzinfo else value
    if isinstance(value, date):
        base = datetime.combine(value, dtime.min)
        return base.replace(hour=23, minute=59, second=59) if end_of_day else base
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        secs = float(value)
        if secs > 1e11:
            secs /= 1000.0
        return datetime.fromtimestamp(secs, TZ).replace(tzinfo=None)

    text = str(value).strip()
    if not text or text in _NULL_TOKENS:
        return default
    # RFC3339 / ISO8601 带时区
    iso = text.replace("Z", "+00:00")
    if "T" in iso or "+" in iso[10:] or iso.endswith("-00:00"):
        try:
            dt = datetime.fromisoformat(iso)
            if dt.tzinfo:
                return dt.astimezone(TZ).replace(tzinfo=None)
            return dt
        except ValueError:
            pass
    for fmt in _LOCAL_FORMATS:
        try:
            dt = datetime.strptime(text, fmt)
        except ValueError:
            continue
        if end_of_day and len(text) <= 10:
            dt = dt.replace(hour=23, minute=59, second=59)
        return dt
    return default


def to_utc_rfc3339(value: Any, *, default: str | None = None) -> str | None:
    """本地时间 → Influx 需要的 RFC3339 UTC 字符串（``2026-11-02T22:00:00Z``）。

    **绝不要**用整数纳秒构造 ``range(start:)``：InfluxDB 2.1 会静默返回 0 行。
    """
    dt = parse_time(value)
    if dt is None:
        return default
    return dt.replace(tzinfo=TZ).astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def today() -> str:
    """今天的本地日期字符串 ``YYYY-MM-DD``。"""
    return now().strftime("%Y-%m-%d")


@dataclass
class TimeWindow:
    """时间窗口（本地 naive）。``stop is None`` 表示「截至最新」。"""

    start: datetime | None = None
    stop: datetime | None = None
    days: int = 0

    def as_params(self) -> dict[str, Any]:
        return {"start": fmt_time(self.start), "stop": fmt_time(self.stop), "days": self.days}

    def as_sql(self, column: str = "ts") -> tuple[str, list[Any]]:
        """生成 ``AND col >= %s AND col < %s`` 片段（无窗口时返回空片段）。"""
        clauses: list[str] = []
        params: list[Any] = []
        if self.start is not None:
            clauses.append(f"{column} >= %s")
            params.append(fmt_time(self.start))
        if self.stop is not None:
            clauses.append(f"{column} <= %s")
            params.append(fmt_time(self.stop))
        return (" AND ".join(clauses), params)

    def as_influx_range(self) -> str:
        """生成 Flux ``range(start: ..., stop: ...)`` 的整段文本（UTC RFC3339）。"""
        start = self.start or (now() - timedelta(days=int(self.days or 90)))
        stop = self.stop
        if stop is None:
            return f'range(start: {to_utc_rfc3339(start)})'
        return f'range(start: {to_utc_rfc3339(start)}, stop: {to_utc_rfc3339(stop)})'

    def rfc3339(self) -> tuple[str, str | None]:
        """``(start, stop)`` 的 RFC3339 UTC 形式（``stop`` 可能为 ``None``）。"""
        start = self.start or (now() - timedelta(days=int(self.days or 90)))
        return to_utc_rfc3339(start) or "", to_utc_rfc3339(self.stop)


def resolve_window(
    start: Any = None,
    end: Any = None,
    days: int = 0,
    *,
    default_days: int = 0,
) -> TimeWindow:
    """解析 ``start`` / ``end`` / ``days`` 三件套。

    优先级：显式 ``start``/``end`` > ``days`` > ``default_days``。
    ``days=0`` 且未给 start/end 且 ``default_days=0`` → 返回**全窗口**
    （``start=None``），调用方按需自己决定是否加时间条件。
    """
    s = parse_time(start)
    e = parse_time(end, end_of_day=True)
    n = int(days or 0) or int(default_days or 0)
    if s is None and e is None and n > 0:
        e = now()
        s = e - timedelta(days=n - 1)
    elif s is not None and e is None and n > 0:
        e = s + timedelta(days=n)
    elif e is not None and s is None and n > 0:
        s = e - timedelta(days=n)
    # 时间窗倒挂必须在这里拦住：往下走会拼出空 range 打到 Influx
    # （``cannot query an empty range``）或让 MySQL 返回空集，现象都是 500/空数据，
    # 而调用方真正想知道的只是“参数写反了”。
    if s is not None and e is not None and s > e:
        raise bad_time_range(
            "start 晚于 end",
            hint="时间窗需满足 start <= end",
            detail={"start": fmt_time(s), "end": fmt_time(e)},
        )
    return TimeWindow(start=s, stop=e, days=n)


class Timer:
    """``with Timer() as t: ...`` → ``t.ms`` 为耗时毫秒。"""

    __slots__ = ("_t0", "ms")

    def __enter__(self) -> "Timer":
        self._t0 = time.perf_counter()
        self.ms = 0.0
        return self

    def __exit__(self, *exc: Any) -> bool:
        self.ms = round((time.perf_counter() - self._t0) * 1000, 2)
        return False


# ============================================================
# 入参抽取
# ============================================================
def flag(value: Any, default: bool = False) -> bool:
    """宽松布尔解析：``1/true/yes/on/y`` → True；``0/false/no/off/n/""`` → False。"""
    if value is None or value == "":
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    return str(value).strip().lower() in {"1", "true", "yes", "on", "y", "t", "是"}


def clamp_int(value: Any, default: int, *, lo: int | None = None, hi: int | None = None) -> int:
    """宽松整数解析 + 区间截断（非法输入返回 ``default``，不抛异常）。"""
    try:
        n = int(str(value).strip())
    except (TypeError, ValueError):
        return default
    if lo is not None:
        n = max(lo, n)
    if hi is not None:
        n = min(hi, n)
    return n


def as_float(value: Any, default: float | None = None) -> float | None:
    """宽松浮点解析；``"\\N"`` / ``""`` / ``NaN`` / ``inf`` → ``default``。

    前端 ``fmtNum`` 对字符串做 ``Number()`` 得 ``NaN`` 后渲染成 ``"NaN"``，
    所以数值字段**必须**是 JSON number 或 ``null``，不能是字符串。
    """
    if value is None:
        return default
    if isinstance(value, bool):
        return float(value)
    try:
        f = float(str(value).strip() if not isinstance(value, (int, float)) else value)
    except (TypeError, ValueError):
        return default
    if math.isnan(f) or math.isinf(f):
        return default
    return f


def round_or_none(value: Any, ndigits: int = 4) -> float | None:
    """``as_float`` + 四舍五入（``None`` 直接透传）。"""
    f = as_float(value)
    return None if f is None else round(f, ndigits)


def nn(value: Any, default: Any = None) -> Any:
    """NULL 清洗：``"\\N"`` / ``"NULL"`` / ``"null"`` / ``"None"`` / ``""`` / ``"-"`` → ``default``。"""
    if value is None:
        return default
    if isinstance(value, str):
        text = value.strip()
        if not text or text in _NULL_TOKENS:
            return default
        return text
    return value


def nn_rows(rows: Iterable[Mapping[str, Any]], *, strip: bool = True) -> list[dict[str, Any]]:
    """批量 NULL 清洗 + 去掉字符串前后空格。

    ``mes_equipment.resource_type``、``mes_trace_link.t1_supplier`` 等列在源数据里
    **带前导空格**，直接比较枚举会失配，所以统一在这里 ``strip``。
    """
    out: list[dict[str, Any]] = []
    for row in rows or []:
        item: dict[str, Any] = {}
        for key, value in dict(row).items():
            cleaned = nn(value)
            if strip and isinstance(cleaned, str):
                cleaned = cleaned.strip()
            item[key] = cleaned
        out.append(item)
    return out


#: ``nn_rows`` 的别名（语义更直白：把一行行脏数据洗成可 JSON 化的干净数据）
clean_rows = nn_rows


# ============================================================
# 分页
# ============================================================
def normalize_page(page: Any = 1, page_size: Any = DEFAULT_PAGE_SIZE) -> tuple[int, int]:
    """规范化分页参数（``page`` 从 1 起；``page_size`` 截断到 ``[1, 500]``）。"""
    p = clamp_int(page, 1, lo=1)
    size = clamp_int(page_size, DEFAULT_PAGE_SIZE, lo=1, hi=MAX_PAGE_SIZE)
    return p, size


def page_meta(page: int, page_size: int, total: int) -> dict[str, Any]:
    """分页元信息（并入响应 ``meta``）。"""
    pages = int(math.ceil(total / page_size)) if page_size else 0
    return {"page": page, "page_size": page_size, "total": int(total), "pages": pages}


# ============================================================
# 包络
# ============================================================
def meta_of(
    *,
    query_ms: float = 0.0,
    trace_id: str | None = None,
    cached: bool = False,
    page: int | None = None,
    page_size: int | None = None,
    total: int | None = None,
    extra: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """构造 ``meta`` 段。分页字段只在 ``page`` 给出时出现。"""
    meta: dict[str, Any] = {
        "query_ms": round(float(query_ms or 0.0), 2),
        "ts": fmt_time(now()),
        "trace_id": trace_id or new_trace_id(),
        "cached": bool(cached),
        "timezone": TZ_NAME,
        # 语言回显：前端切换语言后可断言「这一屏确实是 en-US 出的包」，
        # 也让排障时不必猜当时用的是哪种文案。
        "lang": get_current_lang(),
    }
    if page is not None and page_size is not None:
        meta.update(page_meta(int(page), int(page_size), int(total or 0)))
    elif total is not None:
        meta["total"] = int(total)
    if extra:
        meta.update(dict(extra))
    return meta


def ok(
    data: Any,
    *,
    message: str = "",
    query_ms: float = 0.0,
    trace_id: str | None = None,
    cached: bool = False,
    extra_meta: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """成功包络。``data`` 为 ``None`` 时**不会**被替换成 ``[]`` —— 语义由调用方负责。"""
    return {
        "code": int(ErrorCode.OK),
        "data": data,
        "message": message or "",
        "meta": meta_of(query_ms=query_ms, trace_id=trace_id, cached=cached, extra=extra_meta),
    }


def ok_page(
    items: Sequence[Any],
    *,
    page: Any = 1,
    page_size: Any = DEFAULT_PAGE_SIZE,
    total: int | None = None,
    message: str = "",
    query_ms: float = 0.0,
    cached: bool = False,
    trace_id: str | None = None,
    extra_meta: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """分页成功包络（``total`` 缺省取 ``len(items)``，调用方通常传 COUNT 结果）。"""
    p, size = normalize_page(page, page_size)
    payload = list(items or [])
    return {
        "code": int(ErrorCode.OK),
        "data": payload,
        "message": message or "",
        "meta": meta_of(
            query_ms=query_ms,
            trace_id=trace_id,
            cached=cached,
            page=p,
            page_size=size,
            total=len(payload) if total is None else int(total),
            extra=extra_meta,
        ),
    }


def fail(
    code: int | ErrorCode,
    message: str,
    *,
    hint: str | None = None,
    detail: Any = None,
    trace_id: str | None = None,
) -> dict[str, Any]:
    """失败包络（**必带 ``data: null``**）。一般直接用 ``error_response()``。"""
    err = ApiError(code, message, hint=hint, detail=detail)
    return err.to_payload(trace_id=trace_id or new_trace_id())


def error_response(
    err: ApiError | Exception,
    *,
    http_status: int | None = None,
    trace_id: str | None = None,
) -> JSONResponse:
    """把 ``ApiError``（或任意异常）渲染成 ``JSONResponse``。"""
    if isinstance(err, ApiError):
        api_err = err
    else:
        api_err = ApiError(ErrorCode.INTERNAL, f"{type(err).__name__}: {err}")
    status = int(http_status or api_err.http_status or 500)
    tid = trace_id or new_trace_id()
    payload = api_err.to_payload(trace_id=tid)
    # 失败包络的 meta 复用成功包络的构造器（``meta_of``）。
    # 早期实现只放 ``{"trace_id": ...}``，后果：
    #   * 报错时刻（ts）无处可查 —— 排障时只能靠服务端日志重新对齐时间轴；
    #   * 客户端要写两套 meta 解析，任何只读 ``meta.ts`` 的日志/链路追踪在错误分支直接拿不到值；
    #   * 骨架阶段 106/107 个响应都是 501，等于绝大多数响应都缺这两个字段。
    payload["meta"] = meta_of(trace_id=tid)
    return JSONResponse(status_code=status, content=payload)


def nyi(path: str, *, phase: str = "B", hint: str | None = None) -> JSONResponse:
    """未实现端点的标准响应（HTTP 501 + ``NOT_IMPLEMENTED`` 包络）。

    骨架阶段所有业务端点都走这里：路由已登记（OpenAPI 可见、前端可探测），
    但返回明确的「尚未交付」而不是 404 —— 404 会被前端误读成「接口不存在」。

    ``phase`` 同时进两个地方：
      * ``message`` 文案（人读）；
      * ``error.detail.phase``（机器读）。
    只放文案的后果是客户端要靠正则从中文句子里抽阶段号 —— 改一个字的措辞
    就会把前端的「建设中」提示打挂。结构化后前端直接读 `error.detail.phase`。
    """
    err = ApiError(
        ErrorCode.NOT_IMPLEMENTED,
        f"{path} 尚未实现（计划 {phase} 阶段交付）",
        hint=hint or default_hint(ErrorCode.NOT_IMPLEMENTED),
        detail={"phase": phase},
    )
    return error_response(err)


# ============================================================
# 请求辅助
# ============================================================
def request_timeout_hint(request: Request | None) -> str:
    """给前端日志用的「调用方是谁」摘要（不参与业务）。"""
    if request is None:
        return ""
    return f"{request.method} {request.url.path}"


def iter_param_values(value: Any) -> Iterator[str]:
    """把 ``?points=A,B,C`` / ``?points=A&points=B`` 统一成迭代器。"""
    if value is None:
        return iter(())
    if isinstance(value, (list, tuple, set)):
        items: list[str] = []
        for v in value:
            items.extend(iter_param_values(v))
        return iter(items)
    text = str(value)
    return iter([p.strip() for p in text.split(",") if p.strip()])


def drop_cache(refresh: Any) -> int:
    """``refresh=1`` 时丢掉 ``services.*`` 的 TTL 缓存，返回清掉的条目数。

    缓存挂在 ``services`` 内部的私有取数函数上（``@ttl_cache(300,
    "services.xxx.rows")``），公开函数本身不带装饰器——所以旧参数式的
    ``refresh`` 在这里统一处理，业务层不需要知道缓存的存在。
    """
    if not flag(refresh):
        return 0
    from core import cache as _cache

    return _cache.clear_prefix("services.")
