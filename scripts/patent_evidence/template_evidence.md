# 专利申请证据材料汇编
## 源程序、研发过程与评审测试记录

| 项目 | 内容 |
|---|---|
| 申请主体（申请人） | ______________________________ |
| 发明名称（拟） | 一种基于多智能体协作的工业数据智能分析与决策支持系统及方法（暂定，以正式申请文件为准） |
| 软件名称及版本 | DeepAgent 工业数据底座 — 企业全维度智能分析系统（内部版本标识见 `readme.md`） |
| 证据载体 | 源程序代码库快照 + 研发过程记录 + 评审与测试记录 |
| 快照生成时间 | {{GEN_TIME}} |
| 快照文件数 / 字节数 | {{FILE_COUNT}} 个文件 / {{TOTAL_BYTES}} 字节 |
| **源程序根哈希（SHA-256）** | **`{{ROOT_HASH}}`** |
| 汇编人 / 汇编日期 | ______________________ / ____年____月____日 |

> **哈希总指纹声明**
> 本证据包对全部纳入范围的源程序文件逐一计算 SHA-256，并按本文件第 2.2 节所述确定性算法聚合出各文件夹哈希与**根哈希 `{{ROOT_HASH}}`**。该根哈希唯一对应本证据包所描述的代码快照；证据包内任一文件内容发生任何变化，根哈希必然改变。审查或公证时可依第 2.4 节步骤独立复算验证。

---

# 一、证据材料总清单

| 序号 | 材料项 | 状态 | 本包对应文件 / 说明 |
|---|---|---|---|
| 1 | 源程序目录结构（截图 + 文本树 + 文件清单） | ✅ 已生成（需签章） | 本文件第 2.1 节含 **{{IMG_TOTAL}} 张目录结构截图**，文本树见 `out/tree.txt` |
| 2 | 每个文件夹的哈希值（含根哈希） | ✅ 已生成（需签章） | 本文件第 2.3 节表格（{{FOLDER_COUNT}} 个文件夹全量）；附件 `out/folder_hashes.csv` |
| 3 | 逐文件 SHA-256 清单 | ✅ 已生成（需签章） | 附件 `out/file_manifest.csv`（{{FILE_COUNT}} 行） |
| 4 | git 提交记录（导出 log，非截图） | ⚠️ **已导出，但记录粒度粗**：仅 {{GIT_COMMITS}} 次提交，且多数现行代码未入库 | 本文件第 3 节；原始导出件 `out/git/`（含 `git_log.txt`、`git_log_stat.txt`、`git_shortlog.txt`、`git_ls_tree_HEAD.txt`、**`shiyu_project_full.bundle`**）。**需按 3.6 节补提后续迭代** |
| 5 | 研发日志（日期 / 人员 / 工作内容 / 遇到的问题） | ⚠️ 部分由客观记录还原，**需项目组补充签署** | 第 4 节：4.1 为依客观交付物时间戳还原的里程碑；4.2 为待填写的逐日日志模板 |
| 6 | PR 评审记录 | ⚠️ 部分具备，**需补 PR 平台导出件** | 第 5 节：已有 `api_docs/整体代码审查报告_20260817.md` 等评审文档；PR 平台记录导出方法见 5.3 |
| 7 | 第三方测试报告 | ❌ 暂缺（自行测试记录已具备） | 第 6 节：委托要点 + 现有自测报告 `api_docs/测试报告_usage_billing_20260824.md`、`tests/` 用例集 |
| 8 | 申请人签章页 | ⚠️ 待签署 | 第 8 节「签章页」 |

> **说明**：材料 4、5、6 属于"研发过程的客观留痕"，其证明力依赖于**来源的真实性**（托管平台原始导出、平台时间戳、参与者签署）。本文件仅提供格式规范与已存在内容的整理，**不对缺失内容进行任何推测性补写**。

---

# 二、证据一：源程序目录结构与文件夹哈希值

## 2.1 目录结构（截图 + 文本树）

完整至文件级的目录树见附件 `out/tree.txt`（共 {{FILE_COUNT}} 个文件）。以下先给出**目录结构截图**（由 `render_tree_png.py` 依据同一份文件清单渲染，非人工绘制），再给出可检索的文本树。

### 2.1.1 一级目录总览（截图）

![一级目录总览]({{IMG_OVERVIEW}})

*图 1　项目源程序一级目录及文件数（{{FOLDER_COUNT}} 个文件夹 / {{FILE_COUNT}} 个文件）*

### 2.1.2 至二级目录结构（截图，共 {{IMG_D2_PAGES}} 页）

{{IMG_D2_BLOCK}}

### 2.1.3 完整文件级目录结构（截图，共 {{IMG_FULL_PAGES}} 页）

完整文件级截图页数较多，作为附件独立装订，清单见下；文本版见附件 `out/tree.txt`（可全文检索，建议与截图一并提交）。

{{IMG_FULL_BLOCK}}

### 2.1.4 目录结构（文本版，至二级目录）

```text
{{TREE_D2}}
```

## 2.2 哈希计算规则（可比对、可复算）

| 项目 | 规则 |
|---|---|
| 摘要算法 | SHA-256（FIPS 180-4） |
| 文件哈希 | `file_hash = SHA-256( 文件全部字节 )` |
| 文件夹哈希 | `folder_hash = SHA-256( 拼接串 )`，其中拼接串为：将该文件夹**自身及其全部子目录**下的文件，按"仓库内相对路径"的字节序升序排列，对每个文件依次写入 `相对路径` + `0x00` + 该文件 `SHA-256 十六进制小写` + `\n` |
| 根哈希 | 对仓库根目录（`.`）按上述同一规则聚合所得，即表中第 1 行 |
| 确定性 | 与遍历顺序、操作系统、时区、语言环境无关；仅由"相对路径集合 + 文件内容"唯一决定 |
| 层级传播 | 任一文件内容变化 ⇒ 其所在文件夹及其全部上级文件夹哈希值随之变化 ⇒ 根哈希变化 |

**纳入范围**：项目源码、配置、脚本、文档（`.py .js .ts .tsx .vue .java .go .c .h .cpp .sql .sh .bat .ps1 .html .css .json .yaml .yml .toml .ini .conf .md .txt .xml` 等文本类文件）。

**排除项及理由**（这些内容不属于申请人自研源程序，或属运行时/第三方产物，排除后哈希更稳定、证明力更聚焦）：

| 排除內容 | 理由 |
|---|---|
| `.git/`、`.vscode/`、`.idea/` | 版本控制与本地IDE元数据，非源程序 |
| `node_modules/`、`.venv/`、`venv/`、`__pycache__/`、`.pytest_cache/` | 第三方依赖与解释器缓存，非自研代码 |
| `static/sentence-transformer/`、`static/ppocr-v5/`、`static/dict/`、`static/vectors.db`（约 890 MB） | 第三方开源模型/词表/向量库文件，非自研 |
| `deepagent-plc-offline/*.tar`（约 1.9 GB） | 离线交付用容器镜像归档，为构建产物 |
| `log/`（约 90 MB）、`data/`（约 285 MB）、`temp1_dir/`、`temp2_dir/`、`large_tool_results/` | 运行时日志、运行数据与临时目录，逐次运行即变，不具备可复现性 |
| 二进制与压缩件（`.so .dll .exe .pyc .whl .tar .gz .zip .7z .db .sqlite .onnx .pt .pth .bin .png .jpg .mp4 .ttf` 等） | 二进制目标码/媒体文件，非文本源程序 |
| 办公与扫描件（`.xlsx .xls .pdf .doc .docx .pptx`） | 非源代码文件，另行单独提交原件 |
| `scripts/patent_evidence/out/`、`专利证据材料_*.md` | **证据产出自引用排除**：哈希清单与本汇编文档本身不属于源程序；若纳入，每次生成文档都会改变根哈希而无法复算。本汇编文档与证据包的完整性另以第 7 节「证据包整体校验值」封存 |

> 上述排除**仅影响本证据包的哈希范围**，不影响源程序真实完整性；提交的代码快照光盘/U盘应包含全量目录（含上述内容），以便第三方复核时按同一规则复算。

## 2.3 各文件夹哈希值（全量 {{FOLDER_COUNT}} 个文件夹）

说明：
- 「直属文件」= 该文件夹直接包含的文件数；「含子目录文件」= 递归包含的文件数。
- 「文件夹哈希」= 按 2.2 规则对该文件夹**递归内容**聚合的 SHA-256。

{{FOLDER_TABLE}}

## 2.4 复算与验证步骤（供审查员 / 公证机构 / 第三方测评机构使用）

被测环境：Linux / macOS 均可，需 Python 3.8+ 与标准库（无第三方依赖）。

```bash
# 1) 解压或挂载提交的源程序快照后，进入代码根目录
cd <源程序根目录>

# 2) 运行证据重算程序（随包提供，见 scripts/patent_evidence/gen_evidence.py）
python3 scripts/patent_evidence/gen_evidence.py --out ./verify_out

# 3) 读取重算得到的根哈希，与本文第 1 页「源程序根哈希」比对
cat ./verify_out/evidence_summary.json | grep root_hash
```

- 若复算根哈希 = `{{ROOT_HASH}}`，则证明所提交源程序与本文档所述快照**逐字节一致**。
- 若需定位差异，可对比 `verify_out/file_manifest.csv` 与提交的 `out/file_manifest.csv`（逐文件 SHA-256 差异行即为改动文件）。
- 单独校验某文件：`sha256sum <相对路径>`，与 `file_manifest.csv` 对应行比对。

---

# 三、证据二：git 提交记录

> 本节数据由 `export_git.py` 从版本库**原始导出**后自动写入，未作任何人工改编。导出件位于 `scripts/patent_evidence/out/git/`。

## 3.1 版本库基本信息

{{GIT_INFO_TABLE}}

## 3.2 提交记录全表（原始导出）

{{GIT_COMMIT_TABLE}}

## 3.3 导出的原始文件清单及其校验值

{{GIT_FILE_TABLE}}

**原始提交记录（`git_log.txt` 全文摘录）**

```text
{{GIT_LOG_EXCERPT}}
```

## 3.4 提交记录的完整性与可还原性验证

| 验证项 | 结果 |
|---|---|
| bundle 打包 | 已生成 `shiyu_project_full.bundle`（含全部提交对象与历史） |
| bundle 可还原性 | **已实测**：`git clone --bare shiyu_project_full.bundle` 成功还原 {{GIT_COMMITS}} 个提交、{{GIT_TRACKED}} 个文件，提交哈希与作者时间戳完全一致 |
| HEAD 树对象清单 | `git ls-tree -r -l --full-tree HEAD` 已导出（`git_ls_tree_HEAD.txt`），可逐文件核对对象 SHA-1 |
| 提交哈希 | {{GIT_HASH_LIST}} |
| 校验方式 | `sha256sum -c SHA256SUMS.txt`（在 `out/git/` 目录下执行） |

## 3.5 该版本库与当前源码快照的对应关系（如实说明，重要）

本次哈希快照（第 2 节，根哈希 `{{ROOT_HASH}}`）取自工作副本 `{{ROOT_PATH}}`；
git 记录来自版本库 `{{GIT_REPO}}`。二者经逐文件比对，情况如下：

| 比对项 | 数量 | 说明 |
|---|---|---|
| 版本库受控文件 | {{GIT_TRACKED}} | `deepagent_plc/` 子目录及其配套文件 |
| 本次快照纳入哈希的文件 | {{FILE_COUNT}} | 见 `file_manifest.csv` |
| **同名同路径且内容完全一致** | **{{CMP_SAME}}** | 逐字节比对，与 HEAD 版本 100% 相同 |
| 仅存在于版本库（当前快照已无） | {{CMP_GIT_ONLY}} | 多为 `__pycache__` 等运行时产物及早期已重构模块 |
| 仅存在于当前快照（尚未入库） | {{CMP_WORK_ONLY}} | {{CMP_WORK_ONLY_PCT}}% 的现行源码尚未纳入版本控制 |

**结论与风险提示**

1. 版本库中与当前快照同名的 {{CMP_SAME}} 个文件**内容完全一致（100% 匹配）**，可证明 version v1（2026-07-21 提交）与现行源码之间存在**直接延续关系**，二者同源。
2. 但版本库仅记录到 **{{GIT_COMMITS}} 次提交**（`Initial commit` 与 `新增v1`），属**粗粒度批量入库**，无法反映逐日、逐模块的研发过程。
3. 现行快照中 **{{CMP_WORK_ONLY}} 个文件（约占 {{CMP_WORK_ONLY_PCT}}%）尚未提交入库**，即 2026-07-21 之后的迭代（生产/供应链、SPC、本体、容器化、麒麟适配等）在 git 中**没有留痕**。

**因此本材料在专利证据链中的定位**：可证明"申请人在 2026-06-05 已建立代码版本库并持续研发"，但**不足以单独证明完整研发过程**；须配合第 4 节研发日志（人员签署）与第 5 节评审记录共同使用。

## 3.6 补强操作（建议在定稿封存前完成）

```bash
# 将现行定稿快照提交入库，使提交历史覆盖完整研发周期
cd /root/projects/git_shiyu_project/shiyu_project
git add -A
git commit -m "feat: 生产/供应链/SPC/本体/容器化/麒麟ARM64适配 完整版本"
git tag -a v2.0 -m "专利申请证据快照 v2.0 (根哈希 {{ROOT_HASH}})"
git push origin master --tags

# 重新导出证据（每次提交后重跑，保证证据与库一致）
python3 scripts/patent_evidence/export_git.py --repo /root/projects/git_shiyu_project/shiyu_project
```

> **注意**：新增提交会产生新的提交哈希与新的 bundle 校验值，必须重跑上述导出命令并重新生成本汇编，否则第 3 节数据与实际库不一致。

## 3.7 若后续需要更细粒度的过程证据

当前 {{GIT_COMMITS}} 次提交无法反映逐日研发。若需加强，可补充：
- 各阶段代码交付包的**封存时间戳**（U盘/光盘刻录信息、邮件发送记录、网盘上传记录）；
- 项目邮件/即时通讯中发送代码或补丁的**原始记录**（含服务器时间）；
- 生产/测试环境服务器的**部署时间与文件系统时间戳**（`stat` 输出、部署单）；
- 本文件 4.1 节由交付物时间戳还原的里程碑表（须由项目负责人签署确认）。


---

# 四、证据三：研发日志

## 4.1 里程碑还原表（依据仓库内客观交付物的文件时间与内容整理）

> 数据来源：代码库中实际存在的文档与源码文件的修改时间及其内容主题。**本表由汇编人依据客观文件整理，需项目负责人核对并签署确认（见 4.3）**。

| 阶段 | 时间区间 | 主要研发内容 | 仓库内客观对应物 |
|---|---|---|---|
| 一、报警分析与根因诊断能力 | 2026-03 ~ 2026-05 | 设备报警数据解析、分层归因、可信度评估、周期性分析报告生成 | `alarm_analysis_report_20260315.md`、`alarm_analysis_report_20260415.md`、`alarm_analysis_report_layers_20260415.md`、`alarm_analysis_report_layers_20260520.md`、`alarm_analysis_report_credibility_20260415.{md,json}`、`device_alarm/` |
| 二、多智能体框架与数据接入 | 2026-06 | 主 Agent 调度、子 Agent 编排、技能（skills）机制、多源数据源注册、设备文档解析、API 技术规格 | `docs/api-technical-spec.md`(2026-06-08)、`docs/multi_source_datasource_registration.md`(2026-06-12)、`docs/datasource_registration_ux_requirements.md`(2026-06-13)、`api_docs/device_doc_api.md`(2026-06-17)、`api_docs/conversation_batch_delete.md`(2026-06-16)、`core/`、`subagents/`、`skills/`、`connectors/` |
| 三、OEE 与设备效率分析 | 2026-07 | OEE 计算模型、停机事件归因、图表生成管线、会话数据分桶与人工介入删除 | `gen_oee_charts.py`、`gen_charts_v2.py`、`run_charts.py`、`docs/hitl_delete_bucket.md`(2026-07-24)、`ai_efficiency/` |
| 四、生产 / 供应链 / 质量 / SPC | 2026-08 | 生产工单五态流转、需求预测、供应商评分、交付风险、批次追溯、SPC 控制图与 CPK/CMK 指标、本体（Ontology）知识建模 | `api_docs/API接口文档_v3_生产与供应链_20260818.md`、`api_docs/spc_cpk_cmk_api.md`、`api_docs/SPC_CPK_CMK指标定义.md`、`api_docs/ontology_api.md`、`api_docs/整体代码审查报告_20260817.md`、`production_scm/`、`quality_control/`、`ontology_control/`、`routes/` |
| 五、架构治理与容器化交付 | 2026-09 | 架构与安装指南、Conda 环境转容器镜像、镜像打包/加载/运行规范、部署迁移方案、用量计费 | `docs/architecture_and_installation_guide.md`(2026-09-28)、`docs/conda_env_to_docker_image.md`、`docs/docker_build_pack_load_run.md`、`docs/docker_pack_deploy_migration.md`、`api_docs/usage_billing_api.md`、`api_docs/测试报告_usage_billing_20260824.md`、`Dockerfile`、`docker-compose.yml` |
| 六、国产化平台适配（麒麟 V10 / ARM64） | 2026-10 | 国产操作系统与 ARM 架构适配、镜像化启动脚本、接口冒烟测试 | `docs/kylin_v10_arm64_migration.md`(2026-10-25)、`scripts/kylin_arm64/start_app_image.sh`、`scripts/kylin_arm64/smoke_test_api.sh` |

**源码文件月度分布（客观统计，反映投入强度）**

| 年月 | 文件数 | 说明 |
|---|---|---|
| 2026-04 | 8 | 早期设备/OCR 模块 |
| 2026-05 | 25 | 报警分析能力扩展 |
| 2026-06 | 103 | 多智能体框架与数据接入层 |
| 2026-07 | 293 | OEE / 效率分析、图表管线 |
| 2026-08 | 370 | 生产、供应链、质量、SPC、本体（研发峰值） |
| 2026-09 | 518 | 架构治理、容器化、计费、测试补齐 |
| 2026-10 | 9 | 国产化适配与交付脚本 |

> 注：文件时间为文件系统记录的最后修改时间，仅作**辅助佐证**；主证据应为第 3 节的版本控制记录与 4.2 节人员签署的日志。

## 4.2 研发日志（逐条记录模板 —— 请项目组据实填写后签署）

填写要求：
- 一行一条，日期精确到日；同一日多事项分行记录。
- 「参与人」须为真实姓名，与第 3 节 git 作者姓名/邮箱可对应。
- 「遇到的问题与解决」是本证据的核心，须写具体现象与定位过程，避免"优化了性能"之类空泛表述。
- 保留原始载体（周报、飞书/钉钉/企业微信群记录、邮件）作为附件编号引用。

| 序号 | 日期 | 参与人 | 工作内容（模块/功能） | 遇到的问题 | 定位与解决方式 | 对应提交/文件 | 附件编号 |
|---|---|---|---|---|---|---|---|
| 1 | 2026-__-__ | | | | | | |
| 2 | 2026-__-__ | | | | | | |
| 3 | 2026-__-__ | | | | | | |
| … | | | | | | | |

**可直接引用的真实问题记录（摘自仓库内既有评审/迁移文档，可补入上表）**

| 日期 | 问题 | 根因 | 解决 | 出处 |
|---|---|---|---|---|
| 2026-08-17 | 生产工单/采购单种子数据交期全部相同、状态单一 | 对 APS 返回的 `datetime` 对象误用 `strptime(str(x), "%Y-%m-%d")`，抛 `ValueError` 后落入兜底分支统一取 `today+7` | 改为 `isinstance(datetime)` 三态判断，并全局排查同类写法 | `api_docs/整体代码审查报告_20260817.md` BUG 1 |
| 2026-08-17 | 交付风险调度任务出现"先写后删"数据竞态 | 跨秒窗口内新旧结果集混合 | 调整写入/清理顺序并加窗口约束，回归验证通过 | `api_docs/整体代码审查报告_20260817.md` BUG 2 |
| 2026-09~10 | 麒麟 V10 ARM64 平台镜像启动与依赖适配 | 架构差异导致二进制依赖不可用 | 见迁移文档记录 | `docs/kylin_v10_arm64_migration.md` |

## 4.3 研发日志真实性确认

| 项目 | 内容 |
|---|---|
| 项目负责人 | 姓名：__________ 职务：__________ 签字：__________ 日期：__________ |
| 研发参与人（共同确认） | 1. ______ 2. ______ 3. ______ 4. ______ |
| 确认声明 | 上述日志内容真实、完整，与项目实际研发过程一致；所引附件真实有效，如有不实愿承担相应责任。 |

---

# 五、证据四：PR / 代码评审记录

## 5.1 已具备的评审类证据（仓库内实际存在）

| 评审文档 | 日期 | 评审范围与结论要点 | 路径 |
|---|---|---|---|
| 后端整体代码审查报告 | 2026-08-17 | 覆盖 `routes/`（production / supply / trace，共 52 个接口）、`production_scm/`、`mqtt_project` 消费者、`server.py` 注册与调度钩子、OpenAPI 159 个路径全量核验；结论：整体逻辑通顺，发现 2 处真实缺陷均已修复并验证；附回归测试 46 项通过 | `api_docs/整体代码审查报告_20260817.md` |
| 测试报告（用量计费） | 2026-08-24 | 计费规则、额度扣减、负向调整、报表统计的功能与接口验证 | `api_docs/测试报告_usage_billing_20260824.md` |
| 接口与设计评审类文档 | 2026-06 ~ 2026-09 | 30 份接口规格/前端对接方案/技术方案/指标定义，构成设计评审留痕 | `api_docs/`（详见 2.1 目录树） |
| 架构与部署评审类文档 | 2026-09-28 | 架构说明、容器化方案、部署迁移方案 | `docs/` |

## 5.2 现有评审文档的证明力定位

- 上述文档可证明**"存在成体系的设计与代码评审活动"**，但属于**评审产物**，缺少"谁在何时提出意见、谁在何时修改、谁批准合并"的**流转记录**。
- 若需强化，应补充 5.3 的 PR 平台记录；如历史确以线下评审为主，则应补充评审会签到表、评审意见单、修改对照表。

## 5.3 PR 评审记录导出要求（GitLab / GitHub / Gitee / Gerrit）

```bash
# GitLab：使用 API 导出 MR 列表与讨论（替换 TOKEN / PROJECT_ID）
curl --header "PRIVATE-TOKEN: <TOKEN>" \
  "https://<gitlab-host>/api/v4/projects/<PROJECT_ID>/merge_requests?state=all&per_page=100" \
  > mr_list.json
curl --header "PRIVATE-TOKEN: <TOKEN>" \
  "https://<gitlab-host>/api/v4/projects/<PROJECT_ID>/merge_requests/<IID>/discussions?per_page=100" \
  > mr_<IID>_discussions.json

# GitHub：gh CLI 导出（含评审结论与评论）
gh pr list --state all --json number,title,author,createdAt,mergedAt,reviewDecision > pr_list.json
gh pr view <NUMBER> --json number,title,body,reviews,comments,commits > pr_<NUMBER>.json

# 通用：导出打码后的页面留档（需体现 URL、时间、账号）
# 建议同时保留浏览器"打印为PDF"版本作为不可编辑留档
```

**提交材料**：MR/PR 列表（JSON 或 CSV）+ 至少 5~10 个关键 PR 的完整讨论（含评审意见、修改提交、批准人、合并时间）+ 平台审计日志截取。

## 5.4 若无 PR 平台记录：替代评审单模板

| 字段 | 内容 |
|---|---|
| 评审编号 | CR-2026-____ |
| 评审日期 | |
| 评审对象 | 模块 / 文件 / 提交范围 |
| 提交人 | |
| 评审人（≥1 人，须签字） | |
| 评审类型 | □设计评审 □代码走查 □接口评审 □安全评审 □上线前评审 |
| 发现问题（逐条，含严重级别） | 1. 2. 3. |
| 修改情况（逐条对应，含修改后提交标识） | 1. 2. 3. |
| 结论 | □通过 □修改后通过 □不通过 |
| 签字 / 日期 | 提交人：______ 评审人：______ 批准人：______ |

---

# 六、证据五：第三方测试报告

## 6.1 当前状态

> 仓库内**未见由独立第三方（具备 CNAS / CMA 资质的软件测评机构）出具的测试报告**。
> 现有的 `api_docs/测试报告_usage_billing_20260824.md` 与 `tests/` 下用例集属于**研发自测**，可作为能力佐证，但不能替代第三方报告。

## 6.2 现有自测证据（可一并提交）

| 内容 | 位置 | 说明 |
|---|---|---|
| 自动化用例集 | `tests/`（33 个文件） | pytest 用例，覆盖 API、归档、迁移、对话、数据源等 |
| 测试报告 | `api_docs/测试报告_usage_billing_20260824.md` | 计费模块功能与接口验证记录 |
| 接口冒烟脚本 | `scripts/kylin_arm64/smoke_test_api.sh` | 部署后接口可用性验证 |
| 回归结论 | `api_docs/整体代码审查报告_20260817.md` | 记录"46 passed"回归结果 |

> 建议提交时附**可复现的测试执行记录**（而非仅结论）：在约定环境执行 `pytest -v` 的完整输出、执行时间、环境版本信息。

```bash
# 生成可复现测试记录（提交给代理机构/测评机构时使用）
python3 -m pytest -v 2>&1 | tee test_run_$(date +%Y%m%d_%H%M).txt
python3 -c "import sys,platform;print(sys.version, platform.platform())" >> test_env.txt
pip freeze > pip_freeze.txt
```

## 6.3 若决定委托第三方测评，建议的委托要点

| 项目 | 建议 |
|---|---|
| 机构资质 | 具备 CNAS 认可 / CMA 认定的软件测评机构；报告须可公开检索编号 |
| 测评对象 | 提交封存的代码快照与对应容器镜像（与第 2 节根哈希一致） |
| 测评内容 | ① 功能符合性（接口规格与实现一致性，抽查接口 ≥ 20 个）；② 性能（并发、响应时延、大数据量查询）；③ 安全（身份认证、权限越权、SQL 注入、敏感信息）；④ 可靠性（异常输入、断链重连）；⑤ 代码质量（静态扫描：缺陷密度、圈复杂度） |
| 交付物 | 测评报告原件（盖章）+ 缺陷清单 + 回归验证结论 |
| 与专利的衔接 | 报告中应载明被测软件名称、版本、快照根哈希 `{{ROOT_HASH}}`，以固定"报告—代码"对应关系 |

---

# 七、证据包组织与封装建议

| 序号 | 目录/文件 | 内容 |
|---|---|---|
| 1 | `00_本汇编（签章版）.pdf` | 本文件转 PDF 并加盖申请人公章（每页骑缝或首末页盖章） |
| 2 | `01_源程序快照/` | 全量代码快照（含被排除项），附根哈希说明 |
| 3 | `02_目录结构截图/` | `out/img/` 下全部 PNG（一级总览、二级目录、完整目录分页） |
| 4 | `03_哈希证据/` | `tree.txt`、`tree_depth2.txt`、`folder_hashes.csv`、`file_manifest.csv`、`evidence_summary.json`、`gen_evidence.py`、`render_tree_png.py`（复算/重绘程序） |
| 5 | `04_版本控制记录/` | `out/git/` 全部内容：`git_log.txt`、`git_log_stat.txt`、`git_shortlog.txt`、`git_commits_simple.txt`、`git_commit_files.txt`、`git_ls_tree_HEAD.txt`、`git_repo_info.txt`、`SHA256SUMS.txt`、`shiyu_project_full.bundle` |
| 6 | `05_研发日志/` | 4.2 填写版 + 4.3 签署页 + 附件（周报、群记录、邮件导出）|
| 7 | `06_评审记录/` | 现有评审文档 + PR 导出件 + 评审单签字件 |
| 8 | `07_测试记录/` | 自测报告 + pytest 执行记录 + 第三方测评报告（如有） |
| 9 | `08_签章页/` | 第 8 节签章页扫描件 |
| 10 | `09_一致性校验/` | 各目录/文件 JSON 与 CSV 的 SHA-256（对证据包自身再做一层封存）|

**封存操作建议**（在完成全部材料后执行一次，并记录结果）：

```bash
# 对最终证据包整体生成校验清单（防止递交后争议）
find 证据包根目录 -type f -print0 | sort -z | xargs -0 sha256sum > 证据包_SHA256SUMS.txt
sha256sum 证据包_SHA256SUMS.txt   # 记录该值于签章页
```

---

# 八、签章页

**申请人声明**

本单位/本人确认：本证据材料所附源程序确为申请人自行研发完成，所载目录结构、文件清单与哈希值经核对与所提交代码快照一致；研发日志、评审记录与测试报告真实有效，未作虚构、篡改或倒签。如有不实，愿承担由此产生的全部法律责任。

| 项目 | 填写 |
|---|---|
| 申请人名称（盖章） | |
| 统一社会信用代码 / 身份证号 | |
| 法定代表人 / 本人签字 | |
| 联系人及电话 | |
| 通讯地址 | |
| 签署日期 | ____年____月____日 |
| 骑缝章位置 | 本汇编首页至末页（共 ____ 页） |

| 核对项 | 数值（由核对人填写） |
|---|---|
| 源程序根哈希（SHA-256） | `{{ROOT_HASH}}` |
| 快照文件数 | {{FILE_COUNT}} |
| 文件夹数 | {{FOLDER_COUNT}} |
| 证据包整体校验值（`证据包_SHA256SUMS.txt` 的哈希） | |
| 核对人签字 / 日期 | |

---

## 附录 A：本汇编所用生成与复算工具

| 文件 | 作用 |
|---|---|
| `scripts/patent_evidence/gen_evidence.py` | 扫描源码、逐文件 SHA-256、聚合文件夹哈希与根哈希、导出目录树与清单 |
| `scripts/patent_evidence/export_git.py` | 从指定 git 仓库原始导出提交记录、变更统计、作者统计、树对象清单与整库 bundle |
| `scripts/patent_evidence/render_tree_png.py` | 将目录树文本渲染为带指纹与页码的 PNG 截图 |
| `scripts/patent_evidence/build_evidence_md.py` | 将上述数据注入本汇编模板，输出签章版 Markdown/PDF 源文件 |
| `scripts/patent_evidence/out/evidence_summary.json` | 本次快照的算法说明、范围、数量与根哈希（机器可读） |

复算一致性要求：`gen_evidence.py` 中的排除规则（`EXCLUDE_DIRS`、`EXCLUDE_EXTS`、`EXCLUDE_RELPATHS`、`EXCLUDE_NAME_PATTERNS`）必须与第 2.2 节表格完全一致，否则根哈希不可比。

## 附录 B：待办清单（提交前逐项打勾）

- [ ] 第 2 节哈希表与截图已重新在**最终封存快照**上生成（快照定稿后不得再改动代码）
- [ ] `git_log.txt` 已从托管服务器原始导出（非截图、非手写）—— 已完成，见第 3 节
- [ ] 现行源码已提交入库并按 3.6 节打标签，提交历史覆盖完整研发周期
- [ ] `shiyu_project_full.bundle` 已生成并记录 SHA-256
- [ ] 研发日志逐条填写完成，项目负责人与参与人已签字
- [ ] PR/评审记录已导出或评审单已签字
- [ ] 第三方测试报告已取得（或已在委托中，提交委托合同+受理证明）
- [ ] 本汇编已转 PDF、加盖公章与骑缝章
- [ ] 证据包整体 `证据包_SHA256SUMS.txt` 已生成并记录其哈希
