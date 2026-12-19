#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
座椅产线拓扑导航工具 (L1 引擎层)
==================================
基于 seat_topology.py 提供的拓扑数据，提供面向用户的拓扑查询 CLI。

功能：
  - 上下游遍历查询（含深度控制）
  - 设备-工位关联查询
  - 缺陷/返修路径查询
  - 完整路径追溯
  - 可视化 ASCII 流程图
"""

from __future__ import annotations

import os
import sys
from typing import List, Optional

# 路径设置
_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
_SKILL_DIR = os.path.dirname(_THIS_DIR)            # seat-topology-nav/
_SKILLS_DIR = os.path.dirname(_SKILL_DIR)           # skills/
_SHARED_DIR = os.path.join(_SKILLS_DIR, "_shared")   # skills/_shared/

if _SHARED_DIR not in sys.path:
    sys.path.insert(0, _SHARED_DIR)

from seat_topology import SeatTopology  # noqa: E402


class TopologyNavigator:
    """拓扑导航器。"""

    def __init__(self):
        self._topo = SeatTopology()

    # ------------------------------------------------------------------
    # 导航查询
    # ------------------------------------------------------------------
    def navigate(
        self,
        device_id: str,
        direction: str = "both",
        depth: int = 1,
    ) -> dict:
        """通用导航查询。

        Args:
            device_id: 设备/工位 ID
            direction: "upstream" / "downstream" / "both"
            depth: 追溯深度（-1=全部）

        Returns:
            {
                "device": {...},
                "upstream": [...],
                "downstream": [...],
                "path_to_root": [...],
                "path_to_leaf": [...]
            }
        """
        result = {"device": self._topo.summary(device_id)}
        is_station = self._topo.is_station(device_id)

        if is_station and direction in ("upstream", "both"):
            result["upstream"] = self._topo.get_upstream(device_id, depth)
            result["path_to_root"] = self._topo.get_path_to_root(device_id)

        if is_station and direction in ("downstream", "both"):
            result["downstream"] = self._topo.get_downstream(device_id, depth)
            result["path_to_leaf"] = self._topo.get_path_to_leaf(device_id)

        return result

    def find_equipment_stations(self, equipment_id: str) -> dict:
        """查找设备安装的所有工位。

        Returns:
            {equipment, stations: [...], station_details: [...]}
        """
        stations = self._topo.get_station_for_eq(equipment_id)
        return {
            "equipment": {
                "id": equipment_id,
                "name": self._topo.get_name(equipment_id),
            },
            "stations": stations,
            "station_details": [
                self._topo.summary(s) for s in stations
            ],
        }

    def trace_defect_flow(self, station_id: str) -> dict:
        """追溯缺陷流向。

        Returns:
            {
                station, defect_dest, defect_type,
                rework_return_path: [...]
            }
        """
        dest = self._topo.get_defect_dest(station_id)
        rework_target = None
        rework_path = []
        if dest:
            rework_target = self._topo.get_rework_return(dest)
            if rework_target:
                rework_path = [dest, rework_target]

        return {
            "station": {"id": station_id, "name": self._topo.get_name(station_id)},
            "defect_dest": dest,
            "defect_dest_name": self._topo.get_name(dest) if dest else None,
            "rework_return_station": rework_target,
            "rework_return_name": self._topo.get_name(rework_target) if rework_target else None,
            "rework_path": rework_path,
        }

    def trace_material_supply(self, station_id: str) -> dict:
        """追溯物料供给链。

        Returns:
            {
                station, materials, sources,
                stock_status: <需从 InfluxDB 查询>
            }
        """
        materials = self._topo.get_materials_of_station(station_id)
        sources = self._topo.get_material_source(station_id)

        return {
            "station": {"id": station_id, "name": self._topo.get_name(station_id)},
            "materials": materials,
            "material_names": [self._topo.get_name(m) for m in materials],
            "material_sources": sources,
            "source_names": [self._topo.get_name(s) for s in sources],
        }

    # ------------------------------------------------------------------
    # 可视化
    # ------------------------------------------------------------------
    def ascii_flow_chart(
        self,
        center_device: Optional[str] = None,
        highlight_ids: Optional[List[str]] = None,
    ) -> str:
        """生成产线 ASCII 流程图。

        Args:
            center_device: 高亮中心设备
            highlight_ids: 高亮的设备 ID 列表

        Returns:
            多行 ASCII 流程图。
        """
        highlight = set(highlight_ids or [])
        if center_device:
            highlight.add(self._topo.normalize_device_id(center_device))

        # 工艺流主线: FS01→...→FS11
        main_line = ["FS01", "FS02", "FS03", "FS04", "FS05", "FS06",
                      "FS07", "FS08", "FS09", "FS10", "FS11"]

        lines = []
        lines.append("═" * 70)
        lines.append("               🏭 汽车座椅焊装产线工艺流程图")
        lines.append("═" * 70)

        # 主线
        main_str = ""
        for i, sid in enumerate(main_line):
            marker = "█" if sid in highlight else "─"
            name = self._topo.get_name(sid)[:6]
            main_str += f"[{sid}]{marker}"
            if i < len(main_line) - 1:
                main_str += "→"
        lines.append(main_str)

        # 辅线 - A03 物料供给
        lines.append("")
        lines.append("  📦 物料流:")
        mat_str = "     A03(料架) ──→ FS01,FS04,FS06"
        lines.append(mat_str)

        # 辅线 - A01 滑轨
        lines.append("     A01(滑轨预装) ──→ FS06")

        # 缺陷线
        lines.append("")
        lines.append("  ⚠️ 缺陷流:")
        lines.append("     FS03,FS09,FS10 ──→ A02(返修区) ──→ FS07(回流补焊)")

        # 设备线
        lines.append("")
        lines.append("  🤖 设备搭载:")
        eq_lines = [
            "     EQ01(焊接机器人) → FS02, FS05, FS07",
            "     EQ02(伺服压装机) → FS06",
            "     EQ03(激光扫描仪) → FS09",
            "     EQ04(AI相机)     → FS10",
            "     EQ05(激光打码机) → FS11",
        ]
        for el in eq_lines:
            lines.append(el)

        lines.append("═" * 70)

        if highlight:
            lines.append(f"  🔍 高亮设备: {', '.join(sorted(highlight))}")
            for hid in sorted(highlight):
                s = self._topo.summary(hid)
                lines.append(f"     {hid}: {s['name']}")

        return "\n".join(lines)

    def ascii_neighborhood(
        self, device_id: str, upstream_depth: int = 2, downstream_depth: int = 2
    ) -> str:
        """生成某个工位的局部邻域 ASCII 图。

        Returns:
            多行 ASCII 邻域图。
        """
        nid = self._topo.normalize_device_id(device_id)
        name = self._topo.get_name(nid)

        upstream = self._topo.get_upstream(nid, upstream_depth)
        downstream = self._topo.get_downstream(nid, downstream_depth)
        eq = self._topo.get_equipment(nid)

        lines = [f"\n  📍 {nid} ({name}) 局部邻域 (上{upstream_depth}层, 下{downstream_depth}层)"]
        lines.append("  " + "─" * 50)

        # 上游
        if upstream:
            lines.append(f"  ⬆ 上游: {' ← '.join(reversed(upstream))} ← [{nid}]")
        else:
            lines.append(f"  ⬆ 上游: (无) → [{nid}]")

        # 当前
        eq_str = f" [{eq}] 搭载" if eq else ""
        lines.append(f"      [{nid}]{eq_str}")

        # 下游
        if downstream:
            lines.append(f"  ⬇ 下游: [{nid}] → {' → '.join(downstream)}")
        else:
            lines.append(f"  ⬇ 下游: [{nid}] → (无)")

        # 缺陷
        defect_dest = self._topo.get_defect_dest(nid)
        if defect_dest:
            lines.append(f"  ⚠ 缺陷流向: [{nid}] → {defect_dest}(返修区)")

        # 物料
        materials = self._topo.get_materials_of_station(nid)
        sources = self._topo.get_material_source(nid)
        if materials:
            mat_str = ", ".join(materials)
            src_str = ", ".join(sources)
            lines.append(f"  📦 物料: {mat_str} (来自 {src_str})")

        return "\n".join(lines)


# ── CLI ──
if __name__ == "__main__":
    import argparse
    import json as _json

    parser = argparse.ArgumentParser(description="座椅产线拓扑导航")
    parser.add_argument("device_id", nargs="?", help="设备/工位 ID")
    parser.add_argument("--direction", choices=["upstream", "downstream", "both"],
                        default="both", help="查询方向")
    parser.add_argument("--depth", type=int, default=1, help="追溯深度（-1=全部）")
    parser.add_argument("--find-eq", metavar="EQ_ID", help="查找设备安装的工位")
    parser.add_argument("--defect", metavar="STATION_ID", help="追溯缺陷流向")
    parser.add_argument("--material", metavar="STATION_ID", help="追溯物料供给")
    parser.add_argument("--flow", action="store_true", help="显示完整产线流程图")
    parser.add_argument("--neighborhood", metavar="STATION_ID", help="显示局部邻域")
    parser.add_argument("--highlight", nargs="*", help="流程图中高亮的设备ID")
    parser.add_argument("--json", action="store_true", help="以 JSON 格式输出")

    args = parser.parse_args()
    nav = TopologyNavigator()

    if args.flow:
        print(nav.ascii_flow_chart(highlight_ids=args.highlight))

    elif args.find_eq:
        result = nav.find_equipment_stations(args.find_eq)
        if args.json:
            print(_json.dumps(result, ensure_ascii=False, indent=2))
        else:
            print(f"\n🤖 设备 {args.find_eq} ({nav._topo.get_name(args.find_eq)})")
            print(f"   安装工位:")
            for s in result["station_details"]:
                print(f"     {s['id']}: {s['name']}")

    elif args.defect:
        result = nav.trace_defect_flow(args.defect)
        if args.json:
            print(_json.dumps(result, ensure_ascii=False, indent=2))
        else:
            print(f"\n⚠️ 缺陷追溯: {args.defect} ({nav._topo.get_name(args.defect)})")
            print(f"   缺陷流向: {result['defect_dest']} ({result['defect_dest_name']})")
            print(f"   返修回流: {result['rework_return_station']} ({result['rework_return_name']})")

    elif args.material:
        result = nav.trace_material_supply(args.material)
        if args.json:
            print(_json.dumps(result, ensure_ascii=False, indent=2))
        else:
            print(f"\n📦 物料供给追溯: {args.material} ({nav._topo.get_name(args.material)})")
            print(f"   所需物料: {', '.join(result['materials'])}")
            print(f"   物料来源: {', '.join(result['material_sources'])}")

    elif args.neighborhood:
        print(nav.ascii_neighborhood(args.neighborhood))

    elif args.device_id:
        result = nav.navigate(args.device_id, args.direction, args.depth)
        if args.json:
            print(_json.dumps(result, ensure_ascii=False, indent=2))
        else:
            d = result["device"]
            print(f"\n📋 设备: {d['id']} ({d['name']})")
            if d.get("equipment"):
                print(f"   搭载设备: {d['equipment']}")
            if d.get("stations"):
                print(f"   对应工位: {d['stations']}")
            if result.get("upstream"):
                print(f"   ⬆ 上游: {result['upstream']}")
            if result.get("downstream"):
                print(f"   ⬇ 下游: {result['downstream']}")
            if result.get("path_to_root"):
                print(f"   🔼 源头路径: {' ← '.join(reversed(result['path_to_root']))}")
            if result.get("path_to_leaf"):
                print(f"   🔽 终点路径: {' → '.join(result['path_to_leaf'])}")
            if d.get("materials"):
                print(f"   📦 物料: {d['materials']}")
    else:
        # 默认显示流程图
        print(nav.ascii_flow_chart())
        print("\n用法: python topology_query.py <DEVICE_ID> [选项]")
        print("  --flow            显示完整流程图")
        print("  --neighborhood ID 显示局部邻域")
        print("  --find-eq EQ_ID   查找设备安装工位")
        print("  --defect ID       追溯缺陷流向")
        print("  --material ID     追溯物料供给")
        print("  --json            JSON 格式输出")
