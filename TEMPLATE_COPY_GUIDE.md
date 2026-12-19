# deepagent_plc 项目拷贝模板清单

> 用途：为每一家新公司复制一套完整的 DeepAgent 工业数据智能分析系统。
> 本清单基于对 `deepagent_plc` 项目的完整梳理，区分 **核心框架（必须拷贝）**、
> **按需内容（可选）** 与 **冗余内容（不拷贝）**。

---

## 一、必须拷贝（核心框架，全公司通用）

### 1. 根目录文件

| 文件 | 说明 |
|------|------|
| `server.py` | **FastAPI 服务入口**（主 Agent 构建、工具注册、路由挂载、HITL、权限、监控调度全部在此） |
| `db_archive.py` | 对话历史归档模块（`server.py` 直接 import） |
| `requirements.txt` | Python 依赖清单 |
| `readme.md` | 项目架构说明文档 |

### 2. 核心框架目录（整目录拷贝）

| 目录 | 内容 | 说明 |
|------|------|------|
| `core/` | 9 个 py | 配置管理、连接器注册、Schema 注册、SQL 权限、租户/配额管理、提示词生成 |
| `connectors/` | 7 个 py | MySQL / InfluxDB(OpcUA) / PostgreSQL / MongoDB / REST API / 文件 数据连接器 |
| `parsers/` | 7 个 py | 自动探测解析、代码生成/沙箱、技能物化、Parser 编排 |
| `prompts/` | 17 个 md + `__init__.py` | 各子 Agent 的系统提示词 |
| `subagents/` | 14 个 py + `__init__.py` | 子 Agent 定义（text2sql / db-fetch / 复杂度判定 / 改写 / 产能 / 对比 / 复杂分析 / 健康巡检 / 设备报告等） |
| `tools/` | 16 个 py + `__init__.py` | 业务工具（SQL 执行、公司分析框架、APS 排产、告警通知、阈值/质量/停机监控调度等） |
| `routes/` | 6 个 py | FastAPI 业务路由（文档 / 本体 / 质量 / 阈值 / 产线） |
| `auth/` | 10 个 py + 3 个 md | 认证、JWT、权限、角色菜单、短信 |
| `admin/` | 2 个 py | 数据源管理路由 |
| `ontology_control/` | 4 个 py | 本体（RDF/SPARQL）模型与服务 |
| `device_alarm/` | 4 个 py | 设备报警阈值模型与仓库 |
| `device_management/` | 11 个 py + `ppocr/` | 设备文档 RAG 知识库（解析 / OCR / 摘要 / 检索） |
| `quality_control/` | 11 个 py | SPC / CPK / CMK 质量分析引擎 |
| `dict/` | 8 个 json | 数据库表结构元数据（OEE、系统事件、字段元数据等） |
| `docs/` | 5 个 md | 架构与安装指南、数据源注册文档 |
| `api_docs/` | 15 个 md | 全套接口文档（本体 / SPC / 质量 / 阈值 / 产线等） |

### 3. skills/ 通用技能（整目录拷贝）

| 技能目录 | 说明 |
|----------|------|
| `_shared/` | L0 共享层（APS 数据访问、产线配置注册表、拓扑） |
| `analysis/` | 通用数据分析（节拍 / 异常检测 / 视觉质量） |
| `capacity-analysis/` | 产能效益 OEE 分析（6 大损失 / 趋势 / 设备对比 / PDF 报告） |
| `capacity-simulation/` | 产能负荷仿真 |
| `compare-analysis/` | 同比环比对比分析 |
| `complex-analysis/` | 复杂算法分析（异常检测 / 聚类 / 回归） |
| `demand-forecast/` | 需求预测 |
| `device-report/` | 设备整体运行报告 |
| `downtime-monitor/` | 停线风险监控 |
| `dynamic-reschedule/` | 动态滚动重排 |
| `health-inspection/` | 设备健康巡检 |
| `influxdb-skill/` | InfluxDB 时序库操作技能 |
| `metric-threshold-monitor/` | 指标阈值监控 |
| `mysql-skill/` | MySQL 数据库操作技能 |
| `ontology/` | 本体（PFMEA 知识图谱） |
| `plan-optimization/` | 生产计划优化 |
| `plan-risk-check/` | 计划冲突风险检测 |
| `prediction/` | 预测建模 |
| `root-cause-analysis/` | 报警日志根因分析（核心技能，含 8 个分析脚本 + 报告模板） |
| `company-fault-analysis/` | **仅拷贝** `SKILL.md` + `scripts/md2pdf.py`（不含 adient/haili 子目录） |
| `seat-device-query/` `seat-rca/` `seat-topology-nav/` | 座椅产线示例技能（安道拓定制，作为框架示例保留，新公司替换为自己的产线技能） |

---

## 二、按需拷贝（可选内容）

| 内容 | 脚本选项 | 说明 |
|------|----------|------|
| `static/`（约 890MB） | `--with-static` | PPOCR OCR 模型(21MB) + 文本嵌入 ONNX 模型(389MB) + vectors.db(447MB)。**设备文档 RAG/OCR 功能必需**，不需要该功能可不拷 |
| `skills/company-fault-analysis/{adient,haili}/` | `--with-examples` | 安道拓 / 海力公司定制分析参考案例（新公司定制分析的样板） |
| `tests/` + 根目录 `test_*.py` | `--with-tests` | 接口/功能测试脚本 |
| `gen_charts_v2.py` `gen_oee_charts.py` `run_charts.py` `run_charts.sh` `run_gen_charts.sh` `run_equip_compare.py` | `--with-charts` | 图表生成辅助脚本（内含硬编码路径，需改） |
| `import_excel_to_mysql.py` `import_line_resources.py` `migrate_add_user_id.py` | `--with-migration` | 数据导入/迁移脚本 |

---

## 三、不拷贝（冗余 / 运行时产物 / 公司私有数据）

| 内容 | 原因 |
|------|------|
| `data/`（254MB） | 历史分析报告（md/pdf），仅保留目录骨架 `Log/Log` `documents` `ontology_imports` `output` |
| `log/`、`skills/log/` | 运行时日志输出 |
| `large_tool_results/` | 工具调用临时结果 |
| `static/` 内容 | 默认排除（见可选） |
| `err*` `out*` `nohup.out` | 终端输出重定向文件 |
| `temp*` `temp1_dir*` `temp.md` `temp.pdf` | 临时文件 / 旧提示词草稿 |
| `20260713*.xlsx` | 客户业务数据 |
| `alarm_analysis_report*.md` 及根目录 `*.pdf` | 历史分析报告 |
| `对话历史*接口文档*.md` | 根目录接口文档（`api_docs/` 已含同类文档） |
| `runner.py` `start_monitor.sh` | 含硬编码路径（`/root/projects/shiyu_project/deepagent_plc`），需按新公司改写 |
| `frontend/` `root/` `app/` | 空目录 |
| `__pycache__/` `*.pyc` `.pytest_cache/` `.git/` | 缓存与版本控制 |

---

## 四、脚本用法

```bash
# 1. 基础拷贝（核心框架，约 5MB）
bash copy_template.sh /root/projects/company_abc

# 2. 完整拷贝（含 OCR/嵌入模型 + 参考案例 + 测试）
bash copy_template.sh /root/projects/company_abc \
    --with-static --with-examples --with-tests

# 3. 预览将拷贝/排除的内容
bash copy_template.sh /root/projects/company_abc --dry-run
```

---

## 五、新公司初始化步骤

1. **LLM 配置** — 编辑 `config/llm_config.json`（模型 / API Key / base_url）
2. **数据库配置** — 编辑 `core/config_manager.py`（MySQL 连接、InfluxDB 连接，支持多数据源 `db_config_name` 隔离）
3. **告警渠道** — 编辑 `config/notify_config.json`、`config/sms_config.json`
4. **设备文档知识库** — 编辑 `config/device_doc_config.json`（存储路径 / OCR 模型目录）
5. **注册新公司分析** — 在 `tools/company_analysis.py` 的 `COMPANY_REGISTRY` 注册公司映射，并在 `skills/company-fault-analysis/` 下新建公司子目录（参考 `adient/`、`haili/` 的结构：`scripts/` + `data/`）
6. **产线/技能定制** — 替换 `skills/_shared/seat_lines_config.py` 与拓扑 JSON 为新公司产线；替换/删除 `skills/seat-*` 示例技能
7. **启动服务**
   ```bash
   pip install -r requirements.txt
   python server.py        # 主服务 :8000
   ```
8. **权限/用户初始化** — 通过 `auth/` 模块的接口创建管理员与角色（见 `auth/接口技术方案.md`）
