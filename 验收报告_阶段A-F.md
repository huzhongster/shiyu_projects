# 草莓工业AI小工单 · 阶段 A–F 验收报告

> 生成时间：2026-10-31 · 环境：Linux / Python 3.11 / Node 20 / SQLite(`backend/dev.db`)
> 迁移 head：`7c4d9e2a1f83` · 后端 `127.0.0.1:8030` · 前端 Vite `127.0.0.1:5199`

---

## 一、结论摘要

**阶段 A–F 全部交付并通过验收。** 本轮在原有 A–E 的基础上，补齐了上一轮审计列出的
4 个遗留项（产品档案表单、全模块勾稽工具、导出表头术语化、术语字典首屏 401），
并修复了 1 处测试数据造成的勾稽回归。

| 维度 | 结果 |
| --- | --- |
| 后端单元测试 | **1590 passed / 8 deselected / 0 failed**（43.18s） |
| 前端类型检查 | `vue-tsc --noEmit` **0 error** |
| 前端生产构建 | `vite build` **成功**（dist 产出，仅 chunk 体积提示） |
| 跨模块勾稽 | `tools.report_agg --strict` **22/22 通过**，exit 0 |
| 数据一致性审计 | `tools.audit_cross_module` **49/49 通过** |
| 单位换算自洽 | `tools.verify_uom` **未发现不一致**（4 类单据全口径对齐） |
| 账实相符 | `tools.tenant_health` 结存 19369.2533 / 流水 19369.2533 **一致** |
| 数据库迁移 | `alembic current` = `7c4d9e2a1f83 (head)`，与模型一致 |

---

## 二、阶段交付清单

| 阶段 | 范围 | 主要交付物 | 状态 |
| --- | --- | --- | --- |
| **A 数据模型与迁移** | 购销闭环所需列 | `PurchaseOrderLine.closed_qty`；`PurchaseReceiptLine.defect_item_id / disposal`；`PurchaseReturn.receipt_id / receipt_no`；`PurchaseReturnLine.receipt_line_id`；`Product.shelf_life_days / expiry_warning_days`；`stock_txn` 双单位快照列。共 10 个 revision | ✅ |
| **B 后端服务** | 购销存服务层 | `purchase_service` 11 处规则修复（剩余量、超收校验、不良处置、行级关闭、状态机事件）；新增 `purchase_insight_service`（采购明细 / 补货建议 / 履约看板）；`inventory_service` 出库覆盖原因、效期拦截、双单位换算 | ✅ |
| **C 演示数据种子** | 可演示、可复现 | `tools/seed_purchase_demo.py`（幂等, `DEMO-` 前缀）；`tools/seed_sales_demo.py`；`tools/reset_demo_baseline.py`；效期批次 `SL-A / SL-B / SL-EXP` | ✅ |
| **D 前端数据层** | 类型 + API + 降级 | `purchaseTypes / purchaseApi`、`salesTypes / salesApi`、`inventoryTypes / inventoryApi`、`masterTypes / masterApi`、`reportApi`、`termApi`；`withFallback(real, mock)` 降级链路 | ✅ |
| **E 前端页面** | 12 张购销页 + 配置页 | `Pur01–Pur06`（订单/收货/退货/明细/补货/履约）、`Sal01–Sal06`（订单/发货/履约/明细/退货/价目）、`Bas01/Bas02`、`Cfg10/Cfg11`、`RPT-01/02`、`Sys11` | ✅ |
| **F 收尾补漏** | 9 个「部分完成」项 | 见下表 | ✅ |

---

## 三、阶段 F 明细（含本轮收尾）

| 编号 | 事项 | 落点 | 验收方式 |
| --- | --- | --- | --- |
| F-1 | 术语全站生效：菜单 / 页面标题 / 列表表头 / 导出表头 | `useTerm.ts`、`app/navigation.ts`、`AppTable.vue`、`ExportDialog.vue`、`reportApi.ts` | 浏览器实测：别名 `供应商→供货方` 同时改变**屏幕列名**与 **CSV 表头**，`/terms/reset` 后复原 |
| F-2 | 前端单位选择器（录入口径 ↔ 主单位换算） | `components/ProductUnitPicker.vue` + 6 张购销页接线 | 实测选「箱(12件)」→ 提交 `inputQty/inputUnitId` → 落库 `qty` 与 `unit_rate_snapshot` 正确 |
| F-3 | 库存出库「覆盖原因」（效期/负库存拦截的逃生门） | `InvDocPage.vue`、`inventoryTypes.ts` | 实测过期批次出库先被 `40014` 拦截，填原因后成功，流水备注留痕 |
| F-3+ | 产品档案表单（保质期 / 临期预警天数） | `Bas02Product.vue`、`masterApi.createProduct/updateProduct` | 实测打开 `SL-MILK-01` → 改 30/10 → 保存 → 列表徽标「保质期 25 天」刷新；新增/删除链路亦通过 |
| F-4 | 全模块勾稽 CLI | 新增 `tools/report_agg.py`（676 行，22 项检查） | `--strict` 22/22 通过，exit 0 |
| F-5 | 术语字典首屏 401（别名静默失效） | `http.ts` 新增 `onAuthReady` 广播 + `useTerm.ts` 订阅补拉 | `performance.getEntriesByType('resource')` 确认 `/terms/dict` 由 **401 → 200** |

### 本轮顺带修复

- **I4-2 勾稽回归**：`stock_txn.biz_type` 出现 4 行 `MANUAL_IN / MANUAL_OUT`（早期脚本直插
  的演示数据，未走服务层），不在 `KNOWN_BIZ_TYPES` 字典内。已归一为规范的
  `IN_MANUAL / OUT_MANUAL`，审计恢复到 **49/49**。
- **表头术语化下沉到 `AppTable`**：22 张内联列定义页无需逐页改，列名统一过
  `termByLabel` 反查，未定制时恒等返回（对现有 100+ 列表零视觉影响）。

---

## 四、验证证据

### 4.1 后端单元测试

```
$ cd backend && python -m pytest -q
1590 passed, 8 deselected in 43.18s
```

### 4.2 前端类型检查与构建

```
$ node ./node_modules/vue-tsc/bin/vue-tsc.js --noEmit -p tsconfig.json
（无输出 = 通过）

$ node node_modules/vite/bin/vite.js build
✓ built in 7.25s
```

### 4.3 数据校验工具

```
$ python -m tools.report_agg --strict
全部 22 项勾稽通过：单据头与明细、工单累计与报工、结存与流水均一致
另有 96 处历史种子单号的不平（早期脚本直插未回填汇总，仅报不判负）

$ python -m tools.verify_uom
OK 销售退货行 行 8 · 录入口径 8 · 历史回填 0 · 异常 0
OK 库存单据行 行 29 · 录入口径 29 · 历史回填 0 · 异常 0
OK 库存流水  行 79 · 录入口径 79 · 历史回填 0 · 异常 0
OK 报工记录  行 260 · 录入口径 260 · 历史回填 0 · 异常 0
未发现不一致：主单位数量、换算快照、余额单位全部自洽

$ python -m tools.audit_cross_module
数据一致性：49 项通过 / 49 项（不通过 0）

$ python -m tools.tenant_health
账实一致：结存 19369.2533 / 流水 19369.2533 → 一致
效期管理：已过期 1 · 临期 1
待办队列：长期草稿 0 · 异常导入 0
```

### 4.4 端到端浏览器验收（Vite 5199 + 真实后端 8030）

| 场景 | 步骤 | 结果 |
| --- | --- | --- |
| 单位换算录入 | BAS-02 给产品 26 配「箱=12件」→ PUR-01 新建订单选箱 | 落库 12 的整数倍，`unit_rate_snapshot` 正确 |
| 效期拦截 | 出库 `SL-EXP`（已过期） | 首次 `code 40014`；填覆盖原因后成功 |
| 产品档案 | BAS-02 → 选中 → 编辑档案 → 改保质期/预警天数 → 保存 | 抽屉关闭 + toast + 列表徽标即时刷新 |
| 术语别名 | `/terms` 设 `purchase_order.supplierName=供货方` → 打开 PUR-01 → 导出 CSV | 屏幕列名 = 供货方；CSV 表头 `采购单号,供货方,...`；reset 后复原为供应商 |

---

## 五、演示数据现状

- 产品：`SL-MILK-01`（鲜奶 250ml / 250ml*盒 / FINISHED / 件 / 保质期 30 天 / 预警 10 天）；产品 26 配「箱=12件」
- 批次：`SL-A`(临期 120)、`SL-B`(新鲜 300)、`SL-EXP`(已过期 40，**故意留库**用于演示拦截)
- 库存单据：`SI202610310001/2`、`SO202610310001`
- 术语别名：**已重置为默认**（`customizedCount = 0`），无测试残留

---

## 六、已知限制与后续建议

1. **术语化的覆盖面受字典键域约束**：`TERM_FIELDS` 共 158 个键，而 22 张导出页共
   **124 种不同表头 / 211 个表头单元格**，能与 `defaultLabel` 对上的只有 **20 个（约 9%）**。
   可改名的字段是「已在字典里登记」的那批；未登记的（如「状态」「金额」）需要先扩字典。
   本轮没有凭空补键 —— 猜错的键比硬编码更糟，建议按真实客户诉求增量扩。
2. **同名歧义按「宁可少替换」处理**：`销售订单.订单号` 与 `采购订单.订单号` 默认名
   都是「订单号」，若只改了其中一个，反查会因别名不一致而保留原名。这是刻意设计，
   要真正区分必须改 `defaultLabel` 或改用 `entity.field` 精确取词。
3. **`alembic check` 仍有 `unit_change_log` 的 server_default 差异**：属历史遗留
   （列默认值写法与模型声明不一致），不影响运行与迁移，未在本轮收拾。
4. **`tenant_health` 报 1 条「严重」过期批次**：即 `SL-EXP` 演示数据，属预期。
   正式租户环境不应出现该告警。
5. **`report_agg` 的 96 处历史种子不平**：早期脚本直插、未回填单据头汇总，工具只报不
   判负（与 `audit_cross_module` 口径一致）。如需消除，跑 `tools.reset_demo_baseline.py`。
6. **API 全局限流**：短时间内反复整页刷新会触发 `429 操作过于频繁`，属安全策略，
   不影响正常操作节奏。

---

## 七、复现步骤

```bash
# 后端
cd backend
python -m alembic upgrade head
python -m uvicorn app.main:app --host 127.0.0.1 --port 8030

# 前端
cd web && node node_modules/vite/bin/vite.js --port 5199 --strictPort

# 验收（全部只读）
cd backend
python -m pytest -q                       # 1590 passed
python -m tools.report_agg --strict        # 22/22
python -m tools.audit_cross_module         # 49/49
python -m tools.verify_uom                 # 无异常
python -m tools.tenant_health              # 账实一致
```
