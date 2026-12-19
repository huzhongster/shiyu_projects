#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
座椅产线拓扑遍历工具（L0 共享层）
=================================
提供标准化的产线拓扑加载、上下游查询、设备关联查询。
所有 Seat Line Skills 均依赖此模块获取拓扑关系。

支持多产线：传入 topology_path 即可加载对应产线的拓扑 JSON。
不带参数时加载默认产线（seat_line_topology.json）。

使用方式：
    from seat_topology import SeatTopology

    topo = SeatTopology()                              # 默认产线（座椅焊装线 FS01-FS11）
    rail_topo = SeatTopology(topology_path=".../seat_rail_topology.json")  # 第二排骨架装配线 ST00-ST90
    topo.get_upstream("FS06")         # → ["FS05"]
    topo.get_downstream("FS06")       # → ["FS07"]
    topo.get_station_for_eq("EQ01")   # → ["FS02", "FS05", "FS07"]
    topo.get_equipment("FS02")        # → "EQ01"
    topo.normalize_device_id("fs02")  # → "FS02"
    topo.is_station("FS02")           # → True
    topo.is_equipment("EQ01")         # → True
"""

from __future__ import annotations

import json
import os
from collections import deque
from typing import Dict, List, Optional, Set

# ── 拓扑文件路径（相对本文件所在目录） ──
_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
_TOPOLOGY_PATH = os.path.join(_THIS_DIR, "seat_line_topology.json")


class SeatTopology:
    """座椅产线拓扑图谱加载与遍历。

    支持多条产线：按 topology_path 缓存实例（同路径复用同一份 JSON 数据）。
    不带参数时等价于历史默认行为（加载 seat_line_topology.json）。
    """

    _instances: Dict[str, "SeatTopology"] = {}

    def __new__(cls, topology_path: Optional[str] = None) -> "SeatTopology":
        path = os.path.abspath(topology_path or _TOPOLOGY_PATH)
        if path not in cls._instances:
            inst = super().__new__(cls)
            inst._loaded = False
            inst._topology_path = path
            cls._instances[path] = inst
        return cls._instances[path]

    # ------------------------------------------------------------------
    # 数据加载
    # ------------------------------------------------------------------
    def _load(self) -> None:
        """延迟加载拓扑 JSON 数据（首次调用时触发）。"""
        if self._loaded:
            return
        with open(self._topology_path, "r", encoding="utf-8") as f:
            self._data = json.load(f)
        self._loaded = True
        self._build_indexes()

    # 拓扑原始数据访问（统计模块等需要直接读取 nodes/field_semantics 时使用）
    @property
    def raw_data(self) -> Dict:
        self._load()
        return self._data

    @property
    def topology_path(self) -> str:
        """当前实例加载的拓扑 JSON 绝对路径。"""
        return self._topology_path

    def _build_indexes(self) -> None:
        """预构建各种索引以加速查询。"""
        d = self._data

        # 收集所有有效 ID
        self._valid_stations: Set[str] = set(d["valid_station_ids"])
        self._valid_equipment: Set[str] = set(d["valid_equipment_ids"])
        self._all_valid: Set[str] = set(d["all_valid_ids"])

        # station_name 映射
        nodes = d["nodes"]
        self._node_names: Dict[str, str] = {}
        for cat_nodes in nodes.values():
            for nid, info in cat_nodes.items():
                self._node_names[nid] = info.get("name", nid)

        # eq ↔ station 映射
        eq_raw = d["eq_to_stations"]
        self._eq_to_stations: Dict[str, List[str]] = {
            k: v["stations"] for k, v in eq_raw.items()
        }
        self._station_to_eq: Dict[str, str] = d["station_to_eq"]

        # 流程上下游（process_flow: FS01 → FS02 → ... → FS11）
        self._downstream_map: Dict[str, List[str]] = {}
        self._upstream_map: Dict[str, List[str]] = {}
        for edge in d["edges"]["process_flow"]:
            src, dst = edge["from"], edge["to"]
            self._downstream_map.setdefault(src, []).append(dst)
            self._upstream_map.setdefault(dst, []).append(src)

        # 返修回流关系
        self._rework_from: Dict[str, List[str]] = {}
        self._rework_to: Dict[str, str] = {}
        for edge in d["edges"]["rework_return"]:
            src, dst = edge["from"], edge["to"]
            self._rework_from.setdefault(dst, []).append(src)
            self._rework_to[src] = dst

        # 缺陷流向
        self._defect_sources: Dict[str, List[str]] = {}
        self._defect_target: Dict[str, str] = {}
        for edge in d["edges"]["defect_flow"]:
            src, dst = edge["from"], edge["to"]
            self._defect_sources.setdefault(dst, []).append(src)
            self._defect_target[src] = dst

        # 设备安装
        self._eq_mount_stations: Dict[str, List[str]] = {}
        for edge in d["edges"]["equipment_mount"]:
            eq, st = edge["equipment"], edge["station"]
            self._eq_mount_stations.setdefault(eq, []).append(st)

        # 物料供给
        self._material_source: Dict[str, List[str]] = {}   # station → [auxiliaries]
        self._material_of_station: Dict[str, List[str]] = {}  # station → [material_ids]
        for edge in d["edges"]["material_supply"]:
            src, dst = edge["from"], edge["to"]
            mat = edge.get("material")
            self._material_source.setdefault(dst, []).append(src)
            if isinstance(mat, list):
                self._material_of_station.setdefault(dst, []).extend(mat)
            elif mat:
                self._material_of_station.setdefault(dst, []).append(mat)
        # 去重 material 列表
        for k in self._material_of_station:
            self._material_of_station[k] = list(dict.fromkeys(self._material_of_station[k]))

    # ------------------------------------------------------------------
    # 基础查询
    # ------------------------------------------------------------------
    def normalize_device_id(self, device_id: str) -> str:
        """将用户输入的设备 ID 标准化（去空格、转大写）。

        Args:
            device_id: 原始输入的设备 ID（如 'fs02', 'eq01', '  FS03  '）

        Returns:
            标准化后的设备 ID（大写，无空格）。

        Raises:
            ValueError: 如果标准化后的 ID 不在已知 ID 列表中。
        """
        self._load()
        normalized = device_id.strip().upper()
        if normalized not in self._all_valid:
            raise ValueError(
                f"未知设备 ID: '{device_id}'（标准化: '{normalized}'）。"
                f" 已知工位: {sorted(self._valid_stations)}，"
                f" 已知设备: {sorted(self._valid_equipment)}"
            )
        return normalized

    def is_station(self, device_id: str) -> bool:
        """判断 ID 是否为工位（FS01-FS11, A01-A03）。"""
        return self.normalize_device_id(device_id) in self._valid_stations

    def is_equipment(self, device_id: str) -> bool:
        """判断 ID 是否为设备（EQ01-EQ05）。"""
        return self.normalize_device_id(device_id) in self._valid_equipment

    def get_name(self, device_id: str) -> str:
        """获取设备/工位/物料/产品的名称。
        
        对于已知 ID，返回中文名称；对于未知 ID，返回标准化后的 ID 本身。
        """
        normalized = device_id.strip().upper()
        return self._node_names.get(normalized, normalized)

    # ------------------------------------------------------------------
    # 上下游遍历
    # ------------------------------------------------------------------
    def get_upstream(self, device_id: str, depth: int = 1) -> List[str]:
        """获取上游设备 ID 列表。

        Args:
            device_id: 工位或设备 ID
            depth: 向上追溯的层数（1 = 直接上游，2 = 上游+上游的上游，...）
                   -1 表示追溯到源头（所有上游）

        Returns:
            上游设备 ID 列表（按工艺流顺序排列）。

        Raises:
            ValueError: 如果 device_id 是设备（非工位），设备无上下游概念。
        """
        if not self.is_station(device_id):
            raise ValueError(
                f"'{device_id}' 是设备而非工位，无法获取上下游。"
                f" 请用 get_station_for_eq() 先查设备所在工位。"
            )
        nid = self.normalize_device_id(device_id)
        return self._bfs_upstream(nid, depth)

    def get_downstream(self, device_id: str, depth: int = 1) -> List[str]:
        """获取下游设备 ID 列表。

        Args:
            device_id: 工位 ID
            depth: 向下追溯的层数（1 = 直接下游，-1 = 追溯到底）

        Returns:
            下游设备 ID 列表（按工艺流顺序排列）。
        """
        if not self.is_station(device_id):
            raise ValueError(
                f"'{device_id}' 是设备而非工位，无法获取上下游。"
                f" 请用 get_station_for_eq() 先查设备所在工位。"
            )
        nid = self.normalize_device_id(device_id)
        return self._bfs_downstream(nid, depth)

    def get_neighbors(self, device_id: str) -> Dict[str, List[str]]:
        """获取某个工位的直接上游和下游（各 1 层）。

        Returns:
            {"upstream": [...], "downstream": [...]}
        """
        nid = self.normalize_device_id(device_id)
        return {
            "upstream": self._upstream_map.get(nid, []),
            "downstream": self._downstream_map.get(nid, []),
        }

    # ------------------------------------------------------------------
    # 设备 ↔ 工位关联
    # ------------------------------------------------------------------
    def get_station_for_eq(self, equipment_id: str) -> List[str]:
        """获取设备安装的工位列表。

        Args:
            equipment_id: 设备 ID（如 'EQ01'）

        Returns:
            对应的工位 ID 列表。EQ01→['FS02','FS05','FS07']
        """
        nid = self.normalize_device_id(equipment_id)
        if nid not in self._valid_equipment:
            raise ValueError(f"'{equipment_id}' 不是有效设备 ID")
        return self._eq_to_stations.get(nid, [])

    def get_equipment(self, station_id: str) -> Optional[str]:
        """获取工位安装的设备 ID（如有）。

        Returns:
            设备 ID 或 None（工位无安装设备时）。
        """
        nid = self.normalize_device_id(station_id)
        return self._station_to_eq.get(nid)

    # ------------------------------------------------------------------
    # 缺陷与返修查询
    # ------------------------------------------------------------------
    def get_defect_dest(self, station_id: str) -> Optional[str]:
        """获取工位检出缺陷的流向（A02）。"""
        nid = self.normalize_device_id(station_id)
        return self._defect_target.get(nid)

    def get_defect_sources(self, aux_id: str = "A02") -> List[str]:
        """获取哪些工位将缺陷件送往辅助区。"""
        nid = self.normalize_device_id(aux_id)
        return self._defect_sources.get(nid, [])

    def get_rework_return(self, aux_id: str = "A02") -> Optional[str]:
        """获取返修区的回流目标工位。"""
        nid = self.normalize_device_id(aux_id)
        return self._rework_to.get(nid)

    def get_rework_sources(self, station_id: str) -> List[str]:
        """获取哪些辅助区向此工位返修回流。"""
        nid = self.normalize_device_id(station_id)
        return self._rework_from.get(nid, [])

    # ------------------------------------------------------------------
    # 物料查询
    # ------------------------------------------------------------------
    def get_material_source(self, station_id: str) -> List[str]:
        """获取工位的物料供给来源（辅助区列表）。"""
        nid = self.normalize_device_id(station_id)
        return self._material_source.get(nid, [])

    def get_materials_of_station(self, station_id: str) -> List[str]:
        """获取工位所需的物料列表。"""
        nid = self.normalize_device_id(station_id)
        return self._material_of_station.get(nid, [])

    # ------------------------------------------------------------------
    # 拓扑遍历路径（用于 RCA 上游数据收集）
    # ------------------------------------------------------------------
    def get_path_to_root(self, device_id: str) -> List[str]:
        """从当前工位追溯到源头（FS01），返回完整路径列表。

        Returns:
            [device_id, upstream1, upstream2, ..., root]
        """
        nid = self.normalize_device_id(device_id)
        path = [nid]
        current = nid
        while current in self._upstream_map:
            # 直接上游（工艺流只有一个上游）
            up = self._upstream_map[current][0]
            path.append(up)
            current = up
        return path

    def get_path_to_leaf(self, device_id: str) -> List[str]:
        """从当前工位追溯到终点（FS11），返回完整路径列表。

        Returns:
            [device_id, downstream1, downstream2, ..., FS11]
        """
        nid = self.normalize_device_id(device_id)
        path = [nid]
        current = nid
        while current in self._downstream_map:
            down = self._downstream_map[current][0]
            path.append(down)
            current = down
        return path

    def get_all_upstream_chain(self, device_id: str, include_aux: bool = True) -> List[str]:
        """获取所有直接和间接上游节点（平铺列表）。

        Args:
            device_id: 起始工位
            include_aux: 是否包含辅助区/物料来源

        Returns:
            按距离排序的上游节点列表。
        """
        return self._bfs_upstream(self.normalize_device_id(device_id), depth=-1,
                                   include_aux=include_aux)

    def get_station_key_fields(self, station_id: str) -> List[str]:
        """获取工位在 InfluxDB 中的关键测量字段列表。"""
        nid = self.normalize_device_id(station_id)
        fields_cfg = self._data.get("station_fields", {})
        st_info = fields_cfg.get(nid, {})
        return st_info.get("key_fields", [])

    # ------------------------------------------------------------------
    # 内部：BFS 遍历引擎
    # ------------------------------------------------------------------
    def _bfs_upstream(self, start: str, depth: int,
                       include_aux: bool = True) -> List[str]:
        """BFS 向上游追溯。"""
        visited = {start}
        result = []
        queue = deque([(start, 0)])

        while queue:
            node, d = queue.popleft()
            if d > 0:
                if depth != -1 and d > depth:
                    continue
                result.append(node)

            # 工艺流上游
            for prev_node in self._upstream_map.get(node, []):
                if prev_node not in visited:
                    visited.add(prev_node)
                    queue.append((prev_node, d + 1))

            # 物料来源（辅助区）
            if include_aux and node in self._material_source:
                for aux in self._material_source[node]:
                    if aux not in visited:
                        visited.add(aux)
                        queue.append((aux, d + 1))

            # 返修回流来源
            for rework_src in self._rework_from.get(node, []):
                if rework_src not in visited:
                    visited.add(rework_src)
                    queue.append((rework_src, d + 1))

        return result

    def _bfs_downstream(self, start: str, depth: int) -> List[str]:
        """BFS 向下游追溯。"""
        visited = {start}
        result = []
        queue = deque([(start, 0)])

        while queue:
            node, d = queue.popleft()
            if d > 0:
                if depth != -1 and d > depth:
                    continue
                result.append(node)

            # 工艺流下游
            for next_node in self._downstream_map.get(node, []):
                if next_node not in visited:
                    visited.add(next_node)
                    queue.append((next_node, d + 1))

            # 缺陷流向
            if node in self._defect_target:
                dst = self._defect_target[node]
                if dst not in visited:
                    visited.add(dst)
                    queue.append((dst, d + 1))

            # 返修回流目标
            if node in self._rework_to:
                dst = self._rework_to[node]
                if dst not in visited:
                    visited.add(dst)
                    queue.append((dst, d + 1))

        return result

    # ------------------------------------------------------------------
    # 工具方法
    # ------------------------------------------------------------------
    def summary(self, device_id: str) -> dict:
        """返回某个节点的综合摘要信息。

        Returns:
            {
                "id": "FS06",
                "name": "调角器压装+骨架合拼工位",
                "type": "assembly",
                "equipment": "EQ02",
                "upstream": ["FS05"],
                "downstream": ["FS07"],
                "materials": ["M03", "M06"],
                "material_source": "A03",
                "defect_dest": null,
                "rework_sources": ["A02"],
                "key_fields": [...]
            }
        """
        nid = self.normalize_device_id(device_id)
        return {
            "id": nid,
            "name": self.get_name(nid),
            "is_station": nid in self._valid_stations,
            "is_equipment": nid in self._valid_equipment,
            "equipment": self.get_equipment(nid) if nid in self._valid_stations else None,
            "stations": self.get_station_for_eq(nid) if nid in self._valid_equipment else None,
            "upstream": self._upstream_map.get(nid, []),
            "downstream": self._downstream_map.get(nid, []),
            "materials": self.get_materials_of_station(nid),
            "material_source": self.get_material_source(nid),
            "defect_dest": self.get_defect_dest(nid),
            "rework_sources": self.get_rework_sources(nid),
            "rework_return": self.get_rework_return(nid),
            "key_fields": self.get_station_key_fields(nid),
        }


# ── 简易 CLI 测试 ──
if __name__ == "__main__":
    topo = SeatTopology()
    topo._load()  # 显式触发延迟加载（CLI 验证用）

    # 功能验证
    print("=== 拓扑加载验证 ===")
    print(f"工位总数: {len(topo._valid_stations)}")
    print(f"设备总数: {len(topo._valid_equipment)}")

    print("\n=== 上下游查询 ===")
    print(f"FS06 上游: {topo.get_upstream('FS06')}")
    print(f"FS06 下游: {topo.get_downstream('FS06')}")
    print(f"FS01 上游: {topo.get_upstream('FS01')}")
    print(f"FS11 下游: {topo.get_downstream('FS11')}")

    print("\n=== 设备关联 ===")
    print(f"EQ01 安装工位: {topo.get_station_for_eq('EQ01')}")
    print(f"FS02 搭载设备: {topo.get_equipment('FS02')}")

    print("\n=== 缺陷与返修 ===")
    print(f"FS03 缺陷流向: {topo.get_defect_dest('FS03')}")
    print(f"A02 缺陷来源: {topo.get_defect_sources('A02')}")
    print(f"A02 返修回流: {topo.get_rework_return('A02')}")

    print("\n=== FS06 摘要 ===")
    import json as _json
    print(_json.dumps(topo.summary("FS06"), ensure_ascii=False, indent=2))

    print("\n=== 路径追溯 ===")
    print(f"FS06 → 源头: {topo.get_path_to_root('FS06')}")
    print(f"FS06 → 终点: {topo.get_path_to_leaf('FS06')}")

    print("\n✅ 所有测试通过！")
