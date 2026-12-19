<!-- 生成物说明（可安全编辑本文件） -->
# MySQL schema 真相源目录

本目录存放各业务域表结构的 **JSON 真相源**，内嵌与 models 源码常量逐字节等价的 DDL。

## 文件（域）

- `ai_efficiency.json` AI 人效价值分析（AI 协作的等效节省工时与价值流水）（2 表）
- `auth.json` 用户/角色/菜单/权限/资产授权/审计（登录鉴权体系）（10 表）
- `conversation.json` 对话历史归档（conversation_archive，从 SQLite 热库滚动归档）（1 表）
- `device_alarm.json` 设备指标阈值/阈值状态/报警事件（metrics 阈值监控体系）（3 表）
- `device_docs.json` 设备文档解析库（SQLite 本地文件库，不走 MySQL 连接；DDL 仅供阅读）（4 表）
- `misc.json` 杂项：座椅设备台账（seat_device_master）、每日报警统计（12 表）
- `ontology.json` 本体知识库：实体/规则/关系/文档/导入任务（5 表）
- `production_scm.json` 生产排程与供应链：工单/班次/设备保养/ECN/采购/供应商/交付风险等（13 表）
- `quality_control.json` SPC 控制限/过程能力/参数规格/报警事件/设备状态与计算日志（7 表）
- `usage.json` LLM 用量计量与计费（按会话/日的 token 与费用流水）（2 表）

## 新业务域接入

`python db_schema/onboard_line.py mysql --domain NAME --db DATABASE`
在线自省新库（或 --files models.py 解析源码），详见 ONBOARDING.md。

## 维护方式

1. **改表结构**：改 models 源码 DDL 后运行
   `python db_schema/extract_mysql_ddl.py` 重新提取，再运行
   `python db_schema/gen_references.py` 生成 reference/ 文档与 generated/*.sql。
2. **运行时取 DDL**：
   ```python
   from db_schema import get_table_ddl, get_table_columns
   cursor.execute(get_table_ddl('users'))
   ```
3. **校验**：`python db_schema/validate_schema.py`

## generated/

`generated/{domain}.sql` 为人读/DBA 用建表脚本（生成物，勿手工编辑）。
