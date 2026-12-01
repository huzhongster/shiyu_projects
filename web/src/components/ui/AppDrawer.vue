<script setup lang="ts">
import { ref, toRef, useId } from 'vue'
import AppButton from './AppButton.vue'
import { useOverlay } from '@/composables/useOverlay'

const props = withDefaults(defineProps<{
  open: boolean
  title: string
  width?: 400 | 480 | 640 | 880 | 1040
  confirmText?: string
  cancelText?: string
  loading?: boolean
  closeOnOverlay?: boolean
  showFooter?: boolean
}>(), {
  width: 480,
  confirmText: '确定',
  cancelText: '取消',
  loading: false,
  closeOnOverlay: true,
  showFooter: false,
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
    <div v-if="open" class="app-drawer__overlay" @mousedown.self="onOverlay">
      <section ref="container" class="app-drawer" :style="{ width: `${width}px` }" role="dialog" aria-modal="true" :aria-labelledby="titleId">
        <header class="app-drawer__header">
          <h2 :id="titleId">{{ title }}</h2>
          <button class="app-drawer__close" type="button" aria-label="关闭抽屉" :disabled="loading" @click="close">×</button>
        </header>
        <div class="app-drawer__body"><slot /></div>
        <footer v-if="showFooter" class="app-drawer__footer">
          <slot name="footer">
            <AppButton :disabled="loading" @click="close">{{ cancelText }}</AppButton>
            <AppButton variant="primary" :loading="loading" @click="emit('confirm')">{{ confirmText }}</AppButton>
          </slot>
        </footer>
      </section>
    </div>
  </Teleport>
</template>

<style scoped>
.app-drawer__overlay {
  position: fixed;
  z-index: var(--z-drawer);
  inset: 0;
  background: var(--overlay);
}

.app-drawer {
  position: absolute;
  top: 0;
  right: 0;
  display: flex;
  flex-direction: column;
  max-width: 100%;
  height: 100%;
  border-left: 1px solid var(--line-strong);
  background: var(--surface);
  box-shadow: var(--shadow-drawer);
  animation: drawer-enter var(--dur-base) var(--ease-standard);
}

.app-drawer__header {
  display: flex;
  align-items: center;
  flex: 0 0 var(--modal-head-h);
  gap: var(--sp-4);
  padding: 0 var(--sp-6);
  border-bottom: 1px solid var(--line);
}

.app-drawer__header h2 {
  overflow: hidden;
  flex: 1;
  font-size: var(--fs-20);
  font-weight: 600;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.app-drawer__close {
  width: var(--ctl-h);
  height: var(--ctl-h);
  padding: 0;
  border: 0;
  color: var(--text-3);
  background: transparent;
  font-size: var(--fs-20);
}

.app-drawer__body {
  flex: 1;
  min-height: 0;
  padding: var(--sp-6);
  overflow-y: auto;
}

.app-drawer__footer {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  flex: 0 0 var(--modal-foot-h);
  gap: var(--sp-2);
  padding: 0 var(--sp-6);
  border-top: 1px solid var(--line);
}

@keyframes drawer-enter {
  from { transform: translateX(100%); }
}
</style>
