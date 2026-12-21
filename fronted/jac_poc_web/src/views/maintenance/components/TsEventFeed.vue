<script setup>
import { computed, nextTick, ref, watch } from 'vue';
import { useLocale } from '@/i18n';
import { fmtClock, levelClass } from '@/utils/tsEvents';
import { PARAM_META } from '@/utils/tsChart';
import { fmtNum } from '@/utils/format';

const props = defineProps({
  events: { type: Array, default: () => [] },
  focusEntity: { type: String, default: '' },
  scope: { type: String, default: 'all' },
  tab: { type: String, default: 'live' },
  level: { type: String, default: '' },
  detectMinutes: { type: Number, default: 60 },
  loading: { type: Boolean, default: false },
  activeId: { type: String, default: '' },
  highlightStart: { type: Number, default: null },
  highlightEnd: { type: Number, default: null },
});
const emit = defineEmits(['select', 'update:scope', 'update:tab', 'update:level']);
const { t } = useLocale();
const LEVELS = ['红灯', '判异', '预警'];
const PAGE = 20;
const visibleCount = ref(PAGE);
const listEl = ref(null);

const labelOf = (param) => (PARAM_META.find((m) => m.param === param) || {}).label || param;

const scoped = computed(() => {
  let rows = props.events || [];
  if (props.scope === 'focus') rows = rows.filter((e) => e.entity === props.focusEntity);
  return rows;
});

const liveCount = computed(() => scoped.value.filter((e) => e.origin === 'live').length);
const slowCount = computed(() => scoped.value.filter((e) => e.origin === 'slow').length);
const ongoingCount = computed(() => scoped.value.filter((e) => e.origin === 'live' && e.status === 'ongoing').length);

const filtered = computed(() => {
  let rows = scoped.value.filter((e) => (props.tab === 'history' ? e.origin === 'slow' : e.origin === 'live'));
  if (props.level) rows = rows.filter((e) => e.level === props.level);
  return [...rows].sort((a, b) => {
    if (a.status !== b.status) return a.status === 'ongoing' ? -1 : 1;
    return b.endMs - a.endMs;
  });
});
const displayed = computed(() => filtered.value.slice(0, visibleCount.value));
const remaining = computed(() => Math.max(0, filtered.value.length - visibleCount.value));

const minutes = (e) => Math.max(1, Math.round((e.endMs - e.startMs) / 60000));

const titleOf = (e) => {
  const metric = t(labelOf(e.param));
  const rule = e.ruleName ? t(e.ruleName) : '';
  return [e.deviceCode || e.entity, metric, rule].filter(Boolean).join(' · ');
};

const isLinked = (e) => props.highlightStart != null && props.highlightEnd != null
  && e.origin === 'slow' && e.startMs === props.highlightStart && e.endMs === props.highlightEnd;

function onCardKey(event, e) {
  if (event.key !== 'Enter' && event.key !== ' ') return;
  event.preventDefault();
  emit('select', e);
}

function scrollToLinked() {
  nextTick(() => {
    const root = listEl.value;
    if (!root) return;
    const el = root.querySelector('.tsa-event.is-linked');
    if (el && el.scrollIntoView) el.scrollIntoView({ block: 'nearest' });
  });
}

watch(() => [props.scope, props.tab, props.level, props.focusEntity], () => {
  visibleCount.value = PAGE;
});

watch(() => [props.highlightStart, props.highlightEnd], ([start]) => {
  if (start == null) return;
  if (props.tab !== 'history') emit('update:tab', 'history');
  if (props.level) emit('update:level', '');
});

// flush: 'post'：等 tab/level 变更生效、列表重算后再把关联事件放出并滚动定位
watch(() => [props.highlightStart, props.highlightEnd, props.tab, props.level], () => {
  if (props.highlightStart == null) return;
  const idx = filtered.value.findIndex((e) => isLinked(e));
  if (idx >= visibleCount.value) visibleCount.value = idx + 1;
  scrollToLinked();
}, { flush: 'post' });
</script>

<template>
  <div class="tsa-feed">
    <div class="tsa-feed__head">
      <div class="tsa-feed__tabs" role="tablist" :aria-label="t('事件列表')">
        <button
          type="button"
          class="tsa-tab"
          :class="{ on: tab === 'live' }"
          role="tab"
          :aria-selected="tab === 'live'"
          @click="emit('update:tab', 'live')"
        >
          {{ t('实时事件') }} <b>{{ liveCount }}</b>
        </button>
        <button
          type="button"
          class="tsa-tab"
          :class="{ on: tab === 'history' }"
          role="tab"
          :aria-selected="tab === 'history'"
          @click="emit('update:tab', 'history')"
        >
          {{ t('历史段') }} <b>{{ slowCount }}</b>
        </button>
      </div>
      <div v-if="tab === 'live'" class="tsa-feed__scope" role="group" :aria-label="t('事件范围')">
        <button
          type="button"
          :class="{ on: scope === 'all' }"
          :aria-pressed="scope === 'all'"
          @click="emit('update:scope', 'all')"
        >{{ t('全厂') }}</button>
        <button
          type="button"
          :class="{ on: scope === 'focus' }"
          :aria-pressed="scope === 'focus'"
          @click="emit('update:scope', 'focus')"
        >{{ t('仅本设备') }}</button>
      </div>
      <span v-else class="tsa-feed__note">{{ t('历史段仅当前测点') }}</span>
    </div>

    <div class="tsa-feed__subhead">
      <label class="tsa-feed__level">
        <span>{{ t('事件等级') }}</span>
        <select :value="level" @change="emit('update:level', $event.target.value)">
          <option value="">{{ t('全部等级') }}</option>
          <option v-for="lv in LEVELS" :key="lv" :value="lv">{{ t(lv) }}</option>
        </select>
      </label>
      <span class="tsa-feed__count">{{ t('显示 {shown} / 共 {total} 条', { shown: displayed.length, total: filtered.length }) }}</span>
      <span class="tsa-sr-only" aria-live="polite">{{ t('活跃事件 {n} 条', { n: ongoingCount }) }}</span>
    </div>

    <div v-if="loading && !filtered.length" class="tsa-feed__loading">
      <div v-for="n in 3" :key="n" class="tsa-skeleton-card" />
    </div>
    <div v-else-if="!filtered.length" class="tsa-empty tsa-empty--sm">
      {{ level ? t('当前筛选条件下暂无异常事件') : t('当前窗口暂无异常事件') }}
    </div>

    <template v-else>
      <ul ref="listEl" class="tsa-events">
        <li
          v-for="e in displayed"
          :key="e.id"
          class="tsa-event"
          :class="[levelClass(e.level), { ongoing: e.status === 'ongoing', active: e.id === activeId, 'is-linked': isLinked(e) }]"
          role="button"
          tabindex="0"
          :aria-label="titleOf(e)"
          @click="emit('select', e)"
          @keydown="onCardKey($event, e)"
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
            <div v-if="e.detail" class="tsa-event__detail">{{ e.detail }}</div>
            <div class="tsa-event__nums">
              <span>{{ t('峰值') }} <b>{{ fmtNum(e.peak) }}{{ e.unit || '' }}</b></span>
              <span>{{ t('持续') }} {{ minutes(e) }} min</span>
              <span v-if="e.count > 1">× {{ e.count }}</span>
            </div>
          </div>
        </li>
      </ul>
      <div v-if="remaining" class="tsa-feed__more">
        <button type="button" class="tsa-link" @click="visibleCount += PAGE">
          {{ t('加载更多（剩余 {n} 条）', { n: remaining }) }}
        </button>
      </div>
    </template>

    <div class="tsa-feed__foot">
      {{ t('点击事件定位设备与测点 · 检测窗口近 {n} 分钟 · 快照 2s 轮询', { n: detectMinutes }) }}
    </div>
  </div>
</template>
