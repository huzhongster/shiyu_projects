<script setup lang="ts">
/**
 * 重复故障（同工位同码 ≥3 次且平均间隔 ≤72 h）。
 *
 * 两条必须写进界面的限制：
 *
 * 1. 后端 `_repeat_faults` 只回传工位**编码**，没有 `stationName` —— 所以这里
 *    只显示编码，不猜中文名（猜错比不显示更糟）。
 * 2. 重复 ≠ 根因。规则只能证明「同一件事反复发生」，是否是同一根因要靠处置
 *    记录串起来判断，所以面板文案明确写「待根因确认」。
 */
import { computed } from 'vue'
import type { DtRepeat } from '@/api/production'
import { SEVERITY_META, durationText, numberText } from '@/config/production'

const props = defineProps<{
  repeat: DtRepeat | null
  loading?: boolean
  sourceEmpty?: boolean
}>()

const items = computed(() => props.repeat?.items || [])

const tagOf = (severity: string) => SEVERITY_META[severity]?.tag || 'info'
</script>

<template>
  <section class="prod-panel">
    <div class="prod-panel__head">
      <div>
        <h3>重复故障</h3>
        <p>同一工位同一报警码反复发生，基本可判定为「同一根因未闭环」（需人工确认）</p>
      </div>
      <div class="prod-panel__actions muted">
        <template v-if="loading">—</template>
        <template v-else>{{ items.length }} 组</template>
      </div>
    </div>

    <el-table v-if="loading || items.length" v-loading="loading" :data="items" size="small" row-key="code" border>
      <el-table-column label="工位" width="78">
        <template #default="{ row }"><span class="mono">{{ row.station }}</span></template>
      </el-table-column>
      <el-table-column label="报警码" min-width="150">
        <template #default="{ row }">
          <div class="mono rf-code">{{ row.code }}</div>
          <div class="muted rf-name">{{ row.name }} · {{ row.groupName }}</div>
        </template>
      </el-table-column>
      <el-table-column label="次数" width="62" align="right">
        <template #default="{ row }"><span class="mono">{{ numberText(row.count) }}</span></template>
      </el-table-column>
      <el-table-column label="累计" width="82" align="right">
        <template #default="{ row }">
          <span class="mono">{{ row.secText || durationText(row.sec) }}</span>
        </template>
      </el-table-column>
      <el-table-column label="平均间隔" width="82" align="right">
        <template #default="{ row }">
          <span class="mono">{{ numberText(row.avgGapHours, 1) }}</span>
          <span class="prod-unit">h</span>
        </template>
      </el-table-column>
      <el-table-column label="最小间隔" width="82" align="right">
        <template #default="{ row }">
          <span class="mono">{{ numberText(row.minGapHours, 2) }}</span>
          <span class="prod-unit">h</span>
        </template>
      </el-table-column>
      <el-table-column label="首次 / 最近" min-width="160">
        <template #default="{ row }">
          <div class="mono rf-time">{{ row.firstAt }}</div>
          <div class="mono rf-time muted">{{ row.lastAt }}</div>
        </template>
      </el-table-column>
      <el-table-column label="严重度" width="72" align="center">
        <template #default="{ row }">
          <el-tag :type="tagOf(row.severity)" size="small" effect="plain">
            {{ row.severityText }}
          </el-tag>
        </template>
      </el-table-column>
    </el-table>

    <div v-else class="prod-empty">
      {{ sourceEmpty ? '当前库没有报警事件，无法判断重复故障' : '窗口内没有达到重复阈值的故障' }}
    </div>

    <p v-if="repeat?.rule" class="rf-rule muted">
      判定规则：{{ repeat.rule }}。表内只显示工位编码 —— 后端重复故障接口不回传
      `stationName`，这里不做猜测。
    </p>
  </section>
</template>

<style scoped lang="scss">
@use '@/views/production/shared' as *;

.rf-code {
  color: #1f2d3d;
  font-size: 12px;
}

.rf-name {
  font-size: 11px;
  line-height: 1.5;
}

.rf-time {
  font-size: 11px;
  line-height: 1.5;
}

.rf-rule {
  margin: 10px 0 0;
  font-size: 11px;
  line-height: 1.7;

  code {
    padding: 0 3px;
    border-radius: 3px;
    background: #f0f3f7;
  }
}
</style>
