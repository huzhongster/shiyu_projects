<!-- 生成物：由 gen_references.py 生成，勿手工编辑；修改 schema JSON 后重新生成 -->
# scm_events 产线 InfluxDB 数据字典

- **Bucket**: `scm_events`　**保留期**: 90 天　
- **别名**: scm, 供应链
- **说明**: 供应链事件流：measurement=事件域（purchase/inventory/logistics/quality…）
- **measurement 建模**: measurement = domain（供应链事件域），时间戳取 payload ts

## 通用字段（全 measurement 共有）

| 字段 | 类型 | 单位 | 语义 | 聚合 | 含义/备注 |
|---|---|---|---|---|---|
| `ts` | float | s | instant | last | 事件时间戳（Unix 秒，同时作为点时间） |


## measurement 一览

| measurement | 名称 | 类型 | MQTT topic |
|---|---|---|---|
| `purchase` | 采购事件域 | - | `scm/purchase/#` |
| `inventory` | 库存事件域 | - | `scm/inventory/#` |
| `logistics` | 物流事件域 | - | `scm/logistics/#` |
| `quality` | 质量事件域 | - | `scm/quality/#` |

## purchase — 采购事件域

### tags

| 字段 | 类型 | 语义 | 聚合 | 含义/备注 |
|---|---|---|---|---|

### fields

| 字段 | 类型 | 单位 | 语义 | 聚合 | 含义/备注 |
|---|---|---|---|---|---|
| `payload` | string | - | instant | last | 事件原始 JSON（扁平化后逐键写入） |

## inventory — 库存事件域

### tags

| 字段 | 类型 | 语义 | 聚合 | 含义/备注 |
|---|---|---|---|---|

### fields

| 字段 | 类型 | 单位 | 语义 | 聚合 | 含义/备注 |
|---|---|---|---|---|---|
| `payload` | string | - | instant | last | 事件原始 JSON（扁平化后逐键写入） |

## logistics — 物流事件域

### tags

| 字段 | 类型 | 语义 | 聚合 | 含义/备注 |
|---|---|---|---|---|

### fields

| 字段 | 类型 | 单位 | 语义 | 聚合 | 含义/备注 |
|---|---|---|---|---|---|
| `payload` | string | - | instant | last | 事件原始 JSON（扁平化后逐键写入） |

## quality — 质量事件域

### tags

| 字段 | 类型 | 语义 | 聚合 | 含义/备注 |
|---|---|---|---|---|

### fields

| 字段 | 类型 | 单位 | 语义 | 聚合 | 含义/备注 |
|---|---|---|---|---|---|
| `payload` | string | - | instant | last | 事件原始 JSON（扁平化后逐键写入） |
