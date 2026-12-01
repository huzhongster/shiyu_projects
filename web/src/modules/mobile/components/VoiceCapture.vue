<script setup lang="ts">
/**
 * 工人端语音输入（AI-011~016）。
 *
 * 一条原则：**录音只是把嘴变成手，识别不了就手输，绝不卡住报工**。
 * 所以这里没有「必须识别成功」的分支：
 * 1) 按住录音 → `POST /voice/transcribe`；
 * 2) `degraded=true`（无 ASR / 无 ffmpeg / 额度用完 / 关闭功能）→ 直接展开
 *    文本框，把后端给的原因显示出来，工人照着说话内容手打；
 * 3) 识别成功也**仍然可以改文字** —— 口音识别错一个字，改比重说快。
 *
 * 音频**不落盘**：录音 Blob 只在内存里活到上传完成，随后 `URL.revokeObjectURL`；
 * 服务端是否留痕由 `keepAudio` 开关控制（默认关）。
 */
import { computed, onBeforeUnmount, ref } from 'vue'

import { voiceApi, type VoiceMode, type VoiceTranscribeResult } from '@/services/voiceApi'
import { errorMessage } from '@/modules/cfg/composables/useAsyncData'

const props = withDefaults(
  defineProps<{
    mode?: VoiceMode
    disabled?: boolean
    placeholder?: string
    /** 录音时长上限（秒），超时自动停止并上传。 */
    maxSeconds?: number
  }>(),
  {
    mode: 'REPORT',
    disabled: false,
    placeholder: '说一句话，例如：三号工序完成三十件，返工两个',
    maxSeconds: 60,
  },
)

const emit = defineEmits<{
  /** 文本变化（父组件用 v-model 接）。 */
  'update:text': [text: string]
  /** 录音被真正识别（未降级）时触发，便于父组件直接解析。 */
  transcribed: [text: string, result: VoiceTranscribeResult]
  /** 识别不可用，已降级为手输。 */
  degraded: [reason: string]
}>()

const text = ref('')
const recording = ref(false)
const uploading = ref(false)
/** 降级提示（识别不可用时一直显示，直到下次录音成功）。 */
const notice = ref('')
const error = ref('')
const elapsedMs = ref(0)
const provider = ref('')

const supported = computed(() => {
  if (typeof window === 'undefined') return false
  const nav = window.navigator as Navigator & { mediaDevices?: MediaDevices }
  return Boolean(nav.mediaDevices?.getUserMedia) && typeof window.MediaRecorder === 'function'
})

const elapsed = computed(() => {
  const total = Math.floor(elapsedMs.value / 1000)
  return `${String(Math.floor(total / 60)).padStart(2, '0')}:${String(total % 60).padStart(2, '0')}`
})

/* ------------------------------------------------------------------ 录音 */
let recorder: MediaRecorder | null = null
let stream: MediaStream | null = null
let chunks: Blob[] = []
let ticker: number | null = null
let startedAt = 0

/** 优先挑后端能直接吃的容器：ogg/wav > webm（webm 需 ffmpeg 转码）。 */
const PREFERRED_TYPES = [
  'audio/ogg;codecs=opus',
  'audio/ogg',
  'audio/webm;codecs=opus',
  'audio/webm',
  'audio/mp4',
]

function pickMime(): string {
  for (const type of PREFERRED_TYPES) {
    if (window.MediaRecorder.isTypeSupported?.(type)) return type
  }
  return ''
}

function extOf(mime: string): string {
  const base = (mime || '').split(';')[0]?.trim().toLowerCase() ?? ''
  if (base.includes('ogg')) return 'ogg'
  if (base.includes('webm')) return 'webm'
  if (base.includes('mp4')) return 'mp4'
  if (base.includes('wav')) return 'wav'
  return 'webm'
}

function clearTicker(): void {
  if (ticker !== null) {
    window.clearInterval(ticker)
    ticker = null
  }
}

function stopTracks(): void {
  stream?.getTracks().forEach((track) => track.stop())
  stream = null
}

async function start(): Promise<void> {
  if (props.disabled || recording.value || uploading.value) return
  if (!supported.value) {
    notice.value = '这台设备的浏览器不支持录音，请直接手输'
    return
  }
  error.value = ''
  notice.value = ''
  try {
    stream = await window.navigator.mediaDevices.getUserMedia({ audio: true })
  } catch {
    notice.value = '没有麦克风权限，请直接手输'
    return
  }
  const mime = pickMime()
  recorder = mime ? new MediaRecorder(stream, { mimeType: mime }) : new MediaRecorder(stream)
  chunks = []
  recorder.ondataavailable = (event: BlobEvent) => {
    if (event.data && event.data.size > 0) chunks.push(event.data)
  }
  recorder.onstop = () => {
    const type = recorder?.mimeType || mime || 'audio/webm'
    const blob = new Blob(chunks, { type })
    chunks = []
    stopTracks()
    void upload(blob, extOf(type))
  }
  recorder.start()
  startedAt = Date.now()
  elapsedMs.value = 0
  recording.value = true
  ticker = window.setInterval(() => {
    elapsedMs.value = Date.now() - startedAt
    if (elapsedMs.value >= props.maxSeconds * 1000) stop()
  }, 250)
}

function stop(): void {
  if (!recording.value) return
  recording.value = false
  clearTicker()
  recorder?.stop()
  recorder = null
}

function toggle(): void {
  if (recording.value) stop()
  else void start()
}

async function upload(blob: Blob, format: string): Promise<void> {
  if (!blob.size) {
    notice.value = '这次没有录到声音，请重试或手输'
    return
  }
  uploading.value = true
  error.value = ''
  try {
    const result = await voiceApi.transcribe(blob, {
      mode: props.mode,
      format,
      durationMs: elapsedMs.value,
      source: 'MOBILE',
    })
    provider.value = result.provider || ''
    const recognized = (result.text || '').trim()
    if (result.degraded) {
      // 语音通道不可用：明确告诉工人「改用打字」，不静默失败
      notice.value = result.reason || '语音识别不可用，请直接手输'
      emit('degraded', notice.value)
      return
    }
    if (!recognized) {
      notice.value = '没听清，请再说一次或直接手输'
      return
    }
    text.value = recognized
    emit('update:text', recognized)
    emit('transcribed', recognized, result)
  } catch (err) {
    error.value = errorMessage(err)
    notice.value = '识别服务连不上，请直接手输'
  } finally {
    uploading.value = false
    elapsedMs.value = 0
  }
}

/* ------------------------------------------------------------------ 文本 */
function onInput(event: Event): void {
  text.value = (event.target as HTMLTextAreaElement).value
  emit('update:text', text.value)
}

function useExample(example: string): void {
  text.value = example
  emit('update:text', example)
}

function reset(): void {
  text.value = ''
  notice.value = ''
  error.value = ''
  provider.value = ''
  emit('update:text', '')
}

onBeforeUnmount(() => {
  clearTicker()
  try {
    recorder?.stop()
  } catch {
    /* 已停止，忽略 */
  }
  recorder = null
  stopTracks()
})

defineExpose({ text, reset, setText: (value: string) => { text.value = value; emit('update:text', value) } })
</script>

<template>
  <div class="mob-voice" data-testid="mob-voice-capture">
    <button
      type="button"
      class="mob-voice__mic"
      :class="{ 'is-recording': recording, 'is-busy': uploading }"
      :disabled="disabled || uploading"
      data-testid="mob-voice-mic"
      @click="toggle"
    >
      <span class="mob-voice__icon" aria-hidden="true">{{ recording ? '◼' : '🎙' }}</span>
      <span class="mob-voice__label">
        <strong>{{ uploading ? '识别中…' : recording ? `松手结束 · ${elapsed}` : '按下说话' }}</strong>
        <small v-if="!recording && !uploading">
          {{ supported ? '说完自动识别，识别不准可以直接改' : '浏览器不支持录音，请手输' }}
        </small>
        <small v-else-if="recording">再说一次要点，最长 {{ maxSeconds }} 秒</small>
      </span>
    </button>

    <p v-if="notice" class="mob-voice__notice" data-testid="mob-voice-notice">{{ notice }}</p>
    <p v-if="error" class="mob-voice__error">{{ error }}</p>

    <textarea
      class="mob-voice__text"
      rows="3"
      :value="text"
      :disabled="disabled"
      :placeholder="placeholder"
      data-testid="mob-voice-text"
      @input="onInput"
    />

    <p v-if="text" class="mob-voice__meta">
      <span v-if="provider">识别通道 {{ provider }}</span>
      <button type="button" class="mob-voice__link" @click="reset">清空</button>
    </p>

    <slot name="examples" :pick="useExample" />
  </div>
</template>

<style scoped>
.mob-voice {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

/* 大按钮：戴手套也能按准 */
.mob-voice__mic {
  display: flex;
  align-items: center;
  gap: 12px;
  width: 100%;
  min-height: 84px;
  padding: 14px 16px;
  border: 1px solid var(--line);
  border-radius: 14px;
  background: var(--surface);
  color: var(--text-1);
  text-align: left;
}

.mob-voice__mic.is-recording {
  border-color: var(--brand-500);
  background: var(--brand-soft, var(--fill-1));
}

.mob-voice__mic.is-busy {
  opacity: 0.7;
}

.mob-voice__icon {
  flex: 0 0 auto;
  display: grid;
  place-items: center;
  width: 48px;
  height: 48px;
  border-radius: 50%;
  background: var(--brand-500);
  color: #fff;
  font-size: 20px;
}

.mob-voice__label {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}

.mob-voice__label strong {
  font-size: var(--mob-t-l, 17px);
}

.mob-voice__label small {
  color: var(--text-3);
  font-size: var(--mob-t-xs, 12px);
}

.mob-voice__notice {
  margin: 0;
  padding: 8px 10px;
  border-radius: 8px;
  background: var(--warning-soft, var(--fill-1));
  color: var(--text-2);
  font-size: var(--mob-t-xs, 12px);
}

.mob-voice__error {
  margin: 0;
  color: var(--danger);
  font-size: var(--mob-t-xs, 12px);
}

.mob-voice__text {
  width: 100%;
  min-height: 84px;
  padding: 10px 12px;
  border: 1px solid var(--line-strong);
  border-radius: 10px;
  background: var(--surface);
  color: var(--text-1);
  font-size: var(--mob-t, 15px);
  line-height: 1.6;
  resize: vertical;
}

.mob-voice__meta {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin: 0;
  color: var(--text-3);
  font-size: var(--mob-t-xs, 12px);
}

.mob-voice__link {
  border: 0;
  background: transparent;
  color: var(--brand-600, var(--brand-500));
  font-size: var(--mob-t-xs, 12px);
}
</style>
