<template>
  <Teleport to="body">
    <div v-if="open" class="modal-mask" @click.self="close">
      <div
        ref="panel"
        class="modal"
        role="dialog"
        aria-modal="true"
        :aria-label="title"
        tabindex="-1"
        @keydown="onKeydown"
      >
        <header class="modal-head">
          <h3>{{ title }}</h3>
          <button class="modal-close" type="button" :aria-label="t('common.close')" @click="close">×</button>
        </header>
        <div class="modal-body" :class="bodyClass">
          <slot />
        </div>
        <footer v-if="$slots.footer" class="modal-foot">
          <slot name="footer" />
        </footer>
      </div>
    </div>
  </Teleport>
</template>

<script setup>
import { nextTick, onBeforeUnmount, ref, watch } from 'vue';
import { useLocale } from '@/i18n';

const props = defineProps({
  open: { type: Boolean, default: false },
  title: { type: String, default: '' },
  bodyClass: { type: String, default: '' },
});
const emit = defineEmits(['close']);
const { t } = useLocale();
const panel = ref(null);
let previousFocus = null;

function close() {
  emit('close');
}

function focusables() {
  if (!panel.value) return [];
  return Array.from(panel.value.querySelectorAll(
    'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])',
  )).filter((el) => el.getClientRects().length > 0);
}

function onKeydown(event) {
  if (event.key === 'Escape') {
    event.preventDefault();
    close();
    return;
  }
  if (event.key !== 'Tab') return;
  const nodes = focusables();
  if (!nodes.length) {
    event.preventDefault();
    panel.value?.focus();
    return;
  }
  const first = nodes[0];
  const last = nodes[nodes.length - 1];
  if (event.shiftKey && document.activeElement === first) {
    event.preventDefault();
    last.focus();
  } else if (!event.shiftKey && document.activeElement === last) {
    event.preventDefault();
    first.focus();
  }
}

watch(() => props.open, async (open) => {
  if (open) {
    previousFocus = document.activeElement;
    await nextTick();
    const nodes = focusables();
    (nodes[0] || panel.value)?.focus();
  } else if (previousFocus && typeof previousFocus.focus === 'function') {
    previousFocus.focus();
    previousFocus = null;
  }
});

onBeforeUnmount(() => {
  if (previousFocus && typeof previousFocus.focus === 'function') previousFocus.focus();
});
</script>
