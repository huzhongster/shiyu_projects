<script setup lang="ts">
import { onBeforeUnmount, onMounted } from 'vue'
import type { ToastMessage } from '@/app/store'

const props = defineProps<{
  message: ToastMessage
}>()

const emit = defineEmits<{
  close: [id: number]
}>()

let timer: number | undefined

onMounted(() => {
  if (props.message.duration > 0) {
    timer = window.setTimeout(() => emit('close', props.message.id), props.message.duration)
  }
})

onBeforeUnmount(() => {
  if (timer !== undefined) window.clearTimeout(timer)
})
</script>

<template>
  <div
    class="app-toast"
    :class="`app-toast--${message.tone}`"
    :role="message.tone === 'error' ? 'alert' : 'status'"
    :aria-live="message.tone === 'error' ? 'assertive' : 'polite'"
    data-testid="toast"
  >
    <span class="app-toast__icon" aria-hidden="true">{{ message.tone === 'success' ? '✓' : message.tone === 'error' ? '×' : message.tone === 'warning' ? '!' : 'i' }}</span>
    <span class="app-toast__text" data-testid="toast-text">{{ message.text }}</span>
    <button class="app-toast__close" type="button" aria-label="关闭提示" @click="emit('close', message.id)">×</button>
  </div>
</template>

<style scoped>
.app-toast {
  display: flex;
  align-items: flex-start;
  gap: var(--sp-2);
  width: max-content;
  max-width: 480px;
  padding: var(--sp-3) var(--sp-4);
  border: 1px solid var(--elevation-border);
  border-left: 3px solid var(--info);
  border-radius: var(--r-xs);
  color: var(--text-1);
  background: var(--surface);
  box-shadow: var(--shadow-2);
  font-size: var(--fs-13);
  pointer-events: auto;
}

.app-toast--success { border-left-color: var(--success); }
.app-toast--error { border-left-color: var(--danger); }
.app-toast--warning { border-left-color: var(--warn); }

.app-toast__icon {
  display: grid;
  place-items: center;
  flex: 0 0 var(--icon-sm);
  height: var(--lh-tight);
  color: var(--info);
  font-weight: 600;
}

.app-toast--success .app-toast__icon { color: var(--success); }
.app-toast--error .app-toast__icon { color: var(--danger); }
.app-toast--warning .app-toast__icon { color: var(--warn); }

.app-toast__text {
  display: -webkit-box;
  overflow: hidden;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 2;
}

.app-toast__close {
  width: var(--sp-5);
  height: var(--sp-5);
  padding: 0;
  border: 0;
  color: var(--text-3);
  background: transparent;
  line-height: var(--lh-tight);
}
</style>
