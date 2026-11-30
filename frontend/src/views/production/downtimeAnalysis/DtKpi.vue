<script setup lang="ts">
/**
 * 停机 KPI 条。
 *
 * ## 为什么必须同时出现「逐条累加」和「区间并集」两个数
 *
 * `unplannedSeconds` 是按事件逐条相加的，同一工位同一时段并行的多条报警会被
 * 重复计入（本数据集重叠 25.3%）；`mergedUnplannedSeconds` 才是区间并集，
 * 与 OEE 页对齐。只显示前者会让「非计划停机 62.82 h」与 OEE 页的可用率对不上，
 * 用户第一反应是「系统算错了」。所以两张卡必须并排、且都带口径提示。
 *
 * 其余卡片同理：凡是折算值（损失包数）不外推到「真实少产」，凡是查不到的指标
 * （维修闭环率）不估算，只出现在门禁里。
 */
import { computed } from 'vue'
import HxKpi from '@/components/ui/HxKpi.vue'
import type { DtKpis } from '@/api/production'
import { decimalText, durationText, numberText, ratioText } from '@/config/production'

const props = defineProps<{
  kpis: DtKpis | null
  loading?: boolean
  /** 报警/呼叫数据源为空时，所有 KPI 显示 —，不能显示 0。 */
  empty?: boolean
}>()

const k = computed(() => (props.empty ? null : props.kpis))

/** 重叠占比越高，「逐条累加」与 OEE 的差距越大 → 用语气色提醒。 */
const overlapTone = computed(() => {
  const value = k.value?.overlapShare
  if (typeof value !== 'number') return ''
  return value >= 0.2 ? 'warn' : ''
})

const mergedFoot = computed(() => {
  const value = k.value
  if (!value) return '—'
  return `重叠 ${ratioText(value.overlapShare)} · 去重 ${durationText(value.overlapSeconds)}`
})
</script>

<template>
  <div class="grid grid-4">
    <HxKpi
      label="非计划停机（逐条累加）"
      :value="k?.unplannedText"
      :loading="loading"
      tip="Σ(EndTime − StartTime)，按窗口裁剪；同一工位并行的多条报警会被重复计入"
      :foot="`占生产时长 ${ratioText(k?.unplannedShare)}`"
    />
    <HxKpi
      label="合并非计划（区间并集）"
      :value="k?.mergedUnplannedText"
      :loading="loading"
      :tone="overlapTone"
      tip="同一工位重叠时段只算一次，与 OEE 页可用率对齐。要算产能请用这个数"
      :foot="mergedFoot"
    />
    <HxKpi
      label="非计划事件"
      :value="k ? numberText(k.unplannedEvents) : null"
      unit="次"
      :loading="loading"
      tip="报警条数（按声明口径划分计划 / 非计划）"
      :foot="`计划停机 ${k ? numberText(k.plannedEvents) : '—'} 次 · 全部 ${k ? numberText(k.totalEvents) : '—'} 次`"
    />
    <HxKpi
      label="折算产能损失"
      :value="k ? numberText(k.lossPacks, 0) : null"
      unit="包"
      :loading="loading"
      tip="非计划停机秒 ÷ 线体节拍。是折算值，不等于真实少产数量"
      :foot="`节拍 ${k ? decimalText(k.taktSeconds, 1) : '—'} s/包`"
    />
    <HxKpi
      label="MTTR 平均修复"
      :value="k?.mttrText"
      :loading="loading"
      tip="非计划停机时长 ÷ 非计划事件数；由报警起止时刻推算，不是维修工单时长"
      :foot="`中位 ${k?.mttrMedianText || '—'}`"
    />
    <HxKpi
      label="MTBF 平均间隔"
      :value="k?.mtbfText"
      :loading="loading"
      tip="运行时长 ÷ 非计划事件数。间隔越短说明故障越密，不代表修复越快"
      :foot="`日均 ${k ? decimalText(k.eventsPerDay, 2) : '—'} 次停机`"
    />
    <HxKpi
      label="窗口停机占比"
      :value="ratioText(k?.shareOfWindow)"
      :loading="loading"
      tip="(计划 + 非计划) 停机秒 ÷ 生产时长；生产时长 = 窗口内各工位运行时长之和"
      :foot="`生产 ${k?.productiveText || '—'} · 运行 ${k?.runText || '—'}`"
    />
    <HxKpi
      label="呼叫按钮"
      :value="k ? numberText(k.callCount) : null"
      unit="次"
      :loading="loading"
      tip="Pack_ButtonCallRecord 与报警是两条独立的流，只作旁证，不当维修工单用"
      :foot="`千包 ${k ? decimalText(k.callPerKPack, 1) : '—'} 次 · 与报警对齐 ${ratioText(k?.callAlignedRate)}`"
    />
  </div>
</template>

<style scoped lang="scss">
@use '@/views/production/shared' as *;
</style>
