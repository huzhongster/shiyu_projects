<script setup lang="ts">
/**
 * BAS 页面顶部指标条。
 *
 * `card` 形态复用 CFG 的 `cfg-stats / cfg-stat` 骨架（已有卡片阴影与栅格），
 * 只补 `bas-stat--warn / --danger` 两个语气色；`strip` 形态是本模块新增的
 * 单行紧凑条，专给「左列表 + 右详情」的双栏页用。
 */
import { computed } from 'vue'

import CfgIcon from '@/modules/cfg/components/CfgIcon.vue'

import type { BasStatItem, BasStatVariant } from '../types'

const props = withDefaults(
  defineProps<{
    items: BasStatItem[]
    variant?: BasStatVariant
    loading?: boolean
  }>(),
  { variant: 'card', loading: false },
)

const visible = computed(() => props.items.filter((item) => Boolean(item.key)))

function toneClass(tone: BasStatItem['tone']): string {
  return !tone || tone === 'default' ? '' : `bas-tone--${tone}`
}
</script>

<template>
  <div v-if="variant === 'strip'" class="bas-strip">
    <div v-for="item in visible" :key="item.key" class="bas-strip__cell">
      <span class="bas-strip__label">
        <CfgIcon v-if="item.icon" :name="item.icon" :size="13" />
        {{ item.label }}
      </span>
      <span class="bas-strip__value" :class="toneClass(item.tone)">
        {{ loading ? '—' : item.value }}<small v-if="item.unit">{{ item.unit }}</small>
      </span>
    </div>
  </div>

  <div v-else class="cfg-stats bas-stats">
    <div
      v-for="item in visible"
      :key="item.key"
      class="cfg-stat"
      :class="!item.tone || item.tone === 'default' ? '' : `bas-stat--${item.tone}`"
    >
      <span class="cfg-stat__head">
        <span class="cfg-stat__icon"><CfgIcon :name="item.icon ?? 'grid'" :size="15" /></span>
        <span class="cfg-stat__label">{{ item.label }}</span>
      </span>
      <span class="cfg-stat__value">
        {{ loading ? '—' : item.value }}<small v-if="item.unit">{{ item.unit }}</small>
      </span>
    </div>
  </div>
</template>
