<script setup lang="ts">
/**
 * 巡检告警等级标签。
 *
 * 红灯 / 判异都用高对比红色：红灯更深，判异略亮，预警保留琥珀色。
 * 不使用 `el-tag` 的默认 plain 样式，因为浅色描边在台账里不够醒目。
 */
import { computed } from 'vue'

const props = defineProps<{
  level: string
}>()

const variant = computed(() => {
  if (props.level === '红灯') return 'red'
  if (props.level === '判异') return 'abnormal'
  return 'warning'
})
</script>

<template>
  <el-tag
    size="small"
    effect="dark"
    class="ins-level-tag"
    :class="`ins-level-tag--${variant}`"
    :type="variant === 'warning' ? 'warning' : 'danger'"
  >
    {{ level || '—' }}
  </el-tag>
</template>

<style scoped lang="scss">
.ins-level-tag {
  border: 1px solid transparent;
  font-weight: 700;
  letter-spacing: 0.02em;
}

.ins-level-tag--red {
  background: #c62828 !important;
  border-color: #b71c1c !important;
  color: #fff !important;
  box-shadow: 0 1px 6px rgb(198 40 40 / 28%);
}

.ins-level-tag--abnormal {
  background: #d92d20 !important;
  border-color: #b42318 !important;
  color: #fff !important;
  box-shadow: 0 1px 6px rgb(217 45 32 / 24%);
}

.ins-level-tag--warning {
  background: #b45309 !important;
  border-color: #92400e !important;
  color: #fff !important;
}
</style>
