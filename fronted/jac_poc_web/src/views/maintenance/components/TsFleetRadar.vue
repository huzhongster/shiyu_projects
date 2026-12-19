<script setup>
import { computed } from 'vue';
import { useLocale } from '@/i18n';
import { PARAM_META } from '@/utils/tsChart';

const props = defineProps({
  series: { type: Array, default: () => [] },
  focusEntity: { type: String, default: '' },
});
const emit = defineEmits(['select']);
const { t } = useLocale();

const metricOrder = ['BRG', 'VIB', 'TMP', 'CUR', 'SPD', 'UNB', 'BRG_INDEX'];

const byMetric = computed(() => {
  const map = new Map();
  for (const s of props.series || []) {
    const key = s.metric || 'UNKNOWN';
    if (!map.has(key)) map.set(key, []);
    map.get(key).push(s);
  }
  return metricOrder
    .filter((m) => map.has(m))
    .map((m) => ({ metric: m, label: (PARAM_META.find((p) => p.metric === m) || {}).label || m, cells: map.get(m) }));
});

const TONE = {
  normal: 'ok', warning: 'warn', abnormal: 'judge', alarm: 'red', insufficient: 'muted',
  正常: 'ok', 预警: 'warn', 判异: 'judge', 红灯: 'red',
};
const tone = (s) => (s.insufficient ? 'muted' : (TONE[s.verdict] || 'ok'));

const title = (s) => `${s.entity} · ${s.param} · ${s.verdict || t('正常')}`;
const total = computed(() => (props.series || []).length);
const alarms = computed(() => (props.series || []).filter((s) => s.verdict
  && s.verdict !== 'normal' && s.verdict !== '正常').length);
</script>

<template>
  <div class="tsa-radar">
    <div class="tsa-radar__legend">
      <span><i class="ok" />{{ t('正常') }}</span>
      <span><i class="warn" />{{ t('预警') }}</span>
      <span><i class="judge" />{{ t('判异') }}</span>
      <span><i class="red" />{{ t('红灯') }}</span>
      <em>{{ total }} {{ t('序列') }} / {{ alarms }} {{ t('异常') }}</em>
    </div>
    <div v-for="row in byMetric" :key="row.metric" class="tsa-radar__row">
      <span class="tsa-radar__label">{{ t(row.label) }}</span>
      <div class="tsa-radar__cells">
        <button
          v-for="s in row.cells"
          :key="s.entity + s.param"
          type="button"
          class="tsa-dot"
          :class="[tone(s), { focus: s.entity === focusEntity }]"
          :title="title(s)"
          @click="emit('select', s)"
        />
      </div>
    </div>
    <div v-if="!total" class="tsa-empty tsa-empty--sm">{{ t('暂无扫描结果') }}</div>
  </div>
</template>
