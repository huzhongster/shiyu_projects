<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import {
  Promotion, VideoPause, UploadFilled, Close, Picture, Document, Loading,
} from '@element-plus/icons-vue'
import { ElMessage } from 'element-plus'
import { deleteChatFile, getPortalStatus, uploadChatFiles } from '@/api/ai.ts'
import type { ChatAttachment, RequestStatus } from '../ai'
import {
  ACCEPT, DEFAULT_LIMITS, formatBytes, toAttachment,
  validateFiles, type AttachmentLimits, type UploadedAttachment,
} from '@/utils/attachment'

const props = withDefaults(defineProps<{
  modelValue: string
  status: RequestStatus
  showUpload?: boolean
  /** 会话 ID：随上传一起提交，后端据此在同会话内做同内容去重 */
  threadId?: string
}>(), {
  showUpload: false,
  threadId: '',
})

const emit = defineEmits<{
  'update:modelValue': [value: string]
  send: [attachments: ChatAttachment[]]
  cancel: []
}>()

const { t } = useI18n()

// 上传限额由 `GET /api/portal/status` 下发，拿不到时用兜底值（与后端 conf 一致）
const limits = ref<AttachmentLimits>({ ...DEFAULT_LIMITS })

interface PendingFile {
  key: string
  file: File
  name: string
  ext: string
  kind: 'image' | 'document'
  size: number
  /** 图片本地预览地址（objectURL），卸载/移除时要 revoke */
  thumb: string
  status: 'uploading' | 'ready' | 'failed'
  percent: number
  /** status=ready 时的后端 DTO */
  dto: UploadedAttachment | null
  /** 解析失败原因（文件本身上传成功，但后台解析失败） */
  error: string
}

const question = computed({
  get: () => props.modelValue,
  set: (value: string) => emit('update:modelValue', value),
})

const fileInput = ref<HTMLInputElement>()
const pending = ref<PendingFile[]>([])
const dragging = ref(false)

const uploading = computed(() => pending.value.some((item) => item.status === 'uploading'))
const readyFiles = computed(() => pending.value.filter((item) => item.status === 'ready' && item.dto))

// 有正文、或只有附件（默认让 AI 先做一份附件分析），都可以发送
const canSend = computed(() => (
  props.status === 'idle'
  && !uploading.value
  && (question.value.trim().length > 0 || readyFiles.value.length > 0)
))

const handleKeyDown = (event: KeyboardEvent) => {
  if (event.key === 'Enter' && !event.shiftKey && canSend.value) {
    event.preventDefault()
    doSend()
  }
}

const releaseThumb = (item: PendingFile) => {
  if (item?.thumb) {
    try { URL.revokeObjectURL(item.thumb) } catch { /* 已释放 */ }
    item.thumb = ''
  }
}

// 发送：把已就绪的附件随消息交给父组件，并清空本地列表。
//
// 图片的 `previewUrl` 用**本地 object URL**：附件在发送时会被后端从暂存目录
// `data/uploads/tmp/` 移入 `data/uploads/{thread_id}/`，上传响应里的
// `/download?filename=data/uploads/tmp/...` 随即失效（404）。本地 blob 在整个页面
// 生命周期内都有效，所以交给气泡继续显示，且**不能** revoke。
const doSend = () => {
  if (!canSend.value) return
  const files = readyFiles.value.map((item) => {
    const dto = item.dto as UploadedAttachment
    const previewUrl = item.kind === 'image' && item.thumb ? item.thumb : dto.previewUrl
    return { ...dto, previewUrl } as unknown as ChatAttachment
  })
  const kept = new Set(files.map((f: any) => f.previewUrl).filter(Boolean))
  for (const item of pending.value) {
    if (item.thumb && kept.has(item.thumb)) continue // 已交给气泡，留着
    releaseThumb(item)
  }
  pending.value = []
  emit('send', files)
}

// ── 选择 / 拖拽 / 粘贴 ──
const pickFiles = () => {
  if (props.status !== 'idle' || uploading.value) return
  fileInput.value?.click()
}

const onPick = (event: Event) => {
  const input = event.target as HTMLInputElement
  handleFiles(input?.files)
  if (input) input.value = '' // 允许再次选同一个文件（change 才会再触发）
}

let dragTimer: ReturnType<typeof setTimeout> | null = null
const onDragOver = () => {
  if (props.status !== 'idle') return
  dragging.value = true
  if (dragTimer) clearTimeout(dragTimer) // 子元素间移动会连续 leave/over，用定时器去抖
}

const onDragLeave = () => {
  if (dragTimer) clearTimeout(dragTimer)
  dragTimer = setTimeout(() => { dragging.value = false }, 160)
}

const onDrop = (event: DragEvent) => {
  dragging.value = false
  if (dragTimer) clearTimeout(dragTimer)
  handleFiles(event?.dataTransfer?.files)
}

// 粘贴图片（截图直接 Ctrl+V）：只取 clipboard 里的文件项。
// el-input 的 textarea 事件会冒泡到根节点，所以这里能收到。
const onPaste = (event: ClipboardEvent) => {
  const items = event?.clipboardData?.items || []
  const files: File[] = []
  for (const item of Array.from(items)) {
    if (item.kind !== 'file') continue
    const file = item.getAsFile()
    if (!file) continue
    // 截图常常没有扩展名，补一个 .png，否则后端判不出类型
    files.push(file.name ? file : new File([file], `paste-${Date.now()}.png`, { type: file.type }))
  }
  if (files.length) {
    event.preventDefault() // 有附件时不要往输入框里粘贴文件名
    handleFiles(files)
  }
}

const handleFiles = (fileList: FileList | File[] | null | undefined) => {
  const files = Array.from(fileList || [])
  if (!files.length) return
  if (props.status !== 'idle') {
    ElMessage.warning(t('ask.upload.busy'))
    return
  }
  const { ok, rejected } = validateFiles(files, { existing: pending.value, ...limits.value })
  for (const item of rejected) {
    ElMessage.warning(`${item.name}：${t(item.code, item.params)}`)
  }
  if (!ok.length) return

  const batch: PendingFile[] = ok.map((file) => {
    const kind = (file.name.toLowerCase().match(/\.(png|jpg|jpeg)$/) ? 'image' : 'document') as
      'image' | 'document'
    return {
      key: `p-${Math.random().toString(36).slice(2, 9)}`,
      file,
      name: file.name,
      ext: (file.name.match(/\.[^.]+$/) || [''])[0].toLowerCase(),
      kind,
      size: file.size,
      thumb: kind === 'image' ? URL.createObjectURL(file) : '',
      status: 'uploading' as const,
      percent: 0,
      dto: null,
      error: '',
    }
  })
  pending.value.push(...batch)
  // push 进去的是原始对象，改它不会触发视图更新（ref 数组里读出来才是 proxy）
  const live = pending.value.slice(pending.value.length - batch.length)
  void uploadBatch(live)
}

// 一次请求批量上传：后端的图片/文档限额都按「批次」计数，只有合并成一个请求，
// 「同时传多张图片 + 多个文档」才在语义上成立。进度回调作用于整批文件。
const uploadBatch = async (items: PendingFile[]) => {
  const live = items.filter((item) => item && item.file)
  if (!live.length) return

  const formData = new FormData()
  for (const item of live) formData.append('files', item.file, item.name)
  if (props.threadId) formData.append('thread_id', props.threadId)

  try {
    const res = await uploadChatFiles(formData, (percent) => {
      for (const item of live) item.percent = percent
    })
    if (res?.limits) limits.value = { ...limits.value, ...res.limits }

    const byName = new Map<string, PendingFile>()
    for (const item of live) byName.set(item.name, item)
    const settled = new Set<string>()

    // 成功项：按文件名回映射（后端 dto.name 就是浏览器给的文件名）
    for (const dto of res?.files || []) {
      const name = String(dto?.name || '')
      const item = byName.get(name)
      if (!item || settled.has(name)) continue
      settled.add(name)
      const attachment = toAttachment(dto)
      item.dto = attachment
      item.status = 'ready'
      item.error = attachment.parseStatus === 'failed'
        ? (attachment.error || t('ask.upload.parse_failed'))
        : ''
      if (item.error) ElMessage.warning(`${name}：${item.error}`)
    }

    // 失败项：超额/格式/大小被拒的文件会出现在 failures 里
    for (const fail of res?.failures || []) {
      const name = String(fail?.name || '')
      const reason = fail?.reason || t('ask.upload.failed')
      const item = byName.get(name)
      if (item && !settled.has(name)) {
        settled.add(name)
        item.status = 'failed'
        item.error = reason
        ElMessage.warning(`${name}：${reason}`)
      } else if (!item) {
        ElMessage.warning(name ? `${name}：${reason}` : reason)
      }
    }

    // 既不在 files 也不在 failures（理论不该发生）：置失败，别让卡片卡在「解析中」
    for (const item of live) {
      if (item.status === 'uploading') {
        item.status = 'failed'
        item.error = t('ask.upload.failed')
        ElMessage.warning(`${item.name}：${item.error}`)
      }
    }
  } catch (error: any) {
    const reason = error?.msg || t('ask.upload.failed')
    for (const item of live) {
      item.status = 'failed'
      item.error = reason
      ElMessage.error(`${item.name}：${reason}`)
    }
  }
}

// 移除尚未随消息发送的附件；已入库的顺手删掉，别在库里留孤儿记录。
const removePending = (index: number) => {
  const item = pending.value[index]
  if (!item) return
  releaseThumb(item)
  pending.value.splice(index, 1)
  const fileId = item.dto?.file_id
  if (fileId && item.status === 'ready') {
    deleteChatFile(fileId).catch(() => { /* 删不掉不阻塞用户 */ })
  }
}

const chipHint = (item: PendingFile) => {
  if (item.status === 'uploading') return t('ask.upload.parsing')
  if (item.status === 'failed') return item.error || t('ask.upload.failed')
  const dto = item.dto
  if (!dto) return ''
  return dto.summaryLine || dto.format || ''
}

// 首屏取一次限额；失败就用兜底值，不打扰用户
onMounted(async () => {
  try {
    const status = await getPortalStatus()
    if (status?.limits) limits.value = { ...limits.value, ...status.limits }
  } catch { /* 后端未启动时保持兜底值 */ }
})
</script>

<template>
  <!--问题输入框-->
  <div class="footer-box">
    <div
      class="write-box"
      :class="{ 'is-drag': dragging }"
      @dragover.prevent="onDragOver"
      @dragleave.prevent="onDragLeave"
      @drop.prevent="onDrop"
    >
      <!--附件区：上传中 / 已上传文件-->
      <div v-if="showUpload && pending.length" class="attachment-box">
        <div
          v-for="(item, index) in pending"
          :key="item.key"
          class="file-chip"
          :class="{ 'is-bad': item.status === 'failed', 'is-loading': item.status === 'uploading' }"
          :title="chipHint(item)"
        >
          <img v-if="item.kind === 'image' && item.thumb" class="file-thumb" :src="item.thumb" :alt="item.name" />
          <el-icon v-else class="file-ico">
            <Picture v-if="item.kind === 'image'" />
            <Document v-else />
          </el-icon>
          <span class="file-name">{{ item.name }}</span>
          <span class="file-size">{{ formatBytes(item.size) }}</span>
          <span v-if="item.status === 'uploading'" class="file-state">
            <el-icon class="is-spin"><Loading /></el-icon>
            {{ item.percent }}%
          </span>
          <span v-else-if="item.status === 'failed'" class="file-state is-bad">
            {{ t('ask.upload.failed_short') }}
          </span>
          <span v-else-if="item.error" class="file-state is-bad">
            {{ t('ask.upload.parse_failed_short') }}
          </span>
          <el-icon class="file-remove" @click="removePending(index)"><Close /></el-icon>
        </div>
      </div>

      <el-input
        v-model="question"
        class="question-input"
        :autosize="{ minRows: 3, maxRows: 6 }"
        type="textarea"
        :placeholder="t('ask.input_placeholder')"
        @keydown="handleKeyDown"
        @paste="onPaste"
      />
      <div class="footer-tools">
        <div class="input-tools">
          <input
            v-if="showUpload"
            ref="fileInput"
            class="file-input"
            type="file"
            multiple
            :accept="ACCEPT"
            @change="onPick"
          />
          <el-tooltip v-if="showUpload" :content="t('ask.upload.tip')" placement="top">
            <el-button
              text
              circle
              :disabled="status !== 'idle' || uploading"
              @click="pickFiles"
            >
              <el-icon :size="20"><UploadFilled /></el-icon>
            </el-button>
          </el-tooltip>
        </div>
        <el-tooltip v-if="status !== 'idle'" :content="t('ask.pause_generation')" placement="top">
          <el-button type="danger" circle @click="emit('cancel')">
            <el-icon :size="20"><VideoPause /></el-icon>
          </el-button>
        </el-tooltip>
        <el-tooltip v-else :content="t('ask.send_question')" placement="top">
          <el-button type="danger" circle :disabled="!canSend" @click="doSend">
            <el-icon :size="20"><Promotion /></el-icon>
          </el-button>
        </el-tooltip>
      </div>

      <div v-if="dragging" class="drop-mask">{{ t('ask.upload.drop_hint') }}</div>
    </div>
  </div>
</template>

<style scoped lang="scss">
.footer-box {
  padding: var(--spac-sm) 0;
  border-top: 1px solid var(--border-color);
  background: var(--bg-white);
  display: flex;
  justify-content: center;

  .write-box {
    position: relative;
    width: calc(var(--ask-width) + 2rem);
    border: 1px solid var(--border-color);
    border-radius: var(--rounded-md);
    box-shadow: var(--shadow-border);
    overflow: hidden;
    transition: border-color 0.15s ease;

    &.is-drag {
      border-color: var(--primary-color, #409eff);
    }

    .question-input {
      :deep(.el-textarea__inner) {
        box-shadow: none !important;
      }
    }
  }

  .file-input {
    display: none;
  }

  .drop-mask {
    position: absolute;
    inset: 0;
    display: flex;
    align-items: center;
    justify-content: center;
    font-size: var(--text-sm);
    color: var(--primary-color, #409eff);
    background: rgba(64, 158, 255, 0.08);
    border: 1px dashed var(--primary-color, #409eff);
    border-radius: var(--rounded-md);
    pointer-events: none;
  }

  .attachment-box {
    display: flex;
    flex-wrap: wrap;
    gap: var(--spac-2xs);
    padding: var(--spac-sm) var(--spac-sm) 0;

    .file-chip {
      display: inline-flex;
      align-items: center;
      gap: var(--spac-2xs);
      max-width: 100%;
      padding: var(--spac-2xs) var(--spac-sm);
      border: 1px solid var(--border-color);
      border-radius: var(--rounded-sm);
      background: var(--bg-muted);
      font-size: var(--text-xs);
      color: var(--text-color);

      &.is-bad {
        border-color: var(--red-color);
      }

      &.is-loading {
        opacity: 0.85;
      }

      .file-thumb {
        width: 1.5rem;
        height: 1.5rem;
        border-radius: 2px;
        object-fit: cover;
        flex-shrink: 0;
      }

      .file-ico {
        color: var(--text-secondary);
        flex-shrink: 0;
      }

      .file-name {
        max-width: 12rem;
        overflow: hidden;
        text-overflow: ellipsis;
        white-space: nowrap;
      }

      .file-size,
      .file-state {
        color: var(--text-secondary);
        flex-shrink: 0;
      }

      .file-state {
        display: inline-flex;
        align-items: center;
        gap: 2px;

        &.is-bad {
          color: var(--red-color);
        }
      }

      .is-spin {
        animation: ask-spin 0.9s linear infinite;
      }

      .file-remove {
        cursor: pointer;
        color: var(--text-secondary);
        flex-shrink: 0;

        &:hover {
          color: var(--red-color);
        }
      }
    }
  }

  .footer-tools {
    display: flex;
    align-items: center;
    justify-content: space-between;
    margin: var(--spac-sm);

    .input-tools {
      min-width: 0;
      display: flex;
      align-items: center;
      gap: var(--spac-sm);
    }
  }
}

@keyframes ask-spin {
  from { transform: rotate(0deg); }
  to { transform: rotate(360deg); }
}
</style>
