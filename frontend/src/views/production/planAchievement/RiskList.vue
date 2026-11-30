<script setup lang="ts">
/**
 * 未到期风险外推 + 已逾期清单。
 *
 * 口径差异必须显性化，否则用户会拿两类数据直接比：
 *
 * - `items[]`（未到期）是**确定性外推**：当前速率 → 剩余量 → 预计收尾时刻；
 * - `overdue[]`（已逾期）是**事后判定**：实际收尾时刻 > 计划结束时刻。
 *
 * `overdue` 行的字段集比 `items` 少（没有 level / reason / goodQty），
 * 所以两张表分开渲染，不做「一个表格兼容两种行」的骚操作。
 * `model` 与 `caveats` 原文展示 —— 这段模型的局限（无置信区间、无法回测）是
 * 结论可信度的一部分。
 */
import { computed, ref } from 'vue'
import type { PlanOverdueItem, PlanRiskBlock, PlanRiskItem } from '@/api/production'
import { LEVEL_META, decimalText, numberText, ratioText, shortTime } from '@/config/production'

const props = defineProps<{
  risk: PlanRiskBlock | null
  loading?: boolean
}>()

const tab = ref<'open' | 'overdue'>('open')

const counts = computed(() => props.risk?.counts)
const items = computed<PlanRiskItem[]>(() => props.risk?.items || [])
const overdue = computed<PlanOverdueItem[]>(() => props.risk?.overdue || [])

/** 计数条：0 也要显示（「0 条高风险」本身是结论），只有整块缺失才 `—`。 */
const chips = computed(() => {
  const c = counts.value
  if (!c) return []
  return [
    { key: 'high', label: '高风险', value: c.high, tone: 'bad' },
    { key: 'mid', label: '中风险', value: c.mid, tone: 'warn' },
    { key: 'low', label: '低风险', value: c.low, tone: 'good' },
    { key: 'overdue', label: '已逾期', value: c.overdue, tone: 'bad' },
    { key: 'onTime', label: '按时', value: c.onTime, tone: 'good' },
    { key: 'done', label: '已完成', value: c.done, tone: '' },
    { key: 'unknown', label: '无法判定', value: c.unknown, tone: '' },
  ]
})

/** 逾期分钟 → 可读时长；`null` → `—`。 */
const overdueText = (minutes: number | null | undefined) => {
  if (typeof minutes !== 'number') return '—'
  if (minutes < 60) return `${decimalText(minutes)} min`
  const hours = minutes / 60
  if (hours < 24) return `${decimalText(hours)} h`
  return `${decimalText(hours / 24)} d`
}

/** `delayMinutes` 为负 = 预计提前完成，正 = 预计拖期。符号必须显式带上。 */
const delayText = (minutes: number | null | undefined) => {
  if (typeof minutes !== 'number') return '—'
  if (minutes === 0) return '0'
  const sign = minutes > 0 ? '+' : '-'
  return `${sign}${overdueText(Math.abs(minutes))}`
}

const delayClass = (minutes: number | null | undefined) => {
  if (typeof minutes !== 'number') return 'prod-dash'
  if (minutes > 120) return 'bad'
  if (minutes > 0) return 'warn'
  return 'good'
}

const levelMeta = (level?: string) => LEVEL_META[level as keyof typeof LEVEL_META] || LEVEL_META.unknown
</script>

<template>
  <section class="prod-panel">
    <div class="prod-panel__head">
      <div>
        <h3>工单风险</h3>
        <p>未到期按当前速率外推；已到期按实际收尾判定。两张表口径不同，不可混读</p>
      </div>
      <div class="prod-panel__actions">
        <!-- 加载中的计数一律显示 —：「未到期 · 0」会被读成「没有在制工单」 -->
        <el-radio-group v-model="tab" size="small">
          <el-radio-button value="open">
            未到期 · {{ loading ? '—' : items.length }}
          </el-radio-button>
          <el-radio-button value="overdue">
            已逾期 · {{ loading ? '—' : overdue.length }}
          </el-radio-button>
        </el-radio-group>
      </div>
    </div>

    <div v-if="chips.length" class="risk-chips">
      <span
        v-for="chip in chips"
        :key="chip.key"
        class="risk-chip"
        :class="[chip.tone, { zero: chip.value === 0 }]"
      >
        {{ chip.label }} <b>{{ numberText(chip.value) }}</b>
      </span>
    </div>

    <!-- 未到期：确定性外推 -->
    <el-table
      v-if="tab === 'open'"
      v-loading="loading"
      :data="items"
      size="small"
      row-key="orderCode"
      class="risk-table"
    >
      <el-table-column label="工单" min-width="150" fixed>
        <template #default="{ row }">
          <span class="mono">{{ row.orderCode }}</span>
        </template>
      </el-table-column>
      <el-table-column label="计划结束" min-width="120">
        <template #default="{ row }">
          <span class="mono">{{ shortTime(row.planEnd) }}</span>
        </template>
      </el-table-column>
      <el-table-column label="计划 / 已生产" min-width="110" align="right">
        <template #default="{ row }">
          <span class="mono">{{ numberText(row.requiredQty) }}</span>
          <span class="prod-unit">/</span>
          <span class="mono">{{ numberText(row.productionQty ?? row.producedQty ?? row.goodQty) }}</span>
          <div class="muted sub">剩余 {{ numberText(row.remainingQty) }} 件</div>
        </template>
      </el-table-column>
      <el-table-column label="当前速率" min-width="96" align="right">
        <template #default="{ row }">
          <span class="mono">{{ decimalText(row.ratePerHour) }}</span>
          <span class="prod-unit">件/h</span>
        </template>
      </el-table-column>
      <el-table-column label="预计收尾" min-width="120">
        <template #default="{ row }">
          <span class="mono">{{ row.projectedEnd ? shortTime(row.projectedEnd) : '—' }}</span>
        </template>
      </el-table-column>
      <el-table-column label="相对计划" min-width="104" align="right">
        <template #default="{ row }">
          <span class="mono" :class="delayClass(row.delayMinutes)">{{ delayText(row.delayMinutes) }}</span>
        </template>
      </el-table-column>
      <el-table-column label="评估" min-width="82">
        <template #default="{ row }">
          <el-tag size="small" :type="levelMeta(row.level).tag" effect="plain">
            {{ levelMeta(row.level).text }}
          </el-tag>
        </template>
      </el-table-column>
      <el-table-column label="依据" min-width="220">
        <template #default="{ row }">
          <span class="muted sub">{{ row.reason || '—' }}</span>
        </template>
      </el-table-column>
      <template #empty>
        <div class="prod-empty">窗口内没有未到期工单</div>
      </template>
    </el-table>

    <!-- 已逾期：事后判定 -->
    <el-table
      v-else
      v-loading="loading"
      :data="overdue"
      size="small"
      row-key="orderCode"
      class="risk-table"
      max-height="360"
    >
      <el-table-column label="工单" min-width="150" fixed>
        <template #default="{ row }">
          <span class="mono">{{ row.orderCode }}</span>
        </template>
      </el-table-column>
      <el-table-column label="计划结束" min-width="140">
        <template #default="{ row }">
          <span class="mono">{{ shortTime(row.planEnd) }}</span>
        </template>
      </el-table-column>
      <el-table-column label="实际收尾" min-width="140">
        <template #default="{ row }">
          <span class="mono">{{ row.actualEnd ? shortTime(row.actualEnd) : '—' }}</span>
        </template>
      </el-table-column>
      <el-table-column label="逾期" min-width="96" align="right">
        <template #default="{ row }">
          <span class="mono bad">{{ overdueText(row.overdueMinutes) }}</span>
        </template>
      </el-table-column>
      <el-table-column label="收尾时缺口" min-width="110" align="right">
        <template #default="{ row }">
          <span class="mono">{{ numberText(row.remainingQty) }}</span>
          <span class="prod-unit">件</span>
        </template>
      </el-table-column>
      <el-table-column v-if="overdue.some((row) => typeof row.requiredQty === 'number')" label="达成" min-width="90" align="right">
        <template #default="{ row }">
          <span class="mono">
            {{ typeof row.requiredQty === 'number' && row.requiredQty > 0
              ? ratioText((row.productionQty ?? row.producedQty ?? row.goodQty ?? 0) / row.requiredQty)
              : '—' }}
          </span>
        </template>
      </el-table-column>
      <template #empty>
        <div class="prod-empty">窗口内没有逾期工单</div>
      </template>
    </el-table>

    <div v-if="risk?.model" class="risk-model">{{ risk.model }}</div>
    <ul v-if="risk?.caveats?.length" class="risk-caveats">
      <li v-for="(line, index) in risk.caveats" :key="index">{{ line }}</li>
    </ul>
  </section>
</template>

<style scoped lang="scss">
@use '@/views/production/shared' as *;

.risk-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-bottom: 8px;
}

.risk-chip {
  padding: 2px 8px;
  border: 1px solid #e3e9f0;
  border-radius: 10px;
  background: #f7f9fc;
  font-size: 11px;
  color: #44505c;

  b {
    font-family: var(--font-num, monospace);
  }

  &.bad {
    border-color: #f2c8c1;
    background: #fdf0ee;
    color: #a83224;
  }

  &.warn {
    border-color: #f3ddb8;
    background: #fff7e8;
    color: #90601a;
  }

  &.good {
    border-color: #c8e2cf;
    background: #f0f8f2;
    color: #2f6b45;
  }

  &.zero {
    opacity: 0.62;
  }
}

.risk-table {
  width: 100%;

  :deep(.cell) {
    font-size: 12px;
  }
}

.sub {
  font-size: 11px;
  line-height: 1.3;
}

.risk-model {
  margin-top: 8px;
  padding: 8px 10px;
  border-radius: 4px;
  background: #f7f9fc;
  font-size: 11px;
  line-height: 1.65;
  color: #6b7785;
}

.risk-caveats {
  margin: 6px 0 0;
  padding-left: 18px;
  font-size: 11px;
  line-height: 1.7;
  color: #9aa4ad;
}

.bad {
  color: #c0392b;
}

.warn {
  color: #c05621;
}

.good {
  color: #2f6f45;
}
</style>
