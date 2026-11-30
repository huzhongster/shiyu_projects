import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  getDowntimeBoard,
  getPlanBoard,
  type DtBoard,
  type DtKpis,
  type PlanBoard,
  type PlanKpis,
  type ProdAnchor,
  type ProdWindow,
} from '@/api/production'
import {
  getEolQuality,
  getQualityOpsOverview,
  type EolQuality,
  type QualityOpsOverview,
} from '@/api/qualityOps'
import { getOeeReadiness, type OeeElement, type OeeReadiness } from '@/api/oee'
import { getOverview, type InspectOverview } from '@/api/inspect'
import {
  decimalText,
  durationText,
  numberText,
  ratioText,
} from '@/config/production'
import { useRequestGuard } from '@/views/production/useRequestGuard.js'

export type CockpitPeriodKey = '1d' | '7d' | '15d' | '30d'

export interface CockpitPeriod {
  key: CockpitPeriodKey
  label: string
  days: number
  /** 传给 plan/downtime 的相对窗口。 */
  window: string
}

export const COCKPIT_PERIODS: CockpitPeriod[] = [
  { key: '1d', label: '当日', days: 1, window: '-1d' },
  { key: '7d', label: '最近7日', days: 7, window: '-7d' },
  { key: '15d', label: '最近15日', days: 15, window: '-15d' },
  { key: '30d', label: '最近30日', days: 30, window: '-30d' },
]

export type CockpitTone = '' | 'good' | 'warn' | 'bad'

export interface CockpitKpi {
  label: string
  value: string | number | null
  unit?: string
  foot?: string
  tip?: string
  tone?: CockpitTone
  loading?: boolean
}

export interface CockpitKpiGroup {
  key: string
  title: string
  items: CockpitKpi[]
}

export interface CockpitReportBullet {
  label: string
  text: string
}

export interface CockpitReportBadge {
  label: string
  type: 'warning' | 'danger' | 'info' | 'success'
}

export interface CockpitReport {
  title: string
  headline: string
  bullets: CockpitReportBullet[]
  badges: CockpitReportBadge[]
  windowText: string
  asOf: string
}

type SectionKey = 'plan' | 'downtime' | 'quality' | 'eol' | 'oee' | 'inspect'

interface CachedCockpit {
  at: number
  plan: PlanBoard | null
  downtime: DtBoard | null
  quality: QualityOpsOverview | null
  eol: EolQuality | null
  oee: OeeReadiness | null
  anchor: ProdAnchor | null
  window: ProdWindow | null
  errors: Record<SectionKey, string>
}

const CACHE_TTL_MS = 120_000
const PLAN_PARTS = 'kpis,trend,stations,bottleneck,risk'
const DOWNTIME_PARTS = 'kpis,trend,buckets,pareto,stations,repeat'

const errorText = (error: any): string => (
  error?.msg || error?.message || '接口不可用'
)

const queryString = (value: unknown): string => (
  Array.isArray(value) ? String(value[0] ?? '') : String(value ?? '')
)

const normalizePeriod = (value: unknown): CockpitPeriodKey => {
  const key = queryString(value)
  return (COCKPIT_PERIODS.some((item) => item.key === key) ? key : '1d') as CockpitPeriodKey
}

const periodOf = (key: CockpitPeriodKey): CockpitPeriod => (
  COCKPIT_PERIODS.find((item) => item.key === key) || COCKPIT_PERIODS[0]
)

/**
 * 生产驾驶舱的数据编排。
 *
 * 页面只消费本 composable 暴露的 ref/computed，不能自己在模板里拼请求：
 * - 先拉计划板拿统一的 `start/stop`，下游质量、停机、OEE 全部用同一个窗口；
 * - 每个区块独立回填，某个接口失败不把整页打空；
 * - 周期缓存 120 秒，切回已加载周期不重复打库；
 * - 请求守卫避免快速切周期时旧响应覆盖新周期。
 */
export const useCockpitData = () => {
  const route = useRoute()
  const router = useRouter()
  const boardGuard = useRequestGuard()
  const inspectGuard = useRequestGuard()

  const period = ref<CockpitPeriodKey>('1d')
  const plan = ref<PlanBoard | null>(null)
  const downtime = ref<DtBoard | null>(null)
  const quality = ref<QualityOpsOverview | null>(null)
  const eol = ref<EolQuality | null>(null)
  const oee = ref<OeeReadiness | null>(null)
  const inspect = ref<InspectOverview | null>(null)
  const anchor = ref<ProdAnchor | null>(null)
  const currentWindow = ref<ProdWindow | null>(null)
  const lastLoadedAt = ref('')

  const loading = reactive<Record<SectionKey, boolean>>({
    plan: false,
    downtime: false,
    quality: false,
    eol: false,
    oee: false,
    inspect: false,
  })

  const errors = reactive<Record<SectionKey, string>>({
    plan: '',
    downtime: '',
    quality: '',
    eol: '',
    oee: '',
    inspect: '',
  })

  const cache = new Map<CockpitPeriodKey, CachedCockpit>()
  let initialized = false

  const clearBoard = () => {
    plan.value = null
    downtime.value = null
    quality.value = null
    eol.value = null
    oee.value = null
    anchor.value = null
    currentWindow.value = null
    ;(['plan', 'downtime', 'quality', 'eol', 'oee'] as SectionKey[]).forEach((key) => {
      errors[key] = ''
      loading[key] = false
    })
  }

  const applyCache = (entry: CachedCockpit) => {
    plan.value = entry.plan
    downtime.value = entry.downtime
    quality.value = entry.quality
    eol.value = entry.eol
    oee.value = entry.oee
    anchor.value = entry.anchor
    currentWindow.value = entry.window
    ;(['plan', 'downtime', 'quality', 'eol', 'oee'] as SectionKey[]).forEach((key) => {
      errors[key] = entry.errors[key] || ''
      loading[key] = false
    })
    lastLoadedAt.value = new Date(entry.at).toLocaleTimeString('zh-CN', { hour12: false })
  }

  const snapshot = (): CachedCockpit => ({
    at: Date.now(),
    plan: plan.value,
    downtime: downtime.value,
    quality: quality.value,
    eol: eol.value,
    oee: oee.value,
    anchor: anchor.value,
    window: currentWindow.value,
    errors: { ...errors },
  })

  const runSection = async <T>(
    request: () => Promise<T>,
    section: SectionKey,
    token: number,
    target: CockpitPeriodKey,
    apply: (value: T) => void,
  ) => {
    try {
      const value = await request()
      if (!boardGuard.isCurrent(token) || period.value !== target) return
      apply(value)
    } catch (error: any) {
      if (!boardGuard.isCurrent(token) || period.value !== target) return
      errors[section] = errorText(error)
    } finally {
      if (boardGuard.isCurrent(token) && period.value === target) {
        loading[section] = false
      }
    }
  }

  const loadInspect = async (force = false) => {
    if (!force && (inspect.value || loading.inspect)) return
    const token = inspectGuard.begin()
    loading.inspect = true
    errors.inspect = ''
    try {
      const response = await getOverview()
      if (!inspectGuard.isCurrent(token)) return
      inspect.value = response.data
    } catch (error: any) {
      if (!inspectGuard.isCurrent(token)) return
      errors.inspect = errorText(error)
    } finally {
      if (inspectGuard.isCurrent(token)) loading.inspect = false
    }
  }

  const loadPeriod = async (key: CockpitPeriodKey, force = false) => {
    const definition = periodOf(key)
    period.value = key

    if (!force) {
      const hit = cache.get(key)
      if (hit && Date.now() - hit.at < CACHE_TTL_MS) {
        applyCache(hit)
        return
      }
    }

    const token = boardGuard.begin()
    clearBoard()
    loading.plan = true
    errors.plan = ''

    let response
    try {
      response = await getPlanBoard({
        window: definition.window,
        anchor: 'auto',
        parts: PLAN_PARTS,
        bust: force,
      })
    } catch (error: any) {
      if (!boardGuard.isCurrent(token) || period.value !== key) return
      errors.plan = errorText(error)
      loading.plan = false
      return
    }

    if (!boardGuard.isCurrent(token) || period.value !== key) return
    plan.value = response.data
    anchor.value = response.meta.anchor || response.data.anchor || null
    currentWindow.value = response.data.window || null
    loading.plan = false
    lastLoadedAt.value = new Date().toLocaleTimeString('zh-CN', { hour12: false })

    const start = currentWindow.value?.start
    const stop = currentWindow.value?.stop

    ;(['downtime', 'quality', 'eol', 'oee'] as SectionKey[]).forEach((section) => {
      errors[section] = ''
      loading[section] = true
    })

    const jobs = [
      runSection(
        () => getDowntimeBoard({
          start,
          stop,
          anchor: 'auto',
          parts: DOWNTIME_PARTS,
          bust: force,
        }),
        'downtime',
        token,
        key,
        (value) => { downtime.value = value.data },
      ),
      runSection(
        () => getQualityOpsOverview({ start, stop }),
        'quality',
        token,
        key,
        (value) => { quality.value = value },
      ),
      runSection(
        () => getEolQuality({ start, stop }),
        'eol',
        token,
        key,
        (value) => { eol.value = value },
      ),
      runSection(
        () => getOeeReadiness({ start, stop, with_proxy: true }),
        'oee',
        token,
        key,
        (value) => { oee.value = value },
      ),
    ]

    void Promise.allSettled(jobs).then(() => {
      if (!boardGuard.isCurrent(token) || period.value !== key) return
      cache.set(key, snapshot())
    })
  }

  const selectPeriod = (key: CockpitPeriodKey) => {
    if (key === period.value) return
    if (queryString(route.query.period) !== key) {
      void router.push({
        query: { ...route.query, period: key },
      })
      return
    }
    void loadPeriod(key)
  }

  const refresh = () => {
    cache.delete(period.value)
    void loadPeriod(period.value, true)
    void loadInspect(true)
  }

  watch(
    () => route.query.period,
    (value) => {
      if (!initialized) return
      const key = normalizePeriod(value)
      if (key === period.value) return
      void loadPeriod(key)
    },
  )

  onMounted(() => {
    const key = normalizePeriod(route.query.period)
    if (queryString(route.query.period) !== key) {
      void router.replace({
        query: { ...route.query, period: key },
      })
    }
    initialized = true
    void loadPeriod(key)
    void loadInspect()
  })

  onBeforeUnmount(() => {
    boardGuard.invalidate()
    inspectGuard.invalidate()
  })

  // ==================== 展示模型 ====================

  const currentPeriod = computed(() => periodOf(period.value))

  const report = computed<CockpitReport | null>(() => {
    const board = plan.value
    if (!board) return null

    const k = board.kpis
    const a = k.attainment
    const d = downtime.value
    const dk = d?.kpis
    const q = quality.value
    const pending = inspect.value?.alarms?.byStatus?.['待处理']
    const sourceEmpty = d?.dataSources?.available === false

    const planBullet = `计划 ${numberText(a.requiredQty)} 包，已生产 ${numberText(a.producedQty)} 包，达成率 ${ratioText(a.value)}；欠产 ${numberText(k.shortfall.value)} ${k.shortfall.unit || '包'}，未到期风险 ${numberText(board.risk?.openCount)} 单，已逾期 ${numberText(board.risk?.counts?.overdue)} 单。`

    const qualityBullet = q
      ? (q.quality?.empty
        ? '该窗口内 EOL / 拧紧无质量记录，质量指标不显示 0，需扩大窗口或检查数据源。'
        : `EOL 首测 FPY ${ratioText(q.eol.fpy)}，最终良率 ${ratioText(q.eol.finalYield)}；拧紧点首测 ${ratioText(q.screw.pointFirstPass)}，焊接 NG 包率 ${ratioText(q.welding.finalNgPackRate)}，涂胶 NG 率 ${ratioText(q.glue.ngRate)}。`)
      : '质量接口加载中或暂不可用，质量指标暂不参与摘要。'

    const downtimeBullet = d
      ? (sourceEmpty
        ? '报警事件源为空，非计划停机、MTBF/MTTR、损失折算不可用；页面显示 —，不当作 0 停机。'
        : `非计划停机 ${dk?.unplannedText || '—'}，区间并集 ${dk?.mergedUnplannedText || '—'}，按节拍折算损失 ${numberText(dk?.lossPacks, 0)} 包；MTBF ${dk?.mtbfText || '—'}，MTTR ${dk?.mttrText || '—'}。`)
      : '停机接口加载中或暂不可用，停机与损失摘要暂不展示。'

    const badges: CockpitReportBadge[] = []
    if (anchor.value?.is_stale) badges.push({ label: `数据滞后 ${anchor.value.lag_text}`, type: 'warning' })
    if (sourceEmpty) badges.push({ label: '报警源为空', type: 'warning' })
    if (oee.value?.oee?.proxy) badges.push({ label: 'OEE 为代理值', type: 'warning' })
    if (q?.quality?.empty) badges.push({ label: '质量窗口无记录', type: 'info' })
    if (errors.downtime || errors.quality || errors.eol || errors.oee || errors.inspect) {
      badges.push({ label: '部分数据不可用', type: 'danger' })
    }

    return {
      title: `${currentPeriod.value.label}生产报告`,
      headline: `本期计划 ${numberText(a.requiredQty)} 包，已生产 ${numberText(a.producedQty)} 包，计划达成率 ${ratioText(a.value)}。`,
      bullets: [
        { label: '计划执行', text: planBullet },
        { label: '质量表现', text: qualityBullet },
        { label: '停机与风险', text: downtimeBullet },
      ],
      badges,
      windowText: board.window?.label || currentWindow.value?.label || '—',
      asOf: anchor.value?.at || '—',
    }
  })

  const hasDownSource = computed(() => downtime.value?.dataSources?.available !== false)

  const kpiGroups = computed<CockpitKpiGroup[]>(() => {
    const p = plan.value
    const k: PlanKpis | null = p?.kpis || null
    const d = downtime.value
    const dk: DtKpis | null = d?.kpis || null
    const q = quality.value
    const o = oee.value
    const oo = o?.oee
    const pending = inspect.value?.alarms?.byStatus?.['待处理']
    const element = (id: string): OeeElement | undefined => (
      o?.elements?.find((item) => item.id === id)
    )
    const elementValue = (item?: OeeElement): string => {
      if (!item) return '—'
      if (typeof item.value === 'number') return ratioText(item.value)
      if (typeof item.proxyValue === 'number') return ratioText(item.proxyValue)
      return '—'
    }
    const elementFoot = (item?: OeeElement): string => {
      if (!item) return '未取到'
      return item.status === 'ready' && typeof item.value === 'number'
        ? item.statusText
        : `${item.statusText}${typeof item.proxyValue === 'number' ? ' · 推断' : ''}`
    }

    const downAvailable = d?.dataSources?.available !== false
    const downValue = (value: string | null | undefined) => (downAvailable ? (value || '—') : '—')

    return [
      {
        key: 'plan',
        title: '计划执行',
        items: [
          {
            label: '计划量',
            value: k ? numberText(k.attainment.requiredQty) : '—',
            unit: '包',
            foot: k ? `${k.attainment.orderCount} 张 Pack 工单` : '加载中…',
            tip: '主 KPI 只统计 Pack（OrderType=4）工单；模组/电芯只在工单明细中展示。',
            loading: loading.plan,
          },
          {
            label: '已生产',
            value: k ? numberText(k.attainment.producedQty) : '—',
            unit: '包',
            foot: k ? `良品 ${numberText(k.attainment.goodQty)}` : '加载中…',
            tip: 'ProducedQty 优先，ERP 为 0 时回退 MES 记录数。',
            loading: loading.plan,
          },
          {
            label: '计划达成率',
            value: k ? ratioText(k.attainment.value) : '—',
            foot: k ? `已生产 ÷ 计划量` : '加载中…',
            tip: '分母为 0 时后端返回 null，页面显示 —，不显示 0.0%。',
            loading: loading.plan,
          },
          {
            label: '欠产量',
            value: k ? numberText(k.shortfall.value) : '—',
            unit: k?.shortfall.unit || '包',
            foot: k ? `${k.shortfall.orderCount} 张工单` : '加载中…',
            tip: '计划量 − 已生产数；不是良品缺口。',
            loading: loading.plan,
          },
          {
            label: '按时收尾',
            value: k?.onTimeClose?.text || '—',
            foot: k ? `${k.onTimeClose.onTime} / ${k.onTimeClose.due}` : '加载中…',
            tip: '按工单计划结束时间与实际结束时间判定。',
            loading: loading.plan,
          },
          {
            label: '线体节拍',
            value: k ? durationText(k.takt.lineSeconds) : '—',
            unit: '/包',
            foot: k ? `理论 ${durationText(k.takt.theorySeconds)}` : '加载中…',
            tip: '实测节拍按工步循环时间计算；理论节拍来自定额或配置。',
            loading: loading.plan,
          },
        ],
      },
      {
        key: 'downtime',
        title: '停机与损失',
        items: [
          {
            label: '非计划停机',
            value: downValue(dk?.unplannedText),
            foot: downAvailable ? '逐条累加' : '报警源为空',
            tip: '用于 Pareto 归因的逐条累加口径，可能与区间并集不同。',
            loading: loading.downtime,
          },
          {
            label: '合并停机',
            value: downValue(dk?.mergedUnplannedText),
            foot: downAvailable ? '区间并集' : '报警源为空',
            tip: '重叠报警去重后的区间并集，与 OEE 可用率对齐。',
            loading: loading.downtime,
          },
          {
            label: '折算损失',
            value: downAvailable && dk ? numberText(dk.lossPacks, 0) : '—',
            unit: '包',
            foot: downAvailable ? '按节拍折算' : '报警源为空',
            tip: '停机秒数 ÷ 线体节拍，是折算值，不是实际少产。',
            loading: loading.downtime,
          },
          {
            label: 'MTBF / MTTR',
            value: downAvailable ? (dk?.mtbfText || '—') : '—',
            foot: downAvailable ? `MTTR ${dk?.mttrText || '—'}` : '报警源为空',
            tip: '基于报警事件开始/结束计算，不是维修工单口径。',
            loading: loading.downtime,
          },
        ],
      },
      {
        key: 'quality',
        title: '质量运营',
        items: [
          {
            label: 'EOL 首测 FPY',
            value: ratioText(q?.eol.fpy),
            foot: q?.quality?.empty ? '窗口无记录' : `最终良率 ${ratioText(q?.eol.finalYield)}`,
            tip: 'EOL 首测通过包数 ÷ 首测包数；窗口内每包独立判定。',
            loading: loading.quality,
          },
          {
            label: 'EOL 最终良率',
            value: ratioText(q?.eol.finalYield),
            foot: q?.quality?.empty ? '窗口无记录' : `复测率 ${ratioText(q?.eol.retestRate)}`,
            tip: '最终通过包数 ÷ 窗口内 EOL 包数。',
            loading: loading.quality,
          },
          {
            label: '拧紧点首测',
            value: ratioText(q?.screw.pointFirstPass),
            foot: q?.quality?.empty ? '窗口无记录' : `包首测 ${ratioText(q?.screw.packFirstPass)}`,
            tip: '点级首次合格率与包级首次合格率分母不同，不能互相替代。',
            loading: loading.quality,
          },
          {
            label: '焊接 NG 包率',
            value: ratioText(q?.welding.finalNgPackRate),
            foot: q?.quality?.empty ? '窗口无记录' : `焊点 NG ${ratioText(q?.welding.pointNgRate)}`,
            tip: '焊接 Result=0/NULL 是 unknown，不是 OK。',
            loading: loading.quality,
          },
          {
            label: '涂胶 NG 率',
            value: ratioText(q?.glue.ngRate),
            foot: q?.quality?.empty
              ? '窗口无记录'
              : (q?.glue.specMismatch ? '规格限可能错配' : `涂胶包 ${numberText(q?.glue.packs)}`),
            tip: '涂胶 Result=1 为 OK、2 为 NG、0/NULL 为 unknown。',
            loading: loading.quality,
          },
        ],
      },
      {
        key: 'oee',
        title: '设备效率',
        items: [
          {
            label: '设备 OEE',
            value: oo && oo.allowed ? ratioText(oo.value) : '—',
            foot: o?.device ? `${o.device}${oo?.proxy ? ' · 代理' : ''}` : '设备口径',
            tip: '当前接口是单设备 OEE，不是整线 OEE；代理值必须按推断理解。',
            loading: loading.oee,
          },
          {
            label: '可用率',
            value: elementValue(element('oee.availability')),
            foot: elementFoot(element('oee.availability')),
            tip: '报警源为空时可用率来自工序间隔推断。',
            loading: loading.oee,
          },
          {
            label: '性能率',
            value: elementValue(element('oee.performance')),
            foot: elementFoot(element('oee.performance')),
            tip: '以 30 天 P5 循环时间作为理想节拍；原始值超过 100% 会被截断并标注。',
            loading: loading.oee,
          },
          {
            label: '质量率',
            value: elementValue(element('oee.quality')),
            foot: elementFoot(element('oee.quality')),
            tip: '优先使用业务质量表；生命周期 Result=2 表示完成，不是 NG。',
            loading: loading.oee,
          },
        ],
      },
      {
        key: 'risk',
        title: '风险与巡检',
        items: [
          {
            label: '高风险工单',
            value: p ? numberText(p.risk?.counts?.high) : '—',
            unit: '单',
            foot: p ? `关注 ${numberText(p.risk?.counts?.mid)} · 未到期 ${numberText(p.risk?.openCount)}` : '加载中…',
            tip: '后端按当前进度与计划结束时间外推的风险等级，不是人工标记。',
            loading: loading.plan,
          },
          {
            label: '已逾期工单',
            value: p ? numberText(p.risk?.counts?.overdue) : '—',
            unit: '单',
            foot: p ? `已完成 ${numberText(p.risk?.counts?.done)}` : '加载中…',
            tip: '已过计划结束时间且未完成收尾的工单。',
            loading: loading.plan,
          },
          {
            label: '巡检待处理',
            value: inspect.value ? numberText(pending ?? 0) : '—',
            unit: '条',
            foot: inspect.value
              ? `近 24h 命中 ${numberText(inspect.value.runs24h?.hits)}`
              : (errors.inspect ? '接口不可用' : '加载中…'),
            tip: '巡检告警是 SQLite 中的检查发现，不是 MES 设备报警。',
            loading: loading.inspect,
          },
          {
            label: '瓶颈工位',
            value: p?.bottleneck?.station || '—',
            foot: p?.bottleneck ? `${decimalText(p.bottleneck.taktSeconds)} s/包` : '加载中…',
            tip: '按实测节拍取最慢工位；不均衡度越大，线体越容易被单站钉住。',
            loading: loading.plan,
          },
        ],
      },
    ]
  })

  return {
    periods: COCKPIT_PERIODS,
    period,
    currentPeriod,
    plan,
    downtime,
    quality,
    eol,
    oee,
    inspect,
    anchor,
    currentWindow,
    lastLoadedAt,
    loading,
    errors,
    hasDownSource,
    report,
    kpiGroups,
    selectPeriod,
    refresh,
  }
}
