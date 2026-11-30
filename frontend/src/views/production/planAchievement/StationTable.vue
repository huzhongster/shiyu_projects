<script setup lang="ts">
/**
 * 工位维度表。
 *
 * 这张表是全页**唯一**容易出现「看起来有数、其实是派生量」的地方，所以：
 *
 * - 计划量列必须带「派生」角标 + `planFormula` 悬浮说明。库里没有工位级计划，
 *   `planQty` 是后端按口径算出来的；
 * - 差额列在 `gapComparable === false`（定额分摊口径）或 `gapQty === null` 时
 *   **必须显示 `—`**，绝不能把 `null` 当 0 渲染成「无差额」；
 * - `loadVariance` 只在 `gapComparable` 为真时才有业务含义，否则不显示，
 *   免得用户拿 625 vs 2496 的 1871 当成欠产。
 */
import { computed } from 'vue'
import type { PlanStation } from '@/api/production'
import {
  decimalText,
  durationText,
  numberText,
  ratioText,
  signedText,
} from '@/config/production'

const props = defineProps<{
  stations: PlanStation[]
  loading?: boolean
  planBasis?: string
}>()

const emit = defineEmits<{
  (event: 'open-orders', station: string): void
}>()

const basisText = computed(() => (props.planBasis === 'takt' ? '定额分摊' : '工单口径'))

/** 差额是否可比：两个条件缺一不可。 */
const comparable = (row: PlanStation) => row.gapComparable === true && row.gapQty !== null

const gapText = (row: PlanStation) => (comparable(row) ? signedText(row.gapQty) : '—')

const gapClass = (row: PlanStation) => {
  if (!comparable(row)) return 'prod-dash'
  return (row.gapQty ?? 0) < 0 ? 'neg' : 'muted'
}

/** 差额列的解释文案：不可比时要说清为什么，而不是只说「不可比」。 */
const gapTip = (row: PlanStation) => {
  if (comparable(row)) {
    return `实际加工 ${numberText(row.actualPacks)} − 派生计划量 ${numberText(row.planQty)}`
  }
  return `当前口径为「${basisText.value}」：${row.planFormula || '计划量不可派生'}；`
    + '工位间差额无业务含义，故不比较（切换为「工单口径」可查看差额）'
}

const planTip = (row: PlanStation) => (
  `派生量（库中无工位级计划）：${row.planFormula || '—'}`
)

const rowClass = ({ row }: { row: PlanStation }) => (
  row.gapComparable === false ? 'row-derived' : ''
)
</script>

<template>
  <section class="prod-panel">
    <div class="prod-panel__head">
      <div>
        <h3>工位维度</h3>
        <p>
          计划量口径 <b>{{ basisText }}</b> · 点任意一行查看该工位在本窗口内的工单明细
        </p>
      </div>
      <div class="prod-panel__actions muted">
        差额 = 实际加工包数 − 派生计划量；「<span class="prod-dash">—</span>」表示该口径下不可比
      </div>
    </div>

    <el-table
      v-loading="loading"
      :data="stations"
      size="small"
      row-key="station"
      :row-class-name="rowClass"
      class="station-table"
      @row-click="(row: PlanStation) => emit('open-orders', row.station)"
    >
      <el-table-column label="工位" min-width="168" fixed>
        <template #default="{ row }">
          <div class="cell-station">
            <span class="mono">{{ row.station }}</span>
            <span class="muted">{{ row.stationName || '—' }}</span>
          </div>
        </template>
      </el-table-column>

      <el-table-column label="计划量" min-width="132" align="right">
        <template #default="{ row }">
          <el-tooltip :content="planTip(row)" placement="top">
            <span class="cell-plan">
              <span class="mono">{{ numberText(row.planQty, 1) }}</span>
              <el-tag v-if="row.planDerived" size="small" type="info" effect="plain">派生</el-tag>
            </span>
          </el-tooltip>
        </template>
      </el-table-column>

      <el-table-column label="实际加工" min-width="96" align="right">
        <template #default="{ row }">
          <span class="mono">{{ numberText(row.actualPacks) }}</span>
        </template>
      </el-table-column>

      <el-table-column label="差额" min-width="96" align="right">
        <template #default="{ row }">
          <el-tooltip :content="gapTip(row)" placement="top">
            <span class="mono" :class="gapClass(row)">{{ gapText(row) }}</span>
          </el-tooltip>
        </template>
      </el-table-column>

      <el-table-column label="加工包数" min-width="96" align="right">
        <template #default="{ row }">
          <span class="mono">{{ numberText(row.procPacks) }}</span>
        </template>
      </el-table-column>

      <el-table-column label="节拍" min-width="116" align="right">
        <template #default="{ row }">
          <span class="mono">{{ decimalText(row.taktSeconds) }}</span>
          <span class="prod-unit">s/包</span>
          <div class="muted sub">理论 {{ decimalText(row.taktTheory) }} s</div>
        </template>
      </el-table-column>

      <el-table-column label="节拍达成" min-width="92" align="right">
        <template #default="{ row }">
          <span class="mono" :class="(row.taktAttainment ?? 1) >= 1 ? 'good' : 'warn'">
            {{ ratioText(row.taktAttainment) }}
          </span>
        </template>
      </el-table-column>

      <el-table-column label="NG 率" min-width="86" align="right">
        <template #default="{ row }">
          <span class="mono" :class="(row.ngRate ?? 0) > 0.02 ? 'warn' : ''">
            {{ ratioText(row.ngRate, 2) }}
          </span>
          <div v-if="row.ngRate == null" class="muted sub">无质量判定</div>
          <div v-else class="muted sub">NG {{ numberText(row.ngRows) }} 行</div>
        </template>
      </el-table-column>

      <el-table-column label="非计划停机" min-width="126" align="right">
        <template #default="{ row }">
          <span class="mono">{{ durationText(row.unplannedDownSec) }}</span>
          <div class="muted sub">{{ numberText(row.downEvents) }} 次 · 计划 {{ durationText(row.plannedDownSec) }}</div>
        </template>
      </el-table-column>

      <el-table-column label="运行时长" min-width="126" align="right">
        <template #default="{ row }">
          <span class="mono">{{ row.runText || durationText(row.runSeconds) }}</span>
          <div class="muted sub">空闲 {{ row.idleText || ratioText(row.idleRatio) }}</div>
        </template>
      </el-table-column>

      <el-table-column label="顺流通过" min-width="112" align="right">
        <template #default="{ row }">
          <span class="mono">{{ ratioText(row.flowPassRate) }}</span>
          <div class="muted sub">流入 {{ numberText(row.packsIn) }} → 良品 {{ numberText(row.flowNextPacks) }}</div>
        </template>
      </el-table-column>

      <template #empty>
        <div class="prod-empty">所选窗口内没有工位加工记录</div>
      </template>
    </el-table>
  </section>
</template>

<style scoped lang="scss">
@use '@/views/production/shared' as *;

.station-table {
  width: 100%;

  :deep(.el-table__row) {
    cursor: pointer;
  }

  /* 派生口径的行整体降一级视觉权重，避免被当成实测值 */
  :deep(.row-derived) {
    background: #fbfcfe;
  }

  :deep(.cell) {
    font-size: 12px;
  }
}

.cell-station {
  display: flex;
  flex-direction: column;
  line-height: 1.35;

  .muted {
    font-size: 11px;
  }
}

.cell-plan {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  justify-content: flex-end;

  :deep(.el-tag) {
    height: 18px;
    padding: 0 4px;
    font-size: 10px;
  }
}

.sub {
  font-size: 11px;
  line-height: 1.3;
}

.good {
  color: #2f855a;
}

.warn {
  color: #c05621;
}

.neg {
  color: #c0392b;
}
</style>
