<script setup lang="ts">
/**
 * 工位维度停机表。
 *
 * 三列容易看错，标题必须写清口径：
 *
 * - 「非计划」按事件逐条累加；「合并后」是同工位区间并集 —— 两者不等是正常的
 * - 「占比」是**占全部非计划停机**（4 个工位加起来 100%）；「占窗口」才是占
 *   该工位的生产时长
 * - 「折算损失」= 非计划秒 ÷ 该工位节拍，工位节拍来自实际加工时长 / 包数，
 *   所以 4 个工位的损失包数不能相加（不是一个节拍）
 *
 * 点击行 → 打开明细抽屉并带上工位筛选。
 */
import { computed } from 'vue'
import type { DtStation } from '@/api/production'
import { durationText, numberText, ratioText } from '@/config/production'

const props = defineProps<{
  stations: DtStation[]
  loading?: boolean
  sourceEmpty?: boolean
  emptyText?: string
}>()

const emit = defineEmits<{
  (event: 'open-events', station: string): void
}>()

const rows = computed(() => props.stations || [])

const total = computed(() => {
  let unplanned = 0
  let planned = 0
  let events = 0
  rows.value.forEach((row) => {
    unplanned += row.unplannedSec || 0
    planned += row.plannedSec || 0
    events += row.events || 0
  })
  return { unplanned: durationText(unplanned), planned: durationText(planned), events: numberText(events) }
})
</script>

<template>
  <section class="prod-panel">
    <div class="prod-panel__head">
      <div>
        <h3>工位维度</h3>
        <p>
          「占比」占全部非计划停机（四站合计 100%）；「占窗口」占该工位生产时长；
          「合并」是包含计划停机的区间并集。点击行查看明细
        </p>
      </div>
      <div class="prod-panel__actions muted">
        <template v-if="loading">—</template>
        <template v-else>
          {{ rows.length }} 个工位 · 非计划 {{ total.unplanned }} · 计划 {{ total.planned }} ·
          {{ total.events }} 次
        </template>
      </div>
    </div>

    <div v-if="!loading && sourceEmpty" class="prod-empty">
      {{ emptyText || '当前库没有报警事件/呼叫记录，停机分析暂不可用' }}
    </div>
    <el-table
      v-else
      v-loading="loading"
      :data="rows"
      size="small"
      row-key="station"
      border
      class="st-table"
      @row-click="(row: DtStation) => emit('open-events', row.station)"
    >
      <el-table-column label="工位" min-width="132" fixed>
        <template #default="{ row }">
          <div class="st-cell">
            <span class="mono st-cell__code">{{ row.station }}</span>
            <span class="muted st-cell__name">{{ row.stationName || '—' }}</span>
          </div>
        </template>
      </el-table-column>

      <el-table-column label="事件" width="82" align="right">
        <template #default="{ row }">
          <span class="mono">{{ numberText(row.unplannedEvents) }}</span>
          <span class="muted"> / {{ numberText(row.plannedEvents) }}</span>
        </template>
      </el-table-column>

      <el-table-column label="非计划时长" width="98" align="right">
        <template #default="{ row }">
          <div class="mono">{{ durationText(row.unplannedSec) }}</div>
          <div class="muted st-sub">{{ ratioText(row.share) }}</div>
        </template>
      </el-table-column>

      <el-table-column label="合并（含计划）" width="104" align="right">
        <template #default="{ row }">
          <span class="mono">{{ durationText(row.mergedSec) }}</span>
        </template>
      </el-table-column>

      <el-table-column label="占窗口" width="76" align="right">
        <template #default="{ row }">
          <span class="mono">{{ ratioText(row.shareOfWindow) }}</span>
        </template>
      </el-table-column>

      <el-table-column label="日均" width="82" align="right">
        <template #default="{ row }">
          <span class="mono">{{ durationText(row.perDaySec) }}</span>
        </template>
      </el-table-column>

      <el-table-column label="MTTR" width="80" align="right">
        <template #default="{ row }">
          <span v-if="row.mttrSeconds" class="mono">{{ row.mttrText }}</span>
          <span v-else class="prod-dash">—</span>
        </template>
      </el-table-column>

      <el-table-column label="折算损失" width="86" align="right">
        <template #default="{ row }">
          <span v-if="row.lossPacks !== null" class="mono">
            {{ numberText(row.lossPacks, 0) }}<span class="prod-unit">包</span>
          </span>
          <span v-else class="prod-dash">—</span>
        </template>
      </el-table-column>

      <el-table-column label="首位报警码" min-width="168">
        <template #default="{ row }">
          <template v-if="row.topCode">
            <div class="st-cell">
              <span class="mono st-cell__code">{{ row.topCode }}</span>
              <span class="muted st-cell__name">{{ row.topCodeName || '—' }}</span>
            </div>
            <div class="muted st-sub">
              {{ durationText(row.topCodeSec) }} · 占本站 {{ ratioText(row.topCodeShare) }}
            </div>
          </template>
          <span v-else class="prod-dash">—</span>
        </template>
      </el-table-column>

      <template #empty>
        <div v-if="!loading" class="prod-empty">所选窗口内没有工位停机记录</div>
      </template>
    </el-table>
  </section>
</template>

<style scoped lang="scss">
@use '@/views/production/shared' as *;

.st-table {
  /* 窄屏下让表格自己在容器里横向滚动，而不是把整页撑开 */
  width: 100%;

  :deep(.el-table__row) {
    cursor: pointer;
  }
}

.st-cell {
  display: flex;
  align-items: baseline;
  gap: 6px;
  min-width: 0;

  &__code {
    color: #1f2d3d;
  }

  &__name {
    overflow: hidden;
    font-size: 11px;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
}

.st-sub {
  font-size: 11px;
  line-height: 1.5;
}
</style>
