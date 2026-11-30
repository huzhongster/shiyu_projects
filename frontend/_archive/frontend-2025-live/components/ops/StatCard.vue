<template>
  <div class="stat" :style="{ '--stat-bar': color }">
    <span class="stat__bar" aria-hidden="true"></span>
    <div class="stat__label">{{ label }}</div>
    <div class="stat__value">
      {{ value }}<span v-if="unit" class="stat__unit">{{ unit }}</span>
    </div>
    <div v-if="foot" class="stat__foot">{{ foot }}</div>
  </div>
</template>

<script setup>
/**
 * KPI 卡（长城 `KpiOverview` 的同款样式）：顶部 3px 色条 + 标签 + 大数值 + 脚注。
 *
 * 只有「顶部色条」需要按卡片变化，所以用 CSS 变量 `--stat-bar` 传，避免给每个
 * 使用点写一套 `:deep()` 覆盖。
 */
defineProps({
  /** 上方小标签 */
  label: { type: String, default: '' },
  /** 主数值（已经是格式化好的字符串） */
  value: { type: [String, Number], default: '—' },
  /** 紧跟数值的单位，如「次」「小时」「元」 */
  unit: { type: String, default: '' },
  /** 脚注：口径说明或辅助数据 */
  foot: { type: String, default: '' },
  /** 顶部色条颜色 */
  color: { type: String, default: '#3478d4' },
});
</script>

<style scoped>
.stat {
  position: relative;
  padding: 14px 16px 16px;
  background: var(--c-bg);
  border: 1px solid var(--c-line);
  border-radius: var(--r-md);
  overflow: hidden;
}

.stat__bar {
  position: absolute;
  inset: 0 0 auto 0;
  height: 3px;
  background: var(--stat-bar);
}

.stat__label {
  font-size: 13px;
  color: var(--c-text-2);
  line-height: 1.4;
}

.stat__value {
  margin-top: 6px;
  font-size: 26px;
  font-weight: 600;
  color: var(--text-title);
  line-height: 1.2;
  font-variant-numeric: tabular-nums;
}

.stat__unit {
  margin-left: 4px;
  font-size: 13px;
  font-weight: 400;
  color: var(--c-text-2);
}

.stat__foot {
  margin-top: 6px;
  font-size: 12px;
  color: var(--c-text-2);
  line-height: 1.4;
}

@media (max-width: 640px) {
  .stat__value {
    font-size: 22px;
  }
}
</style>
