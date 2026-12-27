<script setup>
import { computed, ref } from 'vue';
import { useLocale } from '@/i18n';
import { PARAM_META } from '@/utils/tsChart';

const props = defineProps({
  series: { type: Array, default: () => [] },
  focusEntity: { type: String, default: '' },
  focusParam: { type: String, default: '' },
  loading: { type: Boolean, default: false },
});
const emit = defineEmits(['select']);
const { t } = useLocale();

const metricOrder = ['BRG', 'VIB', 'TMP', 'CUR', 'SPD', 'UNB', 'BRG_INDEX'];
const onlyAbnormal = ref(false);
const hovered = ref(null);

const metricLabel = (metric) => {
  const m = PARAM_META.find((p) => p.metric === metric);
  return m ? t(m.label) : metric;
};

const TONE = {
  normal: 'ok', warning: 'warn', abnormal: 'judge', alarm: 'red', insufficient: 'muted',
  正常: 'ok', 预警: 'warn', 判异: 'judge', 红灯: 'red', 样本不足: 'muted',
};
const VERDICT_TEXT = {
  normal: '正常', warning: '预警', abnormal: '判异', alarm: '红灯', insufficient: '样本不足',
  正常: '正常', 预警: '预警', 判异: '判异', 红灯: '红灯', 样本不足: '样本不足',
};
const tone = (s) => (s.insufficient ? 'muted' : (TONE[s.verdict] || 'ok'));
const isAbnormal = (s) => tone(s) !== 'ok' && tone(s) !== 'muted';
const verdictText = (s) => t(VERDICT_TEXT[s.verdict] || s.verdict || '正常');
const paramLabelOf = (param) => {
  const m = PARAM_META.find((p) => p.param === param);
  return m ? t(m.label) : param;
};
const title = (s) => `${s.entity} · ${paramLabelOf(s.param)} · ${verdictText(s)}`;

const allByMetric = computed(() => {
  const map = new Map();
  for (const s of props.series || []) {
    const key = s.metric || 'UNKNOWN';
    if (!map.has(key)) map.set(key, []);
    map.get(key).push(s);
  }
  return map;
});

const byMetric = computed(() => {
  const map = allByMetric.value;
  const known = metricOrder.filter((m) => map.has(m));
  const extra = Array.from(map.keys())
    .filter((m) => !metricOrder.includes(m))
    .sort();
  return [...known, ...extra]
    .map((m) => ({
      metric: m,
      label: metricLabel(m),
      cells: (map.get(m) || []).filter((s) => !onlyAbnormal.value || isAbnormal(s)),
    }))
    .filter((row) => row.cells.length);
});

const total = computed(() => (props.series || []).length);
const alarms = computed(() => (props.series || []).filter((s) => isAbnormal(s)).length);
const abnormalTotal = computed(() => props.series.filter(isAbnormal).length);
const readoutText = computed(() => {
  const s = hovered.value;
  if (!s) return '';
  return `${s.entity} · ${paramLabelOf(s.param)} · ${verdictText(s)} · ${t('样本')} ${s.n == null ? '—' : s.n}`;
});
</script>

<template>
  <div class="tsa-radar">
    <div class="tsa-radar__toolbar">
      <div class="tsa-radar__legend">
        <span><i class="ok" />{{ t('正常') }}</span>
        <span><i class="warn" />{{ t('预警') }}</span>
        <span><i class="judge" />{{ t('判异') }}</span>
        <span><i class="red" />{{ t('红灯') }}</span>
        <em>{{ total }} {{ t('序列') }} / {{ alarms }} {{ t('异常') }}</em>
      </div>
      <button
        type="button"
        class="tsa-radar__filter"
        :class="{ on: onlyAbnormal }"
        :aria-pressed="onlyAbnormal"
        :disabled="!total"
        @click="onlyAbnormal = !onlyAbnormal"
      >{{ t('仅看异常') }}<b>{{ abnormalTotal }}</b></button>
    </div>

    <div class="tsa-radar__readout" :class="{ active: !!readoutText }" aria-live="polite">
      {{ readoutText || t('悬停或聚焦色点查看测点详情；点击定位到该设备与测点') }}
    </div>

    <div v-if="loading && !total" class="tsa-radar__loading" aria-hidden="true">
      <div v-for="n in 4" :key="n" class="tsa-skeleton-card tsa-skeleton-radar" />
    </div>
    <template v-else>
      <div v-for="row in byMetric" :key="row.metric" class="tsa-radar__row">
        <span class="tsa-radar__label">{{ row.label }}<em>{{ row.cells.length }}</em></span>
        <div class="tsa-radar__cells">
          <button
            v-for="s in row.cells"
            :key="s.entity + s.param"
            type="button"
            class="tsa-dot"
            :class="[
              tone(s),
              {
                focus: s.entity === focusEntity && s.param === focusParam,
                'same-device': s.entity === focusEntity && s.param !== focusParam,
              },
            ]"
            :title="title(s)"
            :aria-label="title(s)"
            :aria-pressed="s.entity === focusEntity && s.param === focusParam"
            @click="emit('select', s)"
            @mouseenter="hovered = s"
            @mouseleave="hovered = null"
            @focus="hovered = s"
            @blur="hovered = null"
          />
        </div>
      </div>
      <div v-if="!byMetric.length" class="tsa-empty tsa-empty--sm">
        {{ onlyAbnormal && total ? t('当前没有异常测点') : t('暂无扫描结果') }}
      </div>
    </template>
  </div>
</template>
