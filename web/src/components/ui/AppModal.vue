<script setup lang="ts">
import { ref, toRef, useId } from 'vue'
import AppButton from './AppButton.vue'
import { useOverlay } from '@/composables/useOverlay'

const props = withDefaults(defineProps<{
  open: boolean
  title: string
  width?: 480 | 560 | 720 | 960
  confirmText?: string
  cancelText?: string
  confirmVariant?: 'primary' | 'danger'
  loading?: boolean
  closeOnOverlay?: boolean
  showFooter?: boolean
}>(), {
  width: 480,
  confirmText: '确定',
  cancelText: '取消',
  confirmVariant: 'primary',
  loading: false,
  closeOnOverlay: false,
  showFooter: true,
})

const emit = defineEmits<{
  close: []
  confirm: []
}>()

const container = ref<HTMLElement>()
const titleId = useId()

function close(): void {
  if (!props.loading) emit('close')
}

function onOverlay(): void {
  if (props.closeOnOverlay) close()
}

useOverlay(toRef(props, 'open'), container, close)
</script>

<template>
  <Teleport to="body">
    <div v-if="open" class="app-modal__overlay" @mousedown.self="onOverlay">
      <section
        ref="container"
        class="app-modal"
        :style="{ width: `${width}px` }"
        role="dialog"
        aria-modal="true"
        :aria-labelledby="titleId"
      >
        <header class="app-modal__header">
          <h2 :id="titleId" class="app-modal__title">{{ title }}</h2>
          <button class="app-modal__close" type="button" aria-label="关闭弹窗" :disabled="loading" @click="close">×</button>
        </header>
        <div class="app-modal__body"><slot /></div>
        <footer v-if="showFooter" class="app-modal__footer">
          <slot name="footer">
            <AppButton :disabled="loading" @click="close">{{ cancelText }}</AppButton>
            <AppButton :variant="confirmVariant" :loading="loading" data-testid="modal-confirm-ok" @click="emit('confirm')">{{ confirmText }}</AppButton>
          </slot>
        </footer>
      </section>
    </div>
  </Teleport>
</template>

<style scoped>
.app-modal__overlay {
  position: fixed;
  z-index: var(--z-modal);
  inset: 0;
  display: grid;
  place-items: center;
  padding: var(--sp-8) var(--sp-5);
  background: var(--overlay);
  animation: modal-fade var(--dur-base) var(--ease-standard);
}

.app-modal {
  display: flex;
  flex-direction: column;
  max-width: 100%;
  max-height: calc(100vh - 80px);
  overflow: hidden;
  border: 1px solid var(--elevation-border);
  border-radius: var(--r-sm);
  background: var(--surface);
  box-shadow: var(--shadow-3);
  animation: modal-enter var(--dur-base) var(--ease-standard);
}

.app-modal__header {
  display: flex;
  align-items: center;
  flex: 0 0 var(--modal-head-h);
  gap: var(--sp-4);
  padding: 0 var(--sp-6);
  border-bottom: 1px solid var(--line);
}

.app-modal__title {
  overflow: hidden;
  flex: 1;
  font-size: var(--fs-20);
  font-weight: 600;
  line-height: 28px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.app-modal__close {
  width: var(--ctl-h);
  height: var(--ctl-h);
  padding: 0;
  border: 0;
  color: var(--text-3);
  background: transparent;
  font-size: var(--fs-20);
}

.app-modal__close:hover {
  color: var(--text-1);
}

.app-modal__body {
  min-height: 0;
  padding: var(--sp-6);
  overflow-y: auto;
}

.app-modal__footer {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  flex: 0 0 var(--modal-foot-h);
  gap: var(--sp-2);
  padding: 0 var(--sp-6);
  border-top: 1px solid var(--line);
}

@keyframes modal-fade {
  from { opacity: 0; }
}

@keyframes modal-enter {
  from { opacity: 0; transform: scale(0.98); }
}
</style>
