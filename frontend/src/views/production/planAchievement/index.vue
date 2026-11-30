<script setup lang="ts">
/**
 * 生产计划达成（P4）。
 *
 * 数据来源：`GET /api/v1/plan/board` 一次性拿全（KPI / 趋势 / 工位 / 瓶颈 / 风险 /
 * 拆分 / 口径 / 门禁），本页只做筛选 + 展示，**不做任何二次计算**。
 *
 * 三个「必须照做」的口径约定：
 *
 * 1. **窗口跟着锚点走**。演示库是冻结的，`anchor=auto` 让后端把窗口平移到数据
 *    末尾。前端只在用户改过「窗口天数」之后才显式传 `start`，且 `start` 一律由
 *    **上一次响应里的 stop** 往回推 —— 这样切工位/切口径不会悄悄换掉时间范围。
 * 2. **`is_stale` 必须可见**。数据落后 6 小时这件事不能只藏在 tooltip 里。
 * 3. **算不出来的指标走门禁**。`gates[]` 里 `blocked` 的项一律 `—`，抽屉里给
 *    「缺什么 / 怎么解锁」，绝不用代理值顶替。
 */
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { ArrowLeft, Refresh, Tickets } from '@element-plus/icons-vue'
import { getPlanBoard, type PlanBoard, type ProdMeta } from '@/api/production'
import {
  ANCHOR_OPTIONS,
  PLAN_BASIS_OPTIONS,
  WINDOW_PRESETS,
  durationText,
  windowStart,
} from '@/config/production'
import PlanKpi from './PlanKpi.vue'
import PlanTrend from './PlanTrend.vue'
import StationTable from './StationTable.vue'
import BottleneckPanel from './BottleneckPanel.vue'
import ShortfallPanel from './ShortfallPanel.vue'
import RiskList from './RiskList.vue'
import OrderDrawer from './OrderDrawer.vue'
import CaliberDrawer from './CaliberDrawer.vue'
import { useRequestGuard } from '../useRequestGuard.js'

const router = useRouter()

const filters = reactive({
  days: 30,
  station: '',
  planBasis: 'wo' as 'wo' | 'takt',
  anchor: 'auto' as 'auto' | 'now',
})

const board = ref<PlanBoard | null>(null)
const meta = ref<ProdMeta>({})
const loading = ref(false)
const error = ref<{ msg: string; hint: string } | null>(null)

/** 上一次响应的 stop：所有「改天数」都以它为基准往回推。 */
const lastStop = ref('')

const orderDrawer = reactive({ open: false, station: '' })
const caliberOpen = ref(false)

/** 请求时序守卫：并发筛选时只让最后一个响应生效。 */
const guard = useRequestGuard()

const window_ = computed(() => board.value?.window || meta.value.window || null)
const anchor = computed(() => board.value?.anchor || meta.value.anchor || null)

/** 工位下拉：编码顺序固定，名字取口径字典（拿不到就只显示编码）。 */
const stationOptions = computed(() => {
  const names = board.value?.caliber?.stationNaming?.names || {}
  return Object.entries(names)
    .map(([code, name]) => ({ code, name: name || '' }))
    .sort((a, b) => a.code.localeCompare(b.code, undefined, { numeric: true }))
})

/** 当前请求的时间范围：首次为空（走后端默认窗口），之后由 lastStop 往回推。 */
const rangeOf = () => {
  if (!lastStop.value) return { start: '', stop: '' }
  return { start: windowStart(lastStop.value, filters.days), stop: lastStop.value }
}

const load = async (bust = false) => {
  // 连点筛选会并发多个请求；只认最后一个，否则慢请求晚回来会盖掉新结果。
  const token = guard.begin()
  loading.value = true
  error.value = null
  try {
    const range = rangeOf()
    const result = await getPlanBoard({
      start: range.start,
      stop: range.stop,
      station: filters.station,
      plan_basis: filters.planBasis,
      anchor: filters.anchor,
      bust,
    })
    if (!guard.isCurrent(token)) return
    board.value = result.data
    meta.value = result.meta
    // stop 只会由后端决定（`anchor=now` 时是数据库当前时间），前端不自己造。
    // 它是后续所有窗口的基准，所以同样只能由当前请求写入。
    lastStop.value = result.meta.window?.stop || lastStop.value
  } catch (err: any) {
    if (!guard.isCurrent(token)) return
    error.value = {
      msg: err?.msg || '计划达成看板加载失败',
      hint: err?.body?.error?.hint || '',
    }
  } finally {
    // loading 只能由当前请求清掉，否则新请求的骨架屏会提前消失。
    if (guard.isCurrent(token)) loading.value = false
  }
}

/** 切锚点等于换时间基准，旧的 stop 不能再复用。 */
watch(() => filters.anchor, () => {
  lastStop.value = ''
  load()
})

watch(() => [filters.days, filters.station, filters.planBasis], () => load())

const openOrders = (station = '') => {
  orderDrawer.station = station
  orderDrawer.open = true
}

/** 首屏：不传 start/stop，让后端按自己的默认窗口 + 锚点算。 */
onMounted(() => load())

// 卸载后任何在途响应都不该再写状态。
onBeforeUnmount(() => guard.invalidate())

const staleBanner = computed(() => {
  const value = anchor.value
  if (!value?.is_stale) return ''
  return `数据滞后 ${value.lag_text}：业务表最新时刻 ${value.latest_data_at}，数据库当前时间 ${value.db_now}。`
    + '所有指标以这个锚点为准，不是「此刻」。'
})

/** 顶部概要：窗口 + 生产时长 + 工单数，帮助确认「我看的是哪一段」。 */
const windowText = computed(() => {
  const win = window_.value
  if (!win?.start || !win?.stop) return '—'
  return `${win.start} → ${win.stop}（${durationText(win.seconds)}）`
})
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

      <span class="filter-label">计划量口径</span>
      <el-select v-model="filters.planBasis" size="small" style="width: 132px">
        <el-option
          v-for="option in PLAN_BASIS_OPTIONS"
          :key="option.value"
          :label="option.label"
          :value="option.value"
        >
          <span>{{ option.label }}</span>
          <span class="opt-hint">{{ option.hint }}</span>
        </el-option>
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
      <el-button size="small" :icon="Tickets" @click="openOrders('')">工单明细</el-button>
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
      <el-alert
        v-if="staleBanner"
        type="warning"
        :closable="false"
        show-icon
        :title="staleBanner"
      />

      <PlanKpi
        :kpis="board?.kpis || null"
        :loading="loading"
        :plan-basis="filters.planBasis"
      />

      <div class="prod-split">
        <PlanTrend :trend="board?.trend || []" :kpis="board?.kpis || null" :loading="loading" />
        <BottleneckPanel :bottleneck="board?.bottleneck || null" :loading="loading" />
      </div>

      <StationTable
        :stations="board?.stations || []"
        :plan-basis="filters.planBasis"
        :loading="loading"
        @open-orders="openOrders"
      />

      <div class="prod-split">
        <RiskList :risk="board?.risk || null" :loading="loading" />
        <ShortfallPanel
          :split="board?.split || null"
          :capacity-loss="board?.capacityLoss || null"
          :loading="loading"
        />
      </div>

      <!-- 口径概要：完整版在抽屉里，这里只放最容易被误读的三条 -->
      <aside v-if="board?.caliber" class="prod-notice">
        <p><strong>计划量是派生量：</strong>库里只有工单级 <code>RequiredQty</code>，工位级计划量是按口径推出来的，
          「工单口径」下每站计划 = Pack 工单计划量；「定额分摊」需要工位定额秒，当前设备目录大多没有定额，
          不能套用旧四站的 700 s，所以该口径下工位计划量与差额一律显示 <span class="prod-dash">—</span>。</p>
        <p><strong>欠产拆分不是因果：</strong>{{ board.split.method }}</p>
        <p><strong>两个口径不做对账：</strong>{{ board.split.reconcile }}</p>
        <p><strong>算不出来的：</strong>在制停留 / 等待占比等
          {{ board.gates.length }} 项走门禁（详见「口径与门禁」），不给猜测值。</p>
      </aside>
    </div>

    <OrderDrawer
      v-model="orderDrawer.open"
      :start="window_?.start || ''"
      :stop="window_?.stop || ''"
      :anchor="filters.anchor"
      :highlight-station="orderDrawer.station"
    />

    <CaliberDrawer
      v-model="caliberOpen"
      :caliber="board?.caliber || null"
      :gates="board?.gates || []"
      :caveats="board?.caveats || []"
      :degraded="board?.degraded || []"
      title="生产计划达成"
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
