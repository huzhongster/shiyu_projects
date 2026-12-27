#!/usr/bin/env bash
# =============================================================================
# pack_aspects.sh —— 按「三条业务主线」把代码切分成三个独立压缩包
#
#   1. 工业产线故障预测预警系统      jac-predict-warn
#   2. 工厂生产态势可视化智能管控平台 jac-production-ops
#   3. 工业领域大模型智能问答Agent系统 jac-agent-qa
#
# 只打包**源码与配置**，不含 node_modules / 数据库 / 日志 / 镜像 tar。
# 同一个文件（如 skills/_shared、utils）在多个主线里都会用到，因此允许重复
# 出现在不同包里——三个包是三个「视角」，不是三次切割。
#
# 用法：
#   tools/pack_aspects.sh                # 输出到 out/aspect_packages/
#   OUT_DIR=/tmp/pkg tools/pack_aspects.sh
# =============================================================================
set -Eeuo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
OUT_DIR="${OUT_DIR:-$ROOT/out/aspect_packages}"
STAGE="$(mktemp -d)"
trap 'rm -rf "$STAGE"' EXIT

log() { printf '\n\033[1;34m[pack]\033[0m %s\n' "$*"; }
ok()  { printf '\033[1;32m[ ok ]\033[0m %s\n' "$*"; }
die() { printf '\033[1;31m[fail]\033[0m %s\n' "$*" >&2; exit 1; }

mkdir -p "$OUT_DIR"

# 把一个文件/目录按仓库相对路径复制进目标包
add() {
  local pkg="$1" rel="$2"
  local src="$ROOT/$rel"
  [ -e "$src" ] || die "缺少文件：$rel"
  mkdir -p "$pkg/$(dirname "$rel")"
  cp -a "$src" "$pkg/$(dirname "$rel")/"
}

# 批量复制（目录名不存在则跳过并提示，避免一个笔误让整个包失败）
add_many() {
  local pkg="$1"; shift
  local rel
  for rel in "$@"; do add "$pkg" "$rel"; done
}

clean_pycache() { find "$1" -name '__pycache__' -type d -prune -exec rm -rf {} + 2>/dev/null || true; }

# =============================================================================
# 包 1：工业产线故障预测预警系统
#   = 时序采集 → 异常/越限检测 → 设备健康度/退化预测 → 告警闭环
# =============================================================================
P1="$STAGE/jac-predict-warn"
log "① 工业产线故障预测预警系统"

# 后端 · 接入层
add_many "$P1" \
  routes/api_v1/equipment_routes.py \
  routes/api_v1/ts_routes.py \
  routes/api_v1/spc_routes.py \
  routes/api_v1/alarm_routes.py \
  routes/api_v1/inspect_routes.py

# 后端 · 业务层
add_many "$P1" \
  services/equipment.py \
  services/ts.py \
  services/ts_tdengine.py \
  services/ts_live.py \
  services/ts_chart.py \
  services/ts_snapshot.py \
  services/ts_anomaly.py \
  services/series.py \
  services/spc.py \
  services/pdm.py \
  services/health_snapshot.py \
  services/alarm.py \
  services/inspect.py \
  services/inspect_scanners.py

# 后端 · 基础设施（连接/缓存/调度）
add_many "$P1" \
  core/db_driver.py \
  core/cache.py \
  core/scheduler.py \
  core/api_errors.py

# 技能（Agent 侧的预测/检测编排）
add_many "$P1" \
  skills/jac-predictive-maintenance \
  skills/jac-anomaly-detection \
  skills/paint-anomaly-scan \
  skills/jac-spc \
  skills/jac-tdengine-skill \
  skills/_shared

# 规则与词典
add_many "$P1" \
  conf/ts_anomaly_rules.json \
  conf/inspect_plans.json \
  dict/ts_dictionary.json \
  dict/point_dictionary.json \
  dict/equipment_dictionary.json \
  conf/jac_spec_limits.json

# 前端
add_many "$P1" \
  fronted/jac_poc_web/src/views/maintenance \
  fronted/jac_poc_web/src/views/Maintenance.vue \
  fronted/jac_poc_web/src/views/AlarmCenter.vue \
  fronted/jac_poc_web/src/views/Spc.vue \
  fronted/jac_poc_web/src/views/Inspect.vue \
  fronted/jac_poc_web/src/api

# 文档
add_many "$P1" \
  docs/异常检测快照方案.md \
  docs/健康度评分模型.md \
  "docs/时序异常全量检测报告_20260807-0813.md" \
  "docs/江淮涂装车间设备与工序技术标准及指标规范手册.md"

# =============================================================================
# 包 2：工厂生产态势可视化智能管控平台
#   = 总览看板 / 追溯 / 供应链质量 / IQC / 整改闭环 / OEE / 数据底座
# =============================================================================
P2="$STAGE/jac-production-ops"
log "② 工厂生产态势可视化智能管控平台"

add_many "$P2" \
  routes/api_v1/overview_routes.py \
  routes/api_v1/trace_routes.py \
  routes/api_v1/iqc_routes.py \
  routes/api_v1/supplier_routes.py \
  routes/api_v1/rectify_routes.py \
  routes/api_v1/report_routes.py \
  routes/api_v1/datahub_routes.py \
  routes/api_v1/oee_routes.py \
  routes/api_v1/release_routes.py \
  routes/api_v1/knowledge_routes.py \
  routes/api_v1/fmea_routes.py \
  routes/api_v1/kb_doc_routes.py \
  routes/api_v1/envelope.py

add_many "$P2" \
  services/overview.py \
  services/trace.py \
  services/iqc.py \
  services/quality.py \
  services/supplier.py \
  services/supplier_alert.py \
  services/supplier_score.py \
  services/supplier_spc.py \
  services/supplier_t1.py \
  services/rectify.py \
  services/report.py \
  services/datahub.py \
  services/points.py \
  services/knowledge.py \
  services/fmea.py \
  services/fmea_extract.py \
  services/kb_service.py \
  services/graph_sync.py

add_many "$P2" \
  core/db_driver.py \
  core/config_env.py \
  core/config_manager.py \
  core/paths.py \
  core/api_errors.py \
  core/locale.py

add_many "$P2" \
  skills/jac-oee-readiness \
  skills/jac-supplier-quality \
  skills/jac-traceability \
  skills/jac-yield-defect \
  skills/jac-data-quality \
  skills/jac-release-eval \
  skills/jac-capa-closure \
  skills/jac-process-param \
  skills/jac-point-catalog \
  skills/jac-mysql-skill \
  skills/jac-neo4j-skill \
  skills/_shared

add_many "$P2" \
  conf/supplier_alert_rules.json \
  conf/supplier_score_weights.json \
  conf/supplier_t1_weights.json \
  conf/jac_spec_limits.json \
  dict/enum_dictionary.json \
  dict/graph_dictionary.json \
  dict/point_dictionary.json \
  db_schema

add_many "$P2" \
  fronted/jac_poc_web/src/views/Overview.vue \
  fronted/jac_poc_web/src/views/Trace.vue \
  fronted/jac_poc_web/src/views/Supplier.vue \
  fronted/jac_poc_web/src/views/Rectify.vue \
  fronted/jac_poc_web/src/views/RootCause.vue \
  fronted/jac_poc_web/src/views/DataHub.vue \
  fronted/jac_poc_web/src/views/DataFoundation.vue \
  fronted/jac_poc_web/src/views/datafoundation \
  fronted/jac_poc_web/src/views/Knowledge.vue \
  fronted/jac_poc_web/src/components/fmea \
  fronted/jac_poc_web/src/api \
  fronted/jac_poc_web/src/router/index.js

add_many "$P2" \
  docs/涂装域数据契约.md \
  docs/健康度评分模型.md \
  "docs/20260921 汽车产业上下游协同制造与质量管控示范场景_功能点说明V4.md"

# =============================================================================
# 包 3：工业领域大模型智能问答 Agent 系统
#   = 对话编排 / 多智能体 / 技能调用 / 附件与文档解析 / 流式输出
# =============================================================================
P3="$STAGE/jac-agent-qa"
log "③ 工业领域大模型智能问答 Agent 系统"

add_many "$P3" \
  server.py \
  core/llm_runtime.py \
  core/chat_runtime.py \
  core/skill_bridge.py \
  core/tool_guard.py \
  core/attachment_runtime.py \
  core/doc_parse.py \
  core/mm_runtime.py \
  core/text_sanitize.py \
  core/app_runtime.py \
  core/app_lifecycle.py \
  core/cache.py \
  core/config_env.py \
  core/config_manager.py \
  core/paths.py \
  core/trace.py \
  core/tool_logging.py \
  core/http_logging.py \
  core/locale.py \
  core/api_errors.py

add_many "$P3" \
  prompts \
  subagents \
  routes/api_v1/qa_routes.py \
  routes/api_v1/conversation_routes.py \
  routes/api_v1/attachment_routes.py \
  routes/api_v1/usage_routes.py \
  routes/api_v1/kb_doc_routes.py \
  routes/api_v1/fmea_routes.py \
  routes/api_v1/envelope.py

add_many "$P3" \
  services/qa.py \
  services/conversation.py \
  services/attachment.py \
  services/report.py \
  services/knowledge.py \
  services/fmea.py \
  services/fmea_extract.py \
  services/kb_service.py \
  services/graph_sync.py

# 技能库整体（问答 Agent 的能力层，含 SKILL.md 的知识口径）
add "$P3" skills
add_many "$P3" \
  conf/attachment_limits.json \
  config/llm_config.json \
  config/env/test/llm_config.json \
  config/env/prod/llm_config.json

add_many "$P3" \
  fronted/jac_poc_web/src/views/Ask.vue \
  fronted/jac_poc_web/src/components/ask \
  fronted/jac_poc_web/src/components/MarkdownView.vue \
  fronted/jac_poc_web/src/components/LangSwitch.vue \
  fronted/jac_poc_web/src/chat/stream.js \
  fronted/jac_poc_web/src/store/chat.js \
  fronted/jac_poc_web/src/api \
  fronted/jac_poc_web/src/router/index.js \
  fronted/jac_poc_web/src/i18n

# =============================================================================
# 生成 README / MANIFEST 并打包
# =============================================================================
write_readme() {
  local pkg="$1" title="$2" desc="$3" body="$4"
  {
    printf '# %s\n\n' "$title"
    printf '%s\n\n' "$desc"
    printf '生成时间：%s\n' "$(date '+%Y-%m-%d %H:%M:%S %z')"
    printf '仓库版本：%s\n\n' "$(cat "$ROOT/config/app_version.txt" 2>/dev/null || echo 'jac-paint (工作副本)')"
    printf '## 目录结构\n\n'
    ( cd "$pkg" && find . -mindepth 1 -type d | sort | sed 's|^\./|  - |' )
    printf '\n## 文件清单\n\n```\n'
    ( cd "$pkg" && find . -type f ! -name README.md | sort | sed 's|^\./||' )
    printf '```\n\n## 说明\n\n%s\n' "$body"
  } > "$pkg/README.md"
}

write_readme "$P1" \
  "工业产线故障预测预警系统（源码包）" \
  "覆盖「时序采集 → 异常/越限检测 → 设备健康度与退化预测 → 告警与检修闭环」的完整链路。" \
  "- 接口：\`/api/v1/equipment/pdm/*\`、\`/api/v1/ts/*\`、\`/api/v1/spc/*\`、\`/api/v1/alarm/*\`、\`/api/v1/inspect/*\`
- 核心服务：\`services/pdm.py\`（预测性维护）、\`services/ts_anomaly.py\`（时序异常检测）、\`services/health_snapshot.py\`（健康度快照）、\`services/alarm.py\`（告警）
- 技能：\`jac-predictive-maintenance\`、\`jac-anomaly-detection\`、\`paint-anomaly-scan\`、\`jac-spc\`、\`jac-tdengine-skill\`
- 前端：\`views/maintenance/\`（健康度 / 时序异常 / 车间健康）、\`AlarmCenter.vue\`、\`Spc.vue\`、\`Inspect.vue\`
- 规则：\`conf/ts_anomaly_rules.json\`、\`conf/inspect_plans.json\`

打包内容为源码与配置，不含 \`node_modules\`、数据库、日志与镜像 tar。"

write_readme "$P2" \
  "工厂生产态势可视化智能管控平台（源码包）" \
  "覆盖「总览看板 / 全链追溯 / 供应链质量 / IQC / 整改闭环 / OEE / 数据底座」的生产管控视角。" \
  "- 接口：\`/api/v1/overview/*\`、\`/api/v1/trace/*\`、\`/api/v1/supplier/*\`、\`/api/v1/iqc/*\`、\`/api/v1/rectify/*\`、\`/api/v1/oee/*\`、\`/api/v1/datahub/*\`
- 核心服务：\`services/overview.py\`（态势总览）、\`services/trace.py\`（追溯）、\`services/supplier_*.py\`（供应商评分/T1/SPC/告警）、\`services/rectify.py\`（整改）、\`services/datahub.py\`
- 技能：\`jac-oee-readiness\`、\`jac-supplier-quality\`、\`jac-traceability\`、\`jac-yield-defect\`、\`jac-data-quality\`、\`jac-capa-closure\`
- 前端：\`Overview.vue\`、\`Trace.vue\`、\`Supplier.vue\`、\`Rectify.vue\`、\`RootCause.vue\`、\`DataHub.vue\`、\`DataFoundation.vue\`
- 数据契约与字典：\`db_schema/\`、\`dict/\`、\`docs/涂装域数据契约.md\`

打包内容为源码与配置，不含 \`node_modules\`、数据库、日志与镜像 tar。"

write_readme "$P3" \
  "工业领域大模型智能问答 Agent 系统（源码包）" \
  "覆盖「对话编排 → 意图路由 → 多智能体协同 → 技能/工具调用 → 流式回答与产物渲染」的 Agent 链路。" \
  "- 入口：\`server.py\`（FastAPI + DeepAgent 装配）
- 核心：\`core/llm_runtime.py\`（模型）、\`core/chat_runtime.py\`（会话编排）、\`core/skill_bridge.py\`（技能子进程桥）、\`core/tool_guard.py\`（工具护栏）、\`core/attachment_runtime.py\` + \`doc_parse.py\`（附件/文档解析）
- 智能体：\`subagents/\`（query_router / query_rewriter / rca_investigator / spc_analyst / report_builder / paint_diagnose …）与 \`subagents/prompts/\`
- 提示词：\`prompts/system_main.py\`、\`prompts/tools.py\`
- 接口：\`/chat/*\`、\`/api/v1/qa/*\`、\`/api/v1/conversation/*\`、\`/api/v1/kb/*\`
- 前端：\`views/Ask.vue\`、\`components/ask/\`、\`chat/stream.js\`（SSE）、\`store/chat.js\`
- 技能库：\`skills/\` 全部（SKILL.md 即领域知识口径）

打包内容为源码与配置，不含 \`node_modules\`、聊天记录、日志与模型密钥。\`.env*\` 已排除。"

for pkg in "$P1" "$P2" "$P3"; do clean_pycache "$pkg"; done

log "写出压缩包到 ${OUT_DIR}"
for pair in "$P1:jac-predict-warn:1" "$P2:jac-production-ops:2" "$P3:jac-agent-qa:3"; do
  IFS=':' read -r dir name _ <<<"$pair"
  tar -czf "$OUT_DIR/${name}.tar.gz" -C "$(dirname "$dir")" "$name"
  ok "${name}.tar.gz  $(du -h "$OUT_DIR/${name}.tar.gz" | cut -f1)  $(find "$dir" -type f | wc -l | tr -d ' ') 个文件"
done

printf '\n校验和：\n'
( cd "$OUT_DIR" && sha256sum ./*.tar.gz | tee SHA256SUMS )
