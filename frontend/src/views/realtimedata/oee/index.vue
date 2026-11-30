<script setup lang="ts">
/**
 * OEE 与停机（`/realtimedata` 第 5 张卡片）。
 *
 * 这个页面的产品定位是**「为什么算不出 OEE」**，不是「OEE 是多少」。
 * 三要素里性能率与合格率所需的数据（模次计数、合格/废品数）在时序库里
 * 完全不存在，后端因此把整值永久锁死：`oee.value === null`、`oee.allowed === false`。
 *
 * 页面必须守住的三条：
 *
 * 1. **不渲染任何 OEE 百分比。** 门禁未放行时只显示破折号 + 阻塞原因；
 *    也不许用 `proxyValue` 或 `lostCycles` 折算一个「估算值」顶上。
 * 2. **停机一律标注「推断」。** `source === 'inferred'` 意味着从循环读数长间隔
 *    反推出来的，不是设备状态记录，界面上不能出现「设备故障中」这种话。
 * 3. **可用率的分母要写出来。** 它是「首个到末个有效读数」的跨度（实测 14.19 h），
 *    不是 24 h、也不是计划时间，所以只能叫「运行密度代理」。
 *
 * 消费的接口（4 个）：
 *  - `GET /api/oee/readiness`        三要素 + 整值门禁 + 六大损失 + 统计窗口
 *  - `GET /api/oee/downtime/summary` MTBF/MTTR + 损失影响（内部含 totals/byShift）
 *  - `GET /api/oee/downtime/events`  停机事件清单
 *  - `GET /api/oee/unlock`           补齐顺序
 * 另加 `GET /api/oee/gap`（缺口矩阵）与 `GET /api/ts/range`（默认时间窗）。
 */
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { ElMessage } from 'element-plus'
import { InfoFilled, Refresh, WarningFilled } from '@element-plus/icons-vue'
import echarts, { type EChartsCoreOption } from '@/components/charts/echarts'
import {
  ELEMENT_STATUS_TYPE,
  durationText,
  getDowntimeEvents,
  getDowntimeSummary,
  getOeeGap,
  getOeeReadiness,
  getOeeUnlock,
  ratioText,
  type OeeDowntimeEvent,
  type OeeDowntimeEvents,
  type OeeDowntimeSummary,
  type OeeElement,
  type OeeGap,
  type OeeLossNode,
  type OeeQuery,
  type OeeReadiness,
  type OeeUnlock,
} from '@/api/oee'
import { getDataRange } from '@/api/diecast'
import { DIECAST_DEVICES } from '@/config/diecast'

const { t } = useI18n()

/* ------------------------------------------------------------------ */
/* 状态                                                                */
/* ------------------------------------------------------------------ */

const loading = ref(false)
const loadError = ref('')

/** `'auto'` = 让后端按数据量自动选设备（当前即 11#布勒压铸机）。空串会被
 * `el-select` 当成「未选择」从而显示「请选择」，所以用哨兵值。 */
const AUTO_DEVICE = 'auto'
const device = ref(AUTO_DEVICE)
/** `['2026-08-01 00:00:00', '2026-08-01 23:59:58']`，`value-format` 直接给字符串。 */
const range = ref<[string, string] | null>(null)

const readiness = ref<OeeReadiness | null>(null)
const summary = ref<OeeDowntimeSummary | null>(null)
const events = ref<OeeDowntimeEvents | null>(null)
const unlock = ref<OeeUnlock | null>(null)
const gap = ref<OeeGap | null>(null)

/* ------------------------------------------------------------------ */
/* 派生                                                                */
/* ------------------------------------------------------------------ */

const gate = computed(() => readiness.value?.oee ?? null)
const elements = computed<OeeElement[]>(() => readiness.value?.elements ?? [])
const availability = computed(() => readiness.value?.availability ?? null)
const lossNodes = computed<OeeLossNode[]>(() => readiness.value?.lossTree?.nodes ?? [])
const caveats = computed(() => readiness.value?.caveats ?? [])
const window_ = computed(() => readiness.value?.window ?? null)

const totals = computed(() => events.value?.totals ?? summary.value?.totals ?? null)
const byShift = computed(() => totals.value?.byShift ?? [])
const byBucket = computed(() => totals.value?.byBucket ?? [])
const quality = computed(() => events.value?.quality ?? null)
const sources = computed(() => events.value?.sources ?? {})
const mtbf = computed(() => summary.value?.mtbf ?? null)
const impact = computed(() => summary.value?.impact ?? null)
const eventRows = computed<OeeDowntimeEvent[]>(() => events.value?.events ?? [])

const deviceLabel = computed(() => {
  const id = readiness.value?.device || (device.value === AUTO_DEVICE ? '' : device.value)
  if (!id) return '自动选择'
  const meta = DIECAST_DEVICES.find((item) => item.deviceId === id)
  return meta ? `${meta.name}（${id}）` : id
})

/** 数据源是不是推断值 —— 决定整页的措辞。 */
const inferred = computed(() => (events.value?.source || readiness.value?.source) === 'inferred')

/** MES 停机流是否可用（当前恒为 false）。 */
const mesAvailable = computed(() => Boolean(sources.value?.mes?.available))

const quantifiedLoss = computed(() => lossNodes.value.filter((node) => node.quantified))
const unquantifiedLoss = computed(() => lossNodes.value.filter((node) => !node.quantified))

/** 缺口矩阵：还缺的按 P0 → P1 → P2 排序（后端已排好，这里只做稳定兜底）。 */
const requirements = computed(() => gap.value?.requirements ?? [])
const satisfied = computed(() => gap.value?.satisfied ?? [])

/* ------------------------------------------------------------------ */
/* 取数                                                                */
/* ------------------------------------------------------------------ */

const query = computed<OeeQuery>(() => ({
  device: device.value === AUTO_DEVICE ? undefined : device.value,
  start: range.value?.[0],
  stop: range.value?.[1],
}))

const loadAll = async () => {
  loading.value = true
  loadError.value = ''
  const params = query.value
  try {
    // 三个重接口并发：各自独立取数，任一失败不影响其它卡片展示。
    const [readyRes, summaryRes, eventsRes, unlockRes, gapRes] = await Promise.allSettled([
      getOeeReadiness({ ...params, with_proxy: true }),
      getDowntimeSummary(params),
      getDowntimeEvents(params),
      getOeeUnlock(),
      getOeeGap({ kpi: 'oee' }),
    ])

    // ⚠️ 失败时**保留上一次成功的数据**：设备号打错或该设备没有循环点位时，
    // 页面不该变成空白，而应「旧数据 + 一条明确的错误」，否则用户会以为
    // 「这台设备真的没有停机」。
    if (readyRes.status === 'fulfilled') readiness.value = readyRes.value
    if (summaryRes.status === 'fulfilled') summary.value = summaryRes.value
    if (eventsRes.status === 'fulfilled') events.value = eventsRes.value
    if (unlockRes.status === 'fulfilled') unlock.value = unlockRes.value
    if (gapRes.status === 'fulfilled') gap.value = gapRes.value

    // 首要接口失败才提示：三要素是这一页的主体，其余为补充。
    if (readyRes.status === 'rejected') {
      const err: any = readyRes.reason || {}
      loadError.value = err?.msg || err?.message || 'OEE 数据加载失败'
      ElMessage.error(loadError.value)
    }
    else if (eventsRes.status === 'rejected') {
      const err: any = eventsRes.reason || {}
      // 设备存在但没有循环点位时后端返回 400 device_unsupported
      ElMessage.warning(err?.msg || err?.message || '停机数据不可用')
    }

    await nextTick()
    renderBucketChart()
  }
  finally {
    loading.value = false
  }
}

/** 首屏：先用 `/api/ts/range` 把时间窗设成「真实有数的那一天」，再取数。 */
const init = async () => {
  try {
    const res: any = await getDataRange()
    const first = res?.data?.first ?? res?.first
    const last = res?.data?.last ?? res?.last
    if (first && last) range.value = [first, last]
  }
  catch {
    // 拿不到范围就让后端用自己的默认窗口
  }
  await loadAll()
}

/* ------------------------------------------------------------------ */
/* 停机分档图                                                          */
/* ------------------------------------------------------------------ */

const bucketChartEl = ref<HTMLElement | null>(null)
let bucketChart: echarts.ECharts | null = null

const renderBucketChart = () => {
  if (!bucketChartEl.value) return
  if (!bucketChart) bucketChart = echarts.init(bucketChartEl.value)

  const rows = byBucket.value
  const option: EChartsCoreOption = {
    grid: { left: 8, right: 16, top: 32, bottom: 8, containLabel: true },
    tooltip: {
      trigger: 'axis',
      axisPointer: { type: 'shadow' },
      formatter: (params: any) => {
        const item = Array.isArray(params) ? params[0] : params
        const row = rows[item?.dataIndex ?? 0]
        if (!row) return ''
        return `${row.label}<br/>${row.count} 次 · ${durationText(row.sec)}`
      },
    },
    xAxis: {
      type: 'category',
      data: rows.map((row) => row.label),
      axisLabel: { fontSize: 11, interval: 0 },
      axisTick: { show: false },
    },
    yAxis: {
      type: 'value',
      name: '停机时长 (min)',
      nameTextStyle: { fontSize: 11 },
      axisLabel: { fontSize: 11 },
      splitLine: { lineStyle: { type: 'dashed' } },
    },
    series: [
      {
        type: 'bar',
        barMaxWidth: 44,
        data: rows.map((row) => ({
          value: Number((row.sec / 60).toFixed(1)),
          itemStyle: { color: '#ea4335', borderRadius: [4, 4, 0, 0] },
          label: {
            show: true,
            position: 'top',
            fontSize: 11,
            formatter: `${row.count} 次`,
          },
        })),
      },
    ],
  }
  bucketChart.setOption(option, true)
  bucketChart.resize()
}

const handleResize = () => bucketChart?.resize()

onMounted(() => {
  window.addEventListener('resize', handleResize)
  init()
})

onBeforeUnmount(() => {
  window.removeEventListener('resize', handleResize)
  bucketChart?.dispose()
  bucketChart = null
})

watch(byBucket, async () => {
  await nextTick()
  renderBucketChart()
})

/* ------------------------------------------------------------------ */
/* 交互                                                                */
/* ------------------------------------------------------------------ */

const handleRefresh = () => loadAll()

/** 「看全部数据」：把窗口重置成后端默认（不传 start/stop）。 */
const resetRange = () => {
  range.value = null
  loadAll()
}

const elementScore = (element: OeeElement) => {
  if (element.value !== null && element.value !== undefined) return ratioText(element.value, 2)
  if (element.proxyValue !== null && element.proxyValue !== undefined) return ratioText(element.proxyValue, 2)
  return '—'
}
</script>

<template>
  <div v-loading="loading" class="oee-page">
    <!-- ── 过滤条 ── -->
    <header class="oee-bar">
      <div class="oee-bar-left">
        <span class="oee-bar-label">设备</span>
        <el-select v-model="device" class="oee-device" @change="handleRefresh">
          <el-option label="自动选择（有循环点位的设备）" :value="AUTO_DEVICE" />
          <el-option
            v-for="item in DIECAST_DEVICES"
            :key="item.deviceId"
            :label="`${item.name}（${item.deviceId}）`"
            :value="item.deviceId"
          />
        </el-select>

        <span class="oee-bar-label">时间窗口</span>
        <el-date-picker
          v-model="range"
          type="datetimerange"
          value-format="YYYY-MM-DD HH:mm:ss"
          start-placeholder="开始"
          end-placeholder="结束"
          class="oee-range"
          @change="handleRefresh"
        />
        <el-button link @click="resetRange">重置为全量</el-button>
      </div>

      <div class="oee-bar-right">
        <span class="oee-bar-hint">
          数据设备：{{ deviceLabel }}
          <template v-if="window_">· 窗口 {{ window_.hours.toFixed(2) }} h（{{ window_.start }} ~ {{ window_.stop }}）</template>
          <template v-if="loadError">·（仍是上一次查询成功的结果）</template>
        </span>
        <el-button :icon="Refresh" @click="handleRefresh">{{ t('common.refresh') }}</el-button>
      </div>
    </header>

    <el-alert
      v-if="loadError"
      type="error"
      :closable="false"
      show-icon
      :title="loadError"
      description="设备没有 PW_T_CYC 循环点位时无法做停机推断 —— 换一台设备，或选择「自动选择」。下方展示的仍是上一次查询成功的结果。"
      class="oee-alert"
    />

    <!-- ── ① 整值门禁 ── -->
    <section v-if="gate" class="oee-gate" :class="gate.allowed ? 'is-open' : 'is-locked'">
      <div class="gate-num">{{ gate.allowed ? ratioText(gate.value, 2) : '—' }}</div>
      <div class="gate-body">
        <h3>
          {{ gate.allowed ? (gate.proxy ? '代理 OEE' : 'OEE 整值') : 'OEE 整值：不可输出' }}
          <el-tag size="small" :type="gate.allowed ? (gate.proxy ? 'warning' : 'success') : 'danger'" effect="dark">
            {{ gate.allowed ? (gate.proxy ? '含推断/截断' : '门禁已放行') : '门禁锁定' }}
          </el-tag>
        </h3>
        <p v-if="gate.proxy" class="gate-text">{{ gate.proxyReason }}</p>
        <p v-if="!gate.allowed" class="gate-text">{{ gate.text }}</p>
        <p class="gate-reason">{{ gate.reason }}</p>
      </div>
      <div class="gate-stats">
        <div class="stat">
          <span class="stat-num">{{ gate.elementsMeasured }}/{{ gate.elementsTotal }}</span>
          <span class="stat-label">要素实测</span>
        </div>
        <div class="stat">
          <span class="stat-num">{{ gate.elementsReady }}/{{ gate.elementsTotal }}</span>
          <span class="stat-label">要素就绪</span>
        </div>
      </div>
    </section>

    <!-- 口径提示：停机是推断值 -->
    <el-alert
      v-if="inferred"
      class="oee-alert"
      type="warning"
      :closable="false"
      show-icon
      title="停机时长为推断值（source = inferred）"
      :description="`Pack_EquipmentAlarmLog 当前为 0 行；停机由工序完成记录的时间间隔反推（source = inferred），不是报警事件。它只能说明「有产出间隔」，不能说明停机原因。MES 停机流接入后会自动切换为实测值。`"
    />

    <!-- ── ② 三要素 ── -->
    <section class="oee-section">
      <div class="section-head">
        <h3>三要素就绪度</h3>
        <span class="section-sub">{{ gate?.proxyReason || '三要素就绪度与来源说明' }}</span>
      </div>

      <div class="element-grid">
        <article v-for="element in elements" :key="element.id" class="element-card">
          <header class="element-head">
            <div>
              <h4>{{ element.name }}</h4>
              <code class="element-id">{{ element.id }}</code>
            </div>
            <el-tag :type="ELEMENT_STATUS_TYPE[element.status]" effect="dark" size="small">
              {{ element.statusText }}
            </el-tag>
          </header>

          <div class="element-value">
            <span class="value-num">{{ elementScore(element) }}</span>
            <el-tag size="small" :type="element.source === 'proxy' ? 'warning' : 'info'" effect="plain">
              {{ element.sourceText }}
            </el-tag>
          </div>
          <p v-if="element.source === 'proxy' || element.source === 'inferred'" class="element-warn">
            这是{{ element.source === 'inferred' ? '推断' : '代理' }}值，不是实测值
          </p>

          <p class="element-formula">{{ element.formula }}</p>

          <div class="element-block">
            <span class="block-title">已有</span>
            <ul class="block-list">
              <li v-for="(item, idx) in element.have" :key="`h${idx}`">{{ item }}</li>
            </ul>
          </div>
          <div v-if="element.caveats?.length" class="element-block">
            <span class="block-title">口径提醒</span>
            <ul class="block-list">
              <li v-for="(item, idx) in element.caveats" :key="`c${idx}`">{{ item }}</li>
            </ul>
          </div>
          <div v-if="element.missing?.length" class="element-block">
            <span class="block-title danger">缺什么</span>
            <ul class="block-list">
              <li v-for="(item, idx) in element.missing" :key="`m${idx}`">{{ item }}</li>
            </ul>
          </div>
          <div v-if="element.unlock?.length" class="element-block">
            <span class="block-title ok">怎么补</span>
            <ul class="block-list">
              <li v-for="(item, idx) in element.unlock" :key="`u${idx}`">{{ item }}</li>
            </ul>
          </div>
        </article>
      </div>
    </section>

    <!-- ── ③ 可用率代理 ── -->
    <section v-if="availability" class="oee-section">
      <div class="section-head">
        <h3>可用率代理（{{ ratioText(availability.value, 2) }}）</h3>
        <span class="section-sub">{{ availability.expr }} · 置信度 {{ availability.confidence }}</span>
      </div>
      <div class="kpi-row">
        <div class="kpi">
          <span class="kpi-num">{{ durationText(availability.runSec) }}</span>
          <span class="kpi-label">运行（覆盖率）</span>
        </div>
        <div class="kpi">
          <span class="kpi-num danger">{{ durationText(availability.downSec) }}</span>
          <span class="kpi-label">推断停机</span>
        </div>
        <div class="kpi">
          <span class="kpi-num">{{ durationText(availability.windowSec) }}</span>
          <span class="kpi-label">窗口跨度（分母）</span>
        </div>
      </div>
      <p class="oee-note">
        <el-icon><InfoFilled /></el-icon>
        {{ availability.note }}
      </p>
    </section>

    <!-- ── ④ 六大损失 ── -->
    <section class="oee-section">
      <div class="section-head">
        <h3>六大损失结构</h3>
        <span class="section-sub">
          可量化 {{ quantifiedLoss.length }} 项 · 可归因 {{ readiness?.lossTree?.attributedCount ?? 0 }} 项
        </span>
      </div>

      <el-table :data="lossNodes" size="small" border class="oee-table">
        <el-table-column prop="no" label="#" width="48" align="center" />
        <el-table-column prop="name" label="损失项" min-width="120" />
        <el-table-column prop="elementName" label="所属要素" width="96" align="center" />
        <el-table-column label="可量化" width="88" align="center">
          <template #default="{ row }">
            <el-tag size="small" :type="row.quantified ? 'success' : 'info'" effect="plain">
              {{ row.quantified ? '是' : '否' }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="可归因" width="88" align="center">
          <template #default="{ row }">
            <el-tag size="small" :type="row.attributed ? 'success' : 'info'" effect="plain">
              {{ row.attributed ? '是' : '否' }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="时长" width="110" align="right">
          <template #default="{ row }">{{ row.quantified ? row.text : '—' }}</template>
        </el-table-column>
        <el-table-column label="次数" width="72" align="right">
          <template #default="{ row }">{{ row.quantified ? row.count : '—' }}</template>
        </el-table-column>
        <el-table-column label="说明" min-width="240">
          <template #default="{ row }">
            <span :class="{ 'cell-muted': !row.quantified }">
              {{ row.reason || '—' }}
            </span>
          </template>
        </el-table-column>
      </el-table>

      <p class="oee-note">
        <el-icon><WarningFilled /></el-icon>
        「可量化」= 能算出时长/次数；「可归因」= 知道原因。缺报警码与维修记录时，
        任何原因都是猜的 —— 当前可归因 {{ readiness?.lossTree?.attributedCount ?? 0 }} 项，推断项不计入。
      </p>
    </section>

    <!-- ── ⑤ 停机总览 ── -->
    <section class="oee-section">
      <div class="section-head">
        <h3>停机总览</h3>
        <span class="section-sub">
          {{ totals?.count ?? 0 }} 次 · {{ totals?.text ?? '—' }}
          <template v-if="events?.medianCycleSec">· 中位循环 {{ events.medianCycleSec.toFixed(1) }} s</template>
        </span>
      </div>

      <div class="kpi-row">
        <div class="kpi">
          <span class="kpi-num">{{ totals?.count ?? 0 }}</span>
          <span class="kpi-label">停机次数</span>
        </div>
        <div class="kpi">
          <span class="kpi-num danger">{{ totals?.text ?? '—' }}</span>
          <span class="kpi-label">停机总时长</span>
        </div>
        <div class="kpi">
          <span class="kpi-num">{{ mtbf?.ok && mtbf.count > 0 ? `${mtbf.mtbfHours.toFixed(2)} h` : '—' }}</span>
          <span class="kpi-label">MTBF（{{ mtbf?.count ?? 0 }} 次计入）</span>
        </div>
        <div class="kpi">
          <span class="kpi-num">{{ mtbf?.ok && mtbf.count > 0 ? `${mtbf.mttrMin.toFixed(1)} min` : '—' }}</span>
          <span class="kpi-label">MTTR</span>
        </div>
        <div class="kpi">
          <span class="kpi-num">{{ impact && impact.lostCycles != null ? impact.lostCycles.toFixed(1) : '—' }}</span>
          <span class="kpi-label">折算损失模次</span>
        </div>
      </div>

      <div class="split-row">
        <div class="chart-box">
          <div ref="bucketChartEl" class="chart-canvas" />
        </div>
        <div class="shift-box">
          <h4>按班次</h4>
          <div v-for="item in byShift" :key="item.shift" class="shift-item">
            <span class="shift-name">{{ item.label }}（{{ item.shift }}）</span>
            <span class="shift-val">{{ item.count }} 次 · {{ durationText(item.sec) }}</span>
          </div>
          <p class="oee-note tight">
            车间只有 A 白班（08:00–20:00）与 B 夜班（20:00–08:00），
            跨班次停机按边界拆开统计。
          </p>
        </div>
      </div>

      <p v-if="impact" class="oee-note">
        <el-icon><InfoFilled /></el-icon>
        损失模次 = 停机秒数 ÷ {{ impact.basisSec.toFixed(2) }} s（{{ impact.basisLabel || impact.basis }}）。
        它是**折算值**，不是产量计数，不能用来反推性能率 —— 性能率需要真实的模次计数器。
      </p>
      <p v-if="quality" class="oee-note">
        数据质量：{{ quality.dedupedFrom }} 段长读数 → {{ totals?.count ?? 0 }} 次事件（连续相同读数先合并，
        否则时长会虚增 2~3 倍）。
      </p>
    </section>

    <!-- ── ⑥ 停机事件表 ── -->
    <section class="oee-section">
      <div class="section-head">
        <h3>停机事件（{{ totals?.count ?? eventRows.length }} 条，展示 {{ eventRows.length }} 条）</h3>
        <span class="section-sub">事件时长为工序完成间隔；超过明细上限时统计仍按全窗口计算</span>
      </div>

      <el-table
        :data="eventRows"
        size="small"
        border
        max-height="420"
        class="oee-table"
        :default-sort="{ prop: 'idleSec', order: 'descending' }"
      >
        <el-table-column prop="seq" label="#" width="48" align="center" />
        <el-table-column prop="start" label="开始" width="128" />
        <el-table-column prop="end" label="结束" width="128" />
        <el-table-column prop="idleSec" label="净停机" width="104" align="right" sortable>
          <template #default="{ row }">{{ row.idleText }}</template>
        </el-table-column>
        <el-table-column prop="ratioToMedian" label="×中位" width="88" align="right" sortable>
          <template #default="{ row }">{{ row.ratioToMedian != null ? row.ratioToMedian.toFixed(2) : '—' }}</template>
        </el-table-column>
        <el-table-column prop="bucketLabel" label="分档" width="130" />
        <el-table-column prop="shift" label="班次" width="64" align="center" />
        <el-table-column label="原因" min-width="220">
          <template #default="{ row }">
            <span class="cell-muted">{{ row.reasonLabel }}</span>
          </template>
        </el-table-column>
        <el-table-column label="来源" width="88" align="center">
          <template #default>
            <el-tag size="small" type="warning" effect="plain">推断</el-tag>
          </template>
        </el-table-column>
      </el-table>
    </section>

    <!-- ── ⑦ 缺口矩阵 ── -->
    <section v-if="gap" class="oee-section">
      <div class="section-head">
        <h3>缺口矩阵：{{ gap.kpi.label }}</h3>
        <span class="section-sub">
          还缺 {{ requirements.length }} 项 · 已满足 {{ satisfied.length }} 项
        </span>
      </div>

      <el-alert
        v-if="!gap.kpi.integer_output_allowed"
        type="error"
        :closable="false"
        show-icon
        title="整值仍被锁住"
        :description="gap.kpi.integer_output_reason"
        class="oee-alert"
      />

      <el-table :data="requirements" size="small" border class="oee-table">
        <el-table-column prop="no" label="清单#" width="72" align="center" />
        <el-table-column prop="pri" label="优先级" width="76" align="center">
          <template #default="{ row }">
            <el-tag size="small" :type="row.pri === 'P0' ? 'danger' : row.pri === 'P1' ? 'warning' : 'info'" effect="dark">
              {{ row.pri }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="name" label="采集项" min-width="180" />
        <el-table-column prop="sub" label="子系统" width="110" />
        <el-table-column prop="status" label="状态" width="90" align="center" />
        <el-table-column prop="reason" label="为什么卡住" min-width="220" />
        <el-table-column prop="action" label="怎么补" min-width="220" />
      </el-table>

      <div v-if="satisfied.length" class="satisfied-box">
        <span class="block-title ok">已满足</span>
        <el-tag v-for="item in satisfied" :key="item.no" size="small" type="success" effect="plain" class="satisfied-tag">
          #{{ item.no }} {{ item.name }}
        </el-tag>
      </div>
    </section>

    <!-- ── ⑧ 补齐顺序 ── -->
    <section v-if="unlock" class="oee-section">
      <div class="section-head">
        <h3>补齐顺序</h3>
        <span class="section-sub">{{ unlock.orderNote }}</span>
      </div>
      <el-timeline class="unlock-timeline">
        <el-timeline-item
          v-for="(item, idx) in unlock.elements"
          :key="`${item.id}-${idx}`"
          :type="ELEMENT_STATUS_TYPE[item.status]"
          :hollow="item.status !== 'blocked'"
        >
          <strong>{{ item.name }}</strong>
          <el-tag size="small" :type="ELEMENT_STATUS_TYPE[item.status]" effect="plain" class="unlock-tag">
            {{ item.status }}
          </el-tag>
          <ul v-if="item.unlock?.length" class="block-list">
            <li v-for="(line, i) in item.unlock" :key="i">{{ line }}</li>
          </ul>
        </el-timeline-item>
      </el-timeline>
      <p class="oee-note">{{ unlock.note }}</p>
    </section>

    <!-- ── ⑨ 口径边界 ── -->
    <section v-if="caveats.length" class="oee-section">
      <div class="section-head">
        <h3>口径与边界</h3>
      </div>
      <ul class="caveat-list">
        <li v-for="(item, idx) in caveats" :key="idx">{{ item }}</li>
      </ul>
    </section>
  </div>
</template>

<style scoped lang="scss">
.oee-page {
  padding: var(--spac-base);
  display: flex;
  flex-direction: column;
  gap: var(--spac-base);
  min-height: 100%;
  background: var(--bg-page);
}

/* ── 过滤条 ── */
.oee-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: var(--spac-sm);
  padding: var(--spac-sm) var(--spac-base);
  background: #fff;
  border: 1px solid var(--border-color);
  border-radius: var(--rounded-md);

  .oee-bar-left,
  .oee-bar-right {
    display: flex;
    align-items: center;
    gap: var(--spac-xs);
    flex-wrap: wrap;
  }

  .oee-bar-label {
    font-size: var(--text-sm);
    color: var(--text-color-2);
  }

  .oee-device {
    width: 240px;
  }

  .oee-range {
    max-width: 380px;
  }

  .oee-bar-hint {
    font-size: var(--text-xs);
    color: var(--text-color-3);
  }
}

.oee-alert {
  border-radius: var(--rounded-md);
}

/* ── 整值门禁 ── */
.oee-gate {
  display: flex;
  align-items: center;
  gap: var(--spac-base);
  padding: var(--spac-base);
  border-radius: var(--rounded-md);
  border: 1px solid var(--border-color);
  background: #fff;

  &.is-locked {
    border-left: 4px solid var(--red-color);
    background: linear-gradient(90deg, rgb(234 67 53 / 6%), #fff 45%);
  }

  &.is-open {
    border-left: 4px solid var(--green-color);
  }

  .gate-num {
    font-size: 44px;
    font-weight: 700;
    line-height: 1;
    min-width: 96px;
    text-align: center;
    color: var(--text-color-3);
    font-variant-numeric: tabular-nums;
  }

  .is-open & .gate-num {
    color: var(--green-color);
  }

  .gate-body {
    flex: 1;
    min-width: 0;

    h3 {
      display: flex;
      align-items: center;
      gap: var(--spac-xs);
      margin: 0 0 6px;
      font-size: var(--text-lg);
      font-weight: 600;
    }

    .gate-text {
      margin: 0 0 4px;
      font-size: var(--text-sm);
      color: var(--red-color);
      font-weight: 600;
    }

    .gate-reason {
      margin: 0;
      font-size: var(--text-xs);
      line-height: 1.6;
      color: var(--text-color-2);
    }
  }

  .gate-stats {
    display: flex;
    gap: var(--spac-base);
    flex: none;

    .stat {
      display: flex;
      flex-direction: column;
      align-items: center;

      .stat-num {
        font-size: var(--text-2xl);
        font-weight: 700;
        font-variant-numeric: tabular-nums;
      }

      .stat-label {
        font-size: var(--text-xs);
        color: var(--text-color-3);
      }
    }
  }
}

/* ── 通用分区 ── */
.oee-section {
  padding: var(--spac-base);
  background: #fff;
  border: 1px solid var(--border-color);
  border-radius: var(--rounded-md);
}

.section-head {
  display: flex;
  align-items: baseline;
  gap: var(--spac-sm);
  margin-bottom: var(--spac-sm);

  h3 {
    margin: 0;
    font-size: var(--text-base);
    font-weight: 600;
  }

  .section-sub {
    font-size: var(--text-xs);
    color: var(--text-color-3);
  }
}

/* ── 三要素卡片 ── */
.element-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(300px, 1fr));
  gap: var(--spac-sm);
}

.element-card {
  display: flex;
  flex-direction: column;
  gap: var(--spac-xs);
  padding: var(--spac-sm);
  border: 1px solid var(--border-color);
  border-radius: var(--rounded-sm);

  .element-head {
    display: flex;
    align-items: flex-start;
    justify-content: space-between;
    gap: var(--spac-xs);

    h4 {
      margin: 0;
      font-size: var(--text-base);
      font-weight: 600;
    }

    .element-id {
      font-size: var(--text-xs);
      color: var(--text-color-3);
    }
  }

  .element-value {
    display: flex;
    align-items: center;
    gap: var(--spac-xs);

    .value-num {
      font-size: var(--text-3xl);
      font-weight: 700;
      font-variant-numeric: tabular-nums;
    }
  }

  .element-warn {
    margin: 0;
    font-size: var(--text-xs);
    color: #b45309;
  }

  .element-formula {
    margin: 0;
    padding: 6px 8px;
    font-size: var(--text-xs);
    color: var(--text-color-2);
    background: var(--bg-page);
    border-radius: var(--rounded-sm);
  }

  .element-block {
    .block-title {
      display: inline-block;
      margin-bottom: 2px;
      font-size: var(--text-xs);
      font-weight: 600;
      color: var(--text-color-2);

      &.danger {
        color: var(--red-color);
      }

      &.ok {
        color: var(--green-color);
      }
    }
  }
}

.block-list {
  margin: 0;
  padding-left: 16px;
  font-size: var(--text-xs);
  line-height: 1.7;
  color: var(--text-color-2);
}

/* ── KPI 行 ── */
.kpi-row {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(140px, 1fr));
  gap: var(--spac-sm);
  margin-bottom: var(--spac-sm);
}

.kpi {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: var(--spac-sm);
  background: var(--bg-page);
  border-radius: var(--rounded-sm);

  .kpi-num {
    font-size: var(--text-2xl);
    font-weight: 700;
    font-variant-numeric: tabular-nums;

    &.danger {
      color: var(--red-color);
    }
  }

  .kpi-label {
    font-size: var(--text-xs);
    color: var(--text-color-3);
  }
}

/* ── 分档图 + 班次 ── */
.split-row {
  display: grid;
  grid-template-columns: minmax(0, 2fr) minmax(220px, 1fr);
  gap: var(--spac-sm);

  @media (max-width: 900px) {
    grid-template-columns: 1fr;
  }
}

.chart-box {
  border: 1px solid var(--border-color);
  border-radius: var(--rounded-sm);
  padding: var(--spac-xs);

  .chart-canvas {
    width: 100%;
    height: 240px;
  }
}

.shift-box {
  border: 1px solid var(--border-color);
  border-radius: var(--rounded-sm);
  padding: var(--spac-sm);

  h4 {
    margin: 0 0 var(--spac-xs);
    font-size: var(--text-sm);
    font-weight: 600;
  }

  .shift-item {
    display: flex;
    justify-content: space-between;
    font-size: var(--text-xs);
    padding: 4px 0;
    border-bottom: 1px dashed var(--border-color);

    .shift-val {
      font-variant-numeric: tabular-nums;
      color: var(--text-color-2);
    }
  }
}

/* ── 表格与说明 ── */
.oee-table {
  width: 100%;
}

.cell-muted {
  color: var(--text-color-3);
}

.oee-note {
  display: flex;
  align-items: flex-start;
  gap: 6px;
  margin: var(--spac-xs) 0 0;
  font-size: var(--text-xs);
  line-height: 1.7;
  color: var(--text-color-3);

  &.tight {
    margin-top: var(--spac-xs);
  }
}

.satisfied-box {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  margin-top: var(--spac-sm);
}

.satisfied-tag {
  font-variant-numeric: tabular-nums;
}

.unlock-timeline {
  padding-left: 4px;
}

.unlock-tag {
  margin-left: var(--spac-xs);
}

.caveat-list {
  margin: 0;
  padding-left: 18px;
  font-size: var(--text-xs);
  line-height: 1.9;
  color: var(--text-color-2);
}
</style>
