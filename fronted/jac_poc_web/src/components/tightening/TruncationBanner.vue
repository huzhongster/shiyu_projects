<template>
  <div v-if="active" class="trunc-banner" role="status">
    <div class="trunc-banner__body">
      <div class="trunc-banner__title">
        {{ t('数据点过多：单次最多加载 {limit} 条，已截断为最近 {returned} 条', {
          limit: truncation.limit,
          returned: truncation.returned,
        }) }}
      </div>
      <div class="trunc-banner__meta">
        {{ t('所选区间 {hours} 小时，实际覆盖 {start} ~ {end}。控制限与 Cpk 只代表这一段样本，仅供参考。', {
          hours: truncation.requestedHours == null ? '—' : truncation.requestedHours,
          start: truncation.effectiveStart || '—',
          end: truncation.effectiveEnd || '—',
        }) }}
      </div>
      <div class="trunc-banner__tip">{{ t('请缩小时间范围，或改用更大的聚合粒度后重试。') }}</div>
    </div>

    <div class="trunc-banner__actions">
      <button class="btn btn-sm" type="button" @click="$emit('pick', { preset: '24h' })">
        {{ t('近 24 小时') }}
      </button>
      <button class="btn btn-sm" type="button" @click="$emit('pick', { preset: '7d' })">
        {{ t('近 7 天') }}
      </button>
      <button class="btn btn-sm" type="button" @click="$emit('pick', { preset: '30d' })">
        {{ t('近 30 天') }}
      </button>
      <button
        v-if="showBucket"
        class="btn btn-sm btn-primary"
        type="button"
        @click="$emit('pick', { bucket: '1h' })"
      >
        {{ t('改为 1 小时聚合') }}
      </button>
    </div>
  </div>
</template>

<script setup>
/**
 * 「数据点过多」黄色告警条（拧紧分析子页共用）。
 *
 * ## 为什么是"提示"而不是"报错"
 *
 * 后端单次最多取 `series.maxRawRows`（默认 20000）条原始结果。超限时它**不报错**，
 * 只取最近 N 条照常出图 —— 因为用户真正想看的是"最近发生了什么"，
 * 直接 422 会把整页打空。但截断后控制限与 Cpk 只由尾部样本算出，
 * 用户必须在**看图之前**就知道这件事，所以这条黄条放在图表上方、默认展开。
 *
 * ## 为什么按钮只给"改区间 / 改粒度"
 *
 * 其余补救手段（换枪、改状态过滤）会改变分析对象本身，不该由告警条一键代劳。
 */
import { computed } from 'vue';
import { useLocale } from '@/i18n';

const { t } = useLocale();

const props = defineProps({
  /** 后端响应里的 `truncation` 块（`{truncated, limit, returned, ...}`） */
  truncation: { type: Object, default: null },
  /** 该页是否支持分桶（/cpk、/spc 固定 raw，传 false） */
  showBucket: { type: Boolean, default: true },
});
defineEmits(['pick']);

const active = computed(() => !!(props.truncation && props.truncation.truncated));
</script>

<style scoped>
.trunc-banner {
  display: flex;
  gap: 16px;
  align-items: flex-start;
  justify-content: space-between;
  flex-wrap: wrap;
  padding: 12px 16px;
  margin-bottom: 14px;
  border: 1px solid var(--c-warning);
  border-left-width: 4px;
  border-radius: 6px;
  background: var(--c-warning-bg);
}

.trunc-banner__body {
  flex: 1 1 520px;
  min-width: 280px;
}

.trunc-banner__title {
  font-size: var(--fs-body, 14px);
  font-weight: 500;
  color: var(--c-warning);
}

.trunc-banner__meta {
  margin-top: 4px;
  font-size: var(--fs-sm);
  color: var(--text-main, #1f2329);
  font-family: var(--font-num, inherit);
}

.trunc-banner__tip {
  margin-top: 4px;
  font-size: var(--fs-sm);
  color: var(--text-dim);
}

.trunc-banner__actions {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
  align-items: center;
}
</style>
