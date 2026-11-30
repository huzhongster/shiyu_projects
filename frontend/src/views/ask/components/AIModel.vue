<script setup lang="ts">
import {onMounted, reactive} from 'vue'
import { useI18n } from 'vue-i18n'
import {getAIModel} from '@/api/ai'

interface State {
  health: any
  healthError: string
  healthLoading: boolean
}

// 模型状态条的内部状态
const state = reactive<State>({
  health: {},
  healthError: '',
  healthLoading: false,
})

const { t } = useI18n()

// 健康检查，确认代理后的 DeepAgent 服务是否可用
const checkHealth = async () => {
  state.healthLoading = true
  state.healthError = ''

  const healthController = new AbortController()
  const timer = window.setTimeout(() => healthController.abort(), 5000)

  try {
    state.health = await getAIModel()
  } catch (error) {
    state.health = null
    state.healthError = error instanceof Error ? error.message : String(error)
  } finally {
    window.clearTimeout(timer)
    state.healthLoading = false
  }
}

onMounted(() => {
  checkHealth()
})
</script>

<template>
  <!--AI模型数据-->
  <div class="service-bar">
    <div class="service-info">
      <span class="status-dot" :class="{ ok: state.health?.status === 'ok', error: state.healthError }"></span>
      <span v-if="state.health">
        {{ state.health.service }}
        <span class="service-muted">{{ t('ask.service.model', { model: state.health.model }) }}</span>
        <span v-if="state.health.version" class="service-muted">{{ t('ask.service.version', { version: state.health.version }) }}</span>
      </span>
      <span v-else class="service-muted">
        {{
          state.healthLoading
            ? t('ask.service.checking')
            : t('ask.service.not_ready', { error: state.healthError || t('error.unknown') })
        }}
      </span>
    </div>
    <el-button size="small" text :loading="state.healthLoading" @click="checkHealth">{{ t('common.refresh') }}</el-button>
  </div>
</template>

<style scoped lang="scss">
.service-bar {
  min-height: 2.4286rem;
  margin-bottom: var(--spac-sm);
  padding: var(--spac-xs) var(--spac-sm);
  border: 1px solid var(--border-color);
  border-radius: var(--rounded-sm);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--spac-sm);
  color: var(--text-title);
  background: var(--bg-muted);
  font-size: var(--text-sm);
}

.service-info {
  min-width: 0;
  display: flex;
  align-items: center;
  gap: var(--spac-xs);
  overflow: hidden;
  white-space: nowrap;
  text-overflow: ellipsis;
}

.service-muted {
  margin-left: var(--spac-xs);
  color: var(--text-secondary);
}

.status-dot {
  width: 0.57rem;
  height: 0.57rem;
  border-radius: var(--rounded-full);
  background: var(--text-grey);
  flex: 0 0 auto;

  &.ok {
    background: #16a34a;
  }

  &.error {
    background: #dc2626;
  }
}
</style>
