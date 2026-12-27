<template>
  <div class="tight-range">
    <div class="search-bar" style="margin-bottom:0">
      <div class="tight-range__presets" role="group" :aria-label="t('时间区间快选')">
        <button
          v-for="p in presets"
          :key="p.key"
          class="btn btn-sm"
          :class="{ 'is-on': mode === 'preset' && preset === p.key }"
          type="button"
          @click="pickPreset(p.key)"
        >{{ t(p.label) }}</button>
      </div>

      <input
        v-model="startInput"
        class="search-input"
        type="datetime-local"
        :aria-label="t('开始时间')"
        style="width:196px"
        @change="useCustom"
      />
      <span style="color:var(--text-dim)">~</span>
      <input
        v-model="endInput"
        class="search-input"
        type="datetime-local"
        :aria-label="t('结束时间')"
        style="width:196px"
        @change="useCustom"
      />

      <select v-if="showBucket" v-model="bucket" class="search-input" style="width:120px" :aria-label="t('聚合粒度')" @change="fire">
        <option v-for="b in buckets" :key="b.key" :value="b.key">{{ bucketLabel(b) }}</option>
      </select>
      <select v-model="status" class="search-input" style="width:132px" :aria-label="t('状态过滤')" @change="fire">
        <option value="all">{{ t('全部状态') }}</option>
        <option value="ok">{{ t('仅 OK') }}</option>
        <option value="nok">{{ t('仅 NOK') }}</option>
      </select>

      <button class="btn btn-sm btn-primary" type="button" :disabled="loading" @click="fire">
        {{ loading ? t('加载中…') : t('应用') }}
      </button>
      <button class="btn btn-sm" type="button" :disabled="loading" @click="backToLatest">
        {{ t('回到最新') }}
      </button>
    </div>

    <div class="tight-range__hint">
      <span v-if="rangeText" class="tag tag-blue" style="min-height:26px">{{ rangeText }}</span>
      <span>
        {{ t('数据可用区间 {min} ~ {max}（共 {n} 条结果）。窗口默认以最新数据时间为锚点，而不是本机当前时间。', {
          min: dw.min || '—', max: dw.max || '—', n: dw.count == null ? '—' : dw.count,
        }) }}
      </span>
      <span class="tight-range__tip">{{ t('图表内拖动缩放手柄只影响视图，不重新取数；要换统计区间请用上面的按钮或时间框。') }}</span>
      <span v-if="maxRows > 0" class="tight-range__tip">
        {{ t('单次取数上限 {n} 条，超出只加载最近的部分并在上方提示。', { n: maxRows }) }}
      </span>
    </div>
  </div>
</template>

<script setup>
/**
 * 拧紧分析的时间区间选择条（五个子页共用）。
 *
 * ## 为什么自己不持有"查询结果"，只往外抛事件
 *
 * 父组件的取数逻辑各自不同（有的请求 /series，有的请求 /cpk + /spc），这里只负责
 * **把用户的选择翻译成后端参数**：
 *   - 选预设 → 只发 `hours`，由后端按 `MAX(ResultDateTime)` 往前推
 *     （本库最新数据停在 2026-12-10，用本机 now 会得到空窗口）；
 *   - 选"全部" → 显式发 `start/end`，取 dataWindow 的极值；
 *   - 改时间框 → 显式发 `start/end`（`datetime-local` 的值是 `YYYY-MM-DDTHH:mm`，
 *     必须转成后端契约要求的 `YYYY-MM-DD HH:mm:ss`）。
 */
import { computed, ref, watch } from 'vue';
import { useLocale } from '@/i18n';

const { t } = useLocale();

const props = defineProps({
  /** `{min, max, count}`，来自 /tightening/filters 的 dataWindow */
  dataWindow: { type: Object, default: () => ({}) },
  /** 粒度选项，来自 filters.buckets；为空时内置四档 */
  buckets: { type: Array, default: () => [] },
  /** 初始小时数（预设） */
  hours: { type: Number, default: 24 },
  /** 初始粒度 */
  bucket: { type: String, default: 'raw' },
  /** 初始状态过滤；本库状态随机分布，务必默认 all */
  status: { type: String, default: 'all' },
  loading: { type: Boolean, default: false },
  /** 生效区间的可读文案（父组件用后端回执的 range 拼） */
  rangeText: { type: String, default: '' },
  /** 是否显示聚合粒度选择；/cpk、/stats、/detail 不支持分桶，传 false */
  showBucket: { type: Boolean, default: true },
  /** 单次取数上限（来自 filters.limits.maxRawRows），0 表示不提示 */
  maxRows: { type: Number, default: 0 },
});
const emit = defineEmits(['change']);

const presets = [
  { key: '1h', label: '近 1 小时', hours: 1 },
  { key: '8h', label: '近 8 小时', hours: 8 },
  { key: '24h', label: '近 24 小时', hours: 24 },
  { key: '7d', label: '近 7 天', hours: 168 },
  { key: '30d', label: '近 30 天', hours: 720 },
  { key: 'all', label: '全部数据', hours: 0 },
];

const fallbackBuckets = [
  { key: 'raw', seconds: 0 },
  { key: '1m', seconds: 60 },
  { key: '5m', seconds: 300 },
  { key: '1h', seconds: 3600 },
];

const mode = ref('preset');
const preset = ref(presets.find((p) => p.hours === props.hours)?.key || '24h');
const bucket = ref(props.bucket || 'raw');
const status = ref(props.status || 'all');
const startInput = ref('');
const endInput = ref('');

const dw = computed(() => props.dataWindow || {});
const bucketList = computed(() => (props.buckets && props.buckets.length ? props.buckets : fallbackBuckets));

function bucketLabel(b) {
  if (b.key === 'raw') return t('原始点');
  if (b.seconds >= 3600) return t('每 {n} 小时', { n: Math.round(b.seconds / 3600) });
  return t('每 {n} 分钟', { n: Math.round(b.seconds / 60) });
}

/** `2026-12-10 15:16:39` → `2026-12-10T15:16`（datetime-local 只认这种） */
function toInput(ts) {
  const s = String(ts || '');
  return s.length >= 16 ? s.slice(0, 16).replace(' ', 'T') : '';
}

/** `2026-12-10T15:16` → `2026-12-10 15:16:59`（后端契约） */
function toApi(v) {
  const s = String(v || '').replace('T', ' ');
  if (!s) return '';
  if (s.length === 10) return `${s} 23:59:59`;
  if (s.length === 16) return `${s}:00`;
  return s;
}

/** 数据窗口到位后初始化时间框（不动用户的已选值） */
watch(
  () => [dw.value.min, dw.value.max],
  ([min, max]) => {
    if (!startInput.value) startInput.value = toInput(min);
    if (!endInput.value) endInput.value = toInput(max);
  },
  { immediate: true }
);

function currentPayload() {
  if (mode.value === 'preset') {
    const p = presets.find((x) => x.key === preset.value) || presets[4];
    if (p.key === 'all') return { start: dw.value.min || '', end: dw.value.max || '' };
    return { hours: p.hours };
  }
  const start = toApi(startInput.value);
  const end = toApi(endInput.value);
  // 只填了一头就退回"按预设取数"，避免把非法区间发给后端换来 400
  if (!start || !end) return { hours: presets.find((x) => x.key === preset.value)?.hours || 24 };
  return { start, end };
}

function fire() {
  emit('change', { ...currentPayload(), bucket: bucket.value, status: status.value, preset: preset.value, mode: mode.value });
}

function pickPreset(key) {
  applyPreset(key);
}

/** 外部（如「数据点过多」黄条）改预设区间：同步 UI 内部状态后重新取数 */
function applyPreset(key) {
  preset.value = key;
  mode.value = 'preset';
  if (key === 'all') {
    startInput.value = toInput(dw.value.min);
    endInput.value = toInput(dw.value.max);
  }
  fire();
}

/** 外部改聚合粒度（黄条上的「改为 1 小时聚合」） */
function applyBucket(key) {
  bucket.value = key;
  fire();
}

function useCustom() {
  mode.value = 'custom';
  fire();
}

function backToLatest() {
  endInput.value = toInput(dw.value.max);
  mode.value = 'preset';
  preset.value = '24h';
  fire();
}

// 首次挂载：把默认区间同步给父组件（父组件的 onMounted 里取数要靠它）
function initialQuery() {
  return { ...currentPayload(), bucket: bucket.value, status: status.value, preset: preset.value, mode: mode.value };
}
defineExpose({ initialQuery, currentPayload, applyPreset, applyBucket });
</script>

<style scoped>
.tight-range__presets {
  display: inline-flex;
  gap: 6px;
  flex-wrap: wrap;
}
.tight-range__hint {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px 12px;
  margin-top: 10px;
  font-size: var(--fs-sm);
  color: var(--text-dim);
}
.tight-range__tip {
  flex-basis: 100%;
  opacity: 0.85;
}
</style>
