"""工程变更（ECN）演示数据生成器（RD-17 / RD-18 / RD-19 用）。

工程变更三个页面（变更单、影响分析、变更台账）都依赖真实单据才看得出效果：
列表要有多状态分布、影响分析要有在制工单 / 库存旧料等对象、台账要有已执行且
已核对的单据。本脚本通过 **HTTP 接口**（而不是直接写表）走完整业务流程，因此
审批链、BOM 版本克隆、影响快照、核对差异都是真实的业务产物。

特性
----
* 单据标题统一带 ``ECN-DEMO`` 前缀，便于识别与清理。
* **默认幂等**：库里已存在带前缀的变更单时直接跳过（``--force`` 才会清理重建），
  避免重复执行不断克隆出新的 BOM 版本。
* ``--clear-only`` 只清理演示单据（含明细 / 审批 / 影响），不碰其它数据。
  注意：已执行变更单在业务上还会留下「克隆出的 BOM 版本」，那个是业务结果，
  不随演示单据一起删除。
* ``--dry-run`` 只打印将要创建的单据，不落库。
* 依赖 :8030 后端已启动、库里已有产品与 BOM（否则先跑 ``seed_tutorial_tenant``）。

用法::

    python -m tools.seed_ecn_demo                       # 生成（已存在则跳过）
    python -m tools.seed_ecn_demo --force               # 清理旧演示单据后重建
    python -m tools.seed_ecn_demo --clear-only          # 仅清理
    python -m tools.seed_ecn_demo --dry-run             # 预演
    python -m tools.seed_ecn_demo --base-url http://127.0.0.1:8030/api/v1
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import urllib.error
import urllib.request
from typing import Any

TAG = "ECN-DEMO"
DEFAULT_BASE = "http://127.0.0.1:8030/api/v1"


# ------------------------------------------------------------------ HTTP 客户端
class Api:
    """极简 HTTP 客户端：只处理本脚本用到的 JSON 信封。"""

    def __init__(self, base: str, account: str, password: str, tenant: str) -> None:
        self.base = base.rstrip("/")
        self.account = account
        self.password = password
        self.tenant = tenant
        self.token: str | None = None

    def _request(self, method: str, path: str, body: Any = None) -> Any:
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, method=method)
        req.add_header("Content-Type", "application/json")
        if self.token:
            req.add_header("Authorization", f"Bearer {self.token}")
        try:
            with urllib.request.urlopen(req) as resp:
                payload = json.loads(resp.read().decode())
        except urllib.error.HTTPError as exc:
            payload = json.loads(exc.read().decode() or "{}")
        if payload.get("code") not in (0, None):
            raise SystemExit(f"{method} {path} -> {payload.get('code')} {payload.get('message')}")
        return payload.get("data")

    def login(self) -> None:
        data = self._request(
            "POST",
            "/auth/login",
            {"account": self.account, "password": self.password, "tenantCode": self.tenant},
        )
        self.token = data["accessToken"]

    def get(self, path: str) -> Any:
        return self._request("GET", path)

    def post(self, path: str, body: Any = None) -> Any:
        return self._request("POST", path, body)


# ------------------------------------------------------------------ 演示单据定义
#: (标题后缀, 变更类型, 来源, 风险, 生效方式, 是否加急, 走到哪一步)
DOCS: list[dict[str, Any]] = [
    {
        "title": f"{TAG} 外壳板材由 2.0mm 减薄到 1.5mm",
        "changeType": "BOM",
        "source": "INTERNAL",
        "riskLevel": "MID",
        "effectMode": "IMMEDIATE",
        "urgent": False,
        "flow": "closed",
        "remark": "演示：减薄后单件成本下降，需消化旧料",
    },
    {
        "title": f"{TAG} 客户要求降噪，改用吸音棉",
        "changeType": "MATERIAL",
        "source": "CUSTOMER",
        "riskLevel": "HIGH",
        "effectMode": "USE_UP",
        "urgent": True,
        "flow": "pending",
        "remark": "演示：高风险变更，强制走 BOSS 审批",
    },
    {
        "title": f"{TAG} 工艺路线合并两道工序",
        "changeType": "ROUTE",
        "source": "COST",
        "riskLevel": "LOW",
        "effectMode": "DATE",
        "effectDate": "2027-01-01",
        "urgent": False,
        "flow": "draft",
        "remark": "演示：低风险草稿，可继续编辑明细",
    },
    {
        "title": f"{TAG} 包装方式由木箱改为蜂窝纸板",
        "changeType": "MATERIAL",
        "source": "INTERNAL",
        "riskLevel": "MID",
        "effectMode": "IMMEDIATE",
        "urgent": False,
        "flow": "rejected",
        "remark": "演示：被生产节点驳回，等待申请人补充资料",
    },
]


def _clear() -> int:
    """删除带演示前缀的变更单及其明细 / 审批 / 影响。

    ``session_scope()`` 只做会话生命周期、**不会自动提交**（提交由服务层的
    ``@transactional`` 负责），所以这里必须显式 ``commit()``。
    """
    from sqlalchemy import delete, select

    from app.infra.db import session_scope
    from app.models.rd import EcnApproval, EcnDoc, EcnImpact, EcnLine

    async def run() -> int:
        async with session_scope() as session:
            ids = list(
                (
                    await session.execute(
                        select(EcnDoc.id).where(EcnDoc.title.like(f"{TAG}%"))
                    )
                ).scalars()
            )
            if not ids:
                return 0
            for model in (EcnImpact, EcnApproval, EcnLine, EcnDoc):
                column = model.ecn_id if model is not EcnDoc else model.id
                await session.execute(delete(model).where(column.in_(ids)))
            await session.commit()
            return len(ids)

    return asyncio.run(run())


def _pick(api: Api) -> tuple[dict, dict | None, list[dict]]:
    """挑一个产品 + 它的 BOM + 几个物料，全部复用库里的主数据。"""
    products = api.get("/options/product?limit=50") or []
    if not products:
        raise SystemExit("库里没有产品，请先执行 python -m tools.seed_tutorial_tenant")
    product = products[0]
    boms = api.get(f"/boms?productId={product['id']}&pageSize=5") or {}
    bom = (boms.get("list") or [None])[0]
    materials = [item for item in products if item["id"] != product["id"]][:3]
    return product, bom, materials


def _create(api: Api, spec: dict, product: dict, bom: dict | None) -> dict:
    payload = {
        "title": spec["title"],
        "changeType": spec["changeType"],
        "source": spec["source"],
        "riskLevel": spec["riskLevel"],
        "effectMode": spec["effectMode"],
        "effectDate": spec.get("effectDate"),
        "productId": product["id"],
        "productName": product["label"],
        "bomId": bom["id"] if bom else None,
        "reason": spec["remark"],
        "description": "由 tools/seed_ecn_demo.py 生成，可随时清理。",
        "urgent": spec["urgent"],
    }
    return api.post("/ecn", payload)


def _add_lines(api: Api, doc: dict, materials: list[dict]) -> None:
    """按「修改 / 新增 / 停用」各来一条明细。"""
    plan = [("UPDATE", 2.0, 1.5), ("ADD", None, 0.8), ("DELETE", 1.0, 0.0)]
    for material, (action, old_qty, new_qty) in zip(materials, plan):
        api.post(
            f"/ecn/{doc['id']}/lines",
            {
                "action": action,
                "materialId": material["id"],
                "materialName": material["label"],
                "oldQty": old_qty,
                "newQty": new_qty,
                "remark": "演示明细",
            },
        )


def _approve_all(api: Api, doc_id: int) -> dict:
    """逐节点审批直到流转出去（审批链长度由配置决定，这里不写死）。"""
    doc = api.get(f"/ecn/{doc_id}")
    guard = 0
    while doc.get("currentNode") and guard < 10:
        doc = api.post(f"/ecn/{doc_id}/node-approve", {"comment": "演示：同意"})
        guard += 1
    return doc


def _walk(api: Api, doc: dict, flow: str, materials: list[dict]) -> dict:
    """按 ``flow`` 把单据推进到对应的演示状态。"""
    ecn_id = doc["id"]
    _add_lines(api, doc, materials)
    api.post(f"/ecn/{ecn_id}/analyze")
    if flow == "draft":
        return doc
    api.post(f"/ecn/{ecn_id}/submit")
    if flow == "pending":
        return api.get(f"/ecn/{ecn_id}")
    if flow == "rejected":
        return api.post(f"/ecn/{ecn_id}/reject", {"comment": "演示：请补充成本测算后重提"})
    _approve_all(api, ecn_id)
    if flow == "closed":
        api.post(f"/ecn/{ecn_id}/execute")
        impacts = api.get(f"/ecn/{ecn_id}/impacts") or {}
        items = impacts.get("items") or []
        if items:
            api.post(f"/ecn/impacts/{items[0]['id']}/handle", {"note": "演示：已通知相关方"})
        api.post(f"/ecn/{ecn_id}/verify")
        api.post(f"/ecn/{ecn_id}/close")
    return api.get(f"/ecn/{ecn_id}")


def main() -> int:
    parser = argparse.ArgumentParser(description="生成工程变更演示数据")
    parser.add_argument("--base-url", default=DEFAULT_BASE, help="后端 API 前缀")
    parser.add_argument("--account", default="admin")
    parser.add_argument("--password", default="Admin@123")
    parser.add_argument("--tenant", default="F001", help="租户编码")
    parser.add_argument("--force", action="store_true", help="清理旧演示单据后重建")
    parser.add_argument("--clear-only", action="store_true", help="仅清理演示单据")
    parser.add_argument("--dry-run", action="store_true", help="只打印计划，不落库")
    args = parser.parse_args()

    if args.clear_only:
        removed = _clear()
        print(f"已清理演示变更单 {removed} 张")
        return 0

    api = Api(args.base_url, args.account, args.password, args.tenant)
    api.login()

    existing = api.get(f"/ecn?keyword={TAG}&pageSize=200") or {}
    rows = existing.get("list") or []
    if rows and not args.force:
        print(f"已存在 {len(rows)} 张演示变更单，跳过。需要重建请加 --force")
        for row in rows:
            print(f"  {row['ecnNo']}  {row['status']:<10} {row['title']}")
        return 0

    if args.dry_run:
        print("将要创建：")
        for spec in DOCS:
            print(f"  [{spec['flow']:<8}] {spec['title']}")
        return 0

    if args.force:
        print(f"已清理演示变更单 {_clear()} 张")

    product, bom, materials = _pick(api)
    print(f"产品：{product['code']} {product['label']}  BOM：{bom['code'] if bom else '无'}")

    created: list[dict] = []
    for spec in DOCS:
        doc = _create(api, spec, product, bom)
        final = _walk(api, doc, spec["flow"], materials)
        created.append(final)
        print(f"  {final['ecnNo']}  {final['status']:<10} {final['title']}")

    print(f"完成：{len(created)} 张变更单")
    return 0


if __name__ == "__main__":
    sys.exit(main())
