<template>
  <div class="ask-user">
    <div class="ask-user__bubble">
      <div v-if="msg.text" class="ask-user__text">{{ msg.text }}</div>
      <div v-if="files.length" class="ask-user__files">
        <button
          v-for="f in files"
          :key="f.id || f.name"
          type="button"
          class="ask-user__file"
          :class="[f.kind === 'image' ? 'is-image' : '', f.status === 'failed' || f.status === 'parse_failed' ? 'is-parse-failed' : '']"
          :title="f.name"
          @click="open(f)"
        >
          <img v-if="f.kind === 'image' && thumbOf(f)" class="ask-user__thumb" :src="thumbOf(f)" :alt="f.name" />
          <span v-else class="ask-user__icon" aria-hidden="true">{{ iconOf(f.kind) }}</span>
          <span class="ask-user__file-body">
            <span class="ask-user__file-name">{{ f.name }}</span>
            <span class="ask-user__file-meta">
              {{ f.status === 'failed' || f.status === 'parse_failed' ? t('解析失败') : formatBytes(f.bytes) }}
            </span>
          </span>
        </button>
      </div>
    </div>
    <div v-if="msg.ts" class="ask-user__ts">{{ shortTime(msg.ts) }}</div>
  </div>
</template>

<script setup>
/**
 * 用户气泡：右对齐，正文 + 附件 chip。
 *
 * 附件点开的行为按类型分流：图片内联预览（新窗口），文档直接下载——
 * 用户在大屏前最常做的是「把刚传的那张图再看一眼」和「把表格下载下来核对」。
 */
import { computed, watch } from 'vue';

import { fetchAttachmentBlob } from '@/api';
import { useAuthedMedia } from '@/composables/useAuthedMedia';
import { formatBytes, kindIcon } from '@/utils/attachment';
import { useLocale } from '@/i18n';

const props = defineProps({
  msg: { type: Object, required: true },
});

const { t } = useLocale();
const media = useAuthedMedia();

const files = computed(() => (Array.isArray(props.msg.files) ? props.msg.files : []));

const iconOf = (kind) => kindIcon(kind);

function thumbOf(f) {
  return f && f.id ? media.url(`att-${f.id}`) : '';
}

watch(files, (rows) => {
  for (const f of rows || []) {
    if (f.kind === 'image' && f.id) {
      media.load(`att-${f.id}`, () => fetchAttachmentBlob(f.id, 0));
    }
  }
}, { immediate: true });

async function open(f) {
  if (!f.id) return;
  const isImage = f.kind === 'image';
  const preview = isImage ? window.open('', '_blank') : null;
  try {
    const blob = await fetchAttachmentBlob(f.id, isImage ? 0 : 1);
    const url = URL.createObjectURL(blob);
    if (preview) {
      preview.location = url;
      setTimeout(() => URL.revokeObjectURL(url), 60000);
    } else {
      const a = document.createElement('a');
      a.href = url;
      a.download = f.name || 'attachment';
      a.rel = 'noopener';
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 4000);
    }
  } catch (e) {
    if (preview) preview.close();
    window.alert((e && e.message) || String(e));
  }
}

/** `2026-11-12 08:41:22` → `08:41`；无法解析就原样返回 */
function shortTime(ts) {
  const text = String(ts || '');
  const m = text.match(/(\d{2}:\d{2})/);
  return m ? m[1] : text;
}
</script>

<style scoped>
.ask-user {
  display: flex;
  flex-direction: column;
  align-items: flex-end;
  gap: 4px;
}
.ask-user__bubble {
  max-width: min(680px, 86%);
  padding: 10px 14px;
  border-radius: var(--r-lg) var(--r-sm) var(--r-lg) var(--r-lg);
  background: var(--c-bg-fill);
}
.ask-user__text {
  font-size: var(--fs-body);
  line-height: 1.7;
  color: var(--c-text-1);
  white-space: pre-wrap;
  word-break: break-word;
}
.ask-user__files {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 8px;
}
.ask-user__file {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  max-width: 240px;
  padding: 5px 10px 5px 6px;
  border: 1px solid var(--c-line-strong);
  border-radius: var(--r-md);
  background: var(--c-bg);
  font: inherit;
  text-align: left;
  cursor: pointer;
}
.ask-user__file:hover {
  border-color: var(--c-primary-light);
  background: var(--c-primary-050);
}
.ask-user__file.is-image {
  padding: 4px;
}
.ask-user__file.is-parse-failed {
  border-color: var(--c-danger);
  color: var(--c-danger);
}
.ask-user__thumb {
  width: 40px;
  height: 40px;
  border-radius: var(--r-sm);
  object-fit: cover;
}
.ask-user__icon {
  font-size: var(--fs-md);
}
.ask-user__file-body {
  display: flex;
  flex-direction: column;
  min-width: 0;
}
.ask-user__file-name {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: var(--fs-sm);
  color: var(--c-text-1);
}
.ask-user__file-meta {
  font-family: var(--font-num);
  font-size: var(--fs-xs);
  color: var(--c-text-3);
}
.ask-user__file.is-parse-failed .ask-user__file-meta {
  color: var(--c-danger);
}
.ask-user__ts {
  font-family: var(--font-num);
  font-size: var(--fs-xs);
  color: var(--c-text-3);
}
</style>
