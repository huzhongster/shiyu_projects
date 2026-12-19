<template>
  <div
    class="ask-composer"
    :class="{ 'is-drag': dragging, 'is-sending': sending }"
    @dragover.prevent="onDragOver"
    @dragleave="onDragLeave"
    @drop.prevent="onDrop"
  >
    <!-- 附件 chips：上传中显示进度，失败显示原因并可移除 -->
    <div v-if="pending.length" class="ask-composer__files">
      <div
        v-for="f in pending"
        :key="f.key"
        class="ask-chip"
        :class="[`is-${f.status}`, f.kind === 'image' ? 'is-image' : '']"
        :title="f.error || f.name"
      >
        <img v-if="f.kind === 'image' && f.thumb" class="ask-chip__thumb" :src="f.thumb" :alt="f.name" />
        <span v-else class="ask-chip__icon" aria-hidden="true">{{ kindIcon(f.kind) }}</span>
        <span class="ask-chip__name">{{ f.name }}</span>
        <span class="ask-chip__meta">
          <template v-if="f.status === 'uploading'">{{ t('解析中 {n}%', { n: Math.round((f.progress || 0) * 100) }) }}</template>
          <template v-else-if="f.status === 'failed'">{{ f.error || t('上传失败') }}</template>
          <template v-else>{{ formatBytes(f.bytes) }}</template>
        </span>
        <button
          type="button"
          class="ask-chip__x"
          :aria-label="t('移除附件')"
          :title="t('移除附件')"
          @click="removeFile(f)"
        >
          ×
        </button>
      </div>
    </div>

    <textarea
      ref="areaEl"
      v-model="text"
      class="ask-composer__input"
      :rows="rows"
      :placeholder="placeholder || t('输入问题，回车发送；可拖入图片 / Word / Excel / PDF 作为附件')"
      :disabled="disabled"
      @keydown="onKeydown"
      @paste="onPaste"
      @input="grow"
    ></textarea>

    <div class="ask-composer__bar">
      <div class="ask-composer__left">
        <button
          type="button"
          class="ask-composer__icon-btn"
          :disabled="disabled || sending || uploading"
          :title="t('添加附件')"
          :aria-label="t('添加附件')"
          @click="pickFiles"
        >
          <svg viewBox="0 0 16 16" width="16" height="16" aria-hidden="true">
            <path
              d="M10.6 4.4 5.9 9.1a1.6 1.6 0 0 0 2.3 2.3l4.9-4.9a3 3 0 0 0-4.3-4.3L3.3 7.7a4.4 4.4 0 0 0 6.2 6.2l4.2-4.2"
              fill="none"
              stroke="currentColor"
              stroke-width="1.4"
              stroke-linecap="round"
            />
          </svg>
        </button>
        <input
          ref="fileEl"
          class="ask-composer__file-input"
          type="file"
          multiple
          :accept="ACCEPT"
          @change="onPick"
        />
        <span v-if="hint" class="ask-composer__hint">{{ hint }}</span>
      </div>

      <button
        v-if="sending"
        type="button"
        class="ask-composer__send is-stop"
        :title="t('停止生成')"
        :aria-label="t('停止生成')"
        @click="emit('stop')"
      >
        <span class="ask-composer__stop-icon" aria-hidden="true"></span>
        {{ t('停止') }}
      </button>
      <button
        v-else
        type="button"
        class="ask-composer__send"
        :disabled="!canSend"
        :title="t('发送')"
        @click="submit"
      >
        {{ t('发送') }}
        <svg viewBox="0 0 16 16" width="14" height="14" aria-hidden="true">
          <path d="M2 8h11M9 4l4 4-4 4" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" />
        </svg>
      </button>
    </div>

    <div v-if="rejects.length" class="ask-composer__rejects">
      <span v-for="(r, i) in rejects" :key="i" class="ask-composer__reject">{{ r }}</span>
    </div>

    <div v-if="dragging" class="ask-composer__drop">{{ t('松开即可上传附件') }}</div>
  </div>
</template>

<script setup>
/**
 * 输入区：自增高输入框 + 附件（选完即传）+ 发送 / 停止。
 *
 * 三个关键取舍：
 * 1. **选完就上传**：xlsx/pdf 解析 + 视觉模型识别要几秒，等点「发送」再传会让
 *    用户以为卡住；先传先解析，发送时只带 `attachmentId`，体感是即时的。
 * 2. **失败的 chip 不占配额**：否则传失败三次就再也选不了文件。
 * 3. **回车发送但跳过输入法组合态**：中文用户敲拼音时按回车是选词，不是发送
 *    （`composing` / `isComposing` / `keyCode 229` 三重判断）。
 */
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue';

import { deleteAttachment, uploadAttachments } from '@/api';
import {
  ACCEPT,
  DEFAULT_LIMITS,
  formatBytes,
  kindIcon,
  validateFiles,
} from '@/utils/attachment';
import { useLocale } from '@/i18n';

const props = defineProps({
  disabled: { type: Boolean, default: false },
  sending: { type: Boolean, default: false },
  threadId: { type: String, default: '' },
  placeholder: { type: String, default: '' },
  /** 「点问题只填不发送」：父组件传 `{text, id}`，id 变化才会重新填充 */
  preset: { type: Object, default: null },
});
const emit = defineEmits(['send', 'stop']);

const { t } = useLocale();

const LINE = 20;
const MAX_H = 100; // 5 行，超过后内部滚动

const areaEl = ref(null);
const fileEl = ref(null);
const text = ref('');
const rows = ref(1);
const dragging = ref(false);
const pending = ref([]); // [{key,file,name,kind,bytes,thumb,status,progress,id,error,dto}]
const rejects = ref([]); // 本地被拒的原因（不进 chips，避免和上传失败混淆）
const limits = ref({ ...DEFAULT_LIMITS });
let keySeq = 0;

const uploading = computed(() => pending.value.some((p) => p.status === 'uploading'));
/** 失败 / 被拒的 chip 不占配额 */
const activeCount = computed(() => pending.value.filter((p) => p.status !== 'failed').length);
const readyFiles = computed(() => pending.value.filter((p) => p.status === 'ready' && p.id));
const canSend = computed(
  () => !props.disabled && !props.sending && !uploading.value && (!!text.value.trim() || readyFiles.value.length > 0),
);

const hint = computed(() => {
  if (props.sending) return t('生成中，可点「停止」或按 Esc 中断…');
  if (uploading.value) return t('附件解析中，稍候即可发送…');
  if (readyFiles.value.length) return t('可直接发送，或补充一句问题…');
  return t('支持图片 / Word / Excel / PDF / 文本，单次最多 {n} 个', { n: limits.value.maxFiles });
});

/* ---------- 自增高 ---------- */
function grow() {
  const el = areaEl.value;
  if (!el) return;
  el.style.height = 'auto';
  const next = Math.min(Math.max(el.scrollHeight, LINE), MAX_H);
  el.style.height = `${next}px`;
  rows.value = Math.max(1, Math.round(next / LINE));
}

function focus() {
  const el = areaEl.value;
  if (!el) return;
  el.focus();
  const len = el.value.length;
  try {
    el.setSelectionRange(len, len);
  } catch {
    /* 部分浏览器在 disabled 时不允许 */
  }
}

watch(
  () => props.preset,
  (p) => {
    if (!p || !p.text) return;
    text.value = String(p.text);
    nextTick(() => {
      grow();
      focus();
    });
  },
);

/* ---------- 附件选择 / 拖放 / 粘贴 ---------- */
function pickFiles() {
  if (props.disabled || props.sending || uploading.value) return;
  if (fileEl.value) fileEl.value.click();
}

function onPick(e) {
  const files = e.target && e.target.files;
  enqueue(files);
  if (e.target) e.target.value = ''; // 允许重复选同一个文件
}

function onDragOver() {
  if (props.disabled || props.sending) return;
  dragging.value = true;
}

function onDragLeave(e) {
  // 只有真的离开容器才算（子元素间的移动也会触发 dragleave）
  if (e.currentTarget === e.target) dragging.value = false;
}

function onDrop(e) {
  dragging.value = false;
  if (props.disabled || props.sending) return;
  const files = e.dataTransfer && e.dataTransfer.files;
  enqueue(files);
}

function onPaste(e) {
  const items = (e.clipboardData && e.clipboardData.files) || [];
  if (!items.length) return;
  e.preventDefault();
  enqueue(items);
}

function makeChip(file) {
  keySeq += 1;
  const image = /^image\//.test(String(file.type || ''));
  return {
    key: `f${keySeq}`,
    file,
    name: file.name,
    kind: image ? 'image' : 'document',
    bytes: Number(file.size) || 0,
    thumb: image && typeof URL !== 'undefined' ? URL.createObjectURL(file) : '',
    status: 'queued',
    progress: 0,
    id: '',
    error: '',
    dto: null,
  };
}

function enqueue(fileList) {
  const list = Array.from(fileList || []);
  if (!list.length) return;
  rejects.value = [];
  const existing = pending.value.filter((p) => p.status !== 'failed').map((p) => ({ name: p.name }));
  const { ok, rejected } = validateFiles(list, { existing, ...limits.value });
  rejects.value = rejected.map((r) => `${r.name}：${r.reason}`);
  if (!ok.length) return;
  for (const file of ok) pending.value.push(makeChip(file));
  upload();
}

/** 把队列里的文件一次性提交上传（后端部分成功语义：拿 rejected[] 逐个提示） */
async function upload() {
  const queue = pending.value.filter((p) => p.status === 'queued');
  if (!queue.length) return;
  // 必须传 reactive 代理对象，否则改了 status 视图不更新
  queue.forEach((p) => {
    p.status = 'uploading';
    p.progress = 0;
  });

  const fd = new FormData();
  queue.forEach((p) => fd.append('files', p.file, p.name));
  if (props.threadId) fd.append('thread_id', props.threadId);

  try {
    const data = await uploadAttachments(fd, {
      onProgress: (ratio) => queue.forEach((p) => { p.progress = ratio; }),
    });
    const items = (data && (data.items || data.accepted_items)) || [];
    const rejected = (data && data.rejected) || [];
    if (data && data.limits) limits.value = { ...limits.value, ...data.limits };

    const claimed = new Set();
    const claim = (name) => {
      const hit = queue.find((p) => !claimed.has(p.key) && p.name === name);
      if (hit) {
        claimed.add(hit.key);
        return hit;
      }
      return null;
    };

    for (const item of items) {
      const hit = claim(item.name) || queue.find((p) => !claimed.has(p.key));
      if (!hit) continue;
      claimed.add(hit.key);
      hit.dto = item;
      hit.id = item.attachmentId || item.id || '';
      if (item.kind) hit.kind = item.kind;
      if (item.bytes) hit.bytes = item.bytes;
      hit.status = hit.id ? 'ready' : 'failed';
      hit.error = hit.id ? '' : t('上传失败');
    }
    for (const r of rejected) {
      const hit = claim(r.name) || queue.find((p) => !claimed.has(p.key));
      if (!hit) continue;
      claimed.add(hit.key);
      hit.status = 'failed';
      hit.error = r.reason || t('上传失败');
    }
    for (const p of queue) {
      if (claimed.has(p.key)) continue;
      p.status = 'failed';
      p.error = t('上传失败');
    }
  } catch (e) {
    queue.forEach((p) => {
      p.status = 'failed';
      p.error = (e && e.message) || t('上传失败');
    });
  }
}

function removeFile(chip) {
  releaseThumb(chip);
  pending.value = pending.value.filter((p) => p.key !== chip.key);
  if (chip.id) deleteAttachment(chip.id).catch(() => {});
}

function releaseThumb(chip) {
  if (chip && chip.thumb) {
    try {
      URL.revokeObjectURL(chip.thumb);
    } catch {
      /* 已释放 */
    }
    chip.thumb = '';
  }
}

/* ---------- 提交 ---------- */
function submit() {
  if (!canSend.value) return;
  const value = text.value.trim();
  const question = value || t('请分析我上传的附件');
  const files = readyFiles.value.map((p) => ({
    id: p.id,
    name: p.name,
    kind: p.kind,
    bytes: p.bytes,
    status: 'ready',
  }));
  emit('send', question, { attachments: files.map((f) => f.id), files });

  text.value = '';
  pending.value.forEach(releaseThumb);
  pending.value = [];
  rejects.value = [];
  nextTick(grow);
}

function onKeydown(e) {
  if (e.key !== 'Enter') return;
  if (e.shiftKey || e.ctrlKey || e.metaKey || e.altKey) return; // 换行 / 快捷键
  if (e.isComposing || e.keyCode === 229) return; // 输入法选词
  e.preventDefault();
  submit();
}

onBeforeUnmount(() => {
  pending.value.forEach(releaseThumb);
});

defineExpose({ focus, grow });
</script>

<style scoped>
.ask-composer {
  position: relative;
  border: 1px solid var(--c-line-strong);
  border-radius: var(--r-lg);
  background: var(--c-bg);
  box-shadow: 0 2px 10px rgba(17, 17, 17, 0.04);
  transition: border-color 0.15s, box-shadow 0.15s;
}
.ask-composer:focus-within {
  border-color: var(--c-primary);
  box-shadow: 0 0 0 3px var(--c-primary-050);
}
.ask-composer.is-drag {
  border-color: var(--c-primary);
  border-style: dashed;
}

/* ---------- 附件 chips ---------- */
.ask-composer__files {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  padding: 10px 12px 0;
}
.ask-chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  max-width: 260px;
  height: 30px;
  padding: 0 6px 0 8px;
  border: 1px solid var(--c-line-strong);
  border-radius: 15px;
  background: var(--c-bg-fill);
  font-size: var(--fs-sm);
  color: var(--c-text-2);
}
.ask-chip.is-uploading {
  border-color: var(--c-primary-light);
  background: var(--c-primary-050);
  color: var(--c-primary);
}
.ask-chip.is-failed {
  border-color: var(--c-danger);
  background: var(--c-danger-bg);
  color: var(--c-danger);
}
.ask-chip__thumb {
  width: 22px;
  height: 22px;
  border-radius: var(--r-sm);
  object-fit: cover;
}
.ask-chip__icon {
  font-size: var(--fs-sm);
}
.ask-chip__name {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.ask-chip__meta {
  flex: 0 0 auto;
  color: var(--c-text-3);
  font-family: var(--font-num);
  font-size: var(--fs-xs);
}
.ask-chip.is-failed .ask-chip__meta {
  color: var(--c-danger);
}
.ask-chip__x {
  flex: 0 0 auto;
  width: 18px;
  height: 18px;
  border: 0;
  border-radius: 50%;
  background: transparent;
  color: inherit;
  font-size: var(--fs-body);
  line-height: 1;
  cursor: pointer;
}
.ask-chip__x:hover {
  background: rgba(17, 17, 17, 0.08);
}

/* ---------- 输入框 ---------- */
.ask-composer__input {
  display: block;
  width: 100%;
  min-height: 20px;
  max-height: 100px;
  padding: 8px 12px 0;
  border: 0;
  background: transparent;
  color: var(--c-text-1);
  font: inherit;
  font-size: var(--fs-body);
  line-height: 20px;
  resize: none;
  overflow-y: auto;
  outline: none;
}
.ask-composer__input::placeholder {
  color: var(--c-text-3);
}

/* ---------- 底部操作条 ---------- */
.ask-composer__bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 4px 8px 6px 10px;
}
.ask-composer__left {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}
.ask-composer__icon-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 26px;
  height: 26px;
  border: 1px solid transparent;
  border-radius: var(--r-md);
  background: transparent;
  color: var(--c-text-2);
  cursor: pointer;
}
.ask-composer__icon-btn:hover:not(:disabled) {
  color: var(--c-primary);
  background: var(--c-primary-050);
}
.ask-composer__icon-btn:disabled {
  opacity: 0.4;
  cursor: not-allowed;
}
.ask-composer__file-input {
  display: none;
}
.ask-composer__hint {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: var(--fs-sm);
  color: var(--c-text-3);
}
.ask-composer__send {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  flex: 0 0 auto;
  min-height: 28px;
  padding: 0 12px;
  border: 1px solid var(--c-primary);
  border-radius: 15px;
  background: var(--c-primary);
  color: var(--c-on-primary);
  font: inherit;
  font-size: var(--fs-sm);
  font-weight: 700;
  cursor: pointer;
  transition: background 0.15s, border-color 0.15s, opacity 0.15s;
}
.ask-composer__send:hover:not(:disabled) {
  background: var(--c-primary-dark);
  border-color: var(--c-primary-dark);
}
.ask-composer__send:disabled {
  opacity: 0.45;
  cursor: not-allowed;
}
.ask-composer__send.is-stop {
  border-color: var(--c-danger);
  background: var(--c-danger-bg);
  color: var(--c-danger);
}
.ask-composer__stop-icon {
  width: 9px;
  height: 9px;
  border-radius: 2px;
  background: currentColor;
}

/* ---------- 被拒提示 / 拖放遮罩 ---------- */
.ask-composer__rejects {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  padding: 0 12px 8px;
}
.ask-composer__reject {
  font-size: var(--fs-sm);
  color: var(--c-danger);
}
.ask-composer__drop {
  position: absolute;
  inset: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  border-radius: var(--r-lg);
  background: rgba(82, 119, 158, 0.08);
  color: var(--c-primary);
  font-size: var(--fs-body);
  font-weight: 700;
  pointer-events: none;
}
</style>
