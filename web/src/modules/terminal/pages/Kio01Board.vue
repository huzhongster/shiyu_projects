<script setup lang="ts">
/**
 * KIO-01 工位机看板（车间平板 / 大屏）。
 *
 * 说明：
 * - `TerminalLayout` 只有 `<main>`，没有页头，所以本页自带顶栏；
 * - `[data-device='kiosk']` 会把设计令牌切换成深色主题，所有颜色取自 token，
 *   不要写死色值，否则暗色下会看瞎；
 * - 看板数据 = `/kiosk/metrics`（产量指标）+ `/tasks`（在制工序）；
 * - 扫码先用 `/kiosk/scan/{code}`（支持工单/员工二维码），失败后回退成按工单号搜索，
 *   避免现场手输单号时只能干瞪眼；
 * - 每 30s 轮询一次，页面卸载时清理定时器。
 */
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'

import AppTag from '@/components/ui/AppTag.vue'
import { useAppStore } from '@/app/store'
import {
  formatQty,
  kioskApi,
  taskApi,
  toNumber,
  workOrderApi,
} from '@/services/workOrderApi'
import type { KioskMetrics, WorkOrderRow, WorkOrderTask } from '@/services/workOrderApi'
import CfgButton from '@/modules/cfg/components/CfgButton.vue'
import { errorMessage } from '@/modules/cfg/composables/useAsyncData'
import { taskStatusLabel, taskStatusTone } from '@/modules/wo/format'
import '@/modules/cfg/cfg.css'
import '@/modules/wo/wo.css'

const router = useRouter()
const store = useAppStore()

const metrics = ref<KioskMetrics>({})
const tasks = ref<WorkOrderTask[]>([])
const loading = ref(false)
const acting = ref(0)
const clock = ref('')
const scanCode = ref('')
const scanLoading = ref(false)
const scannedWo = ref<WorkOrderRow | null>(null)
const scannedTasks = ref<WorkOrderTask[]>([])
const scanError = ref('')

let timer: ReturnType<typeof setInterval> | null = null
let clockTimer: ReturnType<typeof setInterval> | null = null

/* ------------------------------------------------------------------ 指标 */
interface OutputRow { label?: string; goodQty?: number; defectQty?: number }

const outputRows = computed<OutputRow[]>(() => {
  const raw = metrics.value.output
  return Array.isArray(raw) ? (raw as OutputRow[]) : []
})

const totalGood = computed(() => outputRows.value.reduce((sum, row) => sum + toNumber(row.goodQty), 0))
const totalDefect = computed(() => outputRows.value.reduce((sum, row) => sum + toNumber(row.defectQty), 0))
const defectRate = computed(() => {
  const sum = totalGood.value + totalDefect.value
  return sum ? (totalDefect.value / sum) * 100 : 0
})

const runningCount = computed(() => tasks.value.filter((task) => task.status === 'RUNNING').length)
const waitingCount = computed(() =>
  tasks.value.filter((task) => task.status === 'READY' || task.status === 'DISPATCHED').length,
)

const topOutput = computed(() =>
  [...outputRows.value]
    .sort((a, b) => toNumber(b.goodQty) - toNumber(a.goodQty))
    .slice(0, 5),
)

/* ------------------------------------------------------------------ 数据 */
async function load(): Promise<void> {
  loading.value = true
  try {
    const [board, snapshot] = await Promise.all([
      taskApi.list({
        status: 'PENDING,READY,DISPATCHED,RUNNING',
        pageSize: 24,
        sort: 'planEndAt',
      }),
      kioskApi.metrics(),
    ])
    tasks.value = board.list
    metrics.value = snapshot ?? {}
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    loading.value = false
  }
}

function tick(): void {
  const now = new Date()
  clock.value = now.toLocaleTimeString('zh-CN', { hour12: false })
}

/* ------------------------------------------------------------------ 扫码 */
async function doScan(): Promise<void> {
  const code = scanCode.value.trim()
  if (!code) return
  scanLoading.value = true
  scanError.value = ''
  scannedWo.value = null
  scannedTasks.value = []
  try {
    const result = await kioskApi.scan(code)
    const wo = (result.workOrder ?? null) as WorkOrderRow | null
    if (result.type === 'WORK_ORDER' && wo) {
      scannedWo.value = wo
      scannedTasks.value = (result.tasks ?? []) as unknown as WorkOrderTask[]
    } else if (result.type === 'EMPLOYEE') {
      const employee = result.employee as { name?: string } | undefined
      store.notify(`已识别员工：${employee?.name ?? '—'}`, 'success')
    }
    scanCode.value = ''
  } catch {
    // 回退：按工单号/产品搜索
    try {
      const found = await workOrderApi.list({ keyword: code, pageSize: 1 })
      const hit = found.list[0]
      if (!hit) {
        scanError.value = `未识别的码：${code}`
        return
      }
      scannedWo.value = hit
      scannedTasks.value = await workOrderApi.tasks(hit.id)
      scanCode.value = ''
    } catch (err) {
      scanError.value = errorMessage(err)
    }
  } finally {
    scanLoading.value = false
  }
}

/* ------------------------------------------------------------------ 任务动作 */
async function quickAct(task: WorkOrderTask, kind: 'start' | 'finish'): Promise<void> {
  acting.value = task.id
  try {
    const payload = kind === 'finish'
      ? { goodQty: toNumber(task.remainingQty ?? toNumber(task.planQty) - toNumber(task.goodQty)) }
      : {}
    await (kind === 'start' ? taskApi.start(task.id) : taskApi.finish(task.id, payload))
    store.notify(`${task.processName ?? '工序'} ${kind === 'start' ? '已开工' : '已完工'}`, 'success')
    await load()
    if (scannedWo.value) scannedTasks.value = await workOrderApi.tasks(scannedWo.value.id)
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    acting.value = 0
  }
}

function backToList(): void {
  void router.push('/wo/WO-01')
}

onMounted(() => {
  tick()
  clockTimer = setInterval(tick, 1000)
  void load()
  timer = setInterval(() => void load(), 30_000)
})

onBeforeUnmount(() => {
  if (timer) clearInterval(timer)
  if (clockTimer) clearInterval(clockTimer)
})
</script>

<template>
  <div class="wo-kiosk" data-testid="kio-board">
    <!-- 顶栏 -->
    <header class="wo-kiosk__bar">
      <div class="wo-kiosk__brand">
        <span class="wo-kiosk__dot" />
        <div>
          <div class="wo-kiosk__title">{{ store.factoryName }}</div>
          <div class="wo-kiosk__sub">工位机 · 生产看板</div>
        </div>
      </div>
      <div class="wo-kiosk__clock">{{ clock }}</div>
      <div class="wo-kiosk__actions">
        <CfgButton variant="ghost" icon="refresh" :loading="loading" @click="load">刷新</CfgButton>
        <CfgButton variant="ghost" icon="arrow-up" @click="backToList">返回工单</CfgButton>
      </div>
    </header>

    <!-- 指标 -->
    <section class="wo-kiosk__metrics">
      <div class="wo-kiosk__metric">
        <span class="wo-kiosk__metric-label">合格产出</span>
        <span class="wo-kiosk__metric-value">{{ formatQty(totalGood) }}</span>
      </div>
      <div class="wo-kiosk__metric">
        <span class="wo-kiosk__metric-label">不良数量</span>
        <span class="wo-kiosk__metric-value">{{ formatQty(totalDefect) }}</span>
      </div>
      <div class="wo-kiosk__metric">
        <span class="wo-kiosk__metric-label">不良率</span>
        <span class="wo-kiosk__metric-value">{{ defectRate.toFixed(1) }}%</span>
      </div>
      <div class="wo-kiosk__metric">
        <span class="wo-kiosk__metric-label">进行中工序</span>
        <span class="wo-kiosk__metric-value">{{ runningCount }}</span>
      </div>
      <div class="wo-kiosk__metric">
        <span class="wo-kiosk__metric-label">待开工工序</span>
        <span class="wo-kiosk__metric-value">{{ waitingCount }}</span>
      </div>
      <div class="wo-kiosk__metric">
        <span class="wo-kiosk__metric-label">在制任务</span>
        <span class="wo-kiosk__metric-value">{{ tasks.length }}</span>
      </div>
    </section>

    <div class="wo-kiosk__body">
      <!-- 在制工序 -->
      <section class="wo-kiosk__panel">
        <div class="wo-kiosk__panel-head">
          <span>在制工序</span>
          <span class="cfg-muted">按计划完成时间排序 · 每 30 秒刷新</span>
        </div>
        <div class="wo-kiosk__grid">
          <article
            v-for="task in tasks"
            :key="task.id"
            class="wo-kiosk__card"
            :class="`wo-kiosk__card--${task.status.toLowerCase()}`"
          >
            <div class="wo-kiosk__card-head">
              <span class="wo-kiosk__card-no">{{ task.woNo ?? `#${task.woId}` }}</span>
              <AppTag :tone="taskStatusTone(task.status)" size="sm">
                {{ task.statusLabel || taskStatusLabel(task.status) }}
              </AppTag>
            </div>
            <div class="wo-kiosk__card-name">{{ task.processName ?? '工序' }}</div>
            <div class="wo-kiosk__card-meta">
              {{ task.productName ?? '—' }} · 负责人 {{ task.assigneeName ?? '未指派' }}
            </div>
            <div class="wo-kiosk__card-qty">
              <span>{{ formatQty(task.goodQty) }}</span>
              <span class="cfg-muted"> / {{ formatQty(task.planQty) }}</span>
            </div>
            <div class="wo-kiosk__card-ops">
              <CfgButton
                v-if="task.canStart"
                variant="primary"
                size="sm"
                icon="power"
                :loading="acting === task.id"
                @click="quickAct(task, 'start')"
              >开工</CfgButton>
              <CfgButton
                v-if="task.canFinish"
                variant="primary"
                size="sm"
                icon="check"
                :loading="acting === task.id"
                @click="quickAct(task, 'finish')"
              >完工</CfgButton>
            </div>
          </article>
          <p v-if="!tasks.length" class="wo-kiosk__empty">当前没有在制工序</p>
        </div>
      </section>

      <!-- 扫码 -->
      <aside class="wo-kiosk__panel wo-kiosk__panel--scan">
        <div class="wo-kiosk__panel-head">扫码</div>
        <div class="wo-kiosk__scan">
          <input
            v-model="scanCode"
            class="wo-kiosk__scan-input"
            type="text"
            placeholder="扫描工单/员工二维码，或输入工单号"
            @keyup.enter="doScan"
          />
          <CfgButton variant="primary" icon="hash" :loading="scanLoading" @click="doScan">查询</CfgButton>
        </div>
        <p v-if="scanError" class="wo-shortage" style="margin-top: var(--sp-2)">{{ scanError }}</p>

        <div v-if="scannedWo" class="wo-kiosk__scan-result">
          <div class="wo-kiosk__card-name">{{ scannedWo.woNo }}</div>
          <div class="wo-kiosk__card-meta">
            {{ scannedWo.productName ?? '—' }} · 计划 {{ formatQty(scannedWo.planQty) }}
          </div>
          <ul class="wo-kiosk__scan-tasks">
            <li v-for="task in scannedTasks" :key="task.id">
              <span>{{ task.seq }}. {{ task.processNameSnapshot ?? task.processName ?? '工序' }}</span>
              <AppTag :tone="taskStatusTone(task.status)" size="sm">{{ taskStatusLabel(task.status) }}</AppTag>
            </li>
          </ul>
        </div>

        <div v-if="topOutput.length" class="wo-kiosk__top">
          <div class="wo-kiosk__panel-head" style="padding: var(--sp-3) 0 var(--sp-2)">工序产出 TOP5</div>
          <div v-for="row in topOutput" :key="row.label" class="wo-kiosk__top-row">
            <span>{{ row.label ?? '—' }}</span>
            <span class="num">{{ formatQty(row.goodQty) }}</span>
          </div>
        </div>
      </aside>
    </div>
  </div>
</template>

<style scoped>
.wo-kiosk {
  display: flex;
  flex-direction: column;
  gap: var(--sp-4);
  min-height: 100vh;
  padding: var(--sp-4);
  background: var(--canvas);
  color: var(--text-1);
}
.wo-kiosk__bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-4);
  padding: var(--sp-3) var(--sp-4);
  background: var(--surface);
  border: 1px solid var(--line);
  border-radius: var(--r-nav);
}
.wo-kiosk__brand { display: flex; align-items: center; gap: var(--sp-3); }
.wo-kiosk__dot {
  width: 10px;
  height: 10px;
  border-radius: var(--r-full);
  background: var(--brand-500);
  box-shadow: 0 0 0 6px var(--brand-50);
}
.wo-kiosk__title { font-size: var(--fs-16); font-weight: 700; }
.wo-kiosk__sub { font-size: var(--fs-12); color: var(--text-3); }
.wo-kiosk__clock {
  font-family: var(--mono, monospace);
  font-size: var(--fs-20);
  font-weight: 700;
  letter-spacing: 1px;
  color: var(--brand-500);
}
.wo-kiosk__actions { display: flex; gap: var(--sp-2); }
.wo-kiosk__metrics {
  display: grid;
  grid-template-columns: repeat(6, minmax(0, 1fr));
  gap: var(--sp-3);
}
.wo-kiosk__metric {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: var(--sp-3) var(--sp-4);
  background: var(--surface);
  border: 1px solid var(--line);
  border-left: 3px solid var(--brand-500);
  border-radius: var(--r-sm);
}
.wo-kiosk__metric-label { font-size: var(--fs-12); color: var(--text-3); }
.wo-kiosk__metric-value { font-size: var(--fs-20); font-weight: 700; font-variant-numeric: tabular-nums; }
.wo-kiosk__body {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 320px;
  gap: var(--sp-4);
  align-items: start;
}
.wo-kiosk__panel {
  padding: var(--sp-3) var(--sp-4) var(--sp-4);
  background: var(--surface);
  border: 1px solid var(--line);
  border-radius: var(--r-nav);
}
.wo-kiosk__panel-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: var(--sp-3);
  padding-bottom: var(--sp-3);
  font-size: var(--fs-14);
  font-weight: 700;
}
.wo-kiosk__grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(220px, 1fr));
  gap: var(--sp-3);
}
.wo-kiosk__card {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: var(--sp-3);
  background: var(--fill-2);
  border: 1px solid var(--line);
  border-left: 3px solid var(--line-strong);
  border-radius: var(--r-sm);
}
.wo-kiosk__card--running { border-left-color: var(--brand-500); }
.wo-kiosk__card--dispatched { border-left-color: var(--info); }
.wo-kiosk__card--ready { border-left-color: var(--warn); }
.wo-kiosk__card-head { display: flex; align-items: center; justify-content: space-between; gap: var(--sp-2); }
.wo-kiosk__card-no { font-family: var(--mono, monospace); font-size: var(--fs-12); color: var(--text-3); }
.wo-kiosk__card-name { font-size: var(--fs-16); font-weight: 700; }
.wo-kiosk__card-meta { font-size: var(--fs-12); color: var(--text-3); }
.wo-kiosk__card-qty { font-size: var(--fs-20); font-weight: 700; font-variant-numeric: tabular-nums; }
.wo-kiosk__card-ops { display: flex; gap: var(--sp-2); margin-top: var(--sp-2); }
.wo-kiosk__empty { grid-column: 1 / -1; padding: var(--sp-6); text-align: center; color: var(--text-3); }
.wo-kiosk__scan { display: flex; gap: var(--sp-2); }
.wo-kiosk__scan-input {
  flex: 1;
  min-width: 0;
  height: var(--ctl-h);
  padding: 0 var(--sp-3);
  font-size: var(--fs-14);
  color: var(--text-1);
  background: var(--fill-2);
  border: 1px solid var(--line-strong);
  border-radius: var(--r-sm);
}
.wo-kiosk__scan-result { margin-top: var(--sp-3); }
.wo-kiosk__scan-tasks { margin: var(--sp-2) 0 0; padding: 0; list-style: none; }
.wo-kiosk__scan-tasks li {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-2);
  padding: 4px 0;
  font-size: var(--fs-13);
  border-bottom: 1px dashed var(--line);
}
.wo-kiosk__top { margin-top: var(--sp-3); }
.wo-kiosk__top-row {
  display: flex;
  justify-content: space-between;
  gap: var(--sp-2);
  padding: 2px 0;
  font-size: var(--fs-13);
  color: var(--text-2);
}
@media (max-width: 1200px) {
  .wo-kiosk__body { grid-template-columns: minmax(0, 1fr); }
  .wo-kiosk__metrics { grid-template-columns: repeat(3, minmax(0, 1fr)); }
}
</style>
