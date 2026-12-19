#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""InfluxDB 2.x 通用客户端与连接工具。

所有脚本共享此模块以获取已配置好的 InfluxDBClient。
优先从环境变量读取配置，未设置时回退到 reference/influxdb_setting.md 中的默认值。

⚠️ 安全提示：生产环境请通过环境变量或密钥管理服务注入 Token，切勿硬编码。
"""

import os
import sys

try:
    from influxdb_client import InfluxDBClient
    from influxdb_client.client.exceptions import InfluxDBError
except ImportError:
    sys.stderr.write(
        "缺少依赖 influxdb-client，请先安装：pip install influxdb-client\n"
    )
    raise


# ---------------------------------------------------------------------------
# 配置：优先环境变量，回退到默认值
# ---------------------------------------------------------------------------
INFLUXDB_URL = os.getenv("INFLUXDB_URL", "http://localhost:8086")
INFLUXDB_TOKEN = os.getenv(
    "INFLUXDB_TOKEN",
    "change_me_influxdb_token",
)
INFLUXDB_ORG = os.getenv("INFLUXDB_ORG", "shiyu")
INFLUXDB_BUCKET = os.getenv("INFLUXDB_BUCKET", "shiyu")
INFLUXDB_TIMEOUT = int(os.getenv("INFLUXDB_TIMEOUT", "20000"))  # 毫秒


def get_client(verify: bool = True) -> "InfluxDBClient":
    """创建并返回一个已配置的 InfluxDBClient。

    Args:
        verify: 是否执行健康检查。默认 True。

    Returns:
        InfluxDBClient 实例。调用方负责关闭（建议用 with 语句）。
    """
    client = InfluxDBClient(
        url=INFLUXDB_URL,
        token=INFLUXDB_TOKEN,
        org=INFLUXDB_ORG,
        timeout=INFLUXDB_TIMEOUT,
    )
    if verify:
        try:
            health = client.health()
            if health.status != "pass":
                client.close()
                raise ConnectionError(f"InfluxDB 健康检查失败: {health.message}")
        except InfluxDBError as exc:
            client.close()
            raise ConnectionError(f"无法连接 InfluxDB: {exc}") from exc
    return client


def get_org_id(client: "InfluxDBClient", org_name: str = None) -> str:
    """根据组织名称获取 org_id（创建 Bucket 时需要）。"""
    org_name = org_name or INFLUXDB_ORG
    orgs = client.organizations_api().find_organizations()
    target = next((o for o in orgs if o.name == org_name), None)
    if not target:
        raise ValueError(f"未找到组织: {org_name}")
    return target.id


def print_config() -> None:
    """打印当前生效的连接配置（隐藏 Token）。"""
    masked = (
        INFLUXDB_TOKEN[:6] + "..." + INFLUXDB_TOKEN[-4:]
        if len(INFLUXDB_TOKEN) > 12
        else "***"
    )
    print(f"URL   : {INFLUXDB_URL}")
    print(f"Org   : {INFLUXDB_ORG}")
    print(f"Bucket: {INFLUXDB_BUCKET}")
    print(f"Token : {masked}")


if __name__ == "__main__":
    print_config()
    try:
        with get_client() as c:
            print("✅ 连接成功")
    except Exception as exc:  # noqa: BLE001
        print(f"❌ 连接失败: {exc}")
        sys.exit(1)
