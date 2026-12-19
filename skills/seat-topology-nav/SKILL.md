---
name: seat-topology-nav
description: >
  座椅产线拓扑导航技能。基于知识图谱拓扑数据，支持工艺流上下游遍历、
  设备-工位关联查询、缺陷/返修路径追溯、物料供给链追溯，以及 ASCII 流程图可视化。
allowed_tools:
  - run_in_terminal
  - create_file
  - read_file
---

# 座椅产线拓扑导航技能 (seat-topology-nav)

## 技能概述

本技能封装了汽车座椅焊装产线的拓扑关系查询与可视化能力。
产线为 U 型排布、90s takt 的自动化焊装线，共 11 个工艺工位 + 3 个辅助区。

### 核心能力

| 能力 | 说明 | 对应命令 |
|------|------|----------|
| 上下游遍历 | 查询某工位的直接/全部上游/下游 | `--direction upstream --depth -1` |
| 设备关联 | 查找设备安装的所有工位 | `--find-eq EQ01` |
| 缺陷流追溯 | 追溯缺陷品流向与返修路径 | `--defect FS03` |
| 物料供给追溯 | 追溯工位物料的来源与种类 | `--material FS06` |
| 路径追溯 | 从当前工位到源头/终点的完整路径 | `--direction both` |
| 流程图可视化 | ASCII 工艺流程图（带高亮） | `--flow --highlight FS06` |
| 局部邻域图 | 某工位上下游局部图 | `--neighborhood FS06` |

## 目录结构

```
seat-topology-nav/
├── SKILL.md               # 本文件
└── scripts/
    └── topology_query.py   # 拓扑导航查询引擎
```

## 使用方法

### 1. 查看产线完整流程图
```bash
cd skills/seat-topology-nav/scripts
python topology_query.py --flow
```

### 2. 查询工位上下游
```bash
# 直接上下游
python topology_query.py FS06 --direction both --depth 1

# 全部上游（到源头）
python topology_query.py FS06 --direction upstream --depth -1

# JSON 格式输出
python topology_query.py FS06 --json
```

### 3. 查询设备安装工位
```bash
python topology_query.py --find-eq EQ01
```

### 4. 追溯缺陷流向
```bash
python topology_query.py --defect FS03
```

### 5. 追溯物料供给
```bash
python topology_query.py --material FS06
```

### 6. 查看局部邻域
```bash
python topology_query.py --neighborhood FS06
```

### 7. 流程图高亮
```bash
python topology_query.py --flow --highlight FS06 FS02
```

## 产线拓扑概览

```
A03(料架) ──→ FS01,FS04,FS06          (物料供给)
A01(滑轨) ──→ FS06                    (滑轨预装)

主线: FS01→FS02→FS03→FS04→FS05→FS06→FS07→FS08→FS09→FS10→FS11

缺陷: FS03,FS09,FS10 ──→ A02(返修) ──→ FS07(回流)

设备: EQ01→FS02/FS05/FS07  EQ02→FS06  EQ03→FS09  EQ04→FS10  EQ05→FS11
```

## 依赖

- `../_shared/seat_line_topology.json` — 静态拓扑数据
- `../_shared/seat_topology.py` — 拓扑遍历引擎
