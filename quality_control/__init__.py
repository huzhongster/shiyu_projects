# -*- coding: utf-8 -*-
"""质量层（SPC / Cp-Cpk / CMK）—— deepagent_plc 同构迁移。

分层
----
```text
routes/quality_routes.py       HTTP 契约（14 个端点）
  └─ quality_control/*.py      计算与持久化
       ├─ core/samples.py      取样本（**唯一**口径：_spc.load）
       ├─ core/ts_source.py    取原始读数（不做统计）
       ├─ skills/_shared/cc_specs.py   规范限（**唯一**可写来源 conf/cc_spec_limits.json）
       └─ skills/cc-spc/scripts/_spc.py  Cp/Cpk、控制图、判异（**唯一**口径）
```

铁律
----
1. **不在本包内重新实现统计口径**。Cp/Cpk/控制限/判异一律来自 ``_spc``；
   :mod:`quality_control.stat_utils` 只是把 ``_spc`` 与 ``cc_stats`` 的纯函数
   按源项目（deepagent_plc）的函数名重新导出，供旧调用方无缝迁移。
2. **样本必须走 ``spc`` 口径**（冻结裁剪 + 长读数剔除 + 重复压并）。
   直接拿原始读数算 Cpk 会把停机累计值算进过程波动，得到毫无意义的 σ。
3. **没有规范限不算 Cp/Cpk**。返回 ``cpk=None`` + ``status="spec_missing"``，
   并附实测反推的参考限（明确标注「不是规范限」）。
4. **规范限只写 ``conf/cc_spec_limits.json``**，``dict/`` 下的字典只读。

模块
----
* :mod:`quality_control.stat_utils`        —— 纯函数统计工具（兼容层 + 分布辅助）
* :mod:`quality_control.spc_tier_rules`    —— 黄灯/红灯两级业务预警（规则 9–12）
* :mod:`quality_control.spc_rule_engine`   —— Western Electric 判异（规则 1–8）
* :mod:`quality_control.spc_calculator`    —— 控制限计算与图表数据
* :mod:`quality_control.capability_calculator` —— CPK / CMK 计算引擎
* :mod:`quality_control.quality_repo`      —— MySQL DAO（cc_capability_index / cc_spc_limits）
"""

from __future__ import annotations

from typing import Any

__version__ = "1.0.0"

__all__ = ["spc", "LEVEL_LABELS"]


def spc() -> Any:
    """返回技能层 ``_spc`` 模块（延迟导入，避免 qc 包导入即触发路径处理）。"""
    from core.samples import spc_module

    return spc_module()


#: 能力等级 → 中文标签（与 ``_spc`` 的「充足/临界/不足」并存，见 stat_utils）
LEVEL_LABELS = {
    "excellent": "优秀",
    "qualified": "合格",
    "marginal": "临界",
    "unqualified": "不足",
    "unknown": "未计算",
}
