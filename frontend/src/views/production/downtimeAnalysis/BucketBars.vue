<script setup lang="ts">
/**
 * 停机时长分档（长停 ≥30 min / 中停 10~30 / 短停 3~10 / 瞬时 <3 min）。
 *
 * 用 HTML 条形而不是 echarts：只有 4 行，条形宽度按占比直接算，比图更紧凑，
 * 也能顺带把「条数 + 时长 + 占比」三列放在同一行对齐。
 */
import { computed } from 'vue'
import type { DtBucket } from '@/api/production'
import { BUCKET_COLORS, durationText, numberText, ratioText } from '@/config/production'

const props = defineProps<{
  buckets: DtBucket[]
  loading?: boolean
  emptyText?: string
}>()

const rows = computed(() => {
  const max = props.buckets.reduce((acc, item) => Math.max(acc, item.sec || 0), 0)
  return props.buckets.map((item) => ({
    ...item,
    color: BUCKET_COLORS[item.key] || '#6b8e9f',
    /** 条宽按「最大档」归一，这样最短的一档也能看见 */
    width: max > 0 ? `${Math.max(2, ((item.sec || 0) / max) * 100)}%` : '0%',
    secLabel: item.secText || durationText(item.sec),
  }))
})

const total = computed(() => {
  let count = 0
  let sec = 0
  props.buckets.forEach((item) => {
    count += item.count || 0
    sec += item.sec || 0
  })
  return { count: numberText(count), sec: durationText(sec) }
})
</script>

<template>
  <section class="prod-panel">
    <div class="prod-panel__head">
      <div>
        <h3>停机时长分档</h3>
        <p>同一次停机只落一档；分档是时长切分，与「计划 / 非计划」无关</p>
      </div>
      <div class="prod-panel__actions muted">
        <!-- 加载中显示 —：0 条 / 0 s 会被读成「真的没有停机」 -->
        <template v-if="loading">—</template>
        <template v-else>{{ total.count }} 条 · {{ total.sec }}</template>
      </div>
    </div>

    <ul v-if="loading || rows.length" v-loading="loading" class="bk-list">
      <li v-for="row in rows" :key="row.key" class="bk-row">
        <div class="bk-row__main">
          <span class="bk-row__dot" :style="{ background: row.color }" />
          <span class="bk-row__name">{{ row.name }}</span>
          <span class="bk-row__count mono muted">{{ numberText(row.count) }} 条</span>
          <span class="bk-row__sec mono">{{ row.secLabel }}</span>
          <span class="bk-row__share mono muted">{{ ratioText(row.share) }}</span>
        </div>
        <div class="bk-bar">
          <span class="bk-bar__fill" :style="{ width: row.width, background: row.color }" />
        </div>
      </li>
    </ul>
    <div v-else class="prod-empty">{{ emptyText || '所选窗口内没有停机事件' }}</div>

    <p class="bk-note muted">
      长停占大头说明「一次停很久」，瞬时停占大头说明「频繁小停」——两种问题的
      改善动作完全不同，所以先看结构再看 Pareto。
    </p>
  </section>
</template>

<style scoped lang="scss">
@use '@/views/production/shared' as *;

.bk-list {
  margin: 0;
  padding: 0;
  list-style: none;
}

.bk-row + .bk-row {
  margin-top: 10px;
}

.bk-row__main {
  display: grid;
  grid-template-columns: 8px minmax(0, 1fr) auto auto auto;
  align-items: center;
  gap: 8px;
  margin-bottom: 4px;
  font-size: 12px;
}

.bk-row__dot {
  width: 8px;
  height: 8px;
  border-radius: 2px;
}

.bk-row__name {
  overflow: hidden;
  color: #1f2d3d;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.bk-row__count,
.bk-row__share {
  font-size: 11px;
}

.bk-row__sec {
  color: #1f2d3d;
}

.bk-bar {
  height: 6px;
  overflow: hidden;
  border-radius: 3px;
  background: #f0f3f7;
}

.bk-bar__fill {
  display: block;
  height: 100%;
  border-radius: 3px;
}

.bk-note {
  margin: 12px 0 0;
  font-size: 12px;
  line-height: 1.7;
}
</style>
