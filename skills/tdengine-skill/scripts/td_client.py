"""TDengine 3.x 生产级客户端封装（基于 taosws，WebSocket，端口 6041，无需本地客户端）。

设计目标：
- 开箱即用：连接、断线重试、上下文管理、自动关闭；
- 读数方便：直接返回 tuple / dict / pandas.DataFrame；
- 存数安全：默认走 STMT2 参数绑定批量写入，不拼接 SQL，防注入、性能高；
- 类型自动推断：Python 值 -> TDengine 列/标签，调用方无需记忆底层构造函数。

依赖：
    pip install taos-ws-py pandas

快速上手：
    from td_client import TdClient
    with TdClient(host="127.0.0.1", database="power") as c:
        c.execute("CREATE STABLE IF NOT EXISTS meters(ts TIMESTAMP, v FLOAT) TAGS(gid INT)")
        c.insert_rows("meters", "d1", [1], [
            (datetime(2026, 9, 28, 10, 0, 0), 10.3),
            (datetime(2026, 9, 28, 10, 0, 1), 10.5),
        ])
        df = c.query_df("SELECT * FROM meters")
        print(df)
"""

from __future__ import annotations

import logging
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Iterable, Sequence

import taosws

logger = logging.getLogger("td_client")


def _field_name(f: Any) -> str:
    """取结果集字段名。

    taos-ws-py 不同版本 TaosField.name 兼容处理：
    旧版为属性、0.7.x 为方法（f.name 得到的是绑定方法对象）。
    """
    name = f.name
    return name() if callable(name) else name


# --------------------------------------------------------------------------- #
# 配置
# --------------------------------------------------------------------------- #
@dataclass
class TdConfig:
    """连接配置。也可用 TdConfig.from_env() 从环境变量读取。"""

    host: str = "127.0.0.1"
    port: int = 6041
    user: str = "root"
    password: str = "taosdata"
    database: str | None = None
    timezone: str | None = None          # IANA，如 "Asia/Shanghai"
    conn_retries: int = 5               # 连接器内置重试次数
    read_timeout: int = 300             # 响应超时（秒），不含订阅
    extra: dict = field(default_factory=dict)

    @classmethod
    def from_env(cls) -> "TdConfig":
        import os

        def get(k: str, d: Any = None) -> Any:
            return os.environ.get(k, d)

        return cls(
            host=get("TD_HOST", "127.0.0.1"),
            port=int(get("TD_PORT", 6041)),
            user=get("TD_USER", "root"),
            password=get("TD_PASSWORD", "taosdata"),
            database=get("TD_DATABASE"),
            timezone=get("TD_TIMEZONE"),
        )


# --------------------------------------------------------------------------- #
# Python 值 -> TDengine 标签 / 列
# --------------------------------------------------------------------------- #
def _to_tag(value: Any) -> Any:
    """把单个 Python 值转成 STMT2 标签视图。"""
    if value is None:
        # 标签一般不允许 NULL 自动建表；如确需空标签，请显式使用底层函数。
        raise ValueError("自动建表时标签值不能为 None")
    if isinstance(value, bool):
        return taosws.bool_to_tag(value)
    if isinstance(value, int):
        return taosws.int_to_tag(value)
    if isinstance(value, float):
        return taosws.float_to_tag(value)
    if isinstance(value, str):
        return taosws.varchar_to_tag(value)
    if isinstance(value, datetime):
        return taosws.timestamp_to_tag(int(value.timestamp() * 1000))
    raise TypeError(f"不支持的标签类型: {type(value)!r}（值: {value!r}）")


def _ts_to_millis(ts: Any) -> int:
    """时间戳统一转毫秒整数。datetime / int(毫秒) / float(秒) 均可。"""
    if isinstance(ts, datetime):
        return int(ts.timestamp() * 1000)
    if isinstance(ts, (int, float)):
        # 约定：整数即毫秒；若你拿到的是秒，请自行 *1000 或传 datetime
        return int(ts)
    raise TypeError(f"不支持的时间戳类型: {type(ts)!r}")


def _build_column(values: Sequence[Any]) -> Any:
    """按一列 Python 值推断类型并构造列视图（None -> NULL）。"""
    non_null = [v for v in values if v is not None]
    # 空列：按整数列处理（极端情况）
    if not non_null:
        return taosws.ints_to_column([None] * len(values))

    has_bool = any(isinstance(v, bool) for v in non_null)
    has_float = any(isinstance(v, float) for v in non_null)
    has_str = any(isinstance(v, str) for v in non_null)

    if has_str:
        # 字符串列（BINARY/NCHAR 建表时请保证列类型匹配）
        if any(not isinstance(v, str) for v in non_null):
            raise TypeError(
                f"同一列内混用了字符串与其他类型:"
                f"{ {type(v).__name__ for v in non_null} }，请先统一类型"
            )
        return taosws.varchar_to_column(list(values))
    if has_bool:
        return taosws.bools_to_column(list(values))
    if has_float:
        return taosws.floats_to_column(list(values))
    if all(isinstance(v, int) for v in non_null):
        return taosws.ints_to_column(list(values))
    raise TypeError(f"列内存在无法统一的类型: { {type(v).__name__ for v in non_null} }")


# --------------------------------------------------------------------------- #
# 客户端
# --------------------------------------------------------------------------- #
class TdClient:
    """TDengine WebSocket 客户端。推荐用 with 语法自动管理连接。"""

    def __init__(self, config: TdConfig | None = None, **kwargs: Any) -> None:
        if config is None:
            config = TdConfig(**kwargs)
        elif kwargs:
            raise ValueError("config 与关键字参数二选一")
        self.cfg = config
        self._conn = None

    # ---------------- 连接管理 ---------------- #
    def connect(self, retries: int = 3, backoff: float = 1.0) -> "TdClient":
        last_err: Exception | None = None
        for attempt in range(1, retries + 1):
            try:
                args: dict[str, Any] = {
                    "user": self.cfg.user,
                    "password": self.cfg.password,
                    "host": self.cfg.host,
                    "port": self.cfg.port,
                    "conn_retries": str(self.cfg.conn_retries),
                    "read_timeout": str(self.cfg.read_timeout),
                }
                if self.cfg.database:
                    args["database"] = self.cfg.database
                if self.cfg.timezone:
                    args["timezone"] = self.cfg.timezone
                args.update(self.cfg.extra)
                self._conn = taosws.connect(**args)
                logger.info("已连接 TDengine %s:%s db=%s", self.cfg.host, self.cfg.port,
                            self.cfg.database or "(none)")
                return self
            except Exception as e:  # noqa: BLE001
                last_err = e
                wait = backoff * attempt
                logger.warning("第 %d 次连接失败: %s；%.1fs 后重试", attempt, e, wait)
                time.sleep(wait)
        raise ConnectionError(f"无法连接 TDengine: {last_err}") from last_err

    def close(self) -> None:
        if self._conn is not None:
            try:
                self._conn.close()
            finally:
                self._conn = None
                logger.info("连接已关闭")

    def __enter__(self) -> "TdClient":
        if self._conn is None:
            self.connect()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    @property
    def conn(self):
        if self._conn is None:
            raise ConnectionError("尚未连接，请先调用 connect() 或使用 with 语法")
        return self._conn

    def reconnect(self) -> None:
        self.close()
        self.connect()

    # ---------------- TMQ 订阅 ---------------- #
    def consumer(self, extra_config: dict | None = None) -> "taosws.Consumer":
        """创建数据订阅消费者（复用本客户端的连接配置）。

        关键点（taosws 0.7.0 实测）：Consumer 默认走原生 libtaos.so，容器/远程
        环境必须显式带 `td.connect.websocket.scheme: "ws"` 等配置才会走 WebSocket，
        本方法已自动注入，只需补充业务配置（group.id 等）。

        Args:
            extra_config: 消费者配置，常用键：
                - "group.id": 消费组（同名组共享消费进度）
                - "auto.offset.reset": "earliest" 回放 / "latest" 只看新数据
                - "enable.auto.commit": "true"/"false"
                - "msg.with.table.name": "true"（消息中带子表名）
        """
        cfg = {
            "td.connect.websocket.scheme": "ws",
            "td.connect.ip": self.cfg.host,
            "td.connect.port": str(self.cfg.port),
            "td.connect.user": self.cfg.user,
            "td.connect.pass": self.cfg.password,
        }
        cfg.update(extra_config or {})
        return taosws.Consumer(cfg)

    # ---------------- DDL / 写（SQL） ---------------- #
    def execute(self, sql: str) -> int:
        """执行 DDL / INSERT 等无结果集语句，返回受影响行数。"""
        return self.conn.execute(sql)

    # ---------------- 读（查询） ---------------- #
    def query(self, sql: str):
        """执行查询，返回原始 taosws.TaosResult（一次性迭代器）。"""
        return self.conn.query(sql)

    def query_tuples(self, sql: str) -> list[tuple]:
        """查询并一次性取回全部行（tuple 列表）。

        走 conn.query() 而非 conn.cursor()：实测（taosws 0.7.0）cursor 路径
        不继承 `USE` 切换的当前库，会报 `Database not specified`。
        """
        res = self.conn.query(sql)
        return [tuple(r) for r in res]

    def query_dicts(self, sql: str) -> list[dict]:
        """查询并一次性取回全部行（dict 列表）。"""
        res = self.conn.query(sql)
        cols = [_field_name(f) for f in res.fields]
        return [dict(zip(cols, r)) for r in res]

    def query_df(self, sql: str):
        """查询并返回 pandas.DataFrame（数据分析推荐）。"""
        import pandas as pd

        result = self.conn.query(sql)
        columns = [_field_name(f) for f in result.fields]  # 先取字段元信息
        rows = list(result)  # TaosResult 是一次性迭代器，再物化数据
        return pd.DataFrame(rows, columns=columns)

    # ---------------- STMT2 参数绑定批量写入 ---------------- #
    def insert_rows(
        self,
        stable: str,
        table_name: str,
        tag_values: Sequence[Any],
        rows: Sequence[Sequence[Any]],
    ) -> int:
        """向一张子表批量写入（子表不存在则按标签自动建表）。

        Args:
            stable: 超级表名（如需跨库可写 "db.stable"）。
            table_name: 子表名。
            tag_values: 标签值列表，顺序与超级表 TAGS 定义一致；无标签传 []。
            rows: 数据行，每行第一个元素为时间戳（datetime 或毫秒 int），
                  其余为各普通列值，顺序与建表列一致（首列 ts 之后的列）。

        Returns:
            实际写入行数。
        """
        return self.insert_many(
            stable,
            [{"table": table_name, "tags": list(tag_values), "rows": rows}],
        )

    def insert_many(self, stable: str, tables: Iterable[dict]) -> int:
        """一次向多张子表批量写入（推荐，减少往返）。

        tables 中每个元素：
            {"table": 子表名, "tags": [标签值...] 或 [], "rows": [(ts, v...), ...]}

        规则（taosws 0.7.0 实测）：
        - 有标签：`INSERT INTO ? USING stable TAGS(...) VALUES(...)`，
          子表不存在自动建表，多表一次 bind；
        - 无标签（tags 为空）：子表必须已存在，SQL 需写死子表名逐表绑定
          （`INSERT INTO ? VALUES(...)` 表名占位形式会报 `fields is empty`）。
        """
        tables = [t for t in tables if t.get("rows")]
        if not tables:
            return 0

        # 由第一张表推断普通列数（= 每行字段数 - 1 个时间戳），占位符含 ts
        col_placeholders = ",".join(["?"] * len(tables[0]["rows"][0]))

        with_tags = [t for t in tables if t.get("tags")]
        without_tags = [t for t in tables if not t.get("tags")]

        total = 0
        # 1) 带标签：一次 prepare + 多表 bind，子表不存在时按标签自动建表
        if with_tags:
            tag_placeholders = ",".join(["?"] * len(with_tags[0]["tags"]))
            sql = (
                f"INSERT INTO ? USING {stable} TAGS({tag_placeholders}) "
                f"VALUES({col_placeholders})"
            )
            total += self._stmt2_bind_exec(sql, with_tags)

        # 2) 无标签：SQL 写死子表名（要求子表已存在），逐表绑定
        for t in without_tags:
            sql = f"INSERT INTO {t['table']} VALUES({col_placeholders})"
            total += self._stmt2_bind_exec(sql, [t])

        return total

    def _stmt2_bind_exec(self, sql: str, tables: list[dict]) -> int:
        """按给定 INSERT 模板执行 STMT2 绑定写入，返回受影响行数。"""
        n_cols = len(tables[0]["rows"][0]) - 1
        stmt2 = self.conn.stmt2_statement()
        try:
            stmt2.prepare(sql)
            bind_params = []
            for t in tables:
                rows = list(t["rows"])
                # 时间戳列
                ts_col = taosws.millis_timestamps_to_column(
                    [_ts_to_millis(r[0]) for r in rows]
                )
                # 其余普通列：按列位置收集后推断类型
                value_cols = []
                for ci in range(1, n_cols + 1):
                    value_cols.append(_build_column([r[ci] for r in rows]))
                tags = [_to_tag(v) for v in t.get("tags", [])]
                bind_params.append(
                    taosws.stmt2_bind_param_view(
                        # 无标签时表名已写死在 SQL 中，此处必须传空串
                        table_name=t["table"] if t.get("tags") else "",
                        tags=tags,
                        columns=[ts_col] + value_cols,
                    )
                )
            stmt2.bind(bind_params)
            affected = stmt2.execute()
            logger.info("STMT2 写入 %s 张子表，返回 %s", len(bind_params), affected)
            return int(affected)
        finally:
            stmt2.close()

    # ---------------- Schemaless（无模式） ---------------- #
    def schemaless_lines(
        self,
        lines: Sequence[str],
        precision: str = "ms",
        protocol: str = "line",
    ) -> None:
        """无模式写入，支持三种协议（taosws 0.7.0 实测可用）。

        Args:
            lines: 协议格式的字符串列表。
            precision: "s" / "ms" / "us" / "ns" / "minute" / "hour"。
            protocol:
                - "line":   InfluxDB 行协议
                    "meters,location=Shanghai,gid=2 current=10.3,voltage=219 1727490000000"
                - "json":   OpenTSDB JSON
                    '{"metric":"meters.current","timestamp":1681345954000,"value":10.3,
                      "tags":{"location":"Shanghai","groupid":2}}'
                - "telnet": OpenTSDB Telnet（每行一个点）
                    "meters.voltage 1648432611249 219 location=Shanghai group=2"
        """
        prec_map = {
            "hour": taosws.PySchemalessPrecision.Hour,
            "minute": taosws.PySchemalessPrecision.Minute,
            "s": taosws.PySchemalessPrecision.Second,
            "ms": taosws.PySchemalessPrecision.Millisecond,
            "us": taosws.PySchemalessPrecision.Microsecond,
            "ns": taosws.PySchemalessPrecision.Nanosecond,
        }
        proto_map = {
            "line": taosws.PySchemalessProtocol.Line,
            "json": taosws.PySchemalessProtocol.Json,
            "telnet": taosws.PySchemalessProtocol.Telnet,
        }
        self.conn.schemaless_insert(
            list(lines),
            proto_map[protocol],
            prec_map[precision],
            0,
            0,
        )


# --------------------------------------------------------------------------- #
# 自检：python td_client.py
# --------------------------------------------------------------------------- #
if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    # 自检不依赖任何业务库存在：不指定 database，直接查服务器版本。
    host = sys.argv[1] if len(sys.argv) > 1 else "127.0.0.1"
    try:
        with TdClient(host=host) as client:
            ver = client.query_tuples("SELECT SERVER_VERSION()")[0][0]
            print("自检通过，服务器版本：", ver)
    except Exception as e:  # noqa: BLE001
        print("连接/自检失败（请确认 TDengine 已启动并映射 6041）：", e)
        sys.exit(1)
