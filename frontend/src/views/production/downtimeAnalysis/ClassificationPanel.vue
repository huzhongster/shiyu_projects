<script setup lang="ts">
/**
 * 计划 / 非计划口径面板。
 *
 * ## 这个面板存在的唯一理由：口径是**声明的**，不是实测的
 *
 * 库里没有「计划停机 / 非计划停机」字段（`Pack_EquipmentAlarmLog` 只有报警码、
 * 起止时刻）。本项目在 `conf/downtime_classification.json` 里把 4 个报警码声明
 * 为计划停机，其余一律算非计划。换一份口径，非计划时长和占比就会等比例变化。
 *
 * 所以页面必须把三件事原样摆出来，不能只放一个甜甜圈：
 *
 * 1. `disclaimer` —— 完整免责声明（含「声明口径，非实测」字样）
 * 2. `planned[]` —— 哪 4 个码被算成计划，以及各自的责任方
 * 3. `measured` —— 有值时才显示历史实测比例；当前报警源为空时为空串
 *
 * 任何一条被省略，用户都会把「非计划停机 62.82 h」当成客观事实。
 */
import { computed } from 'vue'
import type { DtClassification, DtParetoRow } from '@/api/production'
import { durationText, numberText, ratioText } from '@/config/production'

const props = defineProps<{
  classification: DtClassification | null
  byKind: DtParetoRow[]
  loading?: boolean
}>()

const kinds = computed(() => props.byKind || [])

const totalSec = computed(() => kinds.value.reduce((acc, row) => acc + (row.sec || 0), 0))

const segments = computed(() =>
  kinds.value.map((row) => ({
    ...row,
    color: row.key === 'unplanned' ? '#e3792c' : '#c9d6e3',
    width: totalSec.value > 0 ? `${((row.sec || 0) / totalSec.value) * 100}%` : '0%',
    secLabel: row.secText || durationText(row.sec),
  })),
)

const planned = computed(() => props.classification?.planned || [])
</script>

<template>
  <section class="prod-panel">
    <div class="prod-panel__head">
      <div>
        <h3>计划 / 非计划口径</h3>
        <p>声明式划分：报警码在 planned 里就算计划停机，其余全部算非计划</p>
      </div>
      <div class="prod-panel__actions muted">
        <template v-if="loading">—</template>
        <template v-else>全部 {{ durationText(totalSec) }}</template>
      </div>
    </div>

    <!-- 两段式占比条：不用甜甜圈，两个分片画成圆环反而看不清比例 -->
    <div class="cl-bar">
      <span
        v-for="seg in segments"
        :key="seg.key"
        class="cl-bar__fill"
        :style="{ width: seg.width, background: seg.color }"
        :title="`${seg.name} ${seg.secLabel}`"
      />
    </div>

    <ul class="cl-kinds">
      <li v-for="seg in segments" :key="seg.key" class="cl-kind">
        <span class="cl-kind__dot" :style="{ background: seg.color }" />
        <span class="cl-kind__name">{{ seg.name }}</span>
        <span class="cl-kind__sec mono">{{ seg.secLabel }}</span>
        <span class="cl-kind__share mono muted">
          {{ ratioText(seg.share) }} · {{ numberText(seg.events) }} 次
        </span>
      </li>
    </ul>

    <el-alert
      v-if="classification?.disclaimer"
      class="cl-alert"
      type="warning"
      :closable="false"
      show-icon
      :title="classification.disclaimer"
    />

    <div v-if="classification?.measured" class="cl-measured">
      <span class="cl-measured__label">实测：</span>{{ classification.measured }}
    </div>

    <div class="cl-sub">
      <h4>被判为「计划停机」的报警码（{{ planned.length }} 个）</h4>
      <el-table :data="planned" size="small" border>
        <el-table-column prop="code" label="报警码" width="170">
          <template #default="{ row }"><span class="mono">{{ row.code }}</span></template>
        </el-table-column>
        <el-table-column prop="name" label="名称" width="110" />
        <el-table-column prop="reason" label="为什么算计划内" min-width="160" />
        <el-table-column prop="owner" label="责任" width="66" align="center" />
      </el-table>
    </div>

    <p v-if="classification?.unplannedHint" class="cl-note muted">
      {{ classification.unplannedHint }}
    </p>
    <ul v-if="classification?.notes?.length" class="cl-notes">
      <li v-for="note in classification.notes" :key="note">{{ note }}</li>
    </ul>
    <p v-if="classification?.source" class="cl-source muted">
      口径文件：<code>{{ classification.source }}</code>（v{{ classification.version }}）
    </p>
  </section>
</template>

<style scoped lang="scss">
@use '@/views/production/shared' as *;

.cl-bar {
  display: flex;
  height: 10px;
  overflow: hidden;
  border-radius: 5px;
  background: #f0f3f7;
}

.cl-bar__fill {
  display: block;
  height: 100%;
}

.cl-kinds {
  margin: 8px 0 0;
  padding: 0;
  list-style: none;
}

.cl-kind {
  display: grid;
  grid-template-columns: 8px minmax(0, 1fr) auto auto;
  align-items: center;
  gap: 8px;
  padding: 3px 0;
  font-size: 12px;

  &__dot {
    width: 8px;
    height: 8px;
    border-radius: 2px;
  }

  &__name {
    color: #1f2d3d;
  }

  &__share {
    font-size: 11px;
  }
}

.cl-alert {
  margin-top: 12px;

  /* 免责声明较长，要允许换行 */
  :deep(.el-alert__title) {
    font-size: 12px;
    line-height: 1.7;
    word-break: break-word;
  }
}

.cl-measured {
  margin-top: 8px;
  padding: 8px 10px;
  border-radius: 4px;
  background: #f6f8fb;
  font-size: 12px;
  line-height: 1.7;
  color: #4a5662;

  &__label {
    font-weight: 600;
    color: #1f2d3d;
  }
}

.cl-sub {
  margin-top: 14px;

  h4 {
    margin: 0 0 6px;
    font-size: 13px;
    font-weight: 600;
    color: #1f2d3d;
  }
}

.cl-note {
  margin: 10px 0 0;
  font-size: 12px;
  line-height: 1.7;
}

.cl-notes {
  margin: 6px 0 0;
  padding-left: 18px;
  font-size: 12px;
  line-height: 1.7;
  color: #6b7785;
}

.cl-source {
  margin: 8px 0 0;
  font-size: 11px;

  code {
    padding: 0 3px;
    border-radius: 3px;
    background: #f0f3f7;
  }
}
</style>
