"""自定义字段 EAV + ``cf_ext`` 投影的端到端冒烟脚本（自清理）。

用法（后端需已启动）::

    python -m tools.smoke_cf_ext                 # 跑完自动清理
    python -m tools.smoke_cf_ext --keep          # 保留现场便于排查
    python -m tools.smoke_cf_ext --base http://127.0.0.1:8030

验证链路：建字段定义 → 写值 → 详情/列表类型还原 → 直接读库确认 ``cf_ext``
里是 JSON 原生类型（``12.5`` / ``true`` / ``["A"]``）→ 清空值 → 删定义。
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import uuid
from pathlib import Path
from typing import Any

import httpx

DB = Path(__file__).resolve().parents[1] / "dev.db"
ACCOUNT = {"tenantCode": "F001", "account": "admin", "password": "Admin@123"}
TAG = uuid.uuid4().hex[:6]


class Smoke:
    def __init__(self, base: str) -> None:
        self.client = httpx.Client(base_url=base, timeout=20.0)
        self.field_ids: list[int] = []
        self.wo_id: int | None = None

    # ------------------------------------------------------------------ 基础
    def call(self, method: str, url: str, payload: dict | None = None) -> Any:
        resp = self.client.request(method, url, json=payload)
        body = resp.json()
        if body.get("code") != 0:
            raise SystemExit(f"[FAIL] {method} {url} -> {body.get('code')} {body.get('message')}")
        return body.get("data")

    def login(self) -> None:
        data = self.call("POST", "/api/v1/auth/login", ACCOUNT)
        token = data.get("token") or data.get("accessToken")
        self.client.headers["Authorization"] = f"Bearer {token}"

    def make_field(self, **payload: Any) -> str:
        data = self.call("POST", "/api/v1/config/custom-fields", payload)
        self.field_ids.append(int(data["id"]))
        return str(data["fieldKey"])

    # ------------------------------------------------------------------ 用例
    def pick_work_order(self) -> int:
        """挑一张「待生产」工单：只有 DRAFT 允许改（BR-WO-***）。"""
        for page in range(1, 11):
            rows = self.call("GET", f"/api/v1/work-orders?page={page}&pageSize=100")["list"]
            if not rows:
                break
            for item in rows:
                if item.get("status") == "DRAFT":
                    return int(item["id"])
        raise SystemExit("[SKIP] 演示库里没有待生产工单，无法验证值写入")

    def run(self) -> None:
        self.login()

        entities = self.call("GET", "/api/v1/meta/entities")["list"]
        assert any(item["entity"] == "work_order" for item in entities), entities
        print(f"[ok] /meta/entities 共 {len(entities)} 个可扩展实体")

        num_key = self.make_field(entity="work_order", label=f"冒烟温度{TAG}",
                                  fieldKey=f"smk_num_{TAG}", fieldType="NUMBER", unit="℃")
        sel_key = self.make_field(entity="work_order", label=f"冒烟等级{TAG}",
                                  fieldKey=f"smk_sel_{TAG}", fieldType="SELECT",
                                  options=[{"value": "A"}, {"value": "B"}])
        bool_key = self.make_field(entity="work_order", label=f"冒烟急单{TAG}",
                                   fieldKey=f"smk_bool_{TAG}", fieldType="BOOL")
        print(f"[ok] 建字段 {num_key} / {sel_key} / {bool_key}")

        meta = self.call("GET", "/api/v1/meta/work_order")
        keys = set(meta["customFieldKeys"])
        assert {num_key, sel_key, bool_key} <= keys, keys
        assert meta["keyColumn"] == "id"
        print(f"[ok] /meta/work_order 字段 {len(meta['fields'])} 个，版本 {meta['version']}")

        self.wo_id = self.pick_work_order()
        print(f"[ok] 选中演示工单 #{self.wo_id}（跑完会还原）")

        values = {num_key: 12.5, sel_key: "A", bool_key: True}
        self.call("PUT", f"/api/v1/work-orders/{self.wo_id}", {"customFields": values})
        detail = self.call("GET", f"/api/v1/work-orders/{self.wo_id}")
        got = detail["customFields"]
        assert got == values, f"详情回读不一致: {got!r} != {values!r}"
        print(f"[ok] 详情回读类型正确 {got}")

        rows = self.call("GET", f"/api/v1/work-orders?page=1&pageSize=100")["list"]
        row = next(item for item in rows if int(item["id"]) == self.wo_id)
        assert row["customFields"] == values, row["customFields"]
        print("[ok] 列表批量读取（read_many）一致")

        self.check_projection()
        self.call("PUT", f"/api/v1/work-orders/{self.wo_id}", {"customFields": {}})
        after = self.call("GET", f"/api/v1/work-orders/{self.wo_id}")["customFields"]
        assert after == {}, after
        assert self.raw_ext() in (None, {}), self.raw_ext()
        print("[ok] 清空后 projection 归零")

    def raw_ext(self) -> Any:
        conn = sqlite3.connect(DB)
        try:
            row = conn.execute("SELECT cf_ext FROM work_order WHERE id = ?",
                               (self.wo_id,)).fetchone()
        finally:
            conn.close()
        return json.loads(row[0]) if row and row[0] else None

    def check_projection(self) -> None:
        ext = self.raw_ext()
        assert isinstance(ext, dict), f"cf_ext 不是对象: {ext!r}"
        numbers = [v for v in ext.values() if isinstance(v, float)]
        assert numbers, f"cf_ext 数字没有落成 JSON number: {ext!r}"
        assert True in ext.values(), f"cf_ext 布尔没有落成 true: {ext!r}"
        print(f"[ok] 库内 cf_ext = {json.dumps(ext, ensure_ascii=False)}")

    # ------------------------------------------------------------------ 收尾
    def cleanup(self) -> None:
        if self.wo_id:
            try:
                self.call("PUT", f"/api/v1/work-orders/{self.wo_id}", {"customFields": {}})
            except SystemExit as exc:  # 现场可能已被改坏，不阻塞清理
                print(f"[warn] 还原工单失败: {exc}")
        for field_id in self.field_ids:
            try:
                self.call("DELETE", f"/api/v1/config/custom-fields/{field_id}")
            except SystemExit as exc:
                print(f"[warn] 删除字段 {field_id} 失败: {exc}")
        if self.field_ids:
            print(f"[ok] 已清理 {len(self.field_ids)} 个字段定义")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="cf_ext 投影冒烟")
    parser.add_argument("--base", default="http://127.0.0.1:8030")
    parser.add_argument("--keep", action="store_true", help="保留测试数据")
    args = parser.parse_args(argv)

    smoke = Smoke(args.base)
    try:
        smoke.run()
        print("\n全部通过 ✅")
    finally:
        if not args.keep:
            smoke.cleanup()
    return 0


if __name__ == "__main__":
    sys.exit(main())
