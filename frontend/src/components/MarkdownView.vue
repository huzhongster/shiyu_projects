<template>
  <div
    class="md"
    :class="{ 'is-streaming': streaming }"
    v-html="html"
    @click="onClick"
  ></div>
</template>

<script setup>
/**
 * Markdown 富文本视图。
 *
 * 流式场景下 token 是几十毫秒一个，逐帧重排整篇答案会明显掉帧，
 * 所以这里按 `throttle` 毫秒合并渲染；流结束时（streaming=false）立即渲染一次，
 * 保证最终形态与后端的完整文本一致。
 *
 * 代码块的「复制」按钮由这里做**事件委派**：`v-html` 出来的按钮没有 Vue 事件，
 * 只能靠冒泡到根节点统一处理；按钮本身不携带内容，复制时从同级的
 * `<pre><code>` 取 `textContent`（拿到的就是未经二次转义的原始代码）。
 */
import { ref, watch, onBeforeUnmount } from 'vue';
import { renderMarkdown } from '@/utils/markdown';
import { t } from '@/i18n/translate';

const props = defineProps({
  text: { type: String, default: '' },
  streaming: { type: Boolean, default: false },
  throttle: { type: Number, default: 60 },
});

const html = ref(renderMarkdown(props.text));
let timer = null;
let lastAt = 0;
let copyTimer = null;

function flush() {
  if (timer) { clearTimeout(timer); timer = null; }
  lastAt = Date.now();
  const next = renderMarkdown(props.text);
  if (next !== html.value) html.value = next;
}

watch(
  () => props.text,
  () => {
    if (!props.streaming) { flush(); return; }
    const wait = props.throttle - (Date.now() - lastAt);
    if (wait <= 0) { flush(); return; }
    if (!timer) timer = setTimeout(flush, wait);
  },
);

// 流结束（或中途停止）时补一次立即渲染，避免最后几个 token 卡在节流窗口里
watch(
  () => props.streaming,
  (v) => { if (!v) flush(); },
);

/** 剪贴板 API 在非 https / 无权限时会失败，退回到 textarea + execCommand */
async function writeClipboard(text) {
  if (navigator.clipboard && window.isSecureContext) {
    try {
      await navigator.clipboard.writeText(text);
      return true;
    } catch {
      /* 落到下面的兜底 */
    }
  }
  try {
    const ta = document.createElement('textarea');
    ta.value = text;
    ta.setAttribute('readonly', '');
    ta.style.position = 'fixed';
    ta.style.top = '-1000px';
    document.body.appendChild(ta);
    ta.select();
    const ok = document.execCommand && document.execCommand('copy');
    document.body.removeChild(ta);
    return !!ok;
  } catch {
    return false;
  }
}

async function onCopyClick(btn) {
  const fig = btn.closest('.md-fig');
  const codeEl = fig && fig.querySelector('pre code');
  if (!codeEl) return;
  const ok = await writeClipboard(codeEl.textContent || '');
  if (!ok) return;
  btn.textContent = t('已复制');
  btn.classList.add('is-done');
  if (copyTimer) clearTimeout(copyTimer);
  copyTimer = setTimeout(() => {
    // 期间可能被重渲染换成了新节点，先确认节点还在文档里
    if (btn.isConnected) {
      btn.textContent = t('复制');
      btn.classList.remove('is-done');
    }
    copyTimer = null;
  }, 1400);
}

function onClick(event) {
  const target = event.target;
  if (!target || typeof target.closest !== 'function') return;
  const btn = target.closest('.md-copy');
  if (btn) void onCopyClick(btn);
}

onBeforeUnmount(() => {
  if (timer) clearTimeout(timer);
  if (copyTimer) clearTimeout(copyTimer);
});
</script>
