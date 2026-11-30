<template>
  <div
    class="ask-composer"
    :class="{ 'is-drag': dragging }"
    @dragenter.prevent="onDragEnter"
    @dragover.prevent="onDragEnter"
    @dragleave.prevent="onDragLeave"
    @drop.prevent="onDrop"
  >
    <!-- 待发送附件：上传中就显示进度，失败给原因，一个都不静默丢 -->
    <div v-if="pending.length" class="ask-composer__files">
      <span
        v-for="p in pending"
        :key="p.id"
        class="ask-composer__chip"
        :class="[`is-${p.status}`, { 'is-parse-failed': p.dto && p.dto.parseStatus === 'failed' }]"
        :title="p.error || (p.dto && (p.dto.error || p.dto.summaryLine)) || p.name"
      >
        <img
          v-if="p.thumb"
          class="ask-composer__thumb"
          :src="p.thumb"
          :alt="p.name"
        />
        <el-icon v-else><Loading v-if="p.status === 'uploading'" /><Document v-else /></el-icon>
        <span class="ask-composer__cname">{{ p.name }}</span>
        <span class="ask-composer__cmeta">
          <template v-if="p.status === 'uploading'">{{ p.progress }}%</template>
          <template v-else-if="p.status === 'failed'">{{ t('失败') }}</template>
          <template v-else-if="p.dto && p.dto.parseStatus === 'failed'">{{ t('未解析') }}</template>
          <template v-else>{{ fmtBytes(p.bytes) }}</template>
        </span>
        <button class="ask-composer__x" type="button" :aria-label="t('移除')" @click="removeFile(p)">×</button>
      </span>
    </div>
    <!-- 本地拦截也要说清楚为什么，不能只给个红 chip 让用户猜 -->
    <ul v-if="failedReasons.length" class="ask-composer__errs">
      <li v-for="(reason, i) in failedReasons" :key="i">{{ reason }}</li>
    </ul>

    <div class="ask-composer__box">
      <textarea
        ref="inputEl"
        v-model="text"
        class="ask-composer__input"
        :rows="rows"
        :placeholder="placeholder"
        :disabled="disabled"
        @keydown="onKeydown"
        @compositionstart="composing = true"
        @compositionend="composing = false"
        @input="grow"
        @paste="onPaste"
      ></textarea>

      <div class="ask-composer__bar">
        <button
          class="ask-composer__tool"
          type="button"
          :disabled="disabled || sending || uploading || activeCount >= maxFiles"
          :title="t('上传附件：图片 / Excel / PDF / Word / PPT，单次最多 {n} 个（图片 {img} / 文档 {doc}），单个不超过 {mb}MB', { n: maxFiles, img: maxImageFiles, doc: maxDocFiles, mb: maxMb })"
          @click="pick"
        >
          <el-icon><Paperclip /></el-icon>
        </button>
        <input ref="fileEl" class="ask-composer__hidden" type="file" multiple :accept="ACCEPT" @change="onPick" />

        <span class="ask-composer__tip">{{ t('Enter 发送 · Shift+Enter 换行') }}</span>

        <button v-if="sending" class="ask-composer__send is-stop" type="button" @click="$emit('stop')">
          <el-icon><VideoPause /></el-icon>{{ t('停止') }}
        </button>
        <button
          v-else
          class="ask-composer__send"
          type="button"
          :disabled="disabled || uploading || !canSend"
          @click="submit"
        >
          <el-icon><Promotion /></el-icon>{{ t('发送') }}
        </button>
      </div>
    </div>
  </div>
</template>

<script setup>
/**
 * 输入区：自适应高度 + Enter 发送 + 附件上传 + 拖拽/粘贴。
 *
 * 三个必须做对的细节：
 * 1. **输入法**。中文用 IME 时按 Enter 是在选词，不是发送 —— 必须看
 *    `isComposing`（Safari 还会残留 `keyCode 229`），否则用户打「电池包」就发出去了。
 * 2. **上传是异步的**。只要有文件还在传，发送按钮就禁用，避免把没传完的
 *    `stored_name` 发给后端换来一个 404。
 * 3. **附件引用优先 `file_id`**。后端同时接受 file_id 与旧版 stored_name；
 *    file_id 不随磁盘改名变化，重发/重试更稳。
 * 4. **可选格式别写死**。`accept` / 文件数 / 大小上限全部从 `GET /portal/limits`
 *    下发 —— 前端写死一份白名单，一旦和后端不一致，用户选完文件必然被 400 拒掉。
 */
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import { Document, Loading, Paperclip, Promotion, VideoPause } from '@/components/ui/icons';
import { getPortalLimits, uploadAttachments } from '@/api/portal';
import {
  acceptAttr, attachmentRef, DEFAULT_LIMITS, limitsFromApi,
  normalizeAttachment, progressPercent, validateFiles,
} from '@/utils/attachment';
import { useLocale } from '@/i18n';

const props = defineProps({
  disabled: { type: Boolean, default: false },
  sending: { type: Boolean, default: false },
  /** 当前会话 id：附件按会话存放 */
  threadId: { type: String, default: '' },
  placeholder: { type: String, default: '' },
  /** 由外部塞进来的预填文本（点「猜你想问」用） */
  preset: { type: String, default: '' },
});

const emit = defineEmits(['send', 'stop']);

const { t } = useLocale();

/** 兜底限额；接口回来了就换成服务端的真实配置 */
const limits = ref({ ...DEFAULT_LIMITS, allowedExts: DEFAULT_LIMITS.allowedExts.slice(), hints: {} });
const ACCEPT = computed(() => acceptAttr(limits.value));
const maxFiles = computed(() => Number(limits.value.maxFiles) || DEFAULT_LIMITS.maxFiles);
const maxImageFiles = computed(
  () => Number(limits.value.maxImageFiles) || DEFAULT_LIMITS.maxImageFiles,
);
const maxDocFiles = computed(
  () => Number(limits.value.maxDocFiles) || DEFAULT_LIMITS.maxDocFiles,
);
const maxMb = computed(() => Number(limits.value.maxMb) || DEFAULT_LIMITS.maxMb);

const text = ref('');
const rows = ref(1);
const inputEl = ref(null);
const fileEl = ref(null);
const pending = ref([]);
const dragging = ref(false);
const composing = ref(false);

const uploading = computed(() => pending.value.some((p) => p.status === 'uploading'));
/** 已占名额的条目：失败 chip 不占名额，否则连续被拒几次上传按钮就被锁死 */
const activeCount = computed(() => pending.value.filter((p) => p.status !== 'failed').length);
/** 已上传成功的 DTO；解析失败也允许发送（模型会看到失败原因，不假装看过内容） */
const readyFiles = computed(() =>
  pending.value.filter((p) => p.status === 'ready' && p.dto).map((p) => p.dto),
);
/** 发给后端的引用：优先 file_id，旧后端/旧记录回退 stored_name */
const readyRefs = computed(() => readyFiles.value.map(attachmentRef).filter(Boolean));
const canSend = computed(
  () => !props.disabled && !props.sending && !uploading.value
    && (!!text.value.trim() || readyRefs.value.length > 0),
);
/** 失败原因（本地拦截 + 后端拒绝都算），直接摊在输入框上方 */
const failedReasons = computed(() =>
  pending.value
    .filter((p) => p.status === 'failed' && p.error)
    .map((p) => `${p.name} · ${p.error}`),
);

onMounted(async () => {
  try {
    limits.value = limitsFromApi(await getPortalLimits());
  } catch {
    // 接口不可用时退回兜底值：别因为拿不到限额就把上传整个禁掉
  }
});

let seq = 0;
const fmtBytes = (n) => {
  const v = Number(n) || 0;
  if (v >= 1048576) return `${(v / 1048576).toFixed(1)} MB`;
  if (v >= 1024) return `${Math.round(v / 1024)} KB`;
  return `${v} B`;
};

watch(
  () => props.preset,
  (v) => {
    if (!v) return;
    text.value = v;
    grow();
    nextTick(() => inputEl.value?.focus());
  },
);

function grow() {
  const el = inputEl.value;
  if (!el) return;
  el.style.height = 'auto';
  const line = 22;
  const max = line * 6;
  // 单行起步（豆包式），随内容增长到 6 行；不再默认占两行
  const next = Math.min(Math.max(el.scrollHeight, line), max);
  el.style.height = `${next}px`;
  rows.value = Math.max(1, Math.round(next / line));
}

function onKeydown(e) {
  if (e.key !== 'Enter') return;
  // 输入法选词中的 Enter 不算发送（中英混输、日文输入都会用到）
  if (composing.value || e.isComposing || e.keyCode === 229) return;
  if (e.shiftKey) return;                     // Shift+Enter 换行，浏览器默认行为
  if (e.ctrlKey || e.metaKey || e.altKey) return;
  e.preventDefault();
  submit();
}

function submit() {
  const value = text.value.trim();
  if (!canSend.value) return;
  // 只发附件时补一个默认问句：会话标题、轨迹、后续追问都有正文可读
  const question = value || t('请分析我上传的附件');
  const files = readyFiles.value.slice();
  const attachments = readyRefs.value.slice();
  for (const p of pending.value) releaseThumb(p);
  emit('send', question, { attachments, files });
  text.value = '';
  pending.value = [];
  grow();
}

function releaseThumb(item) {
  if (item && item.thumb) {
    try { URL.revokeObjectURL(item.thumb); } catch { /* 已释放 */ }
    item.thumb = '';
  }
}

/* ── 附件 ─────────────────────────────────────────────────── */

function pick() {
  fileEl.value?.click();
}

function onPick(e) {
  const files = Array.from(e.target.files || []);
  e.target.value = '';                        // 允许重复选同一个文件
  enqueue(files);
}

function canAddFiles() {
  return !props.disabled && !props.sending && !uploading.value;
}

function onDragEnter() {
  if (!canAddFiles()) return;
  dragging.value = true;
}

function onDragLeave(e) {
  // 只有真正离开整个容器才收起高亮（子元素之间移动会连续触发 enter/leave）
  if (e.currentTarget === e.target) dragging.value = false;
}

function onDrop(e) {
  dragging.value = false;
  if (!canAddFiles()) return;
  enqueue(Array.from(e.dataTransfer?.files || []));
}

function onPaste(e) {
  const files = Array.from(e.clipboardData?.files || []);
  if (files.length && canAddFiles()) {
    e.preventDefault();
    enqueue(files);
  }
}

function enqueue(files) {
  if (!files.length || !canAddFiles()) return;
  // 先在本地筛一遍：格式/大小/数量不合规的直接标红说明原因，不发起注定 400 的请求
  const { ok, rejected } = validateFiles(files, {
    ...limits.value,
    // 已被拒的 red chip 不占名额，否则用户改好格式重选一次就被告知「超数量」
    existing: pending.value.filter((p) => p.status !== 'failed'),
  });

  const entries = rejected.map(({ file, name, reason }) => ({
    id: `f${(seq += 1)}`,
    file,
    name,
    storedName: '',
    dto: null,
    thumb: '',
    bytes: file?.size || 0,
    progress: 0,
    status: 'failed',
    error: reason,
  }));

  const accepted = ok.map((file) => ({
    id: `f${(seq += 1)}`,
    file,
    name: file.name,
    storedName: '',
    dto: null,
    // 图片本地缩略图：附件发送后会从暂存目录移入会话目录，上传响应里的
    // previewUrl 在发送前仍可用，但本地 blob 更稳、也不额外打一次网络。
    thumb: file.type && file.type.startsWith('image/') ? URL.createObjectURL(file) : '',
    bytes: file.size,
    progress: 0,
    status: 'uploading',
    error: '',
  }));

  if (entries.length) pending.value = pending.value.concat(entries);
  if (!accepted.length) return;
  pending.value = pending.value.concat(accepted);
  // 传进去的必须是 pending 里的**响应式代理**，不是 accepted 里的原始对象：
  // 改原始对象数据会变，但不触发重渲染，chip 就会一直停在「上传中」。
  upload(pending.value.slice(-accepted.length));
}

async function upload(entries) {
  const files = entries.map((x) => x.file);
  try {
    const data = await uploadAttachments(props.threadId, files, {
      onProgress: (ratio) => {
        // 整批共用一个进度：分文件进度在并发上传下会来回跳，反而看不懂
        const pct = progressPercent(ratio);
        for (const e of pending.value) if (e.status === 'uploading') e.progress = pct;
      },
    });
    const saved = Array.isArray(data?.saved) ? data.saved : [];
    const skipped = Array.isArray(data?.skipped) ? data.skipped : [];
    // 同名文件可能一次选多个，按名字取时要避免两次都落在同一条上
    const claimed = new Set();
    const take = (pred) => {
      const hit = entries.find((p) => !claimed.has(p.id) && pred(p));
      if (hit) claimed.add(hit.id);
      return hit;
    };

    saved.forEach((rec, i) => {
      const target =
        take((p) => p.name === rec.name && p.status === 'uploading') ||
        take((p) => p.name === rec.name) ||
        entries[i];
      if (!target) return;
      target.dto = normalizeAttachment(rec);
      target.storedName = rec.stored_name || rec.name;
      target.bytes = rec.bytes ?? target.bytes;
      target.status = 'ready';
      target.progress = 100;
    });
    for (const rec of skipped) {
      const target = take((p) => p.name === rec.name && p.status === 'uploading');
      if (!target) continue;
      target.status = 'failed';
      target.error = [rec.message, rec.hint].filter(Boolean).join(' · ');
    }
    for (const e of entries) {
      if (e.status === 'uploading') {
        e.status = 'failed';
        e.error = e.error || t('未返回结果');
      }
    }
  } catch (err) {
    for (const e of entries) {
      if (e.status !== 'uploading') continue;
      e.status = 'failed';
      e.error = [err?.message, err?.hint].filter(Boolean).join(' · ') || t('上传失败');
    }
  }
}

function removeFile(item) {
  releaseThumb(item);
  pending.value = pending.value.filter((p) => p.id !== item.id);
}

onBeforeUnmount(() => {
  for (const p of pending.value) releaseThumb(p);
});

defineExpose({ focus: () => inputEl.value?.focus() });
</script>

<style scoped lang="scss">
@use '@/styles/mixins' as *;

.ask-composer {
  padding: 6px 0 2px;

  &.is-drag .ask-composer__box {
    border-color: var(--c-primary);
    background: var(--c-primary-050);
  }

  &__files {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
    margin-bottom: 8px;
  }

  &__chip {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    max-width: 240px;
    padding: 3px 6px 3px 8px;
    border: 1px solid var(--c-line-strong);
    border-radius: var(--r-sm);
    background: var(--c-bg);
    font-size: var(--fs-xs);
    color: var(--c-text-2);

    &.is-failed { border-color: var(--c-danger); color: var(--c-danger); background: var(--c-danger-bg); }
    &.is-parse-failed { border-color: var(--c-warning, #e6a23c); }
    &.is-uploading { color: var(--c-primary); }
  }

  &__thumb {
    width: 18px;
    height: 18px;
    border-radius: 3px;
    object-fit: cover;
  }

  &__cname { @include ellipsis; max-width: 140px; }
  &__cmeta { color: var(--c-text-3); font-family: var(--ff-mono); }

  &__errs {
    margin: 0 0 8px;
    padding: 0 0 0 16px;
    list-style: disc;
    font-size: var(--fs-xs);
    line-height: 1.5;
    color: var(--c-danger);
  }

  &__x {
    border: 0;
    background: none;
    color: var(--c-text-3);
    font-size: 14px;
    line-height: 1;
    cursor: pointer;
    padding: 0 2px;

    &:hover { color: var(--c-danger); }
  }

  &__box {
    border: 1px solid var(--c-line-strong);
    border-radius: var(--r-lg);
    background: var(--c-bg);
    transition: border-color 0.15s, background 0.15s;

    &:focus-within { border-color: var(--c-primary); }
  }

  &__input {
    display: block;
    width: 100%;
    border: 0;
    outline: none;
    resize: none;
    padding: 7px 14px 2px;
    background: transparent;
    color: var(--c-text-1);
    font-family: var(--ff-body);
    font-size: var(--fs-md);
    line-height: 22px;
    max-height: 154px;
    overflow-y: auto;
    @include scroll-thin(6px);

    &::placeholder { color: var(--c-text-3); }
  }

  &__bar {
    display: flex;
    align-items: center;
    gap: 8px;
    padding: 0 8px 5px 10px;
  }

  &__tool {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    width: 24px;
    height: 24px;
    border: 0;
    border-radius: var(--r-sm);
    background: transparent;
    color: var(--c-text-2);
    cursor: pointer;
    @include focus-ring;

    &:hover:not(:disabled) { background: var(--c-primary-100); color: var(--c-primary); }
    &:disabled { color: var(--c-line-strong); cursor: not-allowed; }
  }

  &__hidden { display: none; }

  &__tip {
    color: var(--c-text-3);
    font-size: var(--fs-xs);

    @include down($bp-xs) { display: none; }
  }

  &__send {
    margin-left: auto;
    display: inline-flex;
    align-items: center;
    gap: 4px;
    height: 26px;
    padding: 0 12px;
    border: 1px solid var(--c-primary);
    border-radius: var(--r-md);
    background: var(--c-primary);
    color: var(--c-on-primary);
    font-size: var(--fs-sm);
    cursor: pointer;
    @include focus-ring;

    &:hover:not(:disabled) { background: var(--c-primary-dark); border-color: var(--c-primary-dark); }
    &:disabled { background: var(--c-bg-fill); border-color: var(--c-line-strong); color: var(--c-text-3); cursor: not-allowed; }

    &.is-stop {
      background: var(--c-bg);
      color: var(--c-danger);
      border-color: var(--c-danger);

      &:hover { background: var(--c-danger-bg); }
    }
  }
}
</style>
