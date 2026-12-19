"""TDengine 3.x 端到端快速入门（taosws / WebSocket / 6041）。

运行前：
    pip install taos-ws-py pandas
    # 并确保 TDengine 已启动、6041 端口可访问（Docker 映射 -p 6041:6041）

运行：
    python quickstart.py
    # 自定义主机：python quickstart.py 192.168.1.10
"""

import os
import sys
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from td_client import TdClient  # noqa: E402

HOST = sys.argv[1] if len(sys.argv) > 1 else "127.0.0.1"
DB = "demo_quick"
STABLE = "meters"


def main() -> None:
    with TdClient(host=HOST) as c:
        # 1) 建库 / 切库
        c.execute(f"CREATE DATABASE IF NOT EXISTS {DB} KEEP 365 DURATION 10 BUFFER 16")
        c.execute(f"USE {DB}")

        # 2) 建超级表：一个采集点一张子表，标签描述设备静态属性
        c.execute(
            f"""
            CREATE STABLE IF NOT EXISTS {STABLE} (
                ts      TIMESTAMP,
                current FLOAT,
                voltage INT,
                phase   FLOAT
            ) TAGS (
                groupid  INT,
                location BINARY(64)
            )
            """
        )
        print("数据库与超级表就绪")

        # 3) 写入：子表 d1001 自动建表，标签 (2, 'Shanghai')
        base = datetime(2026, 9, 28, 10, 0, 0)
        rows = [
            (base + timedelta(seconds=i), 10.3 + i * 0.1, 219 + i, 0.31 + i * 0.01)
            for i in range(5)
        ]
        n = c.insert_rows(STABLE, "d1001", [2, "Shanghai"], rows)
        print(f"写入完成：{n} 行")

        # 4) 读取：tuple / dict / DataFrame 三种方式
        print("\n-- query_tuples --")
        for r in c.query_tuples(f"SELECT ts, current FROM {STABLE} LIMIT 3"):
            print(r)

        print("\n-- query_dicts --")
        for d in c.query_dicts(f"SELECT * FROM {STABLE} LIMIT 2"):
            print(d)

        print("\n-- query_df --")
        df = c.query_df(f"SELECT ts, current, voltage, location FROM {STABLE}")
        print(df)

        # 5) 清理（演示用，正式环境通常保留）
        # c.execute(f"DROP DATABASE {DB}")


if __name__ == "__main__":
    main()
