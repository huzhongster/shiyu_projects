<script setup lang="ts">
/**
 * 巡检计划与调度。
 *
 * ## 三条界面规则
 *
 * 1. **`skipped` 是成功**。同一 cron 槽位只跑一次，手工点第二下必然 `skipped`。
 *    这里统一按「本轮已执行过，跳过」提示，不弹红。
 * 2. **`cronValid=false` 不许静默**。库里若有历史脏 cron，调度器不会注册它，
 *    计划永远不会自己跑。红色标签 + 提示文案，比「没反应」好排查。
 * 3. **改参数是整份替换**。`params` 后端不做深合并，弹窗里给的是完整 JSON，
 *    `JSON.parse` 失败就拦在本地 —— 不要送去让后端 400。
 */
import { computed, inject, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Refresh, VideoPlay } from '@element-plus/icons-vue'
import {
  listPlans,
  runAll,
  runPlan,
  updatePlan,
  type InspectPlan,
  type KindOption,
  type RunResult,
} from '@/api/inspect'
import { useRequestGuard } from '@/views/production/useRequestGuard.js'
import { OPERATOR, RUN_STATUS_TEXT, RUN_TAG_TYPE, TRIGGER_PREVIEW } from './constants'
// 参数摘要的键名映射（纯展示，可单测）
import { paramSummary } from './params'
import InspectLevelTag from './InspectLevelTag.vue'
import PlanEditDialog from './PlanEditDialog.vue'
import SchedulerPanel from './SchedulerPanel.vue'

const tick = inject('inspectTick', ref(0))

const guard = useRequestGuard()
const rows = ref<InspectPlan[]>([])
const kinds = ref<KindOption[]>([])
const total = ref(0)
const enabled = ref(0)
const loading = ref(false)
const failed = ref('')

const kind = ref('')
const enabledOnly = ref(false)

/** 正在跑的计划 id（行内按钮 loading）；`__all__` 表示一键全跑。 */
const runningId = ref('')

/** 编辑弹窗 */
const editVisible = ref(false)
const editing = ref<InspectPlan | null>(null)

/** 预览结果弹窗 */
const previewVisible = ref(false)
const preview = ref<RunResult | null>(null)
const previewTitle = ref('')

const load = async () => {
  const token = guard.begin()
  loading.value = true
  failed.value = ''
  try {
    const page = await listPlans({ kind: kind.value, enabledOnly: enabledOnly.value })
    if (!guard.isCurrent(token)) return
    rows.value = page.items
    kinds.value = page.kinds
    total.value = page.total
    enabled.value = page.enabled
  } catch (error: any) {
    if (!guard.isCurrent(token)) return
    failed.value = error?.msg || '接口不可用'
  } finally {
    if (guard.isCurrent(token)) loading.value = false
  }
}

watch([kind, enabledOnly], load)
watch(tick, load)
onBeforeUnmount(() => guard.invalidate())
onMounted(load)

/** 种类下拉：以清单接口返回的 `kinds` 为准，不在前端写死。 */
const kindOptions = computed(() => kinds.value)

/**
 * 参数字段的中文摘要。
 *
 * 只做「键名 → 人话」的翻译，不做任何推导：拿不到就跳过那一段，绝不补默认值，
 * 否则界面上会出现和 `conf/inspect_plans.json` 不一致的数字。
 * 映射表与实现见 `./params.js`（抽出去是为了能直接单测）。
 */
const summaryOf = (row: InspectPlan) => paramSummary(row.kind, row.params || {})

const statusTag = (status: string | null) => (status ? (RUN_TAG_TYPE as any)[status] || 'info' : 'info')

const statusText = (status: string | null) => (status ? (RUN_STATUS_TEXT as any)[status] || status : '未运行')

/** 计划启用开关：直接写库，失败就把开关拨回去（`load()` 重拉真值）。 */
const toggleEnabled = async (row: InspectPlan, next: boolean) => {
  row.enabled = next
  try {
    const updated = await updatePlan(row.taskId, { enabled: next, operator: OPERATOR })
    Object.assign(row, updated)
    ElMessage.success(`${row.name} 已${next ? '启用' : '停用'}`)
    tick.value += 1
  } catch (error: any) {
    ElMessage.error(error?.msg || '启用状态未能保存')
    await load()
  }
}

/** 预览：`dry_run` 零写入，只拿 findings 看看这一轮会命中什么。 */
const doPreview = async (row: InspectPlan) => {
  runningId.value = row.taskId
  try {
    const result = await runPlan(row.taskId, { dryRun: true, trigger: TRIGGER_PREVIEW, notify: false })
    preview.value = result
    previewTitle.value = `${row.name} · 预览`
    previewVisible.value = true
    if (result.status === 'failed') ElMessage.error(result.error || '预览失败')
  } catch (error: any) {
    ElMessage.error(error?.msg || '预览失败')
  } finally {
    runningId.value = ''
  }
}

/**
 * 立即执行。`status==='skipped'` 说明这个 cron 槽位已经跑过 —— 幂等命中，
 * 用 info 提示而不是 error。
 */
const doRun = async (row: InspectPlan) => {
  try {
    await ElMessageBox.confirm(
      `立即执行「${row.name}」？会写入执行台账与告警记录，并按通知配置发送提醒。`,
      '执行巡检',
      { type: 'warning', confirmButtonText: '执行', cancelButtonText: '取消' },
    )
  } catch {
    return
  }
  runningId.value = row.taskId
  try {
    const result = await runPlan(row.taskId, { trigger: 'manual' })
    reportRun(row, result)
    await load()
    tick.value += 1
  } catch (error: any) {
    ElMessage.error(error?.msg || '执行失败')
  } finally {
    runningId.value = ''
  }
}

/** 一键全跑 / 全部预览。 */
const doRunAll = async (dryRun: boolean) => {
  if (!dryRun) {
    try {
      await ElMessageBox.confirm(
        `对当前筛选下的全部启用计划各跑一次？${kind.value ? `（仅 ${kind.value} 类）` : ''}会写入台账与告警。`,
        '一键执行',
        { type: 'warning', confirmButtonText: '执行', cancelButtonText: '取消' },
      )
    } catch {
      return
    }
  }
  runningId.value = '__all__'
  try {
    const result = await runAll({ kinds: kind.value || undefined, trigger: dryRun ? TRIGGER_PREVIEW : 'manual', dryRun })
    const head = dryRun
      ? `预览完成：${result.dry}/${result.total} 条已扫描（零写入）`
      : `执行完成：${result.ok} 成功 · ${result.skipped} 跳过 · ${result.failed} 失败`
    const hits = result.items.reduce((sum, item) => sum + Number(item.hits || 0), 0)
    const message = `${head}，命中 ${hits} 条`
    if (result.failed) ElMessage.warning(message)
    else ElMessage.success(message)
    await load()
    tick.value += 1
  } catch (error: any) {
    ElMessage.error(error?.msg || '批量执行失败')
  } finally {
    runningId.value = ''
  }
}

/**
 * 结果提示。
 *
 * `ok` / `skipped` / `dry-run` 都不是错误；只有 `failed` 才走 error 色。
 */
const reportRun = (row: InspectPlan, result: RunResult) => {
  if (result.status === 'failed') {
    ElMessage.error(`${row.name} 执行失败：${result.error || '未知原因'}`)
    return
  }
  if (result.status === 'skipped') {
    ElMessage.info(`${row.name}：本轮已执行过，跳过（幂等，不是错误）`)
    return
  }
  ElMessage.success(
    `${row.name}：扫描 ${result.scanned ?? 0} 条，命中 ${result.hits ?? 0} 条，新增 ${result.newHits ?? 0} 条`,
  )
}

const openEdit = (row: InspectPlan) => {
  editing.value = row
  editVisible.value = true
}

/** 弹窗保存成功后：用返回值覆盖行，避免再补一次列表请求。 */
const onSaved = (updated: InspectPlan) => {
  const index = rows.value.findIndex((item) => item.taskId === updated.taskId)
  if (index >= 0) rows.value[index] = { ...rows.value[index], ...updated }
  tick.value += 1
}

/** 调度器面板自己刷新完，顺手把外壳 KPI 也拉一遍。 */
const onSchedulerRefresh = () => {
  tick.value += 1
}
</script>

<template>
  <section class="prod-page">
    <!-- ── 筛选条 ───────────────────────────────────────────────── -->
    <div class="prod-filter-bar">
      <span class="filter-label">巡检种类</span>
      <el-select v-model="kind" placeholder="全部种类" clearable size="small" style="width: 150px">
        <el-option v-for="item in kindOptions" :key="item.kind" :label="item.name" :value="item.kind" />
      </el-select>

      <el-checkbox v-model="enabledOnly" size="small">只看启用</el-checkbox>

      <el-tag type="info" effect="plain" size="small">
        共 {{ total }} 条 · 启用 {{ enabled }}
      </el-tag>

      <span class="filter-spacer" />

      <el-button :icon="Refresh" size="small" :loading="loading" @click="load">刷新</el-button>
      <el-button
        size="small"
        :loading="runningId === '__all__'"
        :disabled="!!runningId"
        @click="doRunAll(true)"
      >
        全部预览
      </el-button>
      <el-button
        type="primary"
        :icon="VideoPlay"
        size="small"
        :loading="runningId === '__all__'"
        :disabled="!!runningId"
        @click="doRunAll(false)"
      >
        一键执行
      </el-button>
    </div>

    <!-- ── 主体：左计划表 / 右调度器 ─────────────────────────────── -->
    <div class="prod-split">
      <div class="prod-grid">
        <el-alert
          v-if="failed"
          type="error"
          :closable="false"
          show-icon
          :title="`计划列表不可用：${failed}`"
        />

        <section class="prod-panel ins-panel--fill">
          <div class="prod-panel__head">
            <div>
              <h3>巡检计划</h3>
              <p>每条计划一个 cron 表达式，由进程内调度器注册；改完立刻生效，不用重启</p>
            </div>
          </div>

          <div class="ins-table">
            <el-table
              v-if="rows.length || loading"
              v-loading="loading"
              :data="rows"
              size="small"
              row-key="taskId"
              border
              height="100%"
              empty-text="该筛选下没有计划"
            >
              <el-table-column label="计划" min-width="210">
                <template #default="{ row }">
                  <div class="ins-cell">
                    <strong>{{ row.name }}</strong>
                    <div class="ins-cell-sub">
                      <el-tag size="small" effect="plain">{{ row.kindName }}</el-tag>
                      <span class="mono muted">{{ row.taskId }}</span>
                    </div>
                  </div>
                </template>
              </el-table-column>

              <el-table-column label="周期" width="150">
                <template #default="{ row }">
                  <div class="ins-cell">
                    <span class="mono">{{ row.cron }}</span>
                    <div class="ins-cell-sub">
                      <el-tag v-if="row.cronValid" size="small" type="info" effect="plain">已校验</el-tag>
                      <el-tag v-else size="small" type="danger" effect="plain">cron 非法 · 不会执行</el-tag>
                    </div>
                  </div>
                </template>
              </el-table-column>

              <el-table-column label="参数" min-width="200">
                <template #default="{ row }">
                  <el-tooltip placement="top-start" :show-after="300">
                    <template #content>
                      <pre class="ins-pre">{{ JSON.stringify(row.params || {}, null, 2) }}</pre>
                    </template>
                    <span class="ins-params">{{ summaryOf(row) }}</span>
                  </el-tooltip>
                </template>
              </el-table-column>

              <el-table-column label="启用" width="72" align="center">
                <template #default="{ row }">
                  <el-switch
                    :model-value="row.enabled"
                    size="small"
                    @update:model-value="(value: boolean) => toggleEnabled(row, value)"
                  />
                </template>
              </el-table-column>

              <el-table-column label="下次执行" width="130">
                <template #default="{ row }">
                  <span v-if="row.nextRunAt" class="mono">{{ row.nextRunAt }}</span>
                  <span v-else class="muted">—</span>
                </template>
              </el-table-column>

              <el-table-column label="上次执行" min-width="170">
                <template #default="{ row }">
                  <div class="ins-cell">
                    <span class="mono">{{ row.lastRunAt ? row.lastRunAt.slice(5, 19) : '—' }}</span>
                    <div class="ins-cell-sub">
                      <el-tag size="small" :type="statusTag(row.lastStatus)" effect="plain">
                        {{ statusText(row.lastStatus) }}
                      </el-tag>
                      <span class="muted">命中 {{ row.lastHits }}</span>
                    </div>
                    <el-tooltip v-if="row.lastError" :content="row.lastError" placement="top">
                      <span class="ins-err">最近一次报错</span>
                    </el-tooltip>
                  </div>
                </template>
              </el-table-column>

              <el-table-column label="操作" width="176" align="right">
                <template #default="{ row }">
                  <el-button link type="primary" size="small" :loading="runningId === row.taskId" @click="doPreview(row)">
                    预览
                  </el-button>
                  <el-button link type="primary" size="small" :disabled="!!runningId" @click="doRun(row)">
                    执行
                  </el-button>
                  <el-button link type="primary" size="small" @click="openEdit(row)">编辑</el-button>
                </template>
              </el-table-column>
            </el-table>
          </div>
        </section>
      </div>

      <SchedulerPanel @refresh="onSchedulerRefresh" />
    </div>

    <!-- ── 编辑弹窗 ─────────────────────────────────────────────── -->
    <PlanEditDialog v-model="editVisible" :plan="editing" @saved="onSaved" />

    <!-- ── 预览结果 ─────────────────────────────────────────────── -->
    <el-dialog v-model="previewVisible" :title="previewTitle" width="720px" top="8vh">
      <template v-if="preview">
        <el-alert
          v-if="preview.status === 'failed'"
          type="error"
          :closable="false"
          show-icon
          :title="preview.error || '预览失败'"
        />
        <template v-else>
          <div class="ins-preview-kpi">
            <span>计划扫描 <strong>{{ preview.scanned ?? 0 }}</strong> 条</span>
            <span>命中 <strong>{{ preview.hits ?? 0 }}</strong> 条</span>
            <span>新增 <strong>{{ preview.newHits ?? 0 }}</strong> 条</span>
            <el-tag size="small" type="success" effect="plain">零写入预览</el-tag>
          </div>
          <div v-if="preview.findings?.length" class="ins-preview-list">
            <div
              v-for="(item, index) in preview.findings"
              :key="index"
              class="ins-preview-item"
              :class="{ 'is-alarm': item.level === '红灯' || item.level === '判异' }"
            >
              <div class="ins-preview-head">
                <InspectLevelTag :level="item.level" />
                <span class="ins-preview-title">{{ item.title }}</span>
              </div>
              <div class="ins-preview-meta">
                <span class="mono">对象 {{ item.subject }}</span>
                <span class="mono">规则 {{ item.ruleCode }}</span>
                <span v-if="item.bucket" class="mono">桶 {{ item.bucket }}</span>
              </div>
              <p v-if="item.detail" class="ins-preview-detail">{{ item.detail }}</p>
            </div>
          </div>
          <el-empty v-else :image-size="72" description="这一轮没有命中：阈值未触发，或被静默 / 已闭环" />
        </template>
      </template>
      <template #footer>
        <el-button size="small" @click="previewVisible = false">关闭</el-button>
      </template>
    </el-dialog>
  </section>
</template>

<style scoped lang="scss">
@use '@/views/production/shared' as *;

/* `prod-grid` 默认按行堆叠，这里只要一个面板占满高度 */
.prod-grid {
  grid-template-columns: minmax(0, 1fr);
}

.ins-panel--fill {
  display: flex;
  flex-direction: column;
  min-height: 0;
}

/* 表格自己滚：`el-table height="100%"` 需要一个高度确定且允许收缩的容器 */
.ins-table {
  flex: 1;
  min-height: 240px;
  overflow: hidden;
}

.ins-cell {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}

.ins-cell-sub {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  font-size: 12px;
}

.ins-params {
  display: block;
  overflow: hidden;
  font-size: 12px;
  color: #4a5b6d;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.ins-err {
  font-size: 11px;
  color: #d43030;
  cursor: help;
}

.ins-pre {
  max-width: 420px;
  max-height: 320px;
  margin: 0;
  overflow: auto;
  font-family: var(--el-font-family-mono, monospace);
  font-size: 12px;
  line-height: 1.5;
  white-space: pre-wrap;
}

.ins-preview-kpi {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px 18px;
  padding-bottom: 8px;
  font-size: 13px;
  color: #4a5b6d;
  border-bottom: 1px solid var(--el-border-color-lighter);

  strong {
    font-size: 15px;
    color: #1f2d3d;
  }
}

.ins-preview-list {
  max-height: 56vh;
  overflow-y: auto;
}

.ins-preview-item {
  padding: 8px 10px;
  border-bottom: 1px dashed var(--el-border-color-lighter);

  &.is-alarm {
    border-left: 3px solid #d92d20;
    background: #fff5f4;
  }
}

.ins-preview-head {
  display: flex;
  align-items: center;
  gap: 8px;
}

.ins-preview-title {
  font-size: 13px;
  font-weight: 600;
  color: #1f2d3d;
}

.ins-preview-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 14px;
  margin-top: 4px;
  font-size: 12px;
  color: #6b7785;
}

.ins-preview-detail {
  margin: 4px 0 0;
  font-size: 12px;
  line-height: 1.6;
  color: #4a5b6d;
}
</style>
