<script setup lang="ts">
/** 进度条：`percent` 传 0-100 的数值，超 100 按 100 展示。 */
import { computed } from 'vue'

const props = withDefaults(defineProps<{
  percent: number
  done?: boolean
  warn?: boolean
  showText?: boolean
}>(), {
  done: false,
  warn: false,
  showText: true,
})

const width = computed(() => `${Math.max(0, Math.min(100, Math.round(props.percent)))}%`)
const tone = computed(() => (props.done ? 'wo-progress__bar--done' : props.warn ? 'wo-progress__bar--warn' : ''))
</script>

<template>
  <div class="wo-progress">
    <div class="wo-progress__track">
      <div class="wo-progress__bar" :class="tone" :style="{ width }" />
    </div>
    <span v-if="showText" class="wo-progress__text num">{{ Math.round(percent) }}%</span>
  </div>
</template>
