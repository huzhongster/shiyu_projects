# -*- coding: utf-8 -*-
"""``line_rows`` —— 把 :class:`~tools.line_planner.LinePlan` 铺成 92 张表的行。

这一层只做「事件 → 列」的翻译，不碰数据库：

* 入参是 :class:`tools.line_model.LineConfig`、:class:`tools.line_planner.LinePlan`
  和 ``parse_dictionary()`` 解析出来的表结构；
* 出参是 ``{表名: [行字典, ...]}``，列名严格按数据字典的大小写；
* 字典里没有的列直接丢弃，缺失且 NOT NULL 的列按类型兜底；
* 主键 ``Id`` 由 :class:`IdAllocator` 按「天 × 表」分片，天然有序、可重复生成。

约定（与 ``services/`` 的读取路径一致，改之前先看服务层）：

===============  ==========================================================
StepLevel        0 工序 / 1 工步
Status           1 执行中 / 2 已完成
Result           1 OK / 2 NG / 3 跳过（抽样不检）/ 4 超时
ExecutionType    0 正常 / 1 返修 / 2 复测
PackStatus       0 在制 / 1 完成下线 / 2 NG / 3 返修上线
TestResult       "OK" / "NG"（``services.dashboard_service.NG_VERDICTS``）
StationCrossInfo 每个工站两条：``Type=1`` 进站（OutBoundTime 为空）、``Type=2`` 出站
===============  ==========================================================
"""
from __future__ import annotations

import datetime as dt
import json
from typing import Any, Iterable, Optional

from tools.line_model import (
    DAY_ANCHOR_HOUR,
    LineConfig,
    day_anchor,
    day_serial,
    work_windows,
)
from tools.line_planner import (
    EXEC_REWORK,
    LEVEL_PROCESS,
    LEVEL_STEP,
    PACK_FINISHED,
    PACK_IN_PROGRESS,
    PACK_REWORKING,
    PACK_SCRAPPED,
    RESULT_NG,
    RESULT_OK,
    RESULT_SKIP,
    RESULT_TIMEOUT,
    STEP_DONE,
    CallEvent,
    LinePlan,
    PackJourney,
    StepRun,
    Visit,
)

__all__ = ["IdAllocator", "RowBuilder", "build_rows", "TABLE_ORDER"]

CREATOR = "mes_mock"
CREATOR_ID = 1
COMPANY = "上海华翔"

# 结果 / 状态 → 文本（TestResult 必须落在 NG_VERDICTS 内才算不良）
RESULT_TEXT = {1: "OK", 2: "NG", 3: "SKIP", 4: "TIMEOUT"}
TEST_TEXT = {1: "OK", 2: "NG", 3: "OK", 4: "NG"}
PACK_AREA = {0: "在制区", 1: "成品库", 2: "报废区", 3: "返修上线"}
PACK_STATUS_TEXT = {0: "生产中", 1: "完成下线", 2: "NG", 3: "返修上线"}
ALARM_LEVEL = {"info": "提示", "warn": "警告", "error": "故障", "fatal": "致命"}
HOWELL = "系统管理员"

# 每张表每天最多给 20,000 个 id，92 张表合计 < 10,000,000，不会跨天串号
_ID_SPAN = 20_000
ID_SPAN = _ID_SPAN


def table_bases(tables: Any) -> dict[str, int]:
    """每张表在 Id 分片里的基址（与数据字典顺序一致）。

    ``build_rows`` 与 ``line_mock --top-up`` 都调这个函数，保证
    「按 Id 分区删旧数据」用的区间和插入时分配的 Id 完全对得上。
    """
    names = list(tables) if isinstance(tables, dict) else [t.name for t in tables]
    return {name: index * _ID_SPAN for index, name in enumerate(names)}


# 表的生成顺序（也是 §主键分片的依据），与数据字典顺序保持一致
TABLE_ORDER: tuple[str, ...] = (
    "Basic_CustomFormConfig",
    "Basic_DataDictionary",
    "Basic_UploadFileInfo",
    "Factory_AssemblyCodeRule",
    "Factory_BhTraceLog",
    "Factory_BomItem",
    "Factory_BomMain",
    "Factory_CodeSeq",
    "Factory_Material",
    "Factory_Product",
    "Factory_WorkOrder",
    "Factory_WorkOrderType",
    "LOG_OperationLog",
    "LOG_ProcessReportPushLog",
    "LOG_StationCrossPushLog",
    "LOG_TransportRequestPushLog",
    "LOG_WorkOrderReceiveLog",
    "mes_upload_log_mes_log",
    "Module_BarcodeSerial",
    "Module_CellIncomingData",
    "Module_CellOcvTestData",
    "Module_FirstCheckBarcode",
    "Module_MesCellFetchLog",
    "Module_MesUploadLog",
    "Module_ModuleInfo",
    "Module_ModuleMaterial",
    "Module_OcvFirstCheck",
    "Module_OcvHsdRule",
    "Module_OcvRecipe",
    "Module_ProcessDataCollection",
    "Module_TransitRecord",
    "Pack_AppearanceTesting",
    "Pack_BatteryCamera",
    "Pack_BatteryCodeRule",
    "Pack_BatteryDateRule",
    "Pack_BatteryMagnificationRule",
    "Pack_BatteryMaterial",
    "Pack_BatteryMaterialBatch",
    "Pack_BatteryNameplateRule",
    "Pack_BatteryPackInfo",
    "Pack_BatteryScrew",
    "Pack_BatteryWeigh",
    "Pack_BlockIntoBoxData",
    "Pack_BoxAirFirstCheck",
    "Pack_ButtonCallRecord",
    "Pack_EquipmentAlarmConfig",
    "Pack_EquipmentAlarmLog",
    "Pack_EquipmentStatus",
    "Pack_GlueData",
    "Pack_PoleAddressing",
    "Pack_PoleCleaning",
    "Pack_Route",
    "Pack_RouteImageLibrary",
    "Pack_RouteProcess",
    "Pack_RouteProcessLifeCycle",
    "Pack_RouteProcessParameter",
    "Pack_RouteProcessTightenPosition",
    "Pack_RouteTool",
    "Pack_RouteWarningImage",
    "Pack_StationCrossInfo",
    "Pack_StationParam",
    "Pack_StationParamInfo",
    "Pack_TestBoxAir",
    "Pack_TestCapacity",
    "Pack_TestDCR",
    "Pack_TestEOL",
    "Pack_TestOCV",
    "Pack_TestProcessInsulate",
    "Pack_TestSoftFlashing",
    "Pack_WaterCleaningData",
    "Pack_Welding",
    "Pack_WeldingTest",
    "Print_DataSource",
    "Print_Job",
    "Print_JobReceipt",
    "Print_LabelAsset",
    "Print_MigrationHistory",
    "Print_Printer",
    "Print_Template",
    "Print_TemplateDraft",
    "Print_TemplateVersion",
    "SYS_ApplicationRelease",
    "SYS_Button",
    "SYS_Employee",
    "SYS_Menu",
    "SYS_MenuButton",
    "SYS_OU",
    "SYS_Position",
    "SYS_Role",
    "SYS_RoleMenu",
    "SYS_RoleUsers",
    "SYS_System",
)


class IdAllocator:
    """按「天 × 表」分配 bigint 主键。

    ``id = day_serial * 1e7 + 表序号 * 2e4 + 当日序号``：同一批数据重复生成时
    主键完全一致，方便 ``--top-up`` 按 Id 分区删旧数据。
    """

    def __init__(self, tables: Any) -> None:
        self._base = table_bases(tables)
        self._seq: dict[tuple[str, dt.date], int] = {}

    def next(self, table: str, day: dt.date) -> int:
        key = (table, day)
        seq = self._seq.get(key, 0) + 1
        if seq > _ID_SPAN:  # pragma: no cover - 防御性检查
            raise RuntimeError(f"{table} 在 {day} 的行数超过 {_ID_SPAN}，需要调整分片")
        self._seq[key] = seq
        return day_serial(day) * 10_000_000 + self._base[table] + seq

    def used(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for (table, _day), seq in self._seq.items():
            out[table] = max(out.get(table, 0), seq)
        return out


#: 通用列 → 目标表里的同义列。表里没有原列名时按顺序尝试，全都没有就丢掉。
#: 比如测试类表叫 ``TestResult``、外观检测叫 ``Result``、称重表干脆没有结果列。
COLUMN_ALIASES: dict[str, tuple[str, ...]] = {
    "Result": ("TestResult", "MesResult", "CleanResult"),
    "Process": ("ProcessName",),
    "StartTime": ("GlueStartTime",),
    "EndTime": ("GlueEndTime", "FinishTime"),
    "OperateTime": (),
}


class RowBuilder:
    """按数据字典裁剪/补齐列，并托管主键与审计字段。"""

    def __init__(self, tables: dict[str, Any], ids: IdAllocator, anchor: dt.datetime) -> None:
        self._tables = tables
        self._ids = ids
        self._anchor = anchor
        self._cols = {
            name: {c.name.lower(): c for c in table.columns} for name, table in tables.items()
        }
        self._pk = {
            name: next((c.name for c in table.columns if c.primary_key), None)
            for name, table in tables.items()
        }
        self.skipped: list[str] = []
        #: ``{表名: {被丢弃的键, ...}}`` —— 传了字典里没有的列就会静默丢掉，
        #: 这里记账，供 ``--emit-sql`` / 提测时打印，避免出现「以为写了其实没写」。
        self.unknown_columns: dict[str, set[str]] = {}

    # -- 基础能力 ---------------------------------------------------------- #
    def columns(self, table: str) -> list[str]:
        return [c.name for c in self._tables[table].columns]

    def keep(self, table: str, values: dict[str, Any]) -> dict[str, Any]:
        """按字典裁剪：先按别名落位，再丢掉表里确实没有的列。

        公共列是一把抓的（结果/时间/工序名每张表叫法都不一样），不先对齐就会
        默默丢掉——比如测试表的判定列叫 ``TestResult``，直接传 ``Result`` 就没了。
        这里只做映射，不做兜底，映射不到的一律卡掉，避免脏列进 INSERT。
        """
        cols = self._cols[table]
        out: dict[str, Any] = {}
        for key, value in values.items():
            if key.lower() in cols:
                out[key] = value
                continue
            for alias in COLUMN_ALIASES.get(key, ()):
                if alias.lower() in cols:
                    out[alias] = value
                    break
        return out

    def _default(self, column: Any) -> Any:
        sql = (column.sql_type or "").lower()
        if sql in {"bit"}:
            return 0
        if sql in {"int", "bigint", "smallint", "tinyint"}:
            return 0
        if sql in {"decimal", "numeric", "float", "real", "money", "smallmoney"}:
            return 0
        if sql in {"datetime", "datetime2", "smalldatetime", "date", "time", "datetimeoffset"}:
            return self._anchor
        if sql == "uniqueidentifier":
            return "00000000-0000-0000-0000-000000000000"
        return ""

    def _coerce(self, column: Any, value: Any) -> Any:
        """按目标列类型把 Python 值收敛成能直接拼进 INSERT 的形式。

        SQL Server 的隐式转换不覆盖「空串 → int」这类情况，一旦写错整批回滚，
        所以这里一次性做掉：数字列拿不到数字就写 0，字符串列超长就截断。
        """
        if value is None:
            return None
        sql = (column.sql_type or "").lower()
        if sql in {"datetime", "datetime2", "smalldatetime"}:
            if isinstance(value, dt.datetime):
                return value
            if isinstance(value, dt.date):
                return dt.datetime(value.year, value.month, value.day)
            return self._anchor
        if sql == "date":
            if isinstance(value, dt.datetime):
                return value.date()
            if isinstance(value, dt.date):
                return value
            return self._anchor.date()
        if sql in {"int", "bigint", "smallint", "tinyint", "bit"}:
            if isinstance(value, bool):
                return 1 if value else 0
            if isinstance(value, (int, float)):
                return int(value)
            if isinstance(value, str):
                try:
                    return int(float(value))
                except ValueError:
                    return 0
            return 0
        if sql in {"decimal", "numeric", "float", "real", "money", "smallmoney"}:
            if isinstance(value, bool):
                return int(value)
            if isinstance(value, (int, float)):
                return value
            if isinstance(value, str):
                try:
                    return float(value)
                except ValueError:
                    return 0
            return 0
        if isinstance(value, bool):
            return "1" if value else "0"
        if sql in {"varbinary", "binary", "image"}:
            # 标签附件里存的是图片二进制，往 nvarchar 里塞会报 Msg 257。
            if isinstance(value, (bytes, bytearray)):
                return bytes(value)
            return str(value).encode("utf-8")
        if isinstance(value, dt.datetime):
            return value.strftime("%Y-%m-%dT%H:%M:%S")
        if not isinstance(value, str):
            value = str(value)
        length = getattr(column, "length", 0) or 0
        if 0 < length <= 8000 and len(value) > length:
            value = value[:length]
        return value

    def row(self, table: str, day: dt.date, **values: Any) -> dict[str, Any]:
        cols = self._cols[table]
        pk = self._pk[table]
        out: dict[str, Any] = {}
        for key, value in values.items():
            column = cols.get(key.lower())
            if column is None:
                self.unknown_columns.setdefault(table, set()).add(key)
                continue
            if column.name == pk and value is None:
                continue
            out[column.name] = self._coerce(column, value)
        if pk and pk not in out:
            out[pk] = self._ids.next(table, day)
        elif not pk:
            # 有一批表（Print_*、Module_*、Factory_*）有 ``id`` 列却没在库里声明
            # 主键，不补就会整表写 0，``template_id`` 这类关联也就接不上了。
            # 注意要按字典里的真实列名写回去（``Id`` / ``id`` 大小写都有）。
            id_col = next((c for c in cols.values() if c.name.lower() == "id"), None)
            if id_col is not None and out.get(id_col.name) in (None, 0, ""):
                out[id_col.name] = self._ids.next(table, day)
        for name, column in cols.items():
            if column.name in out:
                if out[column.name] is None and not column.nullable:
                    out[column.name] = self._default(column)
                continue
            if column.identity:
                continue
            if column.nullable:
                out[column.name] = None
            else:
                out[column.name] = self._default(column)
        # 审计字段统一
        stamp = values.get("CreateTime") or values.get("create_time") or self._anchor
        for key, value in (
            ("IsDeleted", 0),
            ("CreaterId", CREATOR_ID),
            ("CreaterID", CREATOR_ID),
            ("ModifierId", CREATOR_ID),
            ("ModifierID", CREATOR_ID),
            ("CreaterName", CREATOR),
            ("ModifierName", CREATOR),
            ("CreateTime", stamp),
            ("ModifyTime", stamp),
        ):
            column = cols.get(key.lower())
            if column is not None and out.get(column.name) in (None, ""):
                out[column.name] = value
        return out


# --------------------------------------------------------------------------- #
# 主数据 / 字典 / 系统表
# --------------------------------------------------------------------------- #
def _dictionary_rows(ctx: "RowContext") -> list[dict]:
    """真正的数据字典：工站、工序、缺陷、停机、物料、结果码各成一支。"""
    cfg = ctx.cfg
    rows: list[dict] = []
    day = ctx.plan.days[-1]

    def group(code: str, name: str, parent: str = "0", parent_name: str = "根节点",
              sort: int = 1, remark: str = "") -> None:
        rows.append(
            ctx.builder.row(
                "Basic_DataDictionary",
                day,
                Code=code,
                Name=name,
                ParentCode=parent,
                ParentName=parent_name,
                ShorterForm=code,
                Sort=sort,
                Remarks=remark,
                Status=1,
            )
        )

    def item(code: str, name: str, parent_code: str, parent_name: str,
             sort: int, remark: str = "") -> None:
        rows.append(
            ctx.builder.row(
                "Basic_DataDictionary",
                day,
                Code=code,
                Name=name,
                ParentCode=parent_code,
                ParentName=parent_name,
                ShorterForm=code,
                Sort=sort,
                Remarks=remark,
                Status=1,
            )
        )

    group("STATION", "产线工站", sort=1, remark="电池包装配线工站")
    for index, station in enumerate(cfg.stations, start=1):
        item(station.code, station.name, "STATION", "产线工站", index, station.name_en)

    group("PROCESS_TYPE", "工序类型", sort=2)
    for index, (code, name) in enumerate(
        ((1, "普通"), (2, "测试"), (3, "拧紧"), (4, "焊接"), (5, "涂胶"), (6, "视觉"), (7, "打印")),
        start=1,
    ):
        item(str(code), name, "PROCESS_TYPE", "工序类型", index)

    group("PROCESS", "工序清单", sort=3, remark="包装线全部工序")
    for process in cfg.all_processes():
        item(process.code, process.name, "PROCESS", "工序清单", process.sort, process.name_en)

    group("DEFECT_GROUP", "缺陷分组", sort=4)
    for index, (code, name) in enumerate(sorted(ctx.defect_groups.items()), start=1):
        item(code, name, "DEFECT_GROUP", "缺陷分组", index)
    group("DEFECT", "缺陷代码", sort=5)
    for index, defect in enumerate(sorted(cfg.defects.values(), key=lambda d: d.code), start=1):
        item(defect.code, defect.name, "DEFECT", "缺陷代码", index, defect.group)

    group("DOWNTIME_GROUP", "停机原因分组", sort=6)
    for index, (code, name) in enumerate(sorted(ctx.cause_groups.items()), start=1):
        item(code, name, "DOWNTIME_GROUP", "停机原因分组", index)
    group("DOWNTIME", "停机原因", sort=7)
    for index, cause in enumerate(sorted(cfg.causes, key=lambda c: c.code), start=1):
        item(cause.code, cause.name, "DOWNTIME", "停机原因", index, cause.group)

    group("MATERIAL_TYPE", "物料类型", sort=8)
    for index, name in enumerate(("电芯", "箱体", "上盖", "涂胶", "螺栓", "BMS", "高压线束", "密封条"), 1):
        item(f"MT{index:02d}", name, "MATERIAL_TYPE", "物料类型", index)
    group("MATERIAL", "物料清单", sort=9)
    for index, material in enumerate(cfg.materials, start=1):
        item(material.code, material.name, "MATERIAL", "物料清单", index, material.unit)

    group("RESULT", "执行结果", sort=10)
    for code, name in ((1, "OK"), (2, "NG"), (3, "跳过"), (4, "超时")):
        item(str(code), name, "RESULT", "执行结果", code)
    group("PACK_STATUS", "电池包状态", sort=11)
    for code, name in sorted(PACK_STATUS_TEXT.items()):
        item(str(code), name, "PACK_STATUS", "电池包状态", code + 1)

    group("SHIFT", "班次", sort=12)
    for index, shift in enumerate(cfg.shifts, start=1):
        item(shift.code, shift.name, "SHIFT", "班次", index, f"{shift.start_minute}-{shift.end_minute}")
    return rows


def _sys_rows(ctx: "RowContext") -> dict[str, list[dict]]:
    cfg = ctx.cfg
    day = ctx.plan.days[-1]
    rows: dict[str, list[dict]] = {name: [] for name in (
        "SYS_System", "SYS_OU", "SYS_Position", "SYS_Role", "SYS_Menu",
        "SYS_MenuButton", "SYS_Button", "SYS_RoleMenu", "SYS_RoleUsers",
        "SYS_Employee", "SYS_ApplicationRelease",
    )}
    b = ctx.builder

    system = b.row("SYS_System", day, Name="电池包装配线MES", Remarks=cfg.meta.get("line_name", ""),
                   Status=1, Sort=1, CreateTime=ctx.start)
    rows["SYS_System"].append(system)
    system_id = system["ID"]

    # 组织：工厂 → 车间 → 线 / 职能部门
    ous = (
        ("上海工厂", "0", 1), ("包装车间", "1", 2), ("包装一线", "2", 3),
        ("质量部", "1", 2), ("工艺部", "1", 2), ("设备部", "1", 2),
        ("物流部", "1", 2), ("信息部", "1", 2),
    )
    ou_ids: list[int] = []
    for index, (name, parent, level) in enumerate(ous, start=1):
        row = b.row("SYS_OU", day, Name=name, ParentID=int(parent), Type=1 if level <= 2 else 2,
                    LevelCode=f"1{index:03d}", Sort=index, Remarks=name, Status=1)
        row["FirstID"] = row["ID"] if level == 1 else ou_ids[0]
        ou_ids.append(row["ID"])
        rows["SYS_OU"].append(row)

    for index, name in enumerate(("总经理", "车间主任", "工艺工程师", "质量工程师", "设备工程师", "操作工"), 1):
        rows["SYS_Position"].append(
            b.row("SYS_Position", day, Name=name, Status=1, Remarks=name)
        )

    roles = (("系统管理员", 1, 1), ("操作工", 2, 1), ("质量工程师", 2, 2),
             ("工艺工程师", 2, 2), ("设备工程师", 2, 2))
    role_ids: dict[str, int] = {}
    for index, (name, group, level) in enumerate(roles, start=1):
        row = b.row("SYS_Role", day, Name=name, GroupID=group, Sort=index, Remarks=name,
                    Status=1, Level=level)
        role_ids[name] = row["ID"]
        rows["SYS_Role"].append(row)

    menus = (
        ("生产总览", "0", "overview", "Overview"),
        ("实时看板", "0", "live", "Live"),
        ("看板大屏", "1", "live-board", "LiveBoard"),
        ("工站实况", "1", "live-stations", "LiveStations"),
        ("质量管理", "0", "quality", "Quality"),
        ("SPC 规格", "5", "quality-specs", "QualitySpecs"),
        ("数据查询", "0", "data", "Data"),
        ("电池包追溯", "7", "data-packs", "DataPacks"),
        ("设备状态", "7", "data-devices", "DataDevices"),
        ("系统设置", "0", "sys", "Sys"),
        ("数据字典", "10", "sys-dict", "SysDict"),
        ("用户管理", "10", "sys-user", "SysUser"),
    )
    menu_ids: list[int] = []
    for index, (name, parent, path, component) in enumerate(menus, start=1):
        parent_id = menu_ids[int(parent) - 1] if parent != "0" else 0
        row = b.row("SYS_Menu", day, MenuName=name, SystemID=system_id, SystemName="电池包装配线MES",
                    ParentID=parent_id, ParentName="" if parent == "0" else menus[int(parent) - 1][0],
                    RouterName=component, RouterPath=path, RouterComponent=f"{path}/index",
                    RouterI18n=f"menu.{path}", RouterRedirect="", MenuIcon=path.split("-")[0],
                    IsSidebar=1, Remarks=path, Sort=index, Status=1)
        menu_ids.append(row["ID"])
        rows["SYS_Menu"].append(row)

    buttons = (
        ("刷新", "btn-refresh"), ("导出", "btn-export"), ("打印", "btn-print"),
        ("呼叫", "btn-call"), ("复位", "btn-reset"), ("开始", "btn-start"), ("停止", "btn-stop"),
    )
    button_ids: dict[str, int] = {}
    for index, (name, code) in enumerate(buttons, start=1):
        row = b.row("SYS_Button", day, Name=name, Code=code, Sort=index, Status=1, Remarks=name)
        button_ids[code] = row["ID"]
        rows["SYS_Button"].append(row)
    for index, (menu_id) in enumerate(menu_ids, start=1):
        rows["SYS_MenuButton"].append(
            b.row("SYS_MenuButton", day, MenuID=menu_id, Name="刷新", Code="btn-refresh", Sort=1)
        )
        if index % 2 == 0:
            rows["SYS_MenuButton"].append(
                b.row("SYS_MenuButton", day, MenuID=menu_id, Name="导出", Code="btn-export", Sort=2)
            )

    grants = (
        ("系统管理员", (1, 2, 5, 7, 10)), ("操作工", (2, 3, 4)),
        ("质量工程师", (5, 6, 7, 8)), ("工艺工程师", (7, 8, 9)), ("设备工程师", (7, 9)),
    )
    for role_name, positions in grants:
        for index, position in enumerate(positions, start=1):
            rows["SYS_RoleMenu"].append(
                b.row("SYS_RoleMenu", day, RoleID=role_ids[role_name], SystemID=system_id,
                      MenuID=menu_ids[position - 1], MenuButtonCodes="btn-refresh,btn-export")
            )

    staff = (
        ("E0001", "系统管理员", "系统管理员", "信息部", "总经理"),
        ("E0002", "李建国", "工艺工程师", "包装车间", "车间主任"),
        ("E0003", "孙丽", "质量工程师", "质量部", "质量工程师"),
        ("E0004", "马超", "工艺工程师", "工艺部", "工艺工程师"),
        ("E0005", "何伟", "设备工程师", "设备部", "设备工程师"),
        ("E0006", "郭静", "操作工", "包装一线", "操作工"),
    )
    for seq, (code, name, role, ou, position) in enumerate(staff, start=1):
        rows["SYS_Employee"].append(
            b.row("SYS_Employee", day, EmpCode=code, EmpName=name, Nickname=name, Sex=1,
                  Age=35, MobilePhone="13800000000", EMail=f"{code.lower()}@huaxiang.com",
                  UserID=seq, CompanyID=1, DepartmentID=seq, DepartmentName=ou,
                  Remarks=position, Status=1, RntryTime=ctx.start)
        )
        rows["SYS_RoleUsers"].append(
            b.row("SYS_RoleUsers", day, RoleID=role_ids[role], UserID=seq)
        )
    for index, operator in enumerate(cfg.operators, start=1):
        rows["SYS_Employee"].append(
            b.row("SYS_Employee", day, EmpCode=operator.code, EmpName=operator.name,
                  Nickname=operator.name, Sex=1 if index % 2 else 2, Age=28 + index % 15,
                  MobilePhone="1390000%04d" % index, EMail="", UserID=100 + index,
                  CompanyID=1, DepartmentID=3, DepartmentName="包装一线",
                  Remarks=f"{operator.station} {operator.shift}", Status=1, RntryTime=ctx.start)
        )
        rows["SYS_RoleUsers"].append(
            b.row("SYS_RoleUsers", day, RoleID=role_ids["操作工"], UserID=100 + index)
        )
    for index, (version, major, minor, patch, status) in enumerate(
        (("3.6.0", 3, 6, 0, 2), ("3.6.1", 3, 6, 1, 2), ("3.6.2", 3, 6, 2, 1)), start=1
    ):
        rows["SYS_ApplicationRelease"].append(
            b.row("SYS_ApplicationRelease", day,
                  ApplicationCode="HSMES", ApplicationName="电池包装配线MES",
                  ReleaseChannel="stable", Platform="win-x64",
                  VersionNo=version, VersionMajor=major, VersionMinor=minor,
                  VersionPatch=patch, VersionRevision=0,
                  PackageFileName=f"HSMES-{version}.zip",
                  PackageStoragePath=f"/release/{version}/HSMES-{version}.zip",
                  DownloadUrl=f"https://mes.local/release/{version}.zip",
                  PackageSize=round(48.0 + index * 1.5, 2) * 1024 * 1024,
                  Sha256=f"{index:064x}", ReleaseNotes=f"{version} 发布",
                  IsMandatory=1 if status == 1 else 0, MinSupportedVersion="3.6.0",
                  DeleteFilesJson="[]", PublishStatus=status,
                  PublishedAt=ctx.start - dt.timedelta(days=30 - index * 10),
                  CreaterName=CREATOR)
        )
    return rows


def _layout_json(code: str, name: str) -> str:
    """标签/铭牌的版式文档，给打印前端一个能渲染的最小骨架。"""
    return json.dumps(
        {
            "code": code,
            "name": name,
            "size": {"width": 100, "height": 60, "unit": "mm"},
            "elements": [
                {"type": "text", "bind": "pack.barcode", "x": 4, "y": 4,
                 "font": 10, "bold": True},
                {"type": "text", "bind": "pack.product_type", "x": 4, "y": 16,
                 "font": 8},
                {"type": "qrcode", "bind": "pack.barcode", "x": 62, "y": 4,
                 "size": 32},
            ],
        },
        ensure_ascii=False,
    )


def _master_rows(ctx: "RowContext") -> dict[str, list[dict]]:
    cfg = ctx.cfg
    day = ctx.plan.days[0]
    b = ctx.builder
    out: dict[str, list[dict]] = {name: [] for name in (
        "Pack_Route", "Pack_RouteProcess", "Pack_RouteProcessParameter",
        "Pack_RouteProcessTightenPosition", "Pack_RouteTool", "Pack_RouteImageLibrary",
        "Pack_RouteWarningImage", "Pack_StationParam", "Pack_StationParamInfo",
        "Factory_Product", "Factory_Material", "Factory_BomMain", "Factory_BomItem",
        "Factory_WorkOrderType", "Factory_AssemblyCodeRule", "Pack_BatteryCodeRule",
        "Pack_BatteryDateRule", "Pack_BatteryMagnificationRule", "Pack_BatteryNameplateRule",
        "Pack_EquipmentAlarmConfig", "Print_Printer", "Print_Template", "Print_TemplateVersion",
        "Print_TemplateDraft", "Print_DataSource", "Print_LabelAsset", "Print_MigrationHistory",
        "Module_OcvRecipe", "Module_OcvHsdRule", "Pack_StationParamInfo",
    )}

    # ---- 工艺路线 / 工序 ------------------------------------------------ #
    route_id: dict[str, int] = {}
    for route in cfg.routes:
        row = b.row("Pack_Route", day, RouteCode=route.code, RouteName=route.name,
                    RouteType=route.type, IsEnable=1, ProductionCode=route.production_code,
                    ProductionName=route.production_name, ProductType=route.product_type,
                    Version=route.version, CreateTime=ctx.start)
        route_id[route.code] = row["ID" if "ID" in row else "Id"]
        out["Pack_Route"].append(row)
    process_id: dict[str, int] = {}
    for route in cfg.routes:
        for process in cfg.all_processes():
            if process.tables and any(t[0].startswith("Pack_Route") for t in process.tables):
                continue
            values: dict[str, Any] = dict(
                RouteCode=route.code, RouteName=route.name, RouteType=route.type,
                Version=route.version, WorkstationCode=process.station,
                WorkstationName=cfg.station(process.station).name,
                ProcessName=process.name, ProcessCode=process.code,
                ProcessType=process.process_type, ProcessSort=process.sort,
                EquipmentCode=process.equipment, Description=process.name_en,
                EnProcessName=process.name_en, Count=process.sub.count if process.sub else 1,
                IsCheck=1, IsScrewSleeve=0, TwistAll=0, Branch="", ProgramNo="",
                MaterialRule="", MaterialLocation="", MaterialType="", TimeStationCode="",
                OKOutNextStationCode="", NGOutNextStationCode=cfg.stations[0].code,
                ScrewTorqueMin=6.0, ScrewTorqueMax=11.0, ScrewAngleMin=0.0,
                ScrewAngleMax=720.0, ScrewElectricMin=0.0, ScrewElectricMax=20.0,
                IsTimeLimit=0, TimeLimitType=0, TimeLimit=0, IsVisionMaterial=0,
            )
            row = b.row("Pack_RouteProcess", day, **values)
            out["Pack_RouteProcess"].append(row)
            pk = "ID" if "ID" in row else "Id"
            process_id.setdefault(process.code, row[pk])

    # 关键测量量 → 工序参数（SPC 规格来源）
    param_map = {
        "P120": (("glue_weight", "涂胶重量", "g", 1.8, 3.0), ("glue_width", "涂胶宽度", "mm", 9.0, 15.0)),
        "P140": (("weld_width", "焊缝宽度", "mm", 0.6, 2.0), ("weld_power", "激光功率", "kW", 2.4, 3.2)),
        "P210": (("torque", "拧紧扭矩", "N·m", 6.0, 11.0), ("angle", "拧紧角度", "°", 0.0, 720.0)),
        "P220": (("weight", "电池包重量", "kg", 120.0, 140.0),),
        "P240": (("pressure", "测试压力", "kPa", 25.0, 35.0), ("leak", "泄漏量", "kPa/min", 0.0, 5.0)),
        "P310": (("resistance", "绝缘电阻", "MΩ", 50.0, 200.0), ("leakage", "泄漏电流", "mA", 0.0, 5.0)),
        "P320": (("dcr", "直流内阻", "mΩ", 15.0, 21.0),),
        "P330": (("capacity", "放电容量", "Ah", 95.0, 105.0),),
        "P350": (("ocv", "开路电压", "V", 3.20, 3.40),),
    }
    for process_code, params in param_map.items():
        for key, name, uom, lo, hi in params:
            out["Pack_RouteProcessParameter"].append(
                b.row("Pack_RouteProcessParameter", day,
                      RouteProcessID=process_id.get(process_code),
                      ProcessName=cfg.process(process_code).name, ProcessCode=process_code,
                      ProcessType=cfg.process(process_code).process_type,
                      ParamterMapCode=key, ParamterMapType="DECIMAL", IsArray=0,
                      ArrayCode="", ArrayIndex=0, Sort=1, Location="", UOMCode=uom,
                      LowerControlLimit=lo, UpperControlLimit=hi)
            )
    screw = cfg.process("P210")
    for index in range(1, (screw.sub.count if screw.sub else 1) + 1):
        out["Pack_RouteProcessTightenPosition"].append(
            b.row("Pack_RouteProcessTightenPosition", day,
                  RouteProcessID=process_id.get("P210"), ProcessName=screw.name,
                  ProcessCode=screw.code, ProcessType=screw.process_type,
                  Description=f"拧紧点位 {index}", PointX=round(120.0 + index * 65.0, 1),
                  PointY=round(80.0 + (index % 3) * 90.0, 1), Sort=index,
                  ScrewGunNo=1 + index % 2, Program=screw_program(index),
                  TrackPoint=index, RenderType=1, LabelDirection=1)
        )
    for index, (code, name, model) in enumerate(
        (("TL-WRENCH-01", "电动拧紧枪", "Atlas PF6000"), ("TL-LASER-01", "激光焊头", "IPG YLR-2000"),
         ("TL-CAM-01", "视觉相机", "Cognex IS8402"), ("TL-SCALE-01", "称重台", "Mettler ICS4")),
        1,
    ):
        out["Pack_RouteTool"].append(
            b.row("Pack_RouteTool", day, ToolName=f"{code} {model}", ToolType=name,
                  WorkstationCode=cfg.stations[0].code,
                  WorkstationName=cfg.stations[0].name, IsAuto=1,
                  IP=f"192.168.10.{20 + index}", Port=8000 + index,
                  Description=model, Sort=index, IsEnable=1)
        )
    img_ids: dict[str, int] = {}
    for index, process in enumerate(cfg.all_processes(), start=1):
        img = b.row("Pack_RouteImageLibrary", day,
                    RouteID=route_id.get("RT-01", 0),
                    RouteProcessID=process_id.get(process.code, 0),
                    ImageURL=f"/images/process/{process.code}.png")
        img_ids[process.code] = img["ID" if "ID" in img else "Id"]
        out["Pack_RouteImageLibrary"].append(img)
        out["Pack_RouteWarningImage"].append(
            b.row("Pack_RouteWarningImage", day,
                  RouteID=route_id.get("RT-01", 0),
                  RouteProcessID=process_id.get(process.code, 0),
                  RouteImageLibraryID=img_ids[process.code],
                  Url=f"/images/warn/{process.code}_ng.png",
                  Width=800, Height=600,
                  PointX=round(120.0 + index * 8.0, 1),
                  PointY=round(90.0 + index * 6.0, 1))
        )

    # ---- 产品 / 物料 / BOM ---------------------------------------------- #
    for product in cfg.products:
        out["Factory_Product"].append(
            b.row("Factory_Product", day, ProductCode=product.code, ProductName=product.name,
                  ProductType=product.pack_type, PlcFormula="", MaterialCode=product.code,
                  BomCode=f"BOM-{product.code}", StepCode=product.route_code,
                  ParamCode=f"PARAM-{product.code}", PathCode=product.route_code)
        )
        out["Factory_BomMain"].append(
            b.row("Factory_BomMain", day, BomCode=f"BOM-{product.code}",
                  BomName=f"{product.name} BOM", Version="V1.0", IsDisable=0)
        )
        for index, material in enumerate(cfg.materials, start=1):
            qty = {
                "MAT-BOLT-001": 8, "MAT-CELL-001": product.cells_per_pack,
                "MAT-CELL-002": product.cells_per_pack, "MAT-SEAL-001": 4.2,
                "MAT-GLUE-001": 0.85,
            }.get(material.code, 1)
            out["Factory_BomItem"].append(
                b.row("Factory_BomItem", day, BomCode=f"BOM-{product.code}",
                      CodingType=1, IsNecessary=1, fmMaterialCode=material.code,
                      fmMaterialName=material.name, fmMaterialType=material.type,
                      MaterialCode=material.code, MaterialName=material.name,
                      MaterialUnit=material.unit, OperationCode="P010", Quantity=qty)
            )
        out["Factory_WorkOrderType"].append(
            b.row("Factory_WorkOrderType", day, CustomerPartNo=product.customer_part_no,
                  ProductType=product.pack_type, ProductCode=product.code,
                  OrderProductCode=product.code, OrderType="标准工单")
        )
        out["Factory_AssemblyCodeRule"].append(
            b.row("Factory_AssemblyCodeRule", day,
                  CustomerPartNo=product.customer_part_no,
                  X6=product.code, X7="yyMMdd")
        )
        out["Pack_BatteryCodeRule"].append(
            b.row("Pack_BatteryCodeRule", day, FactoryCode="SH01",
                  ProductTypeCode=product.pack_type, BatteryTypeCode=product.code,
                  CustomerSerialNo=product.customer_part_no,
                  ProjectSerialNo=product.code, InfoCode="yyMMdd",
                  BatteryType=product.pack_type)
        )
        out["Pack_BatteryNameplateRule"].append(
            b.row("Pack_BatteryNameplateRule", day, BatteryType=product.pack_type,
                  RuleVersion="V1.0", IsEnabled=1, PackCodePrefix=product.code,
                  VWCode=product.customer_part_no, PartCode=product.code,
                  DunsCode="DUNS-CN-SH-001", BGRCode="BGR01",
                  SupplierCode="HX-SH", ProjectCode=product.name,
                  BGRDate="yyMMdd", ProductDate="yyMMdd", AddInfo="额定电压 350V",
                  Separator="-", Connector="/", Separator4="+")
        )
        out["Module_OcvRecipe"].append(
            b.row("Module_OcvRecipe", day, recipe_code=f"OCV-{product.code}",
                  recipe_name=f"{product.code} OCV 判定配方", rule_group="DEFAULT",
                  voltage_upper_mv=3420, voltage_lower_base_mv=3220,
                  lower_decay_coeff=0.15, voltage_lower_min_mv=3150,
                  decay_start_day=1, decay_end_day=30, max_interval_days=14,
                  secondary_lower_mv=3180, secondary_upper_mv=3400,
                  hsd_enabled=1, hsd_time_base=7, hsd_coefficient=1.5,
                  hsd_lower_pct=-0.4, hsd_upper_pct=0.4,
                  ir_enabled=1, ir_lower_mo=0.4, ir_upper_mo=0.9,
                  enabled=1, remark="")
        )
    for material in cfg.materials:
        out["Factory_Material"].append(
            b.row("Factory_Material", day, FmMaterialCode=material.code,
                  FmMaterialName=material.name, FmMaterialType=material.type,
                  MaterialCode=material.code, MaterialName=material.name,
                  MaterialType=material.type, MaterialUnit=material.unit)
        )
    for index, (char, value) in enumerate(
        (("0", 0), ("1", 1), ("A", 10), ("Z", 42)), 1
    ):
        out["Pack_BatteryMagnificationRule"].append(
            b.row("Pack_BatteryMagnificationRule", day, Character=char, DefinedValue=value)
        )
    out["Pack_BatteryDateRule"] += [
        b.row("Pack_BatteryDateRule", day, Code="YMD", Position=1, DatePart="yyMMdd",
              ModelExpression="{\"year\":2,\"month\":2,\"day\":2}",
              ProductPN=cfg.products[0].customer_part_no),
        b.row("Pack_BatteryDateRule", day, Code="YWD", Position=2, DatePart="yywwdd",
              ModelExpression="{\"year\":2,\"week\":2,\"day\":2}",
              ProductPN=cfg.products[0].customer_part_no),
    ]

    # ---- 告警配置（与停机原因一一对应） -------------------------------- #
    for cause in cfg.causes:
        out["Pack_EquipmentAlarmConfig"].append(
            b.row("Pack_EquipmentAlarmConfig", day, AlarmCode=cause.code, AlarmName=cause.name,
                  AlarmMessage=cause.name, AlarmLevel=cause.level)
        )

    # ---- 工站参数 -------------------------------------------------------- #
    for index, station in enumerate(cfg.stations, start=1):
        out["Pack_StationParam"].append(
            b.row("Pack_StationParam", day, EquipmentCode=station.equipment[0].code,
                  StationCode=station.code, StationName=station.name, WipOrder=1,
                  WipOrderType=1, DirectWriteToEquipment=1, Customer=COMPANY,
                  ProductNo=cfg.products[0].code, ProductDesc=cfg.products[0].name,
                  Version="V1.0", OprSequenceNo=index,
                  OperationCode=station.processes[0].code,
                  OprSequenceDesc=station.processes[0].name, FirstArticleNum=1,
                  DebugNum=2, RecipeID=f"RCP-{station.code}", ModuleType=1,
                  StepID=index, StepType=1, RouteCode="RT-01")
        )
        for process in station.processes:
            for param_index, (key, pname, uom, lo, hi) in enumerate(
                param_map.get(process.code, (("cycle", "节拍", "s", 30.0, 120.0),)), start=1
            ):
                out["Pack_StationParamInfo"].append(
                    b.row("Pack_StationParamInfo", day, StationCode=station.code,
                          EquipmentCode=process.equipment, Process=process.name,
                          WipOrder=1, OprSequenceNo=param_index, OperationCode=process.code,
                          OprSequenceDesc=process.name, RecipeID=f"RCP-{station.code}",
                          StepID=index, StepType=1, ParameterCode=key,
                          ParameterType="DECIMAL", TargetValue=round((lo + hi) / 2, 3),
                          UOMCode=uom, UpperControlLimit=hi, LowerControlLimit=lo,
                          Description=f"{process.name} {pname}", UploadFlag=1, Active=1,
                          StationParamId=param_index, ProductNo=cfg.products[0].code,
                          RouteCode="RT-01", Version="V1.0")
                )

    # ---- 打印 ------------------------------------------------------------ #
    printer_codes: list[str] = []
    for index, (name, driver) in enumerate(
        (("包装线标签打印机-1", "Zebra ZT411"), ("包装线标签打印机-2", "Zebra ZT411")), 1
    ):
        code = f"PRT{index:03d}"
        printer_codes.append(code)
        out["Print_Printer"].append(
            b.row("Print_Printer", day, printer_code=code, device_key=f"USB00{index}",
                  printer_name=name, driver_name=driver, output_channel="USB",
                  address=f"USB00{index}", dpi=203, enabled=1, available=1)
        )
    for index, template in enumerate(
        ("电池包铭牌", "模组条码标签", "电芯条码标签", "返修流转单", "下线合格证"), 1
    ):
        code = f"TPL{index:03d}"
        row = b.row("Print_Template", day, application_id=1, scope_code="PACK",
                    template_code=code, template_name=template,
                    category_code="包装线", paper_size="100x60", render_channel="PRINTER",
                    current_published_version_id=0, enabled=1, standalone_enabled=1,
                    default_printer_code=printer_codes[0])
        template_id = row["id"]
        # 模板与版本互相引用：先落模板拿到 id，再用版本 id 回填「当前发布版本」。
        version = b.row("Print_TemplateVersion", day, application_id=1, template_id=template_id,
                        version_no=1, document_json=_layout_json(code, template),
                        data_source_code="pack-info",
                        data_source_version="1.0", document_schema_version="1.0",
                        content_hash=f"{index:064x}", publish_note="初始发布",
                        published_at=ctx.start, published_by=CREATOR)
        row["current_published_version_id"] = version["id"]
        out["Print_Template"].append(row)
        out["Print_TemplateVersion"].append(version)
        out["Print_TemplateDraft"].append(
            b.row("Print_TemplateDraft", day, application_id=1, template_id=template_id,
                  document_json=_layout_json(code, template),
                  data_source_code="pack-info",
                  data_source_version="1.0", document_schema_version="1.0",
                  content_hash=f"{index + 500:064x}")
        )
        out["Print_LabelAsset"].append(
            b.row("Print_LabelAsset", day, application_id=1, scope_code="PACK",
                  sha256=f"{index + 100:064x}", file_name=f"logo{index}.png",
                  content_type="image/png", byte_length=4096 + index * 128,
                  width_px=120, height_px=40,
                  content=b"\x89PNG\r\n\x1a\n" + bytes([index]) * 8)
        )
    for index, (code, name) in enumerate(
        (("pack-info", "电池包信息"), ("module-info", "模组信息"), ("cell-info", "电芯信息"),
         ("wo-info", "工单信息"), ("qc-info", "质量信息")), 1
    ):
        out["Print_DataSource"].append(
            b.row("Print_DataSource", day, application_id=1, source_code=code,
                  source_version="1.0", display_name=name, schema_json="{}",
                  sample_json="{}", rules_json="[]", enabled=1)
        )
    out["Print_MigrationHistory"] += [
        b.row("Print_MigrationHistory", day, migration_id="0001_init", applied_at=ctx.start),
        b.row("Print_MigrationHistory", day, migration_id="0002_template",
              applied_at=ctx.start + dt.timedelta(hours=1)),
    ]
    out["Module_OcvHsdRule"] += [
        b.row("Module_OcvHsdRule", day, recipe_code=f"OCV-{cfg.products[0].code}",
              season=season, day_begin=day_begin, day_begin_inclusive=1,
              day_end=day_end, day_end_inclusive=1,
              hsd_upper_pct=round(0.4 + day_end * 0.01, 3), remark=f"{season} 第{day_end}天")
        for season, day_begin, day_end in (("SPRING", 1, 7), ("SPRING", 8, 14),
                                           ("SUMMER", 1, 7), ("SUMMER", 8, 14),
                                           ("AUTUMN", 1, 7), ("WINTER", 1, 7))
    ]
    return out


def screw_program(index: int) -> str:
    """拧紧程序号：与 ``Pack_RouteProcessTightenPosition.Program`` 对应。"""
    return f"PG-SCR-{index:02d}"


def _cell_material(cell: Any) -> str:
    """电芯物料编码：宁德时代 / 亿纬锂能两家供应商各一个物料号。"""
    supplier = (getattr(cell, "supplier", "") or "").upper()
    return "MAT-CELL-001" if "CATL" in supplier or "宁德" in supplier else "MAT-CELL-002"


# --------------------------------------------------------------------------- #
# 上下文
# --------------------------------------------------------------------------- #
class RowContext:
    """行生成过程中共享的状态。"""

    def __init__(self, plan: LinePlan, builder: RowBuilder) -> None:
        self.plan = plan
        self.cfg = plan.cfg
        self.builder = builder
        self.start = day_anchor(plan.days[0])
        self.end = plan.as_of
        self.rows: dict[str, list[dict]] = {}
        self.defect_groups = {d.group: d.group for d in self.cfg.defects.values()}
        self.cause_groups = {c.group: c.group for c in self.cfg.causes}
        self.defect_groups = {k: GROUP_NAMES.get(k, k) for k in self.defect_groups}
        self.cause_groups = {k: GROUP_NAMES.get(k, k) for k in self.cause_groups}
        self.process_rows: dict[str, list[dict]] = {}

    def emit(self, table: str, rows: Iterable[dict]) -> None:
        bucket = self.rows.setdefault(table, [])
        bucket.extend(rows)

    def equipment_model(self, code: str) -> str:
        """按设备编码反查型号（``Equipment.model`` 是数字型字典码）。"""
        for station in self.cfg.stations:
            for equipment in station.equipment:
                if equipment.code == code:
                    return str(equipment.model)
        return ""


GROUP_NAMES = {
    "DEFECT_APPEARANCE": "外观",
    "DEFECT_WELD": "焊接",
    "DEFECT_GLUE": "涂胶",
    "DEFECT_TIGHTEN": "拧紧",
    "DEFECT_AIR": "气密",
    "DEFECT_ELEC": "电气",
    "DEFECT_DIM": "尺寸",
    "DEFECT_PROCESS": "过程",
    "DT_MAN": "人员",
    "DT_MAC": "设备",
    "DT_MAT": "物料",
    "DT_MET": "方法",
    "DT_ENV": "环境",
    "DT_MEA": "测量",
    "DT_PWR": "动力",
}

# --------------------------------------------------------------------------- #
# 工序事件行（工艺数据 / 测试数据 / 打印 / 追溯）
# --------------------------------------------------------------------------- #
#: 这些表虽然写在 ``process.tables`` 里，但列结构和「包装包」无关，单独生成
SPECIAL_TABLES = frozenset(
    {"Print_Job", "Print_JobReceipt", "Factory_BhTraceLog", "LOG_OperationLog"}
)

#: 测试表共用列（TestResult 走 "OK"/"NG"，服务层按 NG 文本判定不良）
TEST_TABLES = frozenset(
    {
        "Pack_TestBoxAir",
        "Pack_BoxAirFirstCheck",
        "Pack_TestCapacity",
        "Pack_TestDCR",
        "Pack_TestEOL",
        "Pack_TestProcessInsulate",
        "Pack_TestSoftFlashing",
        "Pack_TestOCV",
    }
)

#: 结果列是 int 1/2 的表
INT_RESULT_TABLES = frozenset(
    {
        "Pack_GlueData",
        "Pack_Welding",
        "Pack_WeldingTest",
        "Pack_BatteryScrew",
        "Pack_BatteryCamera",
        "Pack_AppearanceTesting",
        "Pack_PoleCleaning",
        "Pack_WaterCleaningData",
        "Pack_BlockIntoBoxData",
    }
)


def _result(step: StepRun, table: str) -> Any:
    if table in TEST_TABLES:
        return TEST_TEXT.get(step.result, "OK")
    if table in INT_RESULT_TABLES:
        return 1 if step.result == RESULT_OK else 2
    return RESULT_TEXT.get(step.result, "")


def _cycle_seconds(start: dt.datetime, end: dt.datetime | None) -> int:
    """与 SQL Server ``DATEDIFF(SECOND, start, end)`` 完全一致。

    直接 ``int((end - start).total_seconds())`` 是「先减后截」，而 DATEDIFF 是
    「先截再减」，两端小数位不同向时差 1 秒——灌库后约一半的行对不上，所以这里
    先各自抹掉微秒再相减。
    """
    if end is None:
        return 0
    delta = end.replace(microsecond=0) - start.replace(microsecond=0)
    return max(0, int(delta.total_seconds()))


def _rework_flags(ctx: RowContext, step: StepRun) -> dict[str, Any]:
    """返修/复测记录：``ReworkStatus``=1 + ``ReworkId`` 指回首次 NG 的工序记录。"""
    if step.execution_type == 0 or step.previous is None:
        return {}
    return {
        "ReworkStatus": 1,
        "ReworkId": ctx.step_ids.get(id(step.previous), 0),
        "IsRework": 1,
    }


def _detail(measured: dict[str, Any]) -> str:
    return json.dumps({k: v for k, v in measured.items() if not k.startswith("_")},
                      ensure_ascii=False, sort_keys=True)


def _event_columns(ctx: RowContext, pack: PackJourney, step: StepRun, table: str,
                   index: int, total: int, start: dt.datetime, end: dt.datetime) -> dict[str, Any]:
    """按表定制业务列；其余公共列在 :func:`_event_rows` 里统一填。"""
    measured = step.measured or {}
    cfg = ctx.cfg
    product = pack.product
    values: dict[str, Any] = {}

    if table == "Pack_BatteryScrew":
        bolt = index
        torque = float(measured.get("torque", 9.0))
        angle = float(measured.get("angle", 120.0))
        values.update(
            ScrewBoltNo=bolt, ScrewOrderNum=bolt, TightenId=f"TG-{pack.code}-{bolt:02d}",
            TorqueMin=6.0, TorqueMax=11.0, Torque=round(torque + (bolt - 4) * 0.02, 2),
            AngleMin=0.0, AngleMax=720.0, Angle=round(angle + bolt * 1.5, 1),
            ElectricMin=0.0, ElectricMax=20.0, Electric=round(torque * 0.9, 2),
            TightenPositionId=bolt, ScrewProgramNo=screw_program(((bolt - 1) % 2) + 1),
            RouteCode=product.route_code, Version="V1.0", PackageCode=pack.box_code,
            FinishTime=end,
        )
    elif table == "Pack_GlueData":
        weight = float(measured.get("glue_weight", 2.4))
        width = float(measured.get("glue_width", 12.0))
        values.update(
            Position=index, ProgramCode=product.program_no, GlueStartTime=start,
            GlueEndTime=end, TemperatureControl=round(25.0 + index * 0.1, 1),
            GelPortTemperature=round(24.0 + index * 0.2, 1),
            GlueAmountA=round(weight / 2, 3), GlueAmountB=round(weight / 2, 3),
            GlueVolume=round(weight / 1.2, 3), GlueSpeed=round(180.0 + index * 4, 1),
            GlueSpeedA=round(180.0 + index * 4, 1), GlueSpeedB=round(182.0 + index * 4, 1),
            GlueSpeedU=220.0, GlueSpeedL=150.0,
            GluePressureA=round(0.42 + index * 0.005, 3), GluePressureB=round(0.44 + index * 0.005, 3),
            GlueRatio=round(float(measured.get("glue_height", 4.2)) / width, 3),
            GlueWidth=round(width, 2), GluingPathResult=1 if step.result == RESULT_OK else 2,
            GelRuptureResult=1, LeftMargin=round(18.0 + index * 0.3, 1),
            RightMargin=round(17.5 + index * 0.3, 1), GlueSpacing=round(6.0 + index * 0.1, 2),
            TrolleyCode=pack.visits[0].trolley_code, ProcessCode=step.process.code,
            ProcessName=step.process.name, ProcessId=step.process.sort,
        )
    elif table == "Pack_Welding":
        power = float(measured.get("weld_power", 2.85))
        values.update(
            Position=index, WeldNum=index, WeldType=1, WeldOuterPower=round(power * 1000 * 0.6, 1),
            WeldInnerPower=round(power * 1000 * 0.4, 1), WeldSpeed=float(measured.get("weld_speed", 95.0)),
            WeldFreq=50.0, WeldAmp=round(power * 60, 1), WeldShieldGasFlow=round(15.0 + index * 0.2, 1),
            WeldPressure=round(0.35 + index * 0.002, 3),
            WeldDefocus=round(float(measured.get("weld_width", 1.25)) * 0.8, 2),
            WeldDefocusComp=0.0, BBFixID=f"BB-{pack.code}-{index:02d}",
            Process=step.process.name, OperateCode=step.operator_code,
        )
    elif table == "Pack_WeldingTest":
        # 焊缝宽度的 Min/Max 是配方公差（常量），不是当次实测值，所以不随测量波动；
        # 实测值本身落在 Pack_Welding / 设备曲线里。之前按「实测 ± 0.18」生成，一旦
        # 实测被 NG 扰动到 0.55，公差就跟着变成 0.37，等于假数据自相矛盾。
        values.update(
            Position=index,
            WeldWidth_Min=round(1.10 + index * 0.002, 2),
            WeldWidth_Max=round(1.42 + index * 0.002, 2),
            WeldLength_Min=round(18.0 - index * 0.1, 2), WeldLength_Max=round(18.4 + index * 0.1, 2),
            WeldSunken_Min=round(0.05 + index * 0.002, 3), WeldBulge_Max=round(0.18 + index * 0.002, 3),
            WeldOffset_Max=round(0.25 + index * 0.003, 3),
            Process=step.process.name, OperateCode=step.operator_code,
        )
    elif table == "Pack_BatteryCamera":
        values.update(
            CameraNumber=((index - 1) % 3) + 1, Position=index, ProgramNumber=product.program_no,
            ProcessId=step.process.sort, ProcessCode=step.process.code,
            ProcessName=step.process.name,
        )
    elif table == "Pack_PoleAddressing":
        values.update(
            Position=index, PoleCount=product.cells_per_pack,
            TermZDev=round(float(measured.get("offset_x", 0.0)) * 10, 3),
            MesResult=1 if step.result == RESULT_OK else 2,
            ProcessCode=step.process.code, ProcessId=step.process.sort,
            ProcessName=step.process.name, OperateCode=step.operator_code,
            TrolleyCode=pack.visits[0].trolley_code,
        )
    elif table == "Pack_PoleCleaning":
        values.update(
            Position=index, CleanDist=round(60.0 + index * 0.5, 1),
            CleanFreq=round(120.0 + index * 3, 1), CleanSpeed=round(220.0 + index * 4, 1),
            CleanPower=round(float(measured.get("clean_level", 9.4)) * 10, 1),
            DeviceNum=1, ProcessCode=step.process.code, OperateCode=step.operator_code,
            TrolleyCode=pack.visits[0].trolley_code,
        )
    elif table == "Pack_WaterCleaningData":
        values.update(
            CleanSpeed=round(float(measured.get("flow", 18.0)) * 12, 1),
            CleanDistance=round(float(measured.get("pressure", 4.2)) * 40, 1),
            CleanPosition=index, CleanResult=1 if step.result == RESULT_OK else 2,
            ProcessId=step.process.sort, ProcessCode=step.process.code,
            ProcessName=step.process.name, TrayCode=pack.visits[0].trolley_code,
        )
    elif table == "Pack_BlockIntoBoxData":
        values.update(
            MaterialCode="MAT-BOX-001", TrayCode=pack.box_code, ProdType=product.pack_type,
            BBlockStroke=round(320.0 + index, 1), BBlockForce=round(1200.0 + index * 6, 1),
            BInLenPres=round(0.42 + index * 0.002, 3), BInLen=round(1180.0 + index, 1),
            InBoxSpeed=round(85.0 + index, 1), Instructions="LOWER", CleanResult=1,
            BotFilmResult=1, ProcessId=step.process.sort, ProcessCode=step.process.code,
            ProcessName=step.process.name,
        )
    elif table == "Pack_AppearanceTesting":
        values.update(
            Width=round(float(product.weight_kg) * 0.0074, 1),
            Length=round(float(product.weight_kg) * 0.0121, 1),
            Appearance="合格" if step.result == RESULT_OK else "不良",
            Position=index, ProcessCode=step.process.code, ProcessName=step.process.name,
            ProcessId=step.process.sort, OperateCode=step.operator_code,
            TrolleyCode=pack.visits[0].trolley_code,
        )
    elif table == "Pack_BatteryWeigh":
        jitter = float(measured.get("weight", 128.6)) - 128.6
        values.update(
            Weight=round(float(product.weight_kg) + jitter, 2), ProcessId=step.process.sort,
            ProcessCode=step.process.code, ProcessName=step.process.name,
        )
    elif table in TEST_TABLES:
        values.update(_test_columns(ctx, pack, step, table, index, start, end))
    return values


def _test_columns(ctx: RowContext, pack: PackJourney, step: StepRun, table: str,
                  index: int, start: dt.datetime, end: dt.datetime) -> dict[str, Any]:
    measured = step.measured or {}
    product = pack.product
    values: dict[str, Any] = dict(
        TestDetail=_detail(measured),
        WorkOrder=pack.work_order_no,
        Process=step.process.name,
        Channel=((index - 1) % 4) + 1,
        BindStatus=1,
        OperateCode=step.operator_code,
        TaskCode=f"TK-{pack.code}-{step.process.code}-{index:02d}",
        RecipeNo=product.recipe_code,
        ProgramNo=product.program_no,
        BatteryPackType=product.pack_type,
    )
    if table == "Pack_TestCapacity":
        values["FinishTime"] = end
        values["OperateTime"] = end
        values["Verson"] = "1.0.0"
    elif table == "Pack_TestBoxAir":
        values["OperateTime"] = end
        values["Version"] = "1.0.0"
    elif table == "Pack_BoxAirFirstCheck":
        values["OperateTime"] = end
        values["Version"] = "1.0.0"
    elif table == "Pack_TestOCV":
        ocv = float(measured.get("ocv", 3.297))
        # ``Pack_TestOCV`` 没有 TestResult 列，判定只体现在 OCVResultA/B 的数值上：
        # NG 件按 0.25V 压降给一个明显偏低的值。
        shown = round(ocv, 4) if step.result == RESULT_OK else round(ocv - 0.25, 4)
        values.update(
            ModuleCode=(pack.modules[index - 1].barcode if index <= len(pack.modules) else ""),
            ModuleLocation=f"M{index:02d}",
            ProgramNumber=product.program_no,
            ProcessId=step.process.sort,
            ProcessName=step.process.name,
            IsRetest=1 if step.attempt > 1 else 0,
            TestJson=_detail(measured),
            KMax=round(-ocv * 0.02, 4), KMin=round(-ocv * 0.05, 4),
            VoltageDropMin=0.004, VoltageDropMax=0.019,
            OCVResultA=shown, OCVResultB=round(shown - 0.0035, 4),
        )
    else:
        values["Version"] = "1.0.0"
    return values


def _event_rows(ctx: RowContext) -> None:
    """工艺数据表 / 测试表：一个工序表一行（多工位按 Position 展开）。"""
    b = ctx.builder
    for pack in ctx.plan.packs:
        product = pack.product
        for visit in pack.visits:
            for step in visit.steps:
                if step.end is None:
                    continue
                for table, count in step.process.table_counts(product).items():
                    if table in SPECIAL_TABLES or count <= 0:
                        continue
                    span = (step.end - step.start).total_seconds()
                    slot = span / count
                    for index in range(1, count + 1):
                        if count == 1:
                            start, end = step.start, step.end
                        else:
                            start = step.start + dt.timedelta(seconds=slot * (index - 1))
                            end = step.start + dt.timedelta(seconds=slot * index)
                        values: dict[str, Any] = dict(
                            BatteryPackCode=pack.code,
                            StationCode=step.station_code,
                            EquipmentCode=step.equipment_code,
                            Location=step.location,
                            StartTime=start,
                            EndTime=end,
                            Result=_result(step, table),
                            OperateTime=end,
                            Process=step.process.name,
                            Remark=step.remark,
                            TrolleyCode=visit.trolley_code,
                            BatteryPackType=product.pack_type,
                            OperateCode=step.operator_code,
                            CreateTime=end,
                            ModifierName=step.operator_code,
                        )
                        values.update(
                            _event_columns(ctx, pack, step, table, index, count, start, end)
                        )
                        if table in TEST_TABLES:
                            values["TestResult"] = TEST_TEXT.get(step.result, "OK")
                            values.setdefault("WorkOrder", pack.work_order_no)
                        values.update(_rework_flags(ctx, step))
                        # 公共列在各表叫法不同（Result/TestResult、EndTime/FinishTime…），
                        # 统一在这里对齐并裁掉表里没有的列。
                        values = b.keep(table, values)
                        ctx.emit(table, [b.row(table, pack.day, **values)])


# --------------------------------------------------------------------------- #
# 生命周期 / 进出站
# --------------------------------------------------------------------------- #
def _lifecycle_rows(ctx: RowContext) -> None:
    cfg = ctx.cfg
    b = ctx.builder
    rows: list[dict] = []
    for pack in ctx.plan.packs:
        route = cfg.route(pack.product.route_code)
        route_id = ctx.route_ids.get(route.code, 0)
        for visit in pack.visits:
            visit_key = f"VIS-{pack.code}-{visit.index}"
            for step in visit.steps:
                parent_id = 0
                values = dict(
                    ExecutionId=f"EXE-{pack.code}-{visit.index}-{step.process.code}",
                    StationVisitId=visit_key,
                    BatteryPackCode=pack.code,
                    WorkOrderNo=pack.work_order_no,
                    StationCode=step.station_code,
                    EquipmentCode=step.equipment_code,
                    AGVCode=visit.agv_code,
                    TrolleyCode=visit.trolley_code,
                    Location=step.location,
                    OperatorCode=step.operator_code,
                    RouteId=route_id,
                    RouteCode=route.code,
                    RouteName=route.name,
                    RouteType=route.type,
                    RouteVersion=route.version,
                    ProcessId=step.process.sort,
                    ProcessCode=step.process.code,
                    ProcessName=step.process.name,
                    ProcessType=step.process.process_type,
                    ParentId=parent_id or 0,
                    StepLevel=step.level,
                    StepKey=step.step_key,
                    ProcessOrder=step.process.sort,
                    StepOrder=step.step_order,
                    OrderTitle=step.order_title,
                    ENOrderTitle=step.process.name_en,
                    AttemptNo=step.attempt,
                    PreviousLifeCycleId=ctx.step_ids.get(id(step.previous)) if step.previous else None,
                    ExecutionType=step.execution_type,
                    ReworkId=ctx.step_ids.get(id(step.previous), 0) if step.execution_type else 0,
                    Status=step.status,
                    Result=step.result,
                    StartTime=step.start,
                    EndTime=step.end,
                    CycleSeconds=_cycle_seconds(step.start, step.end),
                    NGCount=step.ng_count,
                    ErrorCode=step.error_code,
                    ErrorMessage=step.error_message,
                    Remark=step.remark,
                    CreateTime=step.end or step.start,
                    CreaterName=step.operator_code,
                    ModifierName=step.operator_code,
                )
                row = b.row("Pack_RouteProcessLifeCycle", pack.day, **values)
                pk = "Id" if "Id" in row else "ID"
                ctx.step_ids[id(step)] = row[pk]
                rows.append(row)
                # 工步明细：ParentId 指回工序行，下发的 sub 记录一一对应
                for child in step.sub_steps:
                    child_values = dict(values)
                    child_start = max(child.start, step.start)
                    child_end = child.end
                    if child_end is not None and step.end is not None:
                        child_end = min(child_end, step.end)
                    child_values.update(
                        ExecutionId=f"{values['ExecutionId']}-S{child.step_order}",
                        ParentId=row[pk],
                        StepLevel=LEVEL_STEP,
                        StepKey=child.step_key,
                        StepOrder=child.step_order,
                        OrderTitle=child.order_title,
                        StartTime=child_start,
                        EndTime=child_end,
                        CycleSeconds=_cycle_seconds(child_start, child_end),
                        NGCount=child.ng_count,
                        ErrorCode=child.error_code,
                        ErrorMessage=child.error_message,
                        Remark=child.remark,
                        CreateTime=child_end or child_start,
                    )
                    child_row = b.row("Pack_RouteProcessLifeCycle", pack.day, **child_values)
                    ctx.step_ids[id(child)] = child_row[pk]
                    rows.append(child_row)
    ctx.emit("Pack_RouteProcessLifeCycle", rows)


def _cross_rows(ctx: RowContext) -> None:
    b = ctx.builder
    rows: list[dict] = []
    for pack in ctx.plan.packs:
        for visit in pack.visits:
            base = dict(
                BatteryPackCode=pack.code,
                StationCode=visit.station.code,
                EquipmentCode=visit.station.equipment[0].code,
                TrolleyCode=visit.trolley_code,
                AGVCode=visit.agv_code,
                Location=visit.station.code,
                MessageGuid=f"GUID-{pack.code}-{visit.index}",
            )
            rows.append(
                b.row(
                    "Pack_StationCrossInfo", pack.day, Type=1, InBoundTime=visit.in_at,
                    OutBoundTime=None, InBoundResult=1, OutBoundResult=None,
                    MessageJson=json.dumps({"event": "in", "pack": pack.code}, ensure_ascii=False),
                    CreateTime=visit.in_at,
                    **base,
                )
            )
            if visit.out_at is None:
                continue
            rows.append(
                b.row(
                    "Pack_StationCrossInfo", pack.day, Type=2, InBoundTime=visit.in_at,
                    OutBoundTime=visit.out_at, InBoundResult=1, OutBoundResult=1,
                    MessageJson=json.dumps({"event": "in", "pack": pack.code}, ensure_ascii=False),
                    OutMessageJson=json.dumps({"event": "out", "pack": pack.code}, ensure_ascii=False),
                    CreateTime=visit.out_at, **base,
                )
            )
    ctx.emit("Pack_StationCrossInfo", rows)


# --------------------------------------------------------------------------- #
# 电池包主表 / 工单 / 打印 / 追溯 / 推送日志
# --------------------------------------------------------------------------- #
def _pack_rows(ctx: RowContext) -> None:
    b = ctx.builder
    pack_rows: list[dict] = []
    work_orders: list[dict] = []
    trace: list[dict] = []
    jobs: list[dict] = []
    receipts: list[dict] = []
    push: list[dict] = []
    operation: list[dict] = []

    for pack in ctx.plan.packs:
        product = pack.product
        last_visit = pack.visits[-1] if pack.visits else None
        if pack.pack_status == PACK_FINISHED:
            area, station_code = "成品库", ""
        elif pack.pack_status == PACK_SCRAPPED:
            area, station_code = "报废区", (last_visit.station.code if last_visit else "")
        elif pack.repair_area:
            area, station_code = "返修区", (last_visit.station.code if last_visit else "")
        else:
            area, station_code = PACK_AREA[PACK_IN_PROGRESS], (
                last_visit.station.code if last_visit else ""
            )
        pack_rows.append(
            b.row(
                "Pack_BatteryPackInfo", pack.day,
                BatteryPackCode=pack.code,
                PackStatus=pack.pack_status,
                StartTime=pack.visits[0].in_at if pack.visits else pack.release_at,
                EndTime=pack.end_at if pack.pack_status in (PACK_FINISHED, PACK_SCRAPPED) else None,
                RepairTime=pack.end_at if pack.pack_status == PACK_REWORKING else None,
                BatteryPackType=product.pack_type,
                ProductType=product.code,
                WorkOrderCode=pack.work_order_no,
                Process=(last_visit.station.processes[-1].name if last_visit else ""),
                TrolleyCode=(last_visit.trolley_code if last_visit else ""),
                AGVCode=(last_visit.agv_code if last_visit else ""),
                RecipeCode=pack.recipe,
                Remark=PACK_STATUS_TEXT[pack.pack_status],
                ReworkPosition=area if pack.repair_area else "",
                PrintCodeSN=pack.label_code,
                NowPosition=area,
                CurrentStationCode=station_code,
                OprSequenceNo=len(pack.visits),
                IsUnbind=0,
                IslastOrder=1,
                DataMatrixCode=pack.label_code,
                DmcCode=pack.label_code,
                SerialNo=pack.serial_no,
                Date=pack.day,
                CreateTime=pack.release_at,
            )
        )

        # 追溯推送：下线/报废时上抛厂级 MES
        if pack.pack_status in (PACK_FINISHED, PACK_SCRAPPED) and pack.end_at:
            trace.append(
                b.row(
                    "Factory_BhTraceLog", pack.day,
                    PackCode=pack.code,
                    PushUrl="http://mes.factory.local/api/bh/trace",
                    Payload=json.dumps(
                        {"pack": pack.code, "status": pack.pack_status,
                         "product": product.code, "end": pack.end_at.isoformat()},
                        ensure_ascii=False,
                    ),
                    Response='{"code":0,"message":"success"}',
                    IsSuccess=1, PushCount=1, PushTime=pack.end_at,
                    PushType="PACK_OUT", CreateTime=pack.end_at,
                )
            )
            push.append(
                b.row(
                    "LOG_ProcessReportPushLog", pack.day,
                    SourceEventId=f"EXE-{pack.code}-REPORT",
                    WorkOrderCode=pack.work_order_no,
                    ProcessCode=last_visit.station.processes[-1].code if last_visit else "",
                    ProcessName=last_visit.station.processes[-1].name if last_visit else "",
                    ProductSn=pack.serial_no,
                    ProductLabelCode=pack.label_code,
                    RequestBody=json.dumps(
                        {"workOrder": pack.work_order_no, "sn": pack.serial_no},
                        ensure_ascii=False,
                    ),
                    ResponseBody='{"code":0}',
                    PushStatus=1, ResponseCode="200", ErrorMessage="",
                    RetryCount=0, FirstPushTime=pack.end_at, LastPushTime=pack.end_at,
                    CreateTime=pack.end_at,
                )
            )

        # 打印任务（P370 打印工序）
        print_step = next(
            (s for s in pack.top_steps if s.process.code == "P370" and s.end is not None), None
        )
        if print_step is not None:
            job = b.row(
                "Print_Job", pack.day,
                idempotency_key=f"PRINT-{pack.code}",
                scope_code="PACK",
                scenario_code="PACK_LABEL",
                workstation_code=print_step.station_code,
                template_id=1,
                template_version_id=1,
                object_reference_json=json.dumps({"pack": pack.code}, ensure_ascii=False),
                render_mode="SERVER",
                document_json="{}",
                data_json=json.dumps({"barcode": pack.label_code, "sn": pack.serial_no},
                                     ensure_ascii=False),
                payload="ZPL",
                assets_json="[]",
                printer_id=1,
                printer_device_key="USB001",
                copies=1,
                checksum="",
                trace_id=pack.code,
                status="DONE",
                dispatch_attempts=1,
                created_at=print_step.end,
                updated_at=print_step.end,
            )
            jobs.append(job)
            for status, offset in (("STARTED", 0.2), ("DONE", 1.0)):
                receipts.append(
                    b.row(
                        "Print_JobReceipt", pack.day,
                        job_id=job.get("id"),
                        status=status,
                        occurred_at=print_step.start + dt.timedelta(seconds=offset * 5),
                        received_at=print_step.start + dt.timedelta(seconds=offset * 5 + 1),
                        error_code=None,
                        error_message=None,
                        created_at=print_step.start + dt.timedelta(seconds=offset * 5),
                        updated_at=print_step.start + dt.timedelta(seconds=offset * 5),
                    )
                )

        # 操作日志：NG / 报废 / 返修 / 转返修区
        for step in pack.top_steps:
            if step.result not in (RESULT_NG,) and "返修" not in (step.remark or ""):
                continue
            if step.end is None:
                continue
            operation.append(
                b.row(
                    "LOG_OperationLog", pack.day,
                    LogType="QUALITY" if step.result == RESULT_NG else "REWORK",
                    Message=f"{step.process.name} {step.error_code or step.remark}",
                    EnglishMessage=f"{step.process.name_en} {step.error_code or ''}".strip(),
                    BatteryPackCode=pack.code,
                    StationCode=step.station_code,
                    EquipmentCode=step.equipment_code,
                    Location=step.location,
                    CreateTime=step.end, CreaterName=step.operator_code,
                )
            )

    ctx.emit("Pack_BatteryPackInfo", pack_rows)
    ctx.emit("Factory_BhTraceLog", trace)
    ctx.emit("LOG_ProcessReportPushLog", push)
    ctx.emit("Print_Job", jobs)
    ctx.emit("Print_JobReceipt", receipts)
    ctx.emit("LOG_OperationLog", operation)

    # 工单：一天一张
    for day_plan in ctx.plan.day_plans:
        anchor = day_anchor(day_plan.day)
        status = 3 if day_plan.produced_qty >= day_plan.required_qty > 0 else 2
        work_orders.append(
            b.row(
                "Factory_WorkOrder", day_plan.day,
                OrderCode=day_plan.work_order_no,
                WorkOrderCode=day_plan.work_order_no,
                ClientName="上海汽车",
                CustomerPartNo=ctx.cfg.products[0].customer_part_no,
                PlanStart=anchor,
                PlanEnd=anchor + dt.timedelta(days=1),
                Planner="李建国",
                Remark=day_plan.kind,
                RequiredQty=day_plan.required_qty,
                ProducedQty=day_plan.produced_qty,
                Segment="PACK",
                OrderStatus=status,
                OrderType="标准工单",
                CreateTime=anchor - dt.timedelta(hours=8),
            )
        )
        ctx.emit(
            "LOG_WorkOrderReceiveLog",
            [
                b.row(
                    "LOG_WorkOrderReceiveLog", day_plan.day,
                    InterfaceType="WORK_ORDER",
                    RequestBody=json.dumps({"order": day_plan.work_order_no,
                                            "qty": day_plan.required_qty}, ensure_ascii=False),
                    ResponseBody='{"code":0}',
                    HandleStatus=1, TotalCount=day_plan.required_qty,
                    SuccessCount=day_plan.required_qty, FailCount=0, Message="",
                    CreateTime=anchor - dt.timedelta(hours=8),
                )
            ],
        )
        ctx.emit(
            "mes_upload_log_mes_log",
            [
                b.row(
                    "mes_upload_log_mes_log", day_plan.day,
                    ts=anchor + dt.timedelta(hours=6),
                    task="CELL_INCOMING_UPLOAD",
                    step=f"BATCH-{day_plan.day:%Y%m%d}",
                    ok=1, http=200, msg="",
                )
            ],
        )
        ctx.emit(
            "Factory_CodeSeq",
            [
                b.row(
                    "Factory_CodeSeq", day_plan.day,
                    SeqDate=day_plan.day, CurrentSeq=day_plan.released,
                    LineCode=ctx.cfg.meta.get("line_code", ""),
                    CreateTime=anchor,
                )
            ],
        )
        ctx.emit(
            "Module_MesCellFetchLog",
            [
                b.row(
                    "Module_MesCellFetchLog", day_plan.day,
                    cell_barcode="",
                    mes_url="http://mes.local/api/cell/incoming",
                    request_content=json.dumps({"date": str(day_plan.day)}, ensure_ascii=False),
                    response_content='{"code":0}',
                    is_success=1, upsert_type="BATCH", incoming_id=0, elapsed_ms=320,
                    fetch_time=anchor, error_message="",
                )
            ],
        )
        ctx.emit(
            "Module_MesUploadLog",
            [
                b.row(
                    "Module_MesUploadLog", day_plan.day,
                    cell_barcode="",
                    mes_url="http://mes.local/api/cell/upload",
                    request_content=json.dumps({"count": day_plan.released}, ensure_ascii=False),
                    response_content='{"code":0}',
                    is_success=1, error_message="",
                )
            ],
        )
    ctx.emit("Factory_WorkOrder", work_orders)


def _module_rows(ctx: RowContext) -> None:
    b = ctx.builder
    modules: list[dict] = []
    materials: list[dict] = []
    cells: list[dict] = []
    ocv: list[dict] = []
    transit: list[dict] = []
    process_data: list[dict] = []
    serial: list[dict] = []
    first_check: list[dict] = []
    ocv_first: list[dict] = []
    scale = ctx.cell_scale

    for pack in ctx.plan.packs:
        for module in pack.modules:
            modules.append(
                b.row(
                    "Module_ModuleInfo", pack.day,
                    ModuleBarcode=module.barcode,
                    ModuleType=pack.product.module_type,
                    WorkOrderNo=pack.work_order_no,
                    WorkOrderProductType=pack.product.pack_type,
                    IsLastOfWorkOrder=1,
                    CreateTime=pack.release_at,
                )
            )
            for position, cell in enumerate(module.cells, start=1):
                if scale < 1.0 and (position + pack.seq) % max(1, int(round(1 / scale))):
                    continue
                cells.append(
                    b.row(
                        "Module_CellIncomingData", pack.day,
                        cell_barcode=cell.barcode,
                        upload_batch_no=f"UP-{pack.day:%Y%m%d}",
                        box_no=f"BOX-CELL-{cell.lot_no}",
                        ship_voltage=round(cell.ocv, 4),
                        ocv_test_time=pack.release_at - dt.timedelta(days=3),
                        ocv_test_result="OK" if cell.grade == "A" else "NG",
                        shoulder_height=round(91.2 + (position % 5) * 0.05, 2),
                        total_height=round(124.8 + (position % 7) * 0.06, 2),
                        width=round(173.9 + (position % 3) * 0.04, 2),
                        thickness=round(71.6 + (position % 4) * 0.03, 2),
                        weight=round(cell.weight, 1),
                        acr_resistance=round(cell.ir, 3),
                        insulation_leakage_current=round(0.35 + (position % 6) * 0.02, 3),
                        capacity_mah=round(cell.capacity * 1000, 1),
                        k_value=round(-0.012 + (position % 5) * 0.001, 4),
                        upload_seq=position,
                        customer_name=COMPANY,
                        material_name="磷酸铁锂电芯",
                        material_code=_cell_material(cell),
                        import_by=CREATOR,
                        import_time=pack.release_at - dt.timedelta(days=2),
                        final_judge_status="OK" if cell.grade == "A" else "NG",
                        work_order_no=pack.work_order_no,
                        work_order_product_type=pack.product.pack_type,
                        is_last_of_work_order=1,
                        CreateTime=pack.release_at - dt.timedelta(days=2),
                    )
                )
                ocv.append(
                    b.row(
                        "Module_CellOcvTestData", pack.day,
                        cell_barcode=cell.barcode,
                        voltage=round(cell.ocv, 4),
                        primary_voltage_range="3.25-3.35",
                        secondary_voltage_range="3.20-3.40",
                        voltage_result="OK" if cell.ocv >= 3.27 else "NG",
                        internal_resistance=round(cell.ir, 3),
                        internal_resistance_range="0.4-0.9",
                        internal_resistance_result="OK" if cell.ir <= 0.9 else "NG",
                        v=round(cell.ocv, 4),
                        d=round(0.004 + (position % 5) * 0.001, 4),
                        hsd=round(-0.02 + (position % 7) * 0.003, 4),
                        hsd_range="-0.4~0.4",
                        hsd_result="OK",
                        final_judge_result="OK" if cell.grade == "A" else "NG",
                        calc_time=pack.release_at - dt.timedelta(days=2, hours=3),
                        process_code="M050",
                        equipment_code="EQ-M-OCV",
                        recipe_code=f"OCV-{pack.product.code}",
                        voltage_ng_reason="" if cell.grade == "A" else "电压偏低",
                        CreateTime=pack.release_at - dt.timedelta(days=2, hours=3),
                    )
                )
            # 模组物料绑定：电芯 + 辅料（抽 30% 模组保留明细以控制体量）
            if (pack.seq + module.index) % 10 < 3:
                for position, cell in enumerate(module.cells, start=1):
                    materials.append(
                        b.row(
                            "Module_ModuleMaterial", pack.day,
                            ModuleBarcode=module.barcode,
                            MaterialType="CELL",
                            MaterialBarcode=cell.barcode,
                            MaterialCode=_cell_material(cell),
                            MaterialName="磷酸铁锂电芯",
                            LotNo=cell.lot_no,
                            CellPosition=position,
                            Quantity=1,
                            ProcessCode="P010",
                            EquipmentCode="EQ001",
                            WorkOrderNo=pack.work_order_no,
                            BindTime=pack.release_at + dt.timedelta(minutes=5 + position),
                            CreateTime=pack.release_at + dt.timedelta(minutes=5 + position),
                        )
                    )
            for process_code in ("P010", "P130", "P350"):
                moment = pack.release_at + dt.timedelta(minutes=10 + module.index * 3)
                transit.append(
                    b.row(
                        "Module_TransitRecord", pack.day,
                        BarcodeType="MODULE",
                        MaterialBarcode=module.barcode,
                        ProcessCode=process_code,
                        ProcessName=ctx.cfg.process(process_code).name,
                        EquipmentCode=ctx.cfg.process(process_code).equipment,
                        TransitType=1,
                        TransitTime=moment,
                        IsSuccess=1, ErrorCode="", ErrorMessage="",
                        CreateTime=moment,
                    )
                )
            if module.index == 1:
                for key, value in (("weight", module.weight), ("voltage", module.voltage),
                                   ("ocv", module.ocv), ("ir", module.ir)):
                    process_data.append(
                        b.row(
                            "Module_ProcessDataCollection", pack.day,
                            BarcodeType="MODULE",
                            Barcode=module.barcode,
                            ProcessCode="P010",
                            ProcessName="模组上料",
                            EquipmentCode=module.equipment_code if hasattr(module, "equipment_code") else "",
                            ParamCode=key,
                            ParamName=key,
                            ParamValue=round(float(value), 4),
                            Unit="",
                            LowerLimit=0.0, UpperLimit=0.0, JudgeResult=1, LocationNum=1,
                            CreateTime=pack.release_at + dt.timedelta(minutes=8),
                        )
                    )

    # 日流水号
    by_day: dict[dt.date, list[PackJourney]] = {}
    for pack in ctx.plan.packs:
        by_day.setdefault(pack.day, []).append(pack)
    for day, packs in sorted(by_day.items()):
        anchor = day_anchor(day)
        serial.append(
            b.row("Module_BarcodeSerial", day,
                  SerialKey=f"MODULE:{ctx.cfg.meta.get('line_code', '')}:{day:%Y%m%d}",
                  SerialDate=day.strftime("%Y%m%d"),
                  CurrentSerial=sum(len(p.modules) for p in packs),
                  CreateTime=anchor)
        )
        for station in ctx.cfg.stations:
            first = next((p for p in packs if p.visits), None)
            first_check.append(
                b.row("Module_FirstCheckBarcode", day,
                      Barcode=(first.modules[0].barcode if first else ""),
                      TrolleyCode=(first.visits[0].trolley_code if first else ""),
                      ProductType=(first.product.pack_type if first else ""),
                      StationCode=station.code, WorkStationName=station.name,
                      CreateTime=anchor + dt.timedelta(hours=1))
            )
        ocv_first.append(
            b.row("Module_OcvFirstCheck", day,
                  cell_barcode=(packs[0].modules[0].barcode if packs[0].modules else ""),
                  internal_resistance=round(0.62, 4), process_code="P350",
                  equipment_code="EQ-M-OCV",
                  CreateTime=anchor + dt.timedelta(minutes=30))
        )

    ctx.emit("Module_ModuleInfo", modules)
    ctx.emit("Module_ModuleMaterial", materials)
    ctx.emit("Module_CellIncomingData", cells)
    ctx.emit("Module_CellOcvTestData", ocv)
    ctx.emit("Module_TransitRecord", transit)
    ctx.emit("Module_ProcessDataCollection", process_data)
    ctx.emit("Module_BarcodeSerial", serial)
    ctx.emit("Module_FirstCheckBarcode", first_check)
    ctx.emit("Module_OcvFirstCheck", ocv_first)


def _material_rows(ctx: RowContext) -> None:
    b = ctx.builder
    binding: list[dict] = []
    batches: dict[tuple[str, dt.date], dict[str, Any]] = {}
    for pack in ctx.plan.packs:
        first_visit = pack.visits[0] if pack.visits else None
        for index, material in enumerate(ctx.cfg.materials, start=1):
            lot = pack.lots.get(material.code, "")
            quantity = {
                "MAT-BOLT-001": 8,
                "MAT-CELL-001": pack.product.cells_per_pack,
                "MAT-CELL-002": pack.product.cells_per_pack,
                "MAT-SEAL-001": 4.2,
                "MAT-GLUE-001": 0.85,
            }.get(material.code, 1)
            binding.append(
                b.row(
                    "Pack_BatteryMaterial", pack.day,
                    BatteryPackCode=pack.code,
                    MaterialName=material.name,
                    MaterialType=material.type,
                    LotNo=lot,
                    MaterialNum=f"{lot}-{pack.seq:04d}",
                    MaterialSerialNo=f"{lot}-{pack.seq:04d}",
                    MaterialId=material.code,
                    Quantity=quantity,
                    ConsumeNum=quantity,
                    StationCode=(first_visit.station.code if first_visit else ""),
                    EquipmentCode=(first_visit.station.equipment[0].code if first_visit else ""),
                    Location=(first_visit.station.code if first_visit else ""),
                    Process="上料",
                    ProcessId=1,
                    ProductNo=pack.product.code,
                    IsUpload=1, IsOutLine=0,
                    ModuleAge=2,
                    Sequnce=index,
                    FinishTime=pack.release_at + dt.timedelta(minutes=index * 2),
                    PackageCode=pack.box_code,
                    CreateTime=pack.release_at + dt.timedelta(minutes=index * 2),
                )
            )
            key = (material.code, pack.day)
            entry = batches.setdefault(
                key,
                {
                    "EquipmentCode": (first_visit.station.equipment[0].code if first_visit else ""),
                    "MaterialName": material.name,
                    "LotNo": lot,
                    "LotCount": 0,
                    "Quantity": 0.0,
                    "Unit": material.unit,
                    "StationCode": (first_visit.station.code if first_visit else ""),
                    "MaterialId": material.code,
                    "ProductNo": pack.product.code,
                    "ConsumeNum": 0.0,
                    "Location": "线边库",
                    "MaterialStepId": index,
                },
            )
            entry["LotCount"] += 1
            entry["Quantity"] += quantity
            entry["ConsumeNum"] += quantity
    for (code, day), entry in sorted(batches.items(), key=lambda kv: (kv[0][1], kv[0][0])):
        anchor = day_anchor(day)
        ctx.emit(
            "Pack_BatteryMaterialBatch",
            [
                b.row(
                    "Pack_BatteryMaterialBatch", day,
                    DownQuantity=entry["Quantity"],
                    IsDown=1, IsRunout=0, IsOutLine=0, IsForced=0,
                    ExpiredDate=anchor + dt.timedelta(days=180),
                    CreateTime=anchor,
                    **entry,
                )
            ],
        )
    ctx.emit("Pack_BatteryMaterial", binding)


def _equipment_rows(ctx: RowContext) -> None:
    b = ctx.builder
    status: list[dict] = []
    alarm: list[dict] = []
    cfg = ctx.cfg

    # 每台设备每 6 小时一条状态快照（运行 / 待机）
    for day in ctx.plan.days:
        anchor = day_anchor(day)
        for station in cfg.stations:
            for equipment in station.equipment:
                for hour in (0, 6, 12, 18):
                    moment = anchor + dt.timedelta(hours=hour)
                    if moment > ctx.end:
                        continue
                    status.append(
                        b.row(
                            "Pack_EquipmentStatus", day,
                            EquipmentCode=equipment.code,
                            EquipmentStatus=equipment.code,
                            EquipmentModel=str(equipment.model),
                            IsOutLine=0,
                            WorkStationName=station.name,
                            IsMesControl=1 if equipment.mes_control else 0,
                            StationCode=station.code,
                            Sort=station.processes[0].sort,
                            OnlineMode=1,
                            IsArea=0,
                            IsAuto=1 if equipment.auto else 0,
                            Location=station.code,
                            IsCheck=1,
                            IsOutCheck=1,
                            CreateTime=moment,
                        )
                    )

    for stop in ctx.plan.stops:
        delay = dt.timedelta(seconds=int(stop.start.timestamp()) % 60)
        alarm.append(
            b.row(
                "Pack_EquipmentAlarmLog", stop.day,
                ZoneCode=stop.station_code,
                AlarmName=stop.cause.name,
                AlarmCode=stop.cause.code,
                AlarmMessage=f"{stop.cause.name}（{stop.cause.owner}）",
                AlarmLevel=ALARM_LEVEL.get(stop.cause.level, "提示"),
                EquipmentCode=stop.equipment_code,
                StartTime=stop.start,
                EndTime=stop.end,
                Status=1,
                CreateTime=stop.start + delay,
            )
        )
        status.append(
            b.row(
                "Pack_EquipmentStatus", stop.day,
                EquipmentCode=stop.equipment_code,
                # 服务层约定：EquipmentStatus 存的就是设备编码（历史数据即如此）
                EquipmentStatus=stop.equipment_code,
                EquipmentModel=ctx.equipment_model(stop.equipment_code),
                IsOutLine=0,
                WorkStationName=ctx.cfg.station(stop.station_code).name,
                IsMesControl=1,
                StationCode=stop.station_code,
                Sort=1, OnlineMode=0, IsArea=0, IsAuto=0,
                Location=stop.station_code, IsCheck=1, IsOutCheck=1,
                CreateTime=stop.start,
            )
        )
    ctx.emit("Pack_EquipmentStatus", status)
    ctx.emit("Pack_EquipmentAlarmLog", alarm)


def _call_rows(ctx: RowContext) -> None:
    b = ctx.builder
    buttons: list[dict] = []
    transport: list[dict] = []
    for call in ctx.plan.calls:
        buttons.append(
            b.row(
                "Pack_ButtonCallRecord", call.call_at.date(),
                ButtonType=call.call_type,
                CallType=call.call_type,
                ButtonTimes=1,
                StationCode=call.station_code,
                ButtonId=f"{call.station_code}-{call.call_type}",
                CreateTime=call.call_at,
                CreaterName=call.operator_code,
            )
        )
    for pack in ctx.plan.packs:
        for visit in pack.visits:
            if visit.in_at is None:
                continue
            transport.append(
                b.row(
                    "LOG_TransportRequestPushLog", pack.day,
                    RequestId=f"REQ-{pack.code}-{visit.station.code}",
                    Location=visit.station.code,
                    TaskType=1,
                    PickAgvCode=visit.agv_code,
                    RobotTaskCode=f"RT-{pack.code}-{visit.station.code}",
                    RequestBody=json.dumps(
                        {"agv": visit.agv_code, "pack": pack.code, "station": visit.station.code},
                        ensure_ascii=False,
                    ),
                    ResponseBody='{"code":0}',
                    PushStatus=1,
                    ResponseCode="0",
                    ErrorMessage="",
                    RetryCount=0,
                    FirstPushTime=visit.in_at - dt.timedelta(seconds=60),
                    LastPushTime=visit.in_at - dt.timedelta(seconds=60),
                    CreateTime=visit.in_at - dt.timedelta(seconds=60),
                )
            )
    ctx.emit("Pack_ButtonCallRecord", buttons)
    ctx.emit("LOG_TransportRequestPushLog", transport)


def _log_rows(ctx: RowContext) -> None:
    b = ctx.builder
    rows: list[dict] = []
    for pack in ctx.plan.packs:
        for visit in pack.visits:
            rows.append(
                b.row(
                    "LOG_StationCrossPushLog", pack.day,
                    Direction=1,
                    BatteryPackCode=pack.code,
                    EquipmentCode=visit.station.equipment[0].code,
                    StationCode=visit.station.code,
                    Location=visit.station.code,
                    RequestBody=json.dumps({"pack": pack.code, "in": visit.in_at.isoformat()},
                                           ensure_ascii=False),
                    ResponseBody='{"code":0}',
                    PushStatus=1,
                    ErrorMessage="",
                    RequestTime=visit.in_at,
                    CreateTime=visit.in_at,
                )
            )
            if visit.out_at is not None:
                rows.append(
                    b.row(
                        "LOG_StationCrossPushLog", pack.day,
                        Direction=2,
                        BatteryPackCode=pack.code,
                        EquipmentCode=visit.station.equipment[0].code,
                        StationCode=visit.station.code,
                        Location=visit.station.code,
                        RequestBody=json.dumps({"pack": pack.code, "out": visit.out_at.isoformat()},
                                               ensure_ascii=False),
                        ResponseBody='{"code":0}',
                        PushStatus=1,
                        ErrorMessage="",
                        RequestTime=visit.out_at,
                        CreateTime=visit.out_at,
                    )
                )
    ctx.emit("LOG_StationCrossPushLog", rows)


def _static_rows(ctx: RowContext) -> None:
    """表单配置 / 上传文件等零散主数据，保证每张表都有数据。"""
    b = ctx.builder
    day = ctx.plan.days[0]
    forms = (
        ("PACK_INFO", "电池包信息表单"), ("TEST_RESULT", "测试结果表单"),
        ("REWORK", "返修表单"), ("MATERIAL", "物料绑定表单"),
        ("EQUIPMENT", "设备点检表单"), ("QUALITY", "质量异常表单"),
    )
    for index, (code, name) in enumerate(forms, start=1):
        ctx.emit(
            "Basic_CustomFormConfig",
            [
                b.row("Basic_CustomFormConfig", day, FormCode=code, UserId=0,
                      FormColumnJson=json.dumps(
                          [
                              {"name": "Remark", "label": "备注", "type": "string",
                               "width": 240, "visible": True, "required": False},
                              {"name": "Result", "label": "结果", "type": "enum",
                               "width": 120, "visible": True, "required": True},
                          ],
                          ensure_ascii=False,
                      ),
                      Attr1=name, Attr2="", Attr3="", Attr4="",
                      CreateTime=ctx.start),
            ],
        )
    files = (
        ("WI-PACK-001.pdf", "电池包装配作业指导书"),
        ("WI-TEST-002.pdf", "EOL 测试作业指导书"),
        ("SOP-WELD-003.pdf", "激光焊操作规程"),
        ("FORM-REWORK-004.xlsx", "返修流转单模板"),
        ("DRAW-BOX-005.pdf", "箱体图纸"),
    )
    for index, (name, title) in enumerate(files, start=1):
        ctx.emit(
            "Basic_UploadFileInfo",
            [
                b.row("Basic_UploadFileInfo", day, FileName=name,
                      FilePath=f"/upload/doc/{name}", FileTypeId=1,
                      KeyId=f"DOC-{index:03d}", Remark=title, CreateTime=ctx.start),
            ],
        )


# --------------------------------------------------------------------------- #
# 入口
# --------------------------------------------------------------------------- #
def build_rows(
    plan: LinePlan,
    tables: Any,
    *,
    cell_scale: float = 1.0,
    report: dict[str, Any] | None = None,
) -> dict[str, list[dict]]:
    """把排产计划铺成 ``{表名: [行, ...]}``。

    ``tables`` 可以是 ``parse_dictionary()`` 返回的 ``list[Table]``，也可以是
    ``{表名: Table}``；列名一律以它为准。``cell_scale`` < 1 时按比例抽样电芯明细。
    """
    if not isinstance(tables, dict):
        tables = {table.name: table for table in tables}
    ids = IdAllocator(tables)
    builder = RowBuilder(tables, ids, plan.as_of)
    ctx = RowContext(plan, builder)
    ctx.cell_scale = max(0.0, min(1.0, cell_scale))
    ctx.step_ids = {}
    ctx.parent_ids = {}
    ctx.route_ids = {}

    _static_rows(ctx)
    ctx.emit("Basic_DataDictionary", _dictionary_rows(ctx))
    for table, rows in _sys_rows(ctx).items():
        ctx.emit(table, rows)
    for table, rows in _master_rows(ctx).items():
        ctx.emit(table, rows)
    for row in ctx.rows.get("Pack_Route", []):
        ctx.route_ids[row.get("RouteCode", "")] = row.get("ID") or row.get("Id")

    _lifecycle_rows(ctx)
    _cross_rows(ctx)
    _pack_rows(ctx)
    _event_rows(ctx)
    _module_rows(ctx)
    _material_rows(ctx)
    _equipment_rows(ctx)
    _call_rows(ctx)
    _log_rows(ctx)

    # 补齐缺失表：没有任何行的表也要留一条基线记录，避免看板出现空表
    for name, table in tables.items():
        if ctx.rows.get(name):
            continue
        pk = next((c.name for c in table.columns if c.primary_key), None)
        row = builder.row(name, plan.days[0])
        if pk:
            row[pk] = ids.next(name, plan.days[0])
        ctx.rows[name] = [row]
    if report is not None:
        report.clear()
        report["unknown_columns"] = {
            table: sorted(keys) for table, keys in builder.unknown_columns.items()
        }
    return ctx.rows

