<script setup lang="ts">
/**
 * 布尔标记（是否默认、是否末道、是否关键工序…）。
 *
 * 关闭态默认**不渲染**——表格里一堆灰色「否」会把真正需要注意的行淹掉；
 * 需要明确显示「否」时传 `showOff`。
 */
import { computed } from 'vue'

const props = withDefaults(
  defineProps<{
    on: boolean
    onLabel?: string
    offLabel?: string
    /** 为 true 时关闭态也渲染（灰色弱化） */
    showOff?: boolean
  }>(),
  { onLabel: '是', offLabel: '否', showOff: false },
)

const visible = computed(() => props.on || props.showOff)
</script>

<template>
  <span v-if="visible" class="bas-flag" :class="on ? '' : 'bas-flag--muted'">
    {{ on ? onLabel : offLabel }}
  </span>
</template>
