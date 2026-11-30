# 峰梅 MES Deep Agents 多子代理集合

基于线上 `HSMES_FengMei_SH_MP`（153 张表 / 2862 个字段；历史 HTML 字典 92 表）构建的 LangGraph Deep Agents 子代理代码集合。

- **38 个子代理**，每个一个独立目录，含 `prompt.md`、`agent.py`、`tools.py`、`__init__.py`
- **73 个工具（领域 + 元技能）**，按子代理最小授权，不把全部数据库能力发给一个代理
- **只读安全边界**：单条 SELECT/CTE、真实表名校验、超时与行数限制、DDL/DML 拒绝
- **离线可运行**：没有数据库时返回可执行 SQL；有 CSV 时可算 CPK、Pareto、趋势
- 已用 `deepagents 0.7.41` / `langchain 1.5.2` 实际构建通过

## 目录结构

```text
subagents/
├── agents/                    # 38 个子代理，每个一个目录
│   ├── data_steward/
│   │   ├── prompt.md          # 领域提示词
│   │   ├── agent.py           # Deep Agents SubAgent 声明
│   │   ├── tools.py           # 工具白名单
│   │   └── __init__.py
│   └── ...
├── core/
│   ├── analysis.py            # 纯标准库 CPK / Pareto / 趋势
│   ├── config.py              # 环境变量配置
│   ├── dictionary.py          # 字典检索、关系、逐表软删除
│   ├── sql_guard.py           # 只读 SQL 守卫与执行器
│   └── tooling.py             # LangChain @tool 兼容层
├── tools/                     # 73 个工具（领域 + 元技能），按域分模块
├── assets/data_dict.json      # 唯一事实来源
├── registry.py                # 动态发现与一致性校验
├── orchestrator.py            # create_deep_agent 总入口
├── orchestrator_prompt.md     # 总协调器提示词
├── cli.py                     # list / show / validate / ask
├── tests/                     # 33 个离线/集成测试
├── examples/                  # 总代理与单代理示例
└── SUBAGENT_CATALOG.md        # 38 个代理与工具清单（自动生成）
```

## 快速开始

```bash
cd /root/projects/huaxiang_project

# 1. 建虚拟环境
python3 -m venv .venv
source .venv/bin/activate

# 2. 安装
pip install -r subagents/requirements.txt

# 3. 配置
cp subagents/.env.example subagents/.env
# 编辑 .env，至少填 MES_MODEL 和对应 API Key

# 4. 查看子代理
python -m subagents.cli list

# 5. 校验全部提示词、工具与表名
python -m subagents.cli validate

# 6. 提问
python -m subagents.cli ask "上个月 EOL 直通率下降，帮我定位可能原因"
```

也可以从 Python 调用：

```python
from subagents.orchestrator import build_orchestrator

agent = build_orchestrator()
result = agent.invoke({
    "messages": [{"role": "user", "content": "客户投诉电池包 P20261123001，拉完整履历"}]
})
print(result["messages"][-1].content)
```

## 为什么是 38 个，而不是 153 张表各一个

一个表一个代理只会得到 153 份结构复述，没有决策价值。这里按**业务域和决策动作**拆分：

- 追溯、生命周期、数据质量
- 测试质量、SPC、NG 根因、拧紧、涂胶、焊接
- 电芯/模组、OCV 配方、辅助工艺、视觉外观
- 工单/BOM、物料绑定、OEE、发号器、物流
- 接口、打印、权限、改表影响
- 主数据发布、首检放行、上传对账、容量治理、JSON 契约、交接班

完整清单见 [SUBAGENT_CATALOG.md](SUBAGENT_CATALOG.md)。

## 安全模型

**工具层强制，不依赖模型自觉：**

1. `run_readonly_sql` 只接受单条 `SELECT`/`WITH`，拒绝 `INSERT/UPDATE/DELETE/DDL/EXEC/xp_` 等。
2. 所有 `FROM/JOIN` 表名必须存在于 `data_dict.json`；只读系统视图单独白名单。
3. 查询设置 `MES_SQL_TIMEOUT` 与 `MES_MAX_ROWS`，执行后回滚并关闭连接。
4. 软删除列逐表读取：`Print_*` 是 `deleted_at`，`LOG_OperationLog` 是 `IsDeleted`，`mes_upload_log_mes_log` 无软删除列。
5. DDL 迁移工具只生成评审脚本，不执行；任何写操作必须走人工评审。
6. 子代理的领域工具按白名单分配；文件系统工具由 Deep Agents 默认提供，仅用于工作产物。

**建议连接串使用只读账号**，并加 `ApplicationIntent=ReadOnly`。工具层防护不能替代数据库权限。

## 数据库与离线两种模式

- **有数据库**：设置 `MES_DB_CONNECTION` 并安装 `pyodbc`。工具执行查询，返回 Markdown 表格。
- **无数据库**：工具返回通过校验的 SQL，供人工在只读库执行或导出 CSV；`analyze_csv_*` 可离线算 CPK/Pareto/趋势。

## 新增子代理

1. 在 `agents/<snake_case>/` 下创建四个文件，参考现有目录。
2. `agent.py` 导出 `AGENT` 字典：`name`、`description`、`system_prompt`、`tools`。
3. `description` 写清“什么时候选它”，这是主代理路由的依据。
4. 运行 `python -m subagents.cli validate`，必须 0 问题。
5. 运行 `python -m unittest discover -s subagents/tests`。

批量重建可参考 `.workbuddy/deepagent_build/` 下的规格与生成器。

## 已知限制

1. **关系是推断的**：同名列和人工提示不是数据库外键，围堵结果必须标候选。
2. **枚举不全**：`PushStatus`、`HandleStatus`、`Result` 等必须先用 `SELECT DISTINCT` 采样。
3. **告警表已弃用**：`Pack_EquipmentAlarmConfig`、`Pack_EquipmentAlarmLog` 不能算停机率/MTBF。
4. **无现场版本遥测**：`SYS_ApplicationRelease` 只证明发布了哪个版本，不证明设备已安装。
5. **无完整 OEE 数据**：缺班次、计划停机、保养计划，只能算节拍、产量和可用性代理指标。
6. **打印 Success 不等于出纸**：回执只证明发送事件。
7. **OCV 判定是语义还原**：配方优先级和边界需现场规则确认。
8. **字典不是数据库**：28 张表未记录主键、无索引/外键信息，生成代码必须人工复核。
