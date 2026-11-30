<script setup lang="ts">
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { ElMessage, type UploadInstance, type UploadProps } from 'element-plus'
import { Upload } from '@element-plus/icons-vue'

type ButtonType = 'primary' | 'success' | 'warning' | 'danger' | 'info' | ''

const props = withDefaults(defineProps<{
  accept?: string
  buttonText?: string
  tip?: string
  loading?: boolean
  disabled?: boolean
  buttonType?: ButtonType
  maxSize?: number
}>(), {
  accept: '',
  buttonText: '',
  tip: '',
  loading: false,
  disabled: false,
  buttonType: 'primary',
  maxSize: 0,
})

const emit = defineEmits<{
  select: [file: File]
}>()

const { t } = useI18n()
const uploadRef = ref<UploadInstance>()
const displayButtonText = computed(() => props.buttonText || t('common.upload'))

const getAcceptItems = () => (
  props.accept
    .split(',')
    .map((item) => item.trim().toLowerCase())
    .filter(Boolean)
)

const isAcceptedFile = (file: File) => {
  const acceptItems = getAcceptItems()
  if (!acceptItems.length) return true

  const filename = file.name.toLowerCase()
  const fileType = file.type.toLowerCase()

  return acceptItems.some((accept) => {
    if (accept.startsWith('.')) return filename.endsWith(accept)
    if (accept.endsWith('/*')) return fileType.startsWith(accept.slice(0, -1))
    return fileType === accept
  })
}

const validateFile = (file: File) => {
  if (!isAcceptedFile(file)) {
    ElMessage.warning(t('common.file_format_unsupported', { accept: props.accept }))
    return false
  }

  if (props.maxSize > 0 && file.size > props.maxSize * 1024 * 1024) {
    ElMessage.warning(t('common.file_size_limit', { size: props.maxSize }))
    return false
  }

  return true
}

const handleFileChange: UploadProps['onChange'] = (uploadFile) => {
  const file = uploadFile.raw
  uploadRef.value?.clearFiles()
  if (!file) return
  if (!validateFile(file)) return
  emit('select', file)
}
</script>

<template>
  <el-upload
    ref="uploadRef"
    class="file-upload-button"
    :accept="accept"
    :auto-upload="false"
    :disabled="disabled || loading"
    :show-file-list="false"
    :on-change="handleFileChange"
  >
    <el-button :type="buttonType" :icon="Upload" :loading="loading" :disabled="disabled">
      {{ displayButtonText }}
    </el-button>
    <template v-if="tip" #tip>
      <div class="file-upload-tip">{{ tip }}</div>
    </template>
  </el-upload>
</template>

<style scoped lang="scss">
.file-upload-button {
  display: inline-flex;
  align-items: center;
}

.file-upload-tip {
  margin-top: var(--spac-2xs);
  color: var(--text-grey);
  font-size: var(--text-xs);
  line-height: 1.4;
}
</style>
