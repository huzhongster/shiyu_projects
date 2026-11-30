<template>
  <div class="ef">
    <div v-if="loading && !rows.length" class="ef__empty">{{ t('加载中…') }}</div>
    <div v-else-if="!rows.length" class="ef__empty">{{ t('窗口内没有工序、NG 或呼叫记录') }}</div>
    <ul v-else class="ef__list">
      <li v-for="(row, i) in rows" :key="`${row.kind}-${row.at}-${i}`" class="ef__row">
        <span class="ef__time mono">{{ fmtStamp(row.at, { withSeconds: true }) }}</span>
        <span class="tag" :class="rowTag(row)">{{ rowLabel(row) }}</span>
        <span v-if="showStation" class="ef__st mono">{{ row.station || '—' }}</span>
        <span class="ef__text" :title="rowTitle(row)">{{ rowText(row) }}</span>
      </li>
    </ul>
  </div>
</template>

<script setup>
/**
 * 事件流：工序完成 / NG 判定 / 按键呼叫合成一条倒序流水。
 *
 * 合并排序在**后端**做（`live_service._events`），前端只负责渲染。
 * 千万不要在前端按段拼接：两个数组各自有序但拼起来是乱的。
 *
 * 注意后端只有两种 `kind`：`process` / `call`。**NG 不是独立事件**，它是
 * `kind=process` 且 `result=2` 的工序行 —— 所以标签要按「行」算而不是按 `kind` 算。
 */
import { computed } from 'vue';
import { useLocale } from '@/i18n';
import { fmtStamp, fmtSec, callLabel, resultLabel, execLabel } from '@/utils/liveFormat';

const props = defineProps({
  /** `/live/snapshot` 的 `events`（已按时间倒序） */
  events: { type: Array, default: () => [] },
  /** 只显示前多少条 */
  limit: { type: Number, default: 10 },
  loading: { type: Boolean, default: false },
  showStation: { type: Boolean, default: true },
});

const { t } = useLocale();

const rows = computed(() => (props.events || []).slice(0, props.limit));

const isNg = (row) => row.kind === 'process' && row.result === 2;

const rowLabel = (row) => (row.kind === 'call' ? t('呼叫') : isNg(row) ? t('NG') : t('工序'));

const rowTag = (row) => (row.kind === 'call' ? 'tag-yellow' : isNg(row) ? 'tag-red' : 'tag-blue');

const rowText = (row) => {
  if (row.kind === 'call') {
    const who = row.caller ? ` · ${row.caller}` : '';
    return `${callLabel(row.call_type)}${who}`;
  }
  const parts = [];
  if (row.pack) parts.push(row.pack);
  if (row.name) parts.push(row.name);
  if (row.result != null) parts.push(resultLabel(row.result));
  if (row.cycle_s != null) parts.push(fmtSec(row.cycle_s));
  if (row.exec != null && row.exec !== 0) parts.push(execLabel(row.exec));
  if (row.attempt != null && row.attempt > 1) parts.push(t('第 {n} 次', { n: row.attempt }));
  return parts.join(' · ') || '—';
};

const rowTitle = (row) =>
  row.kind === 'call'
    ? t('按键呼叫：{label}（CallType={n}）', { label: callLabel(row.call_type), n: row.call_type ?? '—' })
    : t('工序记录：{code} {name}，结果 {v}', {
        code: row.code || '—',
        name: row.name || '',
        v: resultLabel(row.result),
      });
</script>

<style scoped>
.ef {
  min-height: 8rem;
}

.ef__empty {
  padding: 24px 0;
  text-align: center;
  font-size: 13px;
  color: var(--c-text-3);
}

.ef__list {
  margin: 0;
  padding: 0;
  list-style: none;
  max-height: 26rem;
  overflow-y: auto;
}

.ef__row {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 6px 0;
  border-bottom: 1px dashed var(--c-line);
  font-size: 12px;
}

.ef__row:last-child {
  border-bottom: none;
}

.ef__time {
  flex: 0 0 auto;
  color: var(--c-text-3);
  font-variant-numeric: tabular-nums;
}

.ef__st {
  flex: 0 0 auto;
  color: var(--c-text-2);
  font-weight: 600;
}

.ef__text {
  flex: 1 1 auto;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--c-text-1);
}
</style>
