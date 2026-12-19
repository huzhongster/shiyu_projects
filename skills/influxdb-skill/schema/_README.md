<!-- 生成物说明（可安全编辑本文件） -->
# InfluxDB schema 真相源目录

本目录存放各产线时序库 schema 的 **JSON 真相源**，是运行时与文档的共同来源。

## 文件

- `foam_line.json` — 延锋座椅发泡产线：HK1/HK2 高压发泡机 + LOOP 干部环形线（foam_line_data，3 measurements: HK1, HK2, LOOP）
- `scm_events.json` — 供应链事件流：measurement=事件域（purchase/inventory/logistics/quality…）（scm_events，4 measurements: inventory, logistics, purchase, quality）
- `seat_line.json` — 汽车座椅焊装产线（延锋）：FS01~FS11 焊装工位 + A01~A03 辅助区（seat_line_data，14 measurements: A01, A02, A03, FS01, FS02, FS03 …）
- `seat_rail.json` — 座椅滑轨/骨架装配产线：ST00~ST90 装配检测工位 + RA01 返修区（seat_rail_line_data，11 measurements: RA01, ST00, ST10, ST20, ST30, ST40 …）

## 新产线接入

`python db_schema/onboard_line.py influx --line NAME --bucket BUCKET`
直连在线 InfluxDB 自省生成新 JSON（详见 ONBOARDING.md）。

## 维护方式

1. **改结构**：直接编辑对应 JSON（字段含义/备注可直接增补），然后运行
   `python db_schema/gen_references.py` 重新生成 reference/ 下的人读文档。
2. **批量重提取**（topology/md 变更后）：
   `python db_schema/extract_influx_schema.py`
   ⚠️ 会以拓扑+md 为权威覆盖手工增补的 meaning，请先确认 diff。
3. **校验一致性**：`python db_schema/validate_schema.py`

## 运行时加载

```python
import sys; sys.path.insert(0, 'skills/_shared')
from db_schema import load_influx_schema, get_measurement_fields, resolve_bucket
```
