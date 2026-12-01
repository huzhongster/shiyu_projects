#!/usr/bin/env python3
"""给 `/api/v1/config/*` 灌入一批评测用的演示数据。

用途：CFG-01 ~ CFG-08 页面的列表默认是空的，手工一条条点太慢。
本脚本通过 HTTP 调用真实接口写入演示数据，因此也顺带验证了接口契约。

用法：
    python3 tools/seed_cfg_demo.py                # 幂等写入（已存在的跳过）
    python3 tools/seed_cfg_demo.py --clean        # 先清空该租户的全部配置数据再写入
    python3 tools/seed_cfg_demo.py --base http://127.0.0.1:8030/api/v1 \
        --tenant F001 --account admin --password Admin@123

注意：脚本只读写 `/config/*` 下的资源，不会碰业务表。
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

TIMEOUT = 15.0


class ApiError(RuntimeError):
    def __init__(self, path: str, code: int, message: str) -> None:
        super().__init__(f"{path} -> code={code} message={message}")
        self.path = path
        self.code = code
        self.message = message


class Client:
    def __init__(self, base: str) -> None:
        self.base = base.rstrip("/")
        self.token: str = ""

    # ---------------------------------------------------------------- 基础请求
    def _call(self, method: str, path: str, body: Any = None, query: dict[str, Any] | None = None) -> Any:
        url = f"{self.base}{path}"
        if query:
            url = f"{url}?{urllib.parse.urlencode(query)}"
        data = None
        headers = {"Accept": "application/json"}
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        request = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:  # 4xx/5xx 也带信封
            payload = json.loads(exc.read().decode("utf-8") or "{}")
        if payload.get("code") != 0:
            raise ApiError(path, int(payload.get("code", -1)), str(payload.get("message", "")))
        return payload.get("data")

    def get(self, path: str, **query: Any) -> Any:
        return self._call("GET", path, query=query or None)

    def post(self, path: str, body: dict[str, Any]) -> Any:
        return self._call("POST", path, body)

    def delete(self, path: str) -> Any:
        return self._call("DELETE", path)

    # ---------------------------------------------------------------- 登录
    def login(self, tenant: str, account: str, password: str) -> None:
        data = self._call(
            "POST",
            "/auth/login",
            {"tenantCode": tenant, "account": account, "password": password},
        )
        self.token = data["accessToken"]


# -------------------------------------------------------------------- 演示数据
FIELDS = [
    {"entity": "work_order", "fieldKey": "customer_order_no", "label": "客户单号",
     "fieldType": "TEXT", "required": False, "sortNo": 1},
    {"entity": "work_order", "fieldKey": "priority", "label": "优先级",
     "fieldType": "SELECT", "options": ["高", "中", "低"], "required": True,
     "defaultValue": "中", "sortNo": 2},
    {"entity": "work_order", "fieldKey": "promised_date", "label": "客户交期",
     "fieldType": "DATE", "required": False, "sortNo": 3},
    {"entity": "task", "fieldKey": "machine_no", "label": "机台号",
     "fieldType": "TEXT", "required": False, "sortNo": 1},
    {"entity": "task", "fieldKey": "skill_level", "label": "技能等级",
     "fieldType": "SELECT", "options": ["初级", "中级", "高级"], "required": False,
     "sortNo": 2},
    {"entity": "customer", "fieldKey": "credit_level", "label": "信用等级",
     "fieldType": "SELECT", "options": ["A", "B", "C"], "required": False, "sortNo": 1},
]

LAYOUT = {
    "entity": "work_order",
    "scene": "FORM",
    "name": "生产工单表单（演示）",
    "isDefault": True,
    "layout": [
        {"key": "base", "title": "基本信息", "columns": 2, "fields": [
            {"key": "code", "span": 1}, {"key": "productId", "span": 1},
            {"key": "planQty", "span": 1}, {"key": "priority", "span": 1},
        ]},
        {"key": "plan", "title": "计划与交期", "columns": 2, "fields": [
            {"key": "plannedStart", "span": 1}, {"key": "plannedEnd", "span": 1},
            {"key": "promised_date", "span": 2},
        ]},
    ],
}

NUMBER_RULES = [
    {"ruleKey": "work_order", "name": "生产工单号", "entity": "work_order",
     "prefix": "WO", "datePattern": "yyyyMMdd", "digits": 4, "resetCycle": "DAY",
     "enabled": True},
    {"ruleKey": "task", "name": "任务号", "entity": "task",
     "prefix": "TK", "datePattern": "yyyyMMdd", "digits": 3, "resetCycle": "DAY",
     "enabled": True},
]

VALIDATE_RULES = [
    {"entity": "work_order", "code": "WO-QTY-POS", "name": "计划数量必须大于 0",
     "trigger": "SAVE", "expression": "planQty > 0", "message": "计划数量必须大于 0",
     "level": "ERROR", "enabled": True},
    {"entity": "work_order", "code": "WO-DATE-ORDER", "name": "计划完成不得早于计划开始",
     "trigger": "SAVE", "expression": "plannedEnd >= plannedStart",
     "message": "计划完成时间不得早于计划开始时间", "level": "ERROR", "enabled": True},
    {"entity": "work_report", "code": "RPT-QTY-LIMIT", "name": "报工数量超过计划时提醒",
     "trigger": "SUBMIT", "expression": "goodQty + defectQty <= planQty",
     "message": "报工数量已超过计划数量，请确认", "level": "WARN", "enabled": True},
]

PRINT_TEMPLATES = [
    {"code": "WO-CARD-A4", "name": "工单流转卡 A4", "entity": "work_order_card",
     "paper": "A4", "isDefault": True,
     "content": "<h1>流转卡 {{code}}</h1><p>产品：{{productName}}</p>"
                "<p>数量：{{planQty}}</p><p>计划完成：{{plannedEnd}}</p>",
     "variables": ["code", "productName", "planQty", "plannedEnd"]},
    {"code": "WO-LABEL-40X30", "name": "工单标签 40×30", "entity": "work_order_label",
     "paper": "40x30", "isDefault": False,
     "content": "<div style='font-size:12px'>{{code}}</div><div>{{productName}}</div>",
     "variables": ["code", "productName"]},
]

CUSTOM_EVENTS = [
    {"code": "WO-FINISH-NOTIFY", "name": "工单完工通知班组长", "event": "work_order.finished",
     "action": "SEND_NOTIFICATION",
     "config": {"receivers": ["role:leader"], "title": "工单已完工"}, "enabled": True},
    {"code": "WO-CREATE-WEBHOOK", "name": "新工单推送 ERP", "event": "work_order.created",
     "action": "WEBHOOK", "config": {"url": "https://example.com/hooks/wo", "method": "POST"},
     "enabled": False},
]

VIEWS = [
    {"entity": "work_order", "name": "我的在制工单", "isDefault": True, "isShared": True,
     "columns": [{"key": "code", "width": 160, "order": 1},
                 {"key": "productName", "width": 200, "order": 2},
                 {"key": "planQty", "width": 100, "order": 3},
                 {"key": "plannedEnd", "width": 140, "order": 4}],
     "sort": {"key": "plannedEnd", "order": "asc"},
     "filters": [{"key": "status", "op": "in", "value": ["待处理", "执行中"]}]},
    {"entity": "task", "name": "今日任务", "isDefault": False, "isShared": True,
     "columns": [{"key": "code", "width": 160, "order": 1},
                 {"key": "processName", "width": 160, "order": 2}],
     "sort": {"key": "code", "order": "desc"}, "filters": []},
]

FILTER_SCHEMES = [
    {"entity": "work_order", "name": "本周待完成", "isDefault": True, "isShared": True,
     "filters": [{"key": "plannedEnd", "op": "lt", "value": "2026-12-31"},
                 {"key": "status", "op": "in", "value": ["待处理", "执行中"]}]},
    {"entity": "work_order", "name": "已延期", "isDefault": False, "isShared": False,
     "filters": [{"key": "delayDays", "op": "gt", "value": 0}]},
]

MOBILE_CARDS = {
    "entity": "work_order",
    "fields": ["TO_REPORT", "MY_TODAY", "MY_WAGE", "NOTICE"],
    "actions": ["start", "report"],
    "style": {"theme": "blue", "compact": False},
}


# -------------------------------------------------------------------- 写入逻辑
def list_all(client: Client, path: str, query: dict[str, Any] | None = None) -> list[dict]:
    data = client.get(path, **(query or {}))
    if isinstance(data, dict):
        return list(data.get("list") or [])
    return list(data or [])


def seed_unique(client: Client, path: str, rows: list[dict], key: str,
                existing: set[Any], label: str) -> int:
    """按唯一键幂等写入，返回新增条数。"""
    created = 0
    for row in rows:
        value = row.get(key)
        if value in existing:
            print(f"  · 跳过 {label} {value}（已存在）")
            continue
        client.post(path, row)
        existing.add(value)
        created += 1
        print(f"  + 新建 {label} {value}")
    return created


def clean(client: Client) -> None:
    """按资源逐个物理/软删除，方便反复运行。"""
    print("[clean] 清空已有配置数据")
    for path, rows in (
        ("/config/custom-fields", list_all(client, "/config/custom-fields", {"pageSize": 200})),
        ("/config/validate-rules", list_all(client, "/config/validate-rules", {"pageSize": 200})),
        ("/config/print-templates", list_all(client, "/config/print-templates", {"pageSize": 200})),
        ("/config/custom-events", list_all(client, "/config/custom-events", {"pageSize": 200})),
        ("/config/layouts", list_all(client, "/config/layouts")),
        ("/config/views", list_all(client, "/config/views")),
        ("/config/filter-schemes", list_all(client, "/config/filter-schemes")),
    ):
        for row in rows:
            row_id = row.get("id")
            if row_id is None:
                continue
            try:
                client.delete(f"{path}/{row_id}")
            except ApiError as exc:
                print(f"  ! 删除失败 {path}/{row_id}: {exc.message}")


def main() -> int:
    parser = argparse.ArgumentParser(description="灌入 CFG 模块演示数据")
    parser.add_argument("--base", default="http://127.0.0.1:8030/api/v1")
    parser.add_argument("--tenant", default="F001")
    parser.add_argument("--account", default="admin")
    parser.add_argument("--password", default="Admin@123")
    parser.add_argument("--clean", action="store_true", help="写入前先清空该租户的配置数据")
    args = parser.parse_args()

    client = Client(args.base)
    try:
        client.login(args.tenant, args.account, args.password)
    except (ApiError, urllib.error.URLError) as exc:
        print(f"登录失败：{exc}")
        return 2
    print(f"[ok] 已登录 {args.tenant}/{args.account}")

    if args.clean:
        clean(client)

    field_rows = list_all(client, "/config/custom-fields", {"pageSize": 200})
    existing_fields = {(row.get("entity"), row.get("fieldKey")) for row in field_rows}
    created = 0
    for row in FIELDS:
        key = (row["entity"], row["fieldKey"])
        if key in existing_fields:
            print(f"  · 跳过 字段 {row['entity']}.{row['fieldKey']}（已存在）")
            continue
        client.post("/config/custom-fields", row)
        existing_fields.add(key)
        created += 1
        print(f"  + 新建 字段 {row['entity']}.{row['fieldKey']}")

    layout_names = {row.get("name") for row in list_all(client, "/config/layouts")}
    if LAYOUT["name"] in layout_names:
        print(f"  · 跳过 布局 {LAYOUT['name']}（已存在）")
    else:
        client.post("/config/layouts", LAYOUT)
        created += 1
        print(f"  + 新建 布局 {LAYOUT['name']}")

    rule_keys = {row.get("ruleKey") for row in list_all(client, "/config/number-rules")}
    for row in NUMBER_RULES:
        if row["ruleKey"] in rule_keys:
            print(f"  · 跳过 编号规则 {row['ruleKey']}（已存在）")
            continue
        client.post("/config/number-rules", row)
        created += 1
        print(f"  + 新建 编号规则 {row['ruleKey']}")

    validate_codes = {row.get("code") for row in list_all(client, "/config/validate-rules", {"pageSize": 200})}
    created += seed_unique(client, "/config/validate-rules", VALIDATE_RULES, "code", validate_codes, "校验规则")

    template_codes = {row.get("code") for row in list_all(client, "/config/print-templates", {"pageSize": 200})}
    created += seed_unique(client, "/config/print-templates", PRINT_TEMPLATES, "code", template_codes, "打印模板")

    event_codes = {row.get("code") for row in list_all(client, "/config/custom-events", {"pageSize": 200})}
    created += seed_unique(client, "/config/custom-events", CUSTOM_EVENTS, "code", event_codes, "自定义事件")

    view_names = {row.get("name") for row in list_all(client, "/config/views")}
    created += seed_unique(client, "/config/views", VIEWS, "name", view_names, "列表视图")

    scheme_names = {row.get("name") for row in list_all(client, "/config/filter-schemes")}
    created += seed_unique(client, "/config/filter-schemes", FILTER_SCHEMES, "name", scheme_names, "筛选方案")

    mobile = list_all(client, "/config/mobile-cards", {"entity": MOBILE_CARDS["entity"]})
    if mobile:
        print(f"  · 跳过 移动端卡片 {MOBILE_CARDS['entity']}（已存在）")
    else:
        client.post("/config/mobile-cards", MOBILE_CARDS)
        created += 1
        print(f"  + 新建 移动端卡片 {MOBILE_CARDS['entity']}")

    print(f"[done] 新增 {created} 条演示数据")
    return 0


if __name__ == "__main__":
    sys.exit(main())
