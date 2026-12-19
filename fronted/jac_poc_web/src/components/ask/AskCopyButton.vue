<template>
  <button
    type="button"
    class="ask-copy"
    :class="{ 'is-done': done }"
    :title="title"
    :aria-label="title"
    @click="copy"
  >
    <svg viewBox="0 0 16 16" width="13" height="13" aria-hidden="true">
      <rect x="5" y="5" width="8" height="9" rx="1.5" fill="none" stroke="currentColor" stroke-width="1.3" />
      <path d="M3.5 10.5H3a1 1 0 0 1-1-1V3a1 1 0 0 1 1-1h6a1 1 0 0 1 1 1v.5" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" />
    </svg>
    <span>{{ done ? t('已复制') : label || t('复制') }}</span>
  </button>
</template>

<script setup>
/**
 * 复制按钮（Markdown 原文）。
 *
 * `navigator.clipboard` 在非 HTTPS / 非 localhost 下不可用（POC 常跑在内网
 * http://ip:port 上），所以保留 `execCommand('copy')` 兜底，并如实反馈成功与失败
 * ——静默失败比没有按钮更糟。
 */
import { onBeforeUnmount, ref } from 'vue';

import { useLocale } from '@/i18n';

const props = defineProps({
  text: { type: String, default: '' },
  label: { type: String, default: '' },
  title: { type: String, default: '' },
});

const { t } = useLocale();
const done = ref(false);
const failed = ref(false);
let timer = null;

function fallbackCopy(value) {
  const el = document.createElement('textarea');
  el.value = value;
  el.setAttribute('readonly', '');
  el.style.position = 'fixed';
  el.style.opacity = '0';
  document.body.appendChild(el);
  el.select();
  let ok = false;
  try {
    ok = document.execCommand('copy');
  } catch {
    ok = false;
  }
  document.body.removeChild(el);
  return ok;
}

async function copy() {
  const value = String(props.text || '');
  if (!value) return;
  let ok = false;
  try {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      await navigator.clipboard.writeText(value);
      ok = true;
    }
  } catch {
    ok = false;
  }
  if (!ok) ok = fallbackCopy(value);
  failed.value = !ok;
  done.value = ok;
  if (timer) clearTimeout(timer);
  timer = setTimeout(() => {
    done.value = false;
    failed.value = false;
  }, 1600);
}

onBeforeUnmount(() => {
  if (timer) clearTimeout(timer);
});

defineExpose({ done, failed });
</script>

<style scoped>
.ask-copy {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  min-height: 24px;
  padding: 0 8px;
  border: 1px solid transparent;
  border-radius: var(--r-sm);
  background: transparent;
  color: var(--c-text-3);
  font: inherit;
  font-size: var(--fs-sm);
  cursor: pointer;
  transition: color 0.15s, border-color 0.15s, background 0.15s;
}
.ask-copy:hover {
  color: var(--c-primary);
  border-color: var(--c-primary-light);
  background: var(--c-primary-050);
}
.ask-copy.is-done {
  color: var(--c-success);
  border-color: var(--c-success);
  background: var(--c-success-bg);
}
</style>
