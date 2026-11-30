<script setup lang="ts">
/**
 * 停机智能分析（P5）。
 *
 * 数据来源：`GET /api/v1/downtime/board` 一次拿全（KPI / 分档 / Pareto / 工位 /
 * 重复故障 / 分类口径 / 门禁），改善建议走 `GET /api/v1/downtime/advice`。
 * 两个请求**共用同一个窗口**：先算 `rangeOf()`，再同时发。
 *
 * 这个页面最容易出错的三件事，都在下面的组件里做了显式处理：
 *
 * 1. **两个停机时长不是一回事**：`unplannedSeconds` 逐条累加、`mergedUnplannedSeconds`
 *    区间并集，重叠 25%。两个数都进 KPI 条，且都带口径提示。
 * 2. **计划 / 非计划是声明口径**，不是库里实测字段 —— `ClassificationPanel` 原样
 *    展示免责声明、4 个计划码、以及 62 天实测比例。
 * 3. **预测性维护 5 项算不出来** → 门禁面板只给「缺什么 / 怎么解锁」，值一律 `—`。
 *
 * 窗口规则与计划达成页一致：首次不传 `start`（走后端默认窗口），之后所有「改天数」
 * 都以**上一次响应的 stop** 往回推；切「时间基准」时把 `lastStop` 清空。
 */
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { ArrowLeft, Refresh, Tickets } from '@element-plus/icons-vue'
import {
  getAdviceBoard,
  getDowntimeBoard,
  type AdviceBoard,
  type DtBoard,
  type ProdMeta,
} from '@/api/production'
import {
  ANCHOR_OPTIONS,
  WINDOW_PRESETS,
  durationText,
  ratioText,
  windowStart,
} from '@/config/production'
import DtKpi from './DtKpi.vue'
import DtTrend from './DtTrend.vue'
import BucketBars from './BucketBars.vue'
import ParetoPanel from './ParetoPanel.vue'
import ClassificationPanel from './ClassificationPanel.vue'
import DtStationTable from './DtStationTable.vue'
import RepeatFaults from './RepeatFaults.vue'
import AdvicePanel from './AdvicePanel.vue'
import GatePanel from './GatePanel.vue'
import EventDrawer from './EventDrawer.vue'
import CaliberDrawer from '../planAchievement/CaliberDrawer.vue'
import { useRequestGuard } from '../useRequestGuard.js'

const router = useRouter()

const filters = reactive({
  days: 30,
  station: '',
  anchor: 'auto' as 'auto' | 'now',
})

const board = ref<DtBoard | null>(null)
const advice = ref<AdviceBoard | null>(null)
const meta = ref<ProdMeta>({})
const loading = ref(false)
const adviceLoading = ref(false)
const error = ref<{ msg: string; hint: string } | null>(null)

/** 上一次响应的 stop：所有「改天数」都以它为基准往回推。 */
const lastStop = ref('')

const eventDrawer = reactive({ open: false, station: '' })
const caliberOpen = ref(false)

/**
 * 两个独立守卫：板子和建议各发各的请求，互不影响。
 * 共用一个守卫会让「建议刷新」把还在跑的板子请求判成过期。
 */
const boardGuard = useRequestGuard()
const adviceGuard = useRequestGuard()

/** 建议自己的错误：不能和板子的 error 混在一起，否则一边失败会遮住另一边。 */
const adviceError = ref<{ msg: string; hint: string } | null>(null)

const window_ = computed(() => board.value?.window || meta.value.window || null)
const anchor = computed(() => board.value?.anchor || meta.value.anchor || null)

/** 工位下拉：固定编码顺序，名字取板上的工位名（拿不到就只显示编码）。 */
const stationOptions = computed(() => (
  (board.value?.stations || [])
    .map((row) => ({ code: row.station, name: row.stationName || '' }))
    .sort((a, b) => a.code.localeCompare(b.code, undefined, { numeric: true }))
))

/** 建议里的 `stationName` 恒为空串，用板上的工位名补。 */
const stationNames = computed(() => {
  const map: Record<string, string> = {}
  ;(board.value?.stations || []).forEach((row) => {
    if (row.station) map[row.station] = row.stationName || ''
  })
  return map
})

/** 当前请求的时间范围：首次为空（走后端默认窗口），之后由 lastStop 往回推。 */
const rangeOf = () => {
  if (!lastStop.value) return { start: '', stop: '' }
  return { start: windowStart(lastStop.value, filters.days), stop: lastStop.value }
}

const loadAdvice = async (range: { start: string; stop: string }, bust = false) => {
  const token = adviceGuard.begin()
  adviceLoading.value = true
  adviceError.value = null
  try {
    const result = await getAdviceBoard({
      start: range.start,
      stop: range.stop,
      station: filters.station,
      anchor: filters.anchor,
      bust,
    })
    if (!adviceGuard.isCurrent(token)) return
    advice.value = result.data
  } catch (err: any) {
    if (!adviceGuard.isCurrent(token)) return
    // 建议失败不能把整页拖垮：板子上的数还有用。
    // 但**不能静默** —— 以前直接 advice.value = null，面板显示的是一句
    // 「当前筛选下没有建议」，把「请求挂了」伪装成了「规则没触发」。
    advice.value = null
    adviceError.value = {
      msg: err?.msg || '改善建议加载失败',
      hint: err?.body?.error?.hint || '',
    }
  } finally {
    if (adviceGuard.isCurrent(token)) adviceLoading.value = false
  }
}

const load = async (bust = false) => {
  const token = boardGuard.begin()
  loading.value = true
  error.value = null
  try {
    const range = rangeOf()
    const result = await getDowntimeBoard({
      start: range.start,
      stop: range.stop,
      station: filters.station,
      anchor: filters.anchor,
      bust,
    })
    if (!boardGuard.isCurrent(token)) return
    board.value = result.data
    meta.value = result.meta
    // stop 只由后端决定（`anchor=now` 时是数据库当前时间），前端不自己造。
    lastStop.value = result.meta.window?.stop || lastStop.value
    // 建议与板子共用同一窗口：用**纠正后**的 stop 再算一次，避免首屏两边窗口不一致。
    loadAdvice(
      {
        start: result.meta.window?.start || range.start,
        stop: result.meta.window?.stop || range.stop,
      },
      bust,
    )
  } catch (err: any) {
    if (!boardGuard.isCurrent(token)) return
    error.value = {
      msg: err?.msg || '停机看板加载失败',
      hint: err?.body?.error?.hint || '',
    }
  } finally {
    if (boardGuard.isCurrent(token)) loading.value = false
  }
}

/** 切锚点等于换时间基准，旧的 stop 不能再复用。 */
watch(
  () => filters.anchor,
  () => {
    lastStop.value = ''
    load()
  },
)

watch(() => [filters.days, filters.station], () => load())

const openEvents = (station = '') => {
  eventDrawer.station = station
  eventDrawer.open = true
}

/** 建议状态变更后只刷新建议，不动板子。 */
const refreshAdvice = () => {
  const win = window_.value
  loadAdvice({ start: win?.start || '', stop: win?.stop || '' })
}

onMounted(() => load())

// 卸载后任何在途响应（板子或建议）都不该再写状态。
onBeforeUnmount(() => {
  boardGuard.invalidate()
  adviceGuard.invalidate()
})

const staleBanner = computed(() => {
  const value = anchor.value
  if (!value?.is_stale) return ''
  return `数据滞后 ${value.lag_text}：业务表最新时刻 ${value.latest_data_at}，数据库当前时间 ${value.db_now}。`
    + '所有指标以这个锚点为准，不是「此刻」。'
})

/** 报警/呼叫整表为空时，页面显示“数据源不可用”，不能伪造成“窗口内没停机”。 */
const sourceEmpty = computed(() => {
  if (!board.value) return false
  const sources = board.value.dataSources
  if (sources) return !sources.available
  return board.value.scope.eventCount === 0 && board.value.kpis.callCount === 0
})

const emptyText = computed(() => (
  sourceEmpty.value
    ? '当前库没有报警事件/呼叫记录，停机分析暂不可用'
    : '所选窗口内没有停机事件'
))

const sourceEmptyDetail = computed(() => {
  const sources = board.value?.dataSources
  if (sources) {
    return `数据源：${sources.alarmTable} = ${sources.alarmRows}，${sources.callTable} = ${sources.callRows}`
  }
  return '数据源：Pack_EquipmentAlarmLog = 0，Pack_ButtonCallRecord = 0'
})

const windowText = computed(() => {
  const win = window_.value
  if (!win?.start || !win?.stop) return '—'
  return `${win.start} → ${win.stop}（${durationText(win.seconds)}）`
})

/** 两个停机口径必须并列出现在说明里，否则用户会以为哪个是错的。 */
const kpi = computed(() => board.value?.kpis || null)
</script>

<template>
  <div class="prod-page">
    <!-- 筛选条 -->
    <section class="prod-filter-bar">
      <el-button :icon="ArrowLeft" link @click="router.push('/production/index')">返回</el-button>

      <span class="filter-label">窗口</span>
      <el-select v-model="filters.days" size="small" style="width: 118px">
        <el-option
          v-for="preset in WINDOW_PRESETS"
          :key="preset.value"
          :label="preset.label"
          :value="preset.value"
        />
      </el-select>

      <span class="filter-label">工位</span>
      <el-select v-model="filters.station" size="small" placeholder="全线" style="width: 168px">
        <el-option label="全线" value="" />
        <el-option
          v-for="item in stationOptions"
          :key="item.code"
          :label="item.name ? `${item.name}（${item.code}）` : item.code"
          :value="item.code"
        />
      </el-select>

      <span class="filter-label">时间基准</span>
      <el-select v-model="filters.anchor" size="small" style="width: 148px">
        <el-option
          v-for="option in ANCHOR_OPTIONS"
          :key="option.value"
          :label="option.label"
          :value="option.value"
        >
          <span>{{ option.label }}</span>
          <span class="opt-hint">{{ option.hint }}</span>
        </el-option>
      </el-select>

      <span class="filter-spacer" />

      <span class="muted window-text">{{ windowText }}</span>
      <el-button size="small" :icon="Tickets" @click="openEvents('')">停机明细</el-button>
      <el-button size="small" @click="caliberOpen = true">口径与门禁</el-button>
      <el-button size="small" :icon="Refresh" :loading="loading" @click="load(true)">刷新</el-button>
    </section>

    <!-- 内容 -->
    <div class="prod-grid">
      <el-alert
        v-if="error"
        type="error"
        :closable="false"
        show-icon
        :title="error.msg"
        :description="error.hint"
      />
      <el-alert v-if="staleBanner" type="warning" :closable="false" show-icon :title="staleBanner" />
      <el-alert
        v-if="sourceEmpty"
        type="warning"
        :closable="false"
        show-icon
        :title="emptyText"
        :description="sourceEmptyDetail"
      />

      <DtKpi :kpis="kpi" :loading="loading" :empty="sourceEmpty" />

      <div class="prod-split">
        <DtTrend :trend="board?.trend || []" :loading="loading" :empty-text="emptyText" :empty="sourceEmpty" />
        <BucketBars :buckets="board?.buckets || []" :loading="loading" :empty-text="emptyText" />
      </div>

      <div class="prod-split">
        <ParetoPanel :pareto="board?.pareto || null" :loading="loading" :empty-text="emptyText" />
        <ClassificationPanel
          :classification="board?.classification || null"
          :by-kind="board?.pareto?.byKind || []"
          :loading="loading"
        />
      </div>

      <DtStationTable
        :stations="board?.stations || []"
        :loading="loading"
        :source-empty="sourceEmpty"
        :empty-text="emptyText"
        @open-events="openEvents"
      />

      <RepeatFaults :repeat="board?.repeat || null" :loading="loading" :source-empty="sourceEmpty" />

      <AdvicePanel
        :board="advice"
        :loading="adviceLoading"
        :error="adviceError"
        :station-names="stationNames"
        :source-empty="sourceEmpty"
        @refresh="refreshAdvice"
        @retry="refreshAdvice"
      />

      <GatePanel :gates="board?.gates || []" :loading="loading" />

      <!-- 口径概要：完整版在抽屉里，这里只放最容易被误读的三条 -->
      <aside v-if="board" class="prod-notice">
        <p>
          <strong>两个停机时长不能混用：</strong>非计划停机逐条累加为
          {{ kpi?.unplannedText || '—' }}，区间并集（去重后）为
          {{ kpi?.mergedUnplannedText || '—' }}，重叠 {{ ratioText(kpi?.overlapShare) }}。
          与 OEE 页对齐请用后一个数。
        </p>
        <p>
          <strong>计划 / 非计划是声明口径：</strong>库里没有这个字段，口径文件是
          <code>{{ board.classification?.source || 'conf/downtime_classification.json' }}</code>；
          换口径会等比例改变非计划时长与占比，页面所有结论都跟着变。
        </p>
        <p>
          <strong>算不出来的：</strong>设备健康分 / RUL / 预警准确率 / 维修工单闭环率 / 参数漂移
          {{ board.gates.length }} 项走门禁，不给代理指标；改善建议的收益是多条分别测算，<strong>不能相加</strong>。
        </p>
      </aside>
    </div>

    <EventDrawer
      v-model="eventDrawer.open"
      :start="window_?.start || ''"
      :stop="window_?.stop || ''"
      :anchor="filters.anchor"
      :station="eventDrawer.station"
      :stations="stationOptions"
    />

    <CaliberDrawer
      v-model="caliberOpen"
      :caliber="board?.caliber || null"
      :gates="board?.gates || []"
      :caveats="board?.caveats || []"
      :degraded="board?.degraded || []"
      title="停机智能分析"
    />
  </div>
</template>

<style scoped lang="scss">
@use '@/views/production/shared' as *;

.window-text {
  font-size: 11px;
  white-space: nowrap;
}

.opt-hint {
  margin-left: 8px;
  font-size: 11px;
  color: #9aa4ad;
}
</style>
