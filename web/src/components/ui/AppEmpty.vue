<script setup lang="ts">
import { computed } from 'vue'
import AppButton from './AppButton.vue'

const props = withDefaults(defineProps<{
  type?: 'default' | 'filtered' | 'forbidden' | 'error'
  title?: string
  description?: string
  actionLabel?: string
}>(), {
  type: 'default',
  title: undefined,
  description: undefined,
  actionLabel: undefined,
})

const emit = defineEmits<{
  action: []
}>()

const defaults = {
  default: { title: '暂无数据', description: '', actionLabel: '' },
  filtered: { title: '没有符合条件的数据', description: '试试减少筛选条件，或清空后重试', actionLabel: '清空筛选' },
  forbidden: { title: '暂无查看权限，请联系管理员', description: '', actionLabel: '' },
  error: { title: '加载失败', description: '请检查网络后重试', actionLabel: '重新加载' },
} as const

const content = computed(() => ({
  title: props.title ?? defaults[props.type].title,
  description: props.description ?? defaults[props.type].description,
  actionLabel: props.actionLabel ?? defaults[props.type].actionLabel,
}))
</script>

<template>
  <div class="app-empty" :class="`app-empty--${type}`" data-testid="empty-state" role="status">
    <svg v-if="type !== 'forbidden'" class="app-empty__illustration" viewBox="0 0 96 72" fill="none" stroke="currentColor" stroke-width="1.5" aria-hidden="true">
      <path v-if="type === 'error'" d="M33 29v14m30-14v14M28 43h10m20 0h10M38 35h20M48 43v17M38 60h20" stroke-linecap="round" />
      <path v-else-if="type === 'filtered'" d="M39 46a16 16 0 1 0 0-32 16 16 0 0 0 0 32Zm12-4 17 17M32 30h14M39 23v14" stroke-linecap="round" stroke-linejoin="round" />
      <path v-else d="M20 27 48 14l28 13-28 13-28-13Zm0 0v27l28 13 28-13V27M48 40v27M34 21l28 13" stroke-linecap="round" stroke-linejoin="round" />
    </svg>
    <p class="app-empty__title">{{ content.title }}</p>
    <p v-if="content.description" class="app-empty__description">{{ content.description }}</p>
    <AppButton v-if="content.actionLabel" class="app-empty__action" :variant="type === 'filtered' ? 'text' : 'secondary'" @click="emit('action')">
      {{ content.actionLabel }}
    </AppButton>
    <slot />
  </div>
</template>

<style scoped>
.app-empty {
  display: flex;
  align-items: center;
  flex-direction: column;
  width: 240px;
  max-width: 100%;
  padding: var(--sp-8) 0;
  margin: 0 auto;
  color: var(--text-3);
  text-align: center;
}

.app-empty__illustration {
  width: 96px;
  height: 72px;
  margin-bottom: var(--sp-4);
  color: var(--border-control);
}

.app-empty__title {
  color: var(--text-3);
  font-size: var(--fs-13);
}

.app-empty__description {
  margin-top: var(--sp-2);
  color: var(--text-3);
  font-size: var(--fs-12);
}

.app-empty__action {
  margin-top: var(--sp-2);
}

.app-empty--forbidden {
  justify-content: center;
  min-height: 240px;
}
</style>
