<script setup lang="ts">
/**
 * 语音输入组件（AI-011）。
 *
 * 生产环境通常由 PDA / 平板上的 ASR 提供识别结果；浏览器端这里优先使用
 * Web Speech API 做即时转写，不支持时自动降级为文本输入，保证「语音不可用
 * 也能报工」的降级链路（AI-020/AI-021）。
 */
import { computed, onBeforeUnmount, ref } from 'vue'

import CfgButton from '@/modules/cfg/components/CfgButton.vue'
import '@/modules/cfg/cfg.css'

/** 浏览器识别接口没有标准 DOM 类型，这里只声明用到的成员。 */
interface SpeechAlternative {
  transcript: string
}
interface SpeechResult {
  isFinal: boolean
  0: SpeechAlternative
}
interface SpeechResultList {
  length: number
  [index: number]: SpeechResult
}
interface SpeechEvent {
  resultIndex: number
  results: SpeechResultList
}
interface SpeechRecognizer {
  lang: string
  continuous: boolean
  interimResults: boolean
  start(): void
  stop(): void
  abort(): void
  onresult: ((event: SpeechEvent) => void) | null
  onerror: ((event: { error?: string }) => void) | null
  onend: (() => void) | null
}
type SpeechCtor = new () => SpeechRecognizer

const props = withDefaults(
  defineProps<{
    disabled?: boolean
    placeholder?: string
    examples?: string[]
    rows?: number
  }>(),
  {
    disabled: false,
    placeholder: '例如：三号工序完成三十件，不良两件',
    examples: () => [],
    rows: 3,
  },
)
void props

const emit = defineEmits<{ submit: [text: string] }>()

const text = ref('')
const listening = ref(false)
const supported = ref(false)
const recognitionError = ref('')

let recognizer: SpeechRecognizer | null = null

const speechCtor = computed<SpeechCtor | null>(() => {
  const scope = window as unknown as {
    SpeechRecognition?: SpeechCtor
    webkitSpeechRecognition?: SpeechCtor
  }
  return scope.SpeechRecognition ?? scope.webkitSpeechRecognition ?? null
})

supported.value = Boolean(speechCtor.value)

function startListening(): void {
  const Ctor = speechCtor.value
  if (!Ctor) {
    recognitionError.value = '当前浏览器不支持语音识别，请直接输入文字'
    return
  }
  recognitionError.value = ''
  const instance = new Ctor()
  instance.lang = 'zh-CN'
  instance.continuous = true
  instance.interimResults = true
  instance.onresult = (event) => {
    let finals = ''
    let interim = ''
    for (let index = event.resultIndex; index < event.results.length; index += 1) {
      const result = event.results[index]
      if (!result) continue
      const transcript = result[0]?.transcript ?? ''
      if (result.isFinal) finals += transcript
      else interim += transcript
    }
    if (finals) text.value = `${text.value}${finals}`.trim()
    if (interim) recognitionError.value = `识别中：${interim}`
  }
  instance.onerror = (event) => {
    recognitionError.value = `语音识别失败：${event.error ?? '未知错误'}`
  }
  instance.onend = () => {
    listening.value = false
    if (recognitionError.value.startsWith('识别中：')) recognitionError.value = ''
  }
  recognizer = instance
  listening.value = true
  instance.start()
}

function stopListening(): void {
  listening.value = false
  recognizer?.stop()
  if (recognitionError.value.startsWith('识别中：')) recognitionError.value = ''
}

function toggle(): void {
  if (listening.value) stopListening()
  else startListening()
}

function useExample(example: string): void {
  text.value = example
}

function reset(): void {
  text.value = ''
  recognitionError.value = ''
  stopListening()
}

function submit(): void {
  const value = text.value.trim()
  if (!value) return
  emit('submit', value)
}

onBeforeUnmount(() => {
  recognizer?.abort()
})

defineExpose({ reset, setText: (value: string) => (text.value = value) })
</script>

<template>
  <div class="as-voice-input">
    <div class="as-voice-input__bar">
      <CfgButton
        variant="soft"
        :disabled="disabled || !supported"
        :data-testid="'voice-record-toggle'"
        @click="toggle"
      >
        {{ listening ? '停止识别' : supported ? '开始语音输入' : '浏览器不支持语音' }}
      </CfgButton>
      <span v-if="!supported" class="cfg-muted">可直接输入或粘贴识别文本</span>
    </div>

    <textarea
      v-model="text"
      class="cfg-textarea"
      :rows="rows"
      :placeholder="placeholder"
      :disabled="disabled"
      data-testid="voice-text"
    />

    <div v-if="recognitionError" class="as-hint" data-testid="voice-recognition-hint">{{ recognitionError }}</div>

    <div v-if="examples.length" class="as-chips">
      <span
        v-for="example in examples"
        :key="example"
        class="as-chip"
        @click="useExample(example)"
      >
        {{ example }}
      </span>
    </div>

    <div class="cfg-ops">
      <CfgButton variant="primary" :disabled="disabled || !text.trim()" data-testid="voice-submit" @click="submit">
        解析报工内容
      </CfgButton>
      <CfgButton variant="secondary" :disabled="disabled" @click="reset">清空</CfgButton>
    </div>
  </div>
</template>
