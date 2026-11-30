<script setup lang="ts">
/**
 * 计划达成 KPI 条（5 张卡）。
 *
 * 三件必须做对的事：
 *
 * 1. **比率一律走 `ratioText`**：`attainment.value` 在分母为 0 时是 `null`，
 *    这时必须显示 `—`（业务含义：没排产），不能显示 `0.0 %`（含义变成了
 *    「排了但全废」）。
 * 2. **`tone` 只在有阈值的地方用**：达成率 / 欠产 / 按时收尾 / 工单进度是判断
 *    性指标，用语义色；节拍是口径值（快于理论节拍是好事但不是「达标」），
 *    保持中性色，避免整条卡五颜六色反而看不出重点。
 * 3. **每张卡的 `foot` 都要给出分母**：达成率 95.7% 单独看没有意义，
 *    必须连着「已生产 2393 / 计划 2501」读。
 */
import HxKpi from '@/components/ui/HxKpi.vue'
import type { PlanKpis } from '@/api/production'
import { decimalText, numberText, ratioText } from '@/config/production'

const props = defineProps<{
  kpis: PlanKpis | null
  loading?: boolean
  /** 计划量口径：`takt` 下欠产口径与本页工位表不一致，需要额外提示。 */
  planBasis?: string
}>()

/** 达成率的分档：≥98% 绿、≥90% 黄、其余红。 */
const attainmentTone = (): string => {
  const value = props.kpis?.attainment?.value
  if (typeof value !== 'number') return ''
  if (value >= 0.98) return 'good'
  if (value >= 0.9) return 'warn'
  return 'bad'
}

/** 按期收尾率：≥80% 绿、≥50% 黄、其余红。 */
const onTimeTone = (): string => {
  const value = props.kpis?.onTimeClose?.value
  if (typeof value !== 'number') return ''
  if (value >= 0.8) return 'good'
  if (value >= 0.5) return 'warn'
  return 'bad'
}

/** 进度是否落后：后端直接给 `healthy`（良品进度 ≥ 时间进度），不再自己算。 */
const progressTone = (): string => {
  const progress = props.kpis?.progress
  if (!progress) return ''
  return progress.healthy ? 'good' : 'warn'
}

const attainmentFoot = (): string => {
  const a = props.kpis?.attainment
  if (!a) return ''
  return `Pack 已生产 ${numberText(a.producedQty)} / 计划 ${numberText(a.requiredQty)}，Pack 良品 ${numberText(a.goodQty)}，Pack NG ${numberText(a.ngQty)} · ${numberText(a.orderCount)} 张工单`
}

const shortfallFoot = (): string => {
  const s = props.kpis?.shortfall
  if (!s) return ''
  return `${numberText(s.orderCount)} 张工单未达计划量（计划量 − 已生产数）`
}

const onTimeFoot = (): string => {
  const o = props.kpis?.onTimeClose
  if (!o) return ''
  const avg = o.avgOverdueMinutes
  return typeof avg === 'number'
    ? `按时 ${numberText(o.onTime)} / 到期 ${numberText(o.due)}，平均逾期 ${decimalText(avg)} min`
    : `按时 ${numberText(o.onTime)} / 到期 ${numberText(o.due)}`
}

const taktFoot = (): string => {
  const t = props.kpis?.takt
  if (!t) return ''
  return `理论 ${decimalText(t.theorySeconds)} s/包 · 达成 ${ratioText(t.attainment)}`
}

const progressFoot = (): string => {
  const p = props.kpis?.progress
  if (!p) return ''
  return `${p.orderCode} · 时间进度 ${ratioText(p.timeProgress)}`
}
</script>

<template>
  <div class="plan-kpi grid grid-4">
    <HxKpi
      label="计划达成率"
      :value="ratioText(kpis?.attainment?.value)"
      :foot="attainmentFoot()"
      :tone="attainmentTone()"
      :loading="loading"
      tip="已生产数 ÷ 计划量（已生产优先取 ERP ProducedQty）；Pack 良品另列；分母为 0 时显示 —"
    />
    <HxKpi
      label="欠产量"
      :value="numberText(kpis?.shortfall?.value)"
      :unit="kpis?.shortfall?.unit || '包'"
      :foot="shortfallFoot()"
      :tone="(kpis?.shortfall?.value ?? 0) > 0 ? 'warn' : ''"
      :loading="loading"
      tip="∑(计划量 − 已生产数)，逐工单取正值后累加；它不等于停机损失，见下方欠产拆分"
    />
    <HxKpi
      label="按期收尾"
      :value="kpis?.onTimeClose?.text || ratioText(kpis?.onTimeClose?.value)"
      :foot="onTimeFoot()"
      :tone="onTimeTone()"
      :loading="loading"
      tip="实际收尾时刻 ≤ 计划结束时刻 的工单占比；判定用实际收尾，不是数量达标"
    />
    <HxKpi
      label="线体节拍"
      :value="decimalText(kpis?.takt?.lineSeconds)"
      unit="s/包"
      :foot="taktFoot()"
      :loading="loading"
      tip="Σ 工位 CycleSeconds ÷ 去重包数；这是实测节拍，不是 config 里的定额 720 s"
    />
    <HxKpi
      label="当前工单进度"
      :value="ratioText(kpis?.progress?.qtyProgress)"
      :foot="progressFoot()"
      :tone="progressTone()"
      :loading="loading"
      tip="最新一张在制工单的已生产进度；低于时间进度说明当前节奏落后"
    />
    <HxKpi
      v-if="planBasis === 'takt'"
      label="计划量口径"
      value="定额分摊"
      foot="工位计划量按定额秒数分摊，四站定额相同 → 工位差额不可比"
      tone="warn"
      :loading="loading"
      tip="takt 口径下 gapQty 恒为 null，工位表显示 — 是设计如此，不是缺数据"
    />
  </div>
</template>

<style scoped lang="scss">
.plan-kpi {
  min-width: 0;
}
</style>
