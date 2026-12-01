<script setup lang="ts">
/** 空态 / 提示占位：列表选空、详情无数据、子表未加行时统一用它。 */
import CfgIcon from '@/modules/cfg/components/CfgIcon.vue'
import type { CfgIconName } from '@/modules/cfg/components/icons'

withDefaults(
  defineProps<{
    title: string
    hint?: string
    icon?: CfgIconName
    /** 紧凑模式（放在窄栏或子表里时用） */
    compact?: boolean
  }>(),
  { hint: '', icon: 'inbox', compact: false },
)
</script>

<template>
  <div class="bas-empty" :class="compact ? 'bas-empty--compact' : ''">
    <span class="bas-empty__icon"><CfgIcon :name="icon" :size="compact ? 18 : 26" /></span>
    <p class="bas-empty__title">{{ title }}</p>
    <p v-if="hint" class="bas-empty__hint">{{ hint }}</p>
    <slot />
  </div>
</template>
