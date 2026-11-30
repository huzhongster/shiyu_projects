<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import DataTable from '@/components/DataTable.vue'
import type { DataTableColumn } from '@/components/DataTable.vue'
import { getUsagePricing } from '../api'

const { t } = useI18n()

// 扁平化后的单价行（模型 + 默认价格）。
const rows = ref<any[]>([])
// 加载状态。
const loading = ref(false)
// 是否配置了单价；未配置时没有“0 元”这回事。
const configured = ref(true)
const pricingNote = ref('')

// 单价表列定义：输入 / 输出 / 缓存命中，单位 元/1M tokens。
const tableColumns = computed<DataTableColumn[]>(() => [
  { prop: 'model', label: t('AgentCenter.model'), minWidth: 16 },
  { prop: 'prompt_per_million', label: t('AgentCenter.input_price'), minWidth: 15 },
  { prop: 'completion_per_million', label: t('AgentCenter.output_price'), minWidth: 15 },
  { prop: 'cache_hit_per_million', label: t('AgentCenter.cache_hit_price'), minWidth: 15 },
])

// 加载计费单价并扁平化模型与默认价格。
const loadPricing = async () => {
  loading.value = true
  try {
    const res = await getUsagePricing()
    const data = res.data
    const models = data.models || {}
    rows.value = Object.entries(models).map(([key, value]: any) => ({ model: key, ...value }))
    configured.value = data.configured !== false
    pricingNote.value = data.note || ''
    if (data.default && configured.value) {
      rows.value.push({ model: t('AgentCenter.default_model'), ...data.default })
    }
  } catch (error) {
    console.error('加载计费单价失败:', error)
  } finally {
    loading.value = false
  }
}

onMounted(() => {
  loadPricing()
})
</script>

<template>
  <div class="pricing">
    <!-- 计费规则说明 -->
    <section class="card">
      <h3 class="card-title">{{ t('AgentCenter.rule_title') }}</h3>
      <p class="rule-text">{{ t('AgentCenter.rule_1') }}</p>
      <p class="rule-text">{{ t('AgentCenter.rule_2') }}</p>
      <p class="rule-text">{{ t('AgentCenter.rule_3') }}</p>
    </section>

    <el-alert
      v-if="!configured"
      type="warning"
      :closable="false"
      show-icon
      title="未配置模型单价，费用不可计算"
      :description="pricingNote || '请在 conf/usage_pricing.json 配置 input/output/cache_hit 单价；当前费用字段不应展示为 0。'"
    />

    <!-- 单价表 -->
    <section class="card">
      <h3 class="card-title">{{ t('AgentCenter.table_title') }}</h3>
      <DataTable :loading="loading" :data="rows" :columns="tableColumns" />
    </section>
  </div>
</template>

<style scoped lang="scss">
.pricing {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: var(--spac-sm);
}

.card {
  border: 1px solid var(--border-color);
  border-radius: var(--rounded-sm);
  background: var(--bg-white);
  padding: var(--spac-base);
}

.card-title {
  margin: 0 0 var(--spac-base);
  font-size: var(--text-md);
  font-weight: 600;
  color: var(--text-title);
}

.rule-text {
  margin: 0 0 var(--spac-xs);
  font-size: var(--text-sm);
  color: var(--text-secondary);
  line-height: 1.6;
}
</style>
