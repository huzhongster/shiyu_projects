<script setup lang="ts">
/**
 * 侧边栏底部服务状态。
 *
 * 原 `UserEntry.vue` 是账号下拉（设置 / 退出登录），依赖已被删除的
 * 登录态与用户设置接口。后端无鉴权，这里改为展示 `/health` 的真实状态。
 */
import { computed, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import service from '@/utils/request'

const { t } = useI18n()

const loading = ref(true)
const model = ref('')
const online = ref(false)

const STATUS_TEXT = computed(() => {
  if (loading.value) return t('ask.service.checking')
  return online.value ? model.value || t('ask.service.model', { model: '-' }) : t('ask.service.not_ready', { error: '' })
})

const loadStatus = async () => {
  loading.value = true
  try {
    // 华翔 /health：`{ ok, service, llm:{model,configured}, agent:{ready} }`
    const res = await service.get<any, any>('/health')
    online.value = Boolean(res?.ok) && res?.agent?.ready !== false
    model.value = res?.llm?.model || ''
  }
  catch {
    online.value = false
    model.value = ''
  }
  finally {
    loading.value = false
  }
}

onMounted(loadStatus)
</script>

<template>
  <div class="service-status" :class="{ offline: !online && !loading }">
    <span class="status-dot" />
    <span class="status-text" :title="STATUS_TEXT">{{ STATUS_TEXT }}</span>
  </div>
</template>

<style scoped lang="scss">
.service-status {
  display: flex;
  align-items: center;
  gap: 6px;
  flex: 1;
  min-width: 0;
  color: #6b7280;
  font-size: 12px;

  .status-dot {
    width: 6px;
    height: 6px;
    flex: none;
    border-radius: 50%;
    background: #10b981;
  }

  &.offline .status-dot {
    background: #ef4444;
  }

  .status-text {
    overflow: hidden;
    white-space: nowrap;
    text-overflow: ellipsis;
  }
}
</style>
