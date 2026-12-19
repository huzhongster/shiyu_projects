#!/usr/bin/env bash
# ==============================================================================
# deepagent_plc 模板拷贝脚本 — 为每一家新公司生成一套独立的 DeepAgent 系统
# ==============================================================================
# 用法:
#   bash copy_template.sh /path/to/目标项目根目录 [选项]
#
# 选项:
#   --with-static    拷贝 static/ 模型库（约 890MB：PPOCR OCR 模型 + 文本嵌入模型 +
#                   vectors.db，设备文档 RAG/OCR 功能需要；不传则仅建空目录）
#   --with-examples  拷贝 skills/company-fault-analysis 下 adient(安道拓)/haili(海力)
#                   参考案例子目录（新公司定制分析的样板）
#   --with-tests     拷贝 tests/ 与根目录 test_*.py 测试脚本
#   --with-charts    拷贝图表生成辅助脚本（gen_charts_v2.py / gen_oee_charts.py 等）
#   --with-migration 拷贝数据导入迁移脚本（import_excel_to_mysql.py 等）
#   --dry-run        仅打印将拷贝/排除的内容清单，不实际执行
#
# 示例:
#   bash copy_template.sh /root/projects/company_abc
#   bash copy_template.sh /root/projects/company_abc --with-static --with-examples
# ==============================================================================

set -euo pipefail

# ── 路径解析 ──
SRC_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [[ $# -lt 1 ]]; then
    echo "用法: bash copy_template.sh <目标项目根目录> [选项]"
    exit 1
fi
DST_DIR="$1"
shift

# ── 选项解析 ──
WITH_STATIC=0
WITH_EXAMPLES=0
WITH_TESTS=0
WITH_CHARTS=0
WITH_MIGRATION=0
DRY_RUN=0
for arg in "$@"; do
    case "$arg" in
        --with-static)    WITH_STATIC=1 ;;
        --with-examples)  WITH_EXAMPLES=1 ;;
        --with-tests)     WITH_TESTS=1 ;;
        --with-charts)    WITH_CHARTS=1 ;;
        --with-migration) WITH_MIGRATION=1 ;;
        --dry-run)        DRY_RUN=1 ;;
        *) echo "未知选项: $arg"; exit 1 ;;
    esac
done

echo "源项目: $SRC_DIR"
echo "目标项目: $DST_DIR"
echo "----------------------------------------"

# ── 基础排除清单（冗余 / 运行时产物 / 公司私有数据）──
EXCLUDES=(
    --exclude='.git/'
    --exclude='.pytest_cache/'
    --exclude='__pycache__/'
    --exclude='*.pyc'
    # 终端输出 / 日志重定向文件
    --exclude='err'
    --exclude='err.*'
    --exclude='out'
    --exclude='out.*'
    --exclude='nohup.out'
    # 临时文件
    --exclude='temp*'
    --exclude='temp1_dir*'
    --exclude='*.xlsx'                # 客户 Excel 数据
    --exclude='*.pdf'                 # 根目录历史报告 PDF
    --exclude='alarm_analysis_report*.md'
    --exclude='对话历史*接口文档*.md'  # 根目录 API 文档（api_docs/ 已含同类文档）
    # 运行时数据目录（只拷贝目录骨架，不拷贝内容）
    --exclude='data/'
    --exclude='log/'
    --exclude='skills/log/'
    --exclude='large_tool_results/'
    # 空目录 / 占位目录
    --exclude='frontend/'
    --exclude='root/'
    --exclude='app/'
    # 静态模型库（默认不拷，--with-static 时放开）
    --exclude='static/'
    # 公司定制技能子目录（默认不拷，--with-examples 时放开）
    --exclude='skills/company-fault-analysis/adient/'
    --exclude='skills/company-fault-analysis/haili/'
    # 根目录辅助脚本（默认不拷，按需放开：--with-charts / --with-migration / --with-tests）
    --exclude='gen_charts_v2.py'
    --exclude='gen_oee_charts.py'
    --exclude='run_charts.py'
    --exclude='run_charts.sh'
    --exclude='run_gen_charts.sh'
    --exclude='run_equip_compare.py'
    --exclude='import_excel_to_mysql.py'
    --exclude='import_line_resources.py'
    --exclude='migrate_add_user_id.py'
    --exclude='runner.py'
    --exclude='start_monitor.sh'      # 内含硬编码路径，需按新公司目录改写
    --exclude='tests/'
    --exclude='test_*.py'
)

# ── 按需选项追加排除/放开 ──
OPTIONAL_FILES=()

# 从排除清单中移除指定模式（放开某项内容）
# 注意: EXCLUDES 数组字面量中的单引号会被 bash 剥离，故此处传不带引号的模式
remove_pattern() {
    local pat="$1"
    local out=()
    for e in "${EXCLUDES[@]}"; do
        if [[ "$e" != "$pat" ]]; then out+=("$e"); fi
    done
    EXCLUDES=("${out[@]}")
}

if [[ "$WITH_STATIC" == "1" ]]; then
    remove_pattern "--exclude=static/"
fi
if [[ "$WITH_EXAMPLES" == "1" ]]; then
    remove_pattern "--exclude=skills/company-fault-analysis/adient/"
    remove_pattern "--exclude=skills/company-fault-analysis/haili/"
fi
if [[ "$WITH_TESTS" == "1" ]]; then
    remove_pattern "--exclude=tests/"
    remove_pattern "--exclude=test_*.py"
fi
if [[ "$WITH_CHARTS" == "1" ]]; then
    OPTIONAL_FILES+=(gen_charts_v2.py gen_oee_charts.py run_charts.py run_charts.sh run_gen_charts.sh run_equip_compare.py)
fi
if [[ "$WITH_MIGRATION" == "1" ]]; then
    OPTIONAL_FILES+=(import_excel_to_mysql.py import_line_resources.py migrate_add_user_id.py)
fi

# ── Dry-run 模式：打印排除/包含决策 ──
if [[ "$DRY_RUN" == "1" ]]; then
    echo "[DRY-RUN] 将排除以下模式:"
    for e in "${EXCLUDES[@]}"; do echo "  $e"; done
    if [[ ${#OPTIONAL_FILES[@]} -gt 0 ]]; then
        echo "[DRY-RUN] 将额外拷贝根目录文件: ${OPTIONAL_FILES[*]}"
    fi
    echo "[DRY-RUN] 目录骨架将创建: data/Log/Log data/documents data/ontology_imports data/output log/output skills/log/output static/{dict,ppocr-v5,sentence-transformer}"
    echo "[DRY-RUN] 完成（未执行实际拷贝）"
    exit 0
fi

# ── 目标目录准备 ──
mkdir -p "$DST_DIR"

# ── 执行拷贝 ──
echo ">>> 拷贝核心框架代码 ..."
rsync -a "${EXCLUDES[@]}" "$SRC_DIR/" "$DST_DIR/"

# ── 按需追加根目录辅助脚本 ──
for f in "${OPTIONAL_FILES[@]}"; do
    if [[ -f "$SRC_DIR/$f" ]]; then
        echo ">>> 拷贝辅助脚本: $f"
        cp "$SRC_DIR/$f" "$DST_DIR/$f"
    fi
done

# ── 创建运行时目录骨架（新公司首次启动即用）──
echo ">>> 创建运行时目录骨架 ..."
mkdir -p \
    "$DST_DIR/data/Log/Log" \
    "$DST_DIR/data/documents" \
    "$DST_DIR/data/ontology_imports" \
    "$DST_DIR/data/output" \
    "$DST_DIR/log/output" \
    "$DST_DIR/skills/log/output" \
    "$DST_DIR/static/dict" \
    "$DST_DIR/static/ppocr-v5" \
    "$DST_DIR/static/sentence-transformer"

echo "========================================"
echo "✅ 拷贝完成 → $DST_DIR"
echo ""
echo "下一步（新公司初始化）:"
echo "  1. 编辑 config/llm_config.json      — 配置 LLM 模型/密钥"
echo "  2. 编辑 core/config_manager.py      — 配置 MySQL/InfluxDB 连接"
echo "  3. 编辑 config/notify_config.json / sms_config.json — 告警渠道"
echo "  4. 编辑 config/device_doc_config.json — 设备文档知识库路径"
echo "  5. tools/company_analysis.py        — 在 COMPANY_REGISTRY 注册新公司"
echo "  6. skills/company-fault-analysis/   — 新建公司子目录（参考 adient/haili）"
echo ""
echo "启动: cd $DST_DIR && pip install -r requirements.txt && python server.py"
