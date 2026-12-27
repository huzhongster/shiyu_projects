<template>
  <div class="metric-panel">
    <div class="metric-panel__head">
      <span class="metric-panel__name">{{ meta.label || block.label }}</span>
      <span class="tag tag-gray" style="min-height:26px">{{ meta.unit || block.unit }}</span>
      <span class="tag" :class="gradeTag" style="min-height:26px" :title="cap.gradeLabel || ''">
        {{ t('能力等级') }} {{ cap.grade || 'N/A' }}
      </span>
      <span class="tag tag-blue" style="min-height:26px" :title="limits.note || ''">
        {{ t('规格限来源') }}：{{ sourceLabel }}
      </span>
      <span v-if="!cap.available" class="tag tag-yellow" style="min-height:26px">
        {{ cap.reason || t('样本不足，暂不评价能力') }}
      </span>
    </div>

    <div class="metric-panel__grid">
      <div v-for="cell in cells" :key="cell.k" class="metric-panel__cell">
        <div class="metric-panel__k">{{ cell.k }}</div>
        <div class="metric-panel__v" :class="cell.cls">{{ cell.v }}</div>
      </div>
    </div>
  </div>
</template>

<script setup>
/**
 * 单指标统计卡（样本量 / 均值 / 标准差 / Cp / Cpk / 超规格 / 物理上限越界）。
 *
 * 关键取舍：**Cp 和 Cpk 同时展示**。只给 Cpk 时，看到 0.9 会误判成"设备不行"，
 * 而实际可能是"窗口中心偏了但波动不大"（Cp 高、Cpk 低）—— 两者的整改动作
 * 完全不同，所以并排放在一起。
 *
 * 规格限来源必须显式标出：`statistical`（μ±3σ 退化）算出来的 Cpk 恒等于 1，
 * 没有评价意义，后端会在 `limits.note` 里警告，这里把它放在 title 上。
 */
import { computed } from 'vue';
import { useLocale } from '@/i18n';
import { fmtValue } from '@/utils/tighteningChart';

const { t } = useLocale();

const props = defineProps({
  /** /series 或 /cpk 的 metrics[key] 块 */
  block: { type: Object, default: () => ({}) },
  /** {label, unit, decimals} */
  meta: { type: Object, default: () => ({}) },
});

const cap = computed(() => props.block.capability || {});
const limits = computed(() => props.block.limits || {});
const stats = computed(() => props.block.stats || {});
const oos = computed(() => props.block.outOfSpec || {});
const dec = computed(() => Number(props.meta.decimals ?? props.block.decimals ?? 2));

const SOURCE_LABEL = {
  serial: '枪级覆盖',
  program: '程序参数',
  config: '配置基准',
  statistical: '统计退化',
  none: '无',
};
const sourceLabel = computed(() => {
  const s = limits.value.source;
  return s ? t(SOURCE_LABEL[s] || s) : t('无');
});

const gradeTag = computed(() => {
  const g = cap.value.grade;
  if (g === 'A+' || g === 'A') return 'tag-green';
  if (g === 'B') return 'tag-yellow';
  if (g === 'C' || g === 'D') return 'tag-red';
  return 'tag-gray';
});

const cells = computed(() => {
  const b = props.block;
  const c = cap.value;
  const d = dec.value;
  const out = [
    { k: t('样本 n'), v: b.n == null ? '—' : b.n },
    { k: t('均值'), v: fmtValue(stats.value.mean, d) },
    { k: t('σ（组内）'), v: fmtValue(stats.value.sdWithin, Math.max(d, 3)) },
    { k: t('σ（整体）'), v: fmtValue(stats.value.sd, Math.max(d, 3)) },
    { k: t('极值'), v: `${fmtValue(stats.value.min, d)} ~ ${fmtValue(stats.value.max, d)}` },
    { k: 'Cp', v: fmtValue(c.cp, 3) },
    { k: 'Cpk', v: fmtValue(c.cpk, 3), cls: cpkClass(c.cpk) },
    { k: 'Pp', v: fmtValue(c.pp, 3) },
    { k: 'Ppk', v: fmtValue(c.ppk, 3), cls: cpkClass(c.ppk) },
    { k: t('规格限'), v: `${fmtValue(limits.value.lsl, d)} ~ ${fmtValue(limits.value.usl, d)}` },
    { k: t('超规格'), v: t('{n} 点', { n: oos.value.outOfSpec ?? 0 }), cls: (oos.value.outOfSpec || 0) > 0 ? 'is-bad' : '' },
    { k: t('超上限'), v: t('{n} 点', { n: oos.value.overUsl ?? 0 }) },
    { k: t('低于下限'), v: t('{n} 点', { n: oos.value.underLsl ?? 0 }) },
  ];
  if (b.hardCap && b.hardCap.value != null) {
    out.push({ k: t('超物理上限'), v: t('{n} 点', { n: b.hardCap.nBeyond ?? 0 }), cls: (b.hardCap.nBeyond || 0) > 0 ? 'is-bad' : '' });
  }
  return out;
});

/** Cpk < 1 视为能力不足；1~1.33 是"临界"，用警示黄而不是绿 */
function cpkClass(v) {
  const n = Number(v);
  if (!Number.isFinite(n)) return '';
  if (n < 1) return 'is-bad';
  if (n < 1.33) return 'is-warn';
  return 'is-good';
}
</script>

<style scoped>
.metric-panel__head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  margin-bottom: 10px;
}
.metric-panel__name {
  font-weight: var(--fw-medium);
  color: var(--c-text-1, #111111);
}
.metric-panel__grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(132px, 1fr));
  gap: 8px;
}
.metric-panel__cell {
  border: 1px solid var(--c-line, #f3f3f3);
  border-radius: 6px;
  padding: 8px 10px;
  background: rgba(82, 119, 158, 0.03);
}
.metric-panel__k {
  font-size: var(--fs-sm);
  color: var(--text-dim);
}
.metric-panel__v {
  margin-top: 2px;
  font-family: var(--font-num);
  font-size: var(--fs-body);
  font-weight: var(--fw-medium);
  color: var(--c-text-1, #111111);
}
.metric-panel__v.is-bad { color: var(--c-danger, #cc000c); }
.metric-panel__v.is-warn { color: var(--c-warning, #eb6100); }
.metric-panel__v.is-good { color: var(--c-success, #1ba86e); }
</style>
