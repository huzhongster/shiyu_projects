<template>
  <div class="md" v-html="html"></div>
</template>

<script setup>
/**
 * Markdown 富文本视图。
 *
 * 流式场景下 token 是几十毫秒一个，逐帧重排整篇答案会明显掉帧，
 * 所以这里按 `throttle` 毫秒合并渲染；流结束时（streaming=false）立即渲染一次，
 * 保证最终形态与后端的完整文本一致。
 */
import { ref, watch, onBeforeUnmount } from 'vue';
import { renderMarkdown } from '@/utils/markdown';

const props = defineProps({
  text: { type: String, default: '' },
  streaming: { type: Boolean, default: false },
  throttle: { type: Number, default: 60 },
});

const html = ref(renderMarkdown(props.text));
let timer = null;
let lastAt = 0;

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

onBeforeUnmount(() => { if (timer) clearTimeout(timer); });
</script>
