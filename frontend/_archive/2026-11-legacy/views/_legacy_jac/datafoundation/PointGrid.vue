<template>
  <div class="df-grid-wrap">
    <div class="search-bar df-grid-bar">
      <input
        v-model="keyword"
        class="search-input"
        type="search"
        :placeholder="t('按点位号 / 参数 / 工位 / 单位搜索，如 LH-01、轴端温度、P-TMT')"
        :aria-label="t('搜索点位')"
      />
      <select v-model="filter" class="filter-select" :aria-label="t('可统计性筛选')">
        <option value="all">{{ t('全部点位') }}</option>
        <option value="analyzable">{{ t('仅可统计（有读数）') }}</option>
        <option value="capable">{{ t('仅可算能力（有规格限）') }}</option>
      </select>
      <span class="tag tag-blue" style="min-height: 34px">{{ t('{a} / {b} 命中', { a: hitCount, b: totalCount }) }}</span>
      <button
        v-if="keyword || filter !== 'all'"
        class="btn btn-sm"
        type="button"
        @click="resetFilter"
      >{{ t('清空筛选') }}</button>
    </div>

    <div v-if="!groups.length" class="df-empty">
      {{ t('没有命中的点位。') }}{{ keyword ? t('换个关键词，或') : '' }}{{ t('点这里清空筛选后重试。') }}
      <button class="btn btn-sm" type="button" style="margin-left: 8px" @click="resetFilter">{{ t('清空筛选') }}</button>
    </div>

    <section v-for="g in groups" :key="g.group" class="df-group">
      <div class="df-group-head">
        <span class="df-group-name">{{ g.label || g.group }}</span>
        <span class="tag tag-gray">{{ t('{n} 个点位', { n: g.pointCount }) }}</span>
        <span class="tag tag-blue" v-if="g.analyzable !== g.pointCount">{{ t('可统计 {n}', { n: g.analyzable }) }}</span>
        <span class="tag tag-green" v-if="g.capable">{{ t('可算能力 {n}', { n: g.capable }) }}</span>
        <span class="df-group-foot">{{ t('{n} 条读数', { n: count(g.rowCount) }) }}</span>
      </div>
      <div class="df-tiles">
        <button
          v-for="p in g.points"
          :key="p.key"
          type="button"
          class="df-tile"
          :class="{ 'is-skip': p.guard && p.guard.skip, 'is-active': p.key === activeKey }"
          :title="plain((p.guard && p.guard.reason) || p.label)"
          @click="$emit('select', p)"
        >
          <div class="df-tile-top">
            <span class="df-tile-key">{{ p.code || p.key }}</span>
            <span class="tag" :class="guardTagClass(p.guard)" v-if="!isOk(p.guard)">{{ guardLabel(p.guard) }}</span>
          </div>
          <div class="df-tile-label">{{ p.label }}</div>
          <div class="df-tile-sub">{{ p.subLabel || '—' }}</div>
          <div class="df-tile-facts">
            <span class="df-tile-n">{{ t('{n} 条', { n: count(p.stats && p.stats.n) }) }}</span>
            <span class="df-tile-range">{{ observedRangeText(p.stats, p.unit) }}</span>
          </div>
        </button>
      </div>
    </section>

    <div class="df-note" v-for="(n, i) in notes" :key="'n' + i">· {{ plain(n) }}</div>
  </div>
</template>

<script setup>
/**
 * 数据底座第 2 层：点位网格（按分组分节，可搜索 / 按可统计性筛选）。
 *
 * ## 两个设计决定
 *
 * 1. **筛选在浏览器里做，不再请求后端**。后端 `/ts/points` 也支持 `keyword`，
 *    但那是给脚本/联调用的；页面上每敲一个字都发一次请求，在 76 点位的设备源上
 *    会明显卡顿，而且输入框会跟请求赛跑（乱序返回）。
 * 2. **`skip` 的点位不隐藏，只打灰**。空序列/恒定值/全 NOK 恰恰是用户想知道
 *    "为什么这条曲线没数"的对象；过滤掉等于把问题藏起来。灰底 + 角标说明原因。
 */
import { computed, ref } from 'vue';
import { count, guardTagClass, observedRangeText, plain } from './shared';
import { useLocale } from '@/i18n';

const { t } = useLocale();

const props = defineProps({
  /** `/ts/points` 的 payload；null 表示还没加载 */
  data: { type: Object, default: null },
  /** 当前选中的点位 key，用于高亮 */
  activeKey: { type: String, default: '' },
});
defineEmits(['select']);

const keyword = ref('');
const filter = ref('all');

const allGroups = computed(() => (props.data && props.data.groups) || []);

const totalCount = computed(() =>
  allGroups.value.reduce((n, g) => n + (g.pointCount || 0), 0)
);

const notes = computed(() => {
  const raw = (props.data && props.data.notes) || [];
  // 页面脚注只需要口径说明，超过 4 条会把页面压得很长
  return raw.slice(0, 4);
});

function match(p, kw) {
  if (!kw) return true;
  const hay = [p.key, p.code, p.label, p.subLabel, p.group, p.unit].filter(Boolean).join(' ').toLowerCase();
  return hay.includes(kw);
}

const groups = computed(() => {
  const kw = keyword.value.trim().toLowerCase();
  const mode = filter.value;
  const out = [];
  allGroups.value.forEach((g) => {
    const pts = (g.points || []).filter((p) => {
      if (!match(p, kw)) return false;
      if (mode === 'analyzable' && p.guard && p.guard.skip) return false;
      if (mode === 'capable' && !(p.guard && p.guard.capable)) return false;
      return true;
    });
    if (!pts.length) return;
    out.push({
      ...g,
      pointCount: pts.length,
      analyzable: pts.filter((p) => !(p.guard && p.guard.skip)).length,
      capable: pts.filter((p) => p.guard && p.guard.capable).length,
      rowCount: pts.reduce((n, p) => n + ((p.stats && p.stats.n) || 0), 0),
      points: pts,
    });
  });
  return out;
});

const hitCount = computed(() => groups.value.reduce((n, g) => n + g.pointCount, 0));

const isOk = (guard) => !!(guard && guard.code === 'ok');
const GUARD_LABELS = {
  empty: '无读数',
  constant: '恒定值',
  all_nok: '全不合格',
  sparse: '样本不足',
  no_limits: '无规格限',
  lagging: '读数滞后',
};
const guardLabel = (guard) =>
  t((guard && guard.label) || GUARD_LABELS[(guard && guard.code) || ''] || '异常');

function resetFilter() {
  keyword.value = '';
  filter.value = 'all';
}
</script>
