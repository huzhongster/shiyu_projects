<script setup>
import { computed, ref } from 'vue';
import { useLocale } from '@/i18n';
import { fmtClock, levelClass } from '@/utils/tsEvents';
import { PARAM_META } from '@/utils/tsChart';
import { fmtNum } from '@/utils/format';

const props = defineProps({
  events: { type: Array, default: () => [] },
  focusEntity: { type: String, default: '' },
  scope: { type: String, default: 'all' },
  loading: { type: Boolean, default: false },
  activeId: { type: String, default: '' },
});
const emit = defineEmits(['select', 'update:scope']);
const { t, lang } = useLocale();
const tab = ref('live');

const labelOf = (param) => (PARAM_META.find((m) => m.param === param) || {}).label || param;

const filtered = computed(() => {
  let rows = props.events || [];
  if (props.scope === 'focus') rows = rows.filter((e) => e.entity === props.focusEntity);
  if (tab.value === 'live') rows = rows.filter((e) => e.origin === 'live');
  if (tab.value === 'history') rows = rows.filter((e) => e.origin === 'slow');
  return [...rows].sort((a, b) => {
    if (a.status !== b.status) return a.status === 'ongoing' ? -1 : 1;
    return b.endMs - a.endMs;
  });
});

const liveCount = computed(() => (props.events || []).filter((e) => e.origin === 'live').length);
const slowCount = computed(() => (props.events || []).filter((e) => e.origin === 'slow').length);

const minutes = (e) => Math.max(1, Math.round((e.endMs - e.startMs) / 60000));

const titleOf = (e) => {
  const metric = t(labelOf(e.param));
  const rule = e.ruleName ? t(e.ruleName) : '';
  return [e.deviceCode || e.entity, metric, rule].filter(Boolean).join(' · ');
};
</script>

<template>
  <div class="tsa-feed">
    <div class="tsa-feed__head">
      <div class="tsa-feed__tabs">
        <button type="button" class="tsa-tab" :class="{ on: tab === 'live' }" @click="tab = 'live'">
          {{ t('实时事件') }} <b>{{ liveCount }}</b>
        </button>
        <button type="button" class="tsa-tab" :class="{ on: tab === 'history' }" @click="tab = 'history'">
          {{ t('历史段') }} <b>{{ slowCount }}</b>
        </button>
      </div>
      <div class="tsa-feed__scope">
        <button type="button" :class="{ on: scope === 'all' }" @click="emit('update:scope', 'all')">
          {{ t('全厂') }}
        </button>
        <button type="button" :class="{ on: scope === 'focus' }" @click="emit('update:scope', 'focus')">
          {{ t('仅本设备') }}
        </button>
      </div>
    </div>

    <div v-if="loading && !filtered.length" class="tsa-feed__loading">
      <div v-for="n in 3" :key="n" class="tsa-skeleton-card" />
    </div>
    <div v-else-if="!filtered.length" class="tsa-empty tsa-empty--sm">
      {{ t('当前窗口暂无异常事件') }}
    </div>

    <ul v-else class="tsa-events">
      <li
        v-for="e in filtered"
        :key="e.id"
        class="tsa-event"
        :class="[levelClass(e.level), { ongoing: e.status === 'ongoing', active: e.id === activeId }]"
        @click="emit('select', e)"
      >
        <span class="tsa-event__rail" />
        <div class="tsa-event__body">
          <div class="tsa-event__top">
            <b class="tsa-event__title">
              {{ titleOf(e) }}
            </b>
            <span class="tsa-tag" :class="`is-${levelClass(e.level)}`">{{ t(e.level) }}</span>
            <span v-if="e.status === 'ongoing'" class="tsa-live-tag">{{ t('活跃') }}</span>
          </div>
          <div class="tsa-event__meta">
            {{ fmtClock(e.startMs) }} · {{ t(e.ruleName || e.ruleCode) }}
            <span v-if="e.truncatedStart" class="tsa-cut">· {{ t('窗左截断') }}</span>
          </div>
          <div v-if="lang === 'zh-CN' && e.detail" class="tsa-event__detail">{{ e.detail }}</div>
          <div class="tsa-event__nums">
            <span>{{ t('峰值') }} <b>{{ fmtNum(e.peak) }}{{ e.unit || '' }}</b></span>
            <span>{{ t('持续') }} {{ minutes(e) }} min</span>
            <span v-if="e.count > 1">× {{ e.count }}</span>
          </div>
        </div>
      </li>
    </ul>

    <div class="tsa-feed__foot">{{ t('点击事件定位设备与测点 · 快照 2s 轮询') }}</div>
  </div>
</template>
