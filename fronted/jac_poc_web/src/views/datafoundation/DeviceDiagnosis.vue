<template>
  <div class="df-diag">
    <div class="search-bar df-trend-head">
      <button class="btn btn-sm" type="button" @click="$emit('back')">{{ t('← 返回网格') }}</button>
      <span class="df-trend-title">
        <b>{{ deviceName }}</b>
        <span class="df-trend-label">{{ t('设备时序诊断') }}</span>
        <span class="df-trend-sub" v-if="deviceSub">{{ deviceSub }}</span>
      </span>
      <span class="tag tag-gray" style="margin-left:auto">{{ t('{n} 个测点', { n: points.length }) }}</span>
    </div>

    <div class="df-facts">
      <span class="tag tag-blue">{{ t('设备：{v}', { v: deviceName }) }}</span>
      <span class="tag tag-gray" v-if="device.deviceCode && device.deviceCode !== deviceName">{{ t('编码：{v}', { v: device.deviceCode }) }}</span>
      <span class="tag tag-gray" v-if="device.entity && device.entity !== device.deviceCode">{{ t('实体：{v}', { v: device.entity }) }}</span>
      <span class="tag tag-gray">{{ t('已隐藏无读数点位') }}</span>
    </div>

    <div v-if="!points.length" class="panel">
      <div class="df-note">{{ t('该设备下暂无可展示的测点') }}</div>
    </div>

    <div v-else class="df-diag-list">
      <section v-for="p in points" :key="p.key" class="panel df-diag-card" :class="{ 'is-open': isOpen(p.key) }">
        <div
          class="df-diag-head"
          role="button"
          tabindex="0"
          :aria-expanded="isOpen(p.key)"
          :title="isOpen(p.key) ? t('点击收起') : t('点击展开')"
          @click="toggle(p.key)"
          @keydown.enter.prevent="toggle(p.key)"
          @keydown.space.prevent="toggle(p.key)"
        >
          <span class="df-group-caret" :class="{ 'is-open': isOpen(p.key) }">▸</span>
          <span class="df-diag-field">
            <small>{{ t('设备') }}</small>
            <b>{{ deviceName }}</b>
          </span>
          <span class="df-diag-sep">·</span>
          <span class="df-diag-field">
            <small>{{ t('点位') }}</small>
            <b>{{ p.label || p.subLabel || p.param }}</b>
          </span>
          <span class="df-diag-sep">·</span>
          <span class="df-diag-field">
            <small>{{ t('指标') }}</small>
            <b>{{ p.code || p.param }}<template v-if="p.unit">（{{ p.unit }}）</template></b>
          </span>
          <span class="df-diag-facts">
            <span class="tag tag-gray">{{ t('{n} 条读数', { n: count(p.stats && p.stats.n) }) }}</span>
            <span class="tag" :class="guardTagClass(p.guard)" v-if="p.guard && p.guard.code !== 'ok'">{{ guardLabel(p.guard) }}</span>
          </span>
          <span class="df-diag-hint">{{ isOpen(p.key) ? t('点击收起') : t('点击展开') }}</span>
        </div>
        <transition name="df-fold">
          <div v-if="isOpen(p.key)" class="df-diag-body">
            <PointTrend :source="source" :point="p" :siblings="[]" embedded />
          </div>
        </transition>
      </section>
    </div>
  </div>
</template>

<script setup>
/**
 * 设备时序诊断：同一设备下的多个测点以折叠卡片列出，点击展开后再加载该点位的
 * 曲线与统计/检测指标（PointTrend embedded 模式）。默认全部折叠，避免一次发
 * 多个窗口查询；`bearing_temp_c` 与无读数点位不展示。
 */
import { computed, ref } from 'vue';
import PointTrend from './PointTrend.vue';
import { count, guardTagClass } from './shared';
import { diagnosisPoints } from '@/utils/deviceDiagnosis';
import { useLocale } from '@/i18n';

const { t } = useLocale();

const props = defineProps({
  source: { type: String, required: true },
  /** 设备对象：/ts/points 的 groups[].devices[] 项 + groupLabel */
  device: { type: Object, required: true },
});
defineEmits(['back']);

const deviceName = computed(() => (
  props.device.name || props.device.deviceCode || props.device.entity || ''
));
const deviceSub = computed(() => (
  [props.device.groupLabel, props.device.station].filter(Boolean).join(' · ')
));
const points = computed(() => diagnosisPoints(props.device));

const openKeys = ref(new Set());
const isOpen = (key) => openKeys.value.has(key);
function toggle(key) {
  const next = new Set(openKeys.value);
  if (next.has(key)) next.delete(key);
  else next.add(key);
  openKeys.value = next;
}

const GUARD_LABELS = {
  empty: '无读数',
  constant: '恒定值',
  all_nok: '全不合格',
  sparse: '样本不足',
  no_limits: '无规格限',
  lagging: '读数滞后',
};
function guardLabel(guard) {
  return t((guard && guard.label) || GUARD_LABELS[(guard && guard.code) || ''] || '异常');
}
</script>
