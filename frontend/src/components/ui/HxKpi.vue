<template>
  <div class="kpi-card hx-kpi" :class="tone ? `hx-kpi--${tone}` : ''">
    <div class="kpi-label">
      <span>{{ label }}</span>
      <el-tooltip v-if="tip" :content="tip" placement="top">
        <el-icon class="hx-kpi__tip"><InfoFilled /></el-icon>
      </el-tooltip>
    </div>
    <div class="kpi-value">
      <span v-if="loading" class="hx-kpi__skeleton" />
      <template v-else>{{ display }}</template>
      <small v-if="unit && !loading" class="hx-kpi__unit">{{ unit }}</small>
    </div>
    <div v-if="foot || $slots.foot" class="kpi-foot">
      <slot name="foot">{{ foot }}</slot>
    </div>
  </div>
</template>

<script setup>
/**
 * KPI 卡：复用 dashboard.css 里的 `.kpi-card / .kpi-label / .kpi-value / .kpi-foot`，
 * 只额外补三件旧页面缺的东西：
 *   1. 数字从未知到已知的过渡（skeleton 而不是闪现 `—`）
 *   2. 语义色（`tone`）—— 但**只用于真正有阈值含义的指标**，不要把装饰性上色
 *   3. `tip`：口径说明（「Cpk 按最近一次快照」这种必须能查得到）
 */
import { computed } from 'vue';
import { InfoFilled } from '@element-plus/icons-vue';

const props = defineProps({
  label: { type: String, default: '' },
  /** 数值；null/undefined 显示 `—`，**不要显示 0**（0 是有效数据，含义完全不同） */
  value: { type: [String, Number], default: null },
  unit: { type: String, default: '' },
  foot: { type: String, default: '' },
  tip: { type: String, default: '' },
  /** '' | 'good' | 'warn' | 'bad' */
  tone: { type: String, default: '' },
  loading: { type: Boolean, default: false },
});

const display = computed(() => {
  const v = props.value;
  if (v === null || v === undefined || v === '') return '—';
  return v;
});
</script>

<style scoped lang="scss">
.hx-kpi {
  position: relative;

  &--good .kpi-value { color: var(--c-success); }
  &--warn .kpi-value { color: var(--c-warning); }
  &--bad .kpi-value { color: var(--c-danger); }
}

.hx-kpi .kpi-label {
  display: flex;
  align-items: center;
  gap: 4px;
}

.hx-kpi__tip {
  color: var(--c-text-3);
  font-size: 12px;
  cursor: help;
}

.hx-kpi__unit {
  margin-left: 2px;
  color: var(--c-text-3);
  font-size: var(--fs-sm);
  font-weight: 400;
}

.hx-kpi__skeleton {
  display: inline-block;
  width: 64px;
  height: 22px;
  border-radius: 4px;
  background: linear-gradient(90deg, var(--c-bg-fill) 25%, var(--c-line) 37%, var(--c-bg-fill) 63%);
  background-size: 400% 100%;
  animation: hx-skeleton 1.4s ease infinite;
}
</style>
