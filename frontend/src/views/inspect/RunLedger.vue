<script setup lang="ts">
/**
 * 巡检执行台账。
 *
 * ## 一行的含义
 *
 * `scanned` 是「本轮看过的数据量」，`hits` 是「命中规则的条数」，`newHits` 是
 * 「其中新建的告警条数」。三个数一起看才有意义：
 *
 * - `hits > 0 && newHits === 0` → 老问题还没闭环，巡检没有重复开单（去重生效）；
 * - `hits === 0` → 阈值没触发，或者窗口内没数据；
 * - `status === 'skipped'` → 同一个 cron 槽位已经跑过，本轮不重复执行。
 *
 * ## `skipped` 一定要在界面上说清楚
 *
 * 定时任务每分钟对一次表，手工点「执行」也可能撞到同一槽位。如果界面把
 * `skipped` 显示成失败，运维会以为巡检坏了，实际上正是幂等保护的正常表现。
 */
import { computed, inject, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { Refresh } from '@element-plus/icons-vue'
import { listPlans, listRuns, type InspectRun, type KindOption } from '@/api/inspect'
import { useRequestGuard } from '@/views/production/useRequestGuard.js'
import { RUN_STATUS_TEXT, RUN_TAG_TYPE } from './constants'
import RunDrawer from './RunDrawer.vue'

const tick = inject('inspectTick', ref(0))

const guard = useRequestGuard()
const rows = ref<InspectRun[]>([])
const loading = ref(false)
const failed = ref('')

const total = ref(0)
const page = ref(1)
const pageSize = ref(20)
const pages = ref(1)

const taskId = ref('')
const kind = ref('')
const status = ref('')

/** 计划清单只用来填「计划」下拉，失败不影响台账本身。 */
const planOptions = ref<{ taskId: string; name: string; kindName: string }[]>([])
const kindOptions = ref<KindOption[]>([])

const STATUS_OPTIONS = [
  { value: 'ok', label: '成功' },
  { value: 'skipped', label: '跳过' },
  { value: 'failed', label: '失败' },
  { value: 'running', label: '运行中' },
]

const drawerVisible = ref(false)
const activeRunId = ref('')

const load = async () => {
  const token = guard.begin()
  loading.value = true
  failed.value = ''
  try {
    const result = await listRuns({
      taskId: taskId.value,
      kind: kind.value,
      status: status.value,
      page: page.value,
      pageSize: pageSize.value,
    })
    if (!guard.isCurrent(token)) return
    rows.value = result.items
    total.value = result.total
    pages.value = result.pages
  } catch (error: any) {
    if (!guard.isCurrent(token)) return
    failed.value = error?.msg || '接口不可用'
  } finally {
    if (guard.isCurrent(token)) loading.value = false
  }
}

const loadOptions = async () => {
  try {
    const plans = await listPlans()
    planOptions.value = plans.items.map((plan) => ({
      taskId: plan.taskId,
      name: plan.name,
      kindName: plan.kindName,
    }))
    kindOptions.value = plans.kinds
  } catch {
    // 下拉只是辅助，列表接口自己的报错会显示在上方，这里静默
  }
}

/** 改筛选回到第一页：停在第 3 页看到空表是最容易被当成「没数据」的情形。 */
watch([taskId, kind, status, pageSize], () => {
  page.value = 1
  load()
})
watch(page, load)
watch(tick, load)
onBeforeUnmount(() => guard.invalidate())
onMounted(() => {
  load()
  loadOptions()
})

const openRun = (row: InspectRun) => {
  activeRunId.value = row.runId
  drawerVisible.value = true
}

const statusText = (value: string) => (RUN_STATUS_TEXT as any)[value] || value
const statusType = (value: string) => (RUN_TAG_TYPE as any)[value] || 'info'

/** 触发来源 → 人话。`cron` 是调度器，其它都是人点的。 */
const triggerText = (value: string) => {
  if (value === 'cron') return '定时'
  if (value === 'manual') return '手工'
  if (value === 'preview') return '预览'
  return value || '—'
}

const summary = computed(() => {
  const list = rows.value
  return {
    ok: list.filter((row) => row.status === 'ok').length,
    skipped: list.filter((row) => row.status === 'skipped').length,
    failed: list.filter((row) => row.status === 'failed').length,
    hits: list.reduce((sum, row) => sum + Number(row.hits || 0), 0),
  }
})

/** 时间列统一显示到秒，去掉年份（页面上都是近期数据）。 */
const shortTime = (value: string | null) => (value ? value.slice(5, 19) : '—')
</script>

<template>
  <section class="prod-page">
    <div class="prod-filter-bar">
      <span class="filter-label">计划</span>
      <el-select v-model="taskId" placeholder="全部计划" clearable size="small" style="width: 190px">
        <el-option
          v-for="option in planOptions"
          :key="option.taskId"
          :label="`${option.name}（${option.kindName}）`"
          :value="option.taskId"
        />
      </el-select>

      <span class="filter-label">种类</span>
      <el-select v-model="kind" placeholder="全部种类" clearable size="small" style="width: 130px">
        <el-option v-for="item in kindOptions" :key="item.kind" :label="item.name" :value="item.kind" />
      </el-select>

      <span class="filter-label">状态</span>
      <el-select v-model="status" placeholder="全部状态" clearable size="small" style="width: 110px">
        <el-option v-for="item in STATUS_OPTIONS" :key="item.value" :label="item.label" :value="item.value" />
      </el-select>

      <span class="filter-spacer" />

      <span class="muted">本页 {{ summary.ok }} 成功 · {{ summary.skipped }} 跳过 · {{ summary.failed }} 失败 · 命中 {{ summary.hits }}</span>
      <el-button :icon="Refresh" size="small" :loading="loading" @click="load">刷新</el-button>
    </div>

    <div class="prod-grid">
      <el-alert
        v-if="failed"
        type="error"
        :closable="false"
        show-icon
        :title="`执行台账不可用：${failed}`"
      />

      <section class="prod-panel ins-panel--fill">
        <div class="prod-panel__head">
          <div>
            <h3>执行记录</h3>
            <p>共 {{ total }} 次；同一计划同一 cron 槽位只会有一条记录</p>
          </div>
        </div>

        <div class="ins-table">
          <el-table
            v-if="rows.length || loading"
            v-loading="loading"
            :data="rows"
            size="small"
            row-key="runId"
            border
            height="100%"
            empty-text="还没有执行记录：可以到「巡检计划与调度」点一次「执行」"
            @row-click="openRun"
          >
            <el-table-column label="执行时间" width="130">
              <template #default="{ row }">
                <span class="mono">{{ shortTime(row.scheduledAt || row.startedAt) }}</span>
              </template>
            </el-table-column>

            <el-table-column label="计划" min-width="190">
              <template #default="{ row }">
                <div class="ins-cell">
                  <strong>{{ row.taskId }}</strong>
                  <div class="ins-cell-sub">
                    <el-tag size="small" effect="plain">{{ row.kindName }}</el-tag>
                    <span class="muted">{{ triggerText(row.trigger) }}</span>
                  </div>
                </div>
              </template>
            </el-table-column>

            <el-table-column label="状态" width="90" align="center">
              <template #default="{ row }">
                <el-tag size="small" :type="statusType(row.status)" effect="plain">
                  {{ statusText(row.status) }}
                </el-tag>
              </template>
            </el-table-column>

            <el-table-column label="耗时" width="86" align="right">
              <template #default="{ row }">
                <span class="mono">{{ row.elapsedMs == null ? '—' : `${row.elapsedMs} ms` }}</span>
              </template>
            </el-table-column>

            <el-table-column label="扫描" width="76" align="right">
              <template #default="{ row }"><span class="mono">{{ row.scanned }}</span></template>
            </el-table-column>

            <el-table-column label="命中" width="76" align="right">
              <template #default="{ row }">
                <span class="mono" :class="{ 'ins-hot': row.hits > 0 }">{{ row.hits }}</span>
              </template>
            </el-table-column>

            <el-table-column label="新增" width="76" align="right">
              <template #default="{ row }">
                <span class="mono" :class="{ 'ins-hot': row.newHits > 0 }">{{ row.newHits }}</span>
              </template>
            </el-table-column>

            <el-table-column label="已解决" width="76" align="right">
              <template #default="{ row }"><span class="mono">{{ row.resolved }}</span></template>
            </el-table-column>

            <el-table-column label="通知" width="76" align="right">
              <template #default="{ row }"><span class="mono">{{ row.notified }}</span></template>
            </el-table-column>

            <el-table-column label="说明" min-width="180">
              <template #default="{ row }">
                <span v-if="row.error" class="ins-fail" :title="row.error">{{ row.error }}</span>
                <span v-else-if="row.meta?.note" class="muted">{{ row.meta.note }}</span>
                <span v-else class="muted">{{ row.meta?.watermarkFrom ? `窗口起点 ${shortTime(row.meta.watermarkFrom)}` : '—' }}</span>
              </template>
            </el-table-column>

            <el-table-column label="" width="66" align="right">
              <template #default>
                <span class="ins-link">详情</span>
              </template>
            </el-table-column>
          </el-table>
        </div>

        <div v-if="total > pageSize" class="ins-pager">
          <el-pagination
            v-model:current-page="page"
            v-model:page-size="pageSize"
            :total="total"
            :page-sizes="[20, 50, 100]"
            layout="total, sizes, prev, pager, next"
            background
            small
          />
          <span class="muted">共 {{ pages }} 页</span>
        </div>
      </section>
    </div>

    <RunDrawer v-model="drawerVisible" :run-id="activeRunId" />
  </section>
</template>

<style scoped lang="scss">
@use '@/views/production/shared' as *;

.prod-grid {
  grid-template-columns: minmax(0, 1fr);
}

.ins-panel--fill {
  display: flex;
  flex-direction: column;
  min-height: 0;
}

.ins-table {
  flex: 1;
  min-height: 240px;
  overflow: hidden;

  :deep(.el-table__row) {
    cursor: pointer;
  }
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

.ins-hot {
  font-weight: 600;
  color: #d48a17;
}

.ins-fail {
  display: inline-block;
  max-width: 100%;
  overflow: hidden;
  color: #d43030;
  text-overflow: ellipsis;
  white-space: nowrap;
  vertical-align: bottom;
}

.ins-link {
  font-size: 12px;
  color: var(--el-color-primary);
}

.ins-pager {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: flex-end;
  gap: 8px;
  padding-top: 8px;
  flex: 0 0 auto;
}
</style>
