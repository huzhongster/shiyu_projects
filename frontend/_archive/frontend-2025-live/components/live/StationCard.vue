<template>
  <button
    type="button"
    class="sc"
    :class="`sc--${station.level || 'idle'}`"
    :style="{ '--sc-bar': levelColor }"
    @click="$emit('open', station)"
  >
    <span class="sc__bar" aria-hidden="true" />

    <span class="sc__head">
      <span class="sc__code mono">{{ station.code }}</span>
      <span class="tag" :class="levelTag">{{ levelLabel }}</span>
    </span>

    <span class="sc__name" :title="station.name">{{ station.name }}</span>

    <span class="sc__facts">
      <span class="sc__fact">
        <i>{{ t('工序') }}</i>
        <b>{{ station.steps == null ? '—' : station.steps }}</b>
      </span>
      <span class="sc__fact">
        <i>{{ t('NG') }}</i>
        <b :class="{ 'is-bad': station.ng > 0 }">{{ station.ng == null ? '—' : station.ng }}</b>
      </span>
      <span class="sc__fact">
        <i>{{ t('节拍') }}</i>
        <b>{{ fmtSec(station.avg_cycle_s) }}</b>
      </span>
      <span class="sc__fact">
        <i>{{ t('过站') }}</i>
        <b>{{ station.crossings == null ? '—' : station.crossings }}</b>
      </span>
    </span>

    <span class="sc__foot">
      <span :title="devicesTip">{{ devicesLabel }}</span>
      <span :title="lastTip">{{ lastLabel }}</span>
    </span>
  </button>
</template>

<script setup>
/**
 * 工位卡：一个工位在**当前窗口**里干了多少活。
 *
 * 卡片顶部 3px 色条 + 右上角标签就是状态灯，五档见 `utils/liveFormat.js`
 * 的 `LEVEL_*`。门槛按**日均**折算（后端 `level_of`），所以换窗口同一台工位的
 * 灯不会变色。
 *
 * 整张卡是 `<button>`：键盘可聚焦、回车可下钻，比 `@click` 挂 div 更省事。
 */
import { computed } from 'vue';
import { useLocale } from '@/i18n';
import { fmtSec, fmtAge, fmtHm, LEVEL_LABEL, LEVEL_TAG, LEVEL_COLOR } from '@/utils/liveFormat';

const props = defineProps({
  /** `/live/snapshot` 的 `stations[]` 元素 */
  station: { type: Object, required: true },
});

defineEmits(['open']);

const { t } = useLocale();

const levelLabel = computed(() => t(LEVEL_LABEL[props.station.level] || LEVEL_LABEL.idle));
const levelTag = computed(() => LEVEL_TAG[props.station.level] || LEVEL_TAG.idle);
const levelColor = computed(() => LEVEL_COLOR[props.station.level] || LEVEL_COLOR.idle);

const devicesLabel = computed(() => {
  const total = props.station.devices || 0;
  const off = props.station.devices_offline || 0;
  if (!total) return t('无设备');
  return off ? t('设备 {n} 台（离线 {m}）', { n: total, m: off }) : t('设备 {n} 台', { n: total });
});

const devicesTip = computed(() =>
  t('按每台设备最新一条状态记录的 IsOutLine 判定。同一台设备只算一次，避免历史工位重复计数。')
);

const lastLabel = computed(() => {
  const at = props.station.last_cross_at;
  if (!at) return t('窗口内无过站');
  return t('过站 {hm}', { hm: fmtHm(at) });
});

const lastTip = computed(() => {
  const s = props.station;
  if (s.last_step_at) {
    return t('最近一道工序 {at}（{age}前）；最近一次过站 {cross}（{crossAge}前）。', {
      at: s.last_step_at,
      age: fmtAge(s.last_step_age_s),
      cross: s.last_cross_at || '—',
      crossAge: fmtAge(s.last_cross_age_s),
    });
  }
  return t('窗口内没有工序记录，状态灯按是否有过站/设备在线判定。');
});
</script>

<style scoped>
.sc {
  position: relative;
  display: flex;
  flex-direction: column;
  gap: 8px;
  width: 100%;
  padding: 14px 14px 12px;
  text-align: left;
  font: inherit;
  color: inherit;
  background: var(--c-bg);
  border: 1px solid var(--c-line);
  border-radius: var(--r-md);
  cursor: pointer;
  overflow: hidden;
  transition: border-color 0.15s ease, box-shadow 0.15s ease;
}

.sc:hover,
.sc:focus-visible {
  border-color: var(--c-primary);
  box-shadow: 0 2px 10px rgba(15, 23, 42, 0.06);
  outline: none;
}

.sc__bar {
  position: absolute;
  inset: 0 0 auto 0;
  height: 3px;
  background: var(--sc-bar);
}

.sc__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.sc__code {
  font-size: 15px;
  font-weight: 700;
  color: var(--text-title);
  letter-spacing: 0.02em;
}

.sc__name {
  font-size: 12px;
  color: var(--c-text-2);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.sc__facts {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 6px 10px;
  padding: 8px 10px;
  background: var(--c-bg-fill);
  border-radius: var(--r-sm);
}

.sc__fact {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 6px;
  min-width: 0;
}

.sc__fact i {
  font-style: normal;
  font-size: 12px;
  color: var(--c-text-2);
  flex: 0 0 auto;
}

.sc__fact b {
  font-size: 13px;
  font-weight: 600;
  color: var(--text-title);
  font-variant-numeric: tabular-nums;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.sc__fact b.is-bad {
  color: var(--c-danger);
}

.sc__foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  font-size: 12px;
  color: var(--c-text-3);
}

.sc__foot span {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
</style>
