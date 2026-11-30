<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { Refresh, Search } from '@element-plus/icons-vue'
import { ElMessage } from 'element-plus'
import DataTable from '@/components/DataTable.vue'
import type { DataTableColumn } from '@/components/DataTable.vue'
import { endpointOptions, getUsageRequests, requestStatusOptions } from '../api'

const { t } = useI18n()

// 审计筛选条件。
const filters = reactive<any>({
  endpoint: '',
  status: '',
  dateRange: null,
})
// 分页状态。
const pagination = reactive<any>({ page: 1, page_size: 20 })
// 审计明细行数据。
const rows = ref<any[]>([])
// 总条数。
const total = ref(0)
// 列表加载状态。
const loading = ref(false)

// 审计表格列定义。
const tableColumns = computed<DataTableColumn[]>(() => [
  { prop: 'created_at', label: t('AgentCenter.time'), minWidth: 16 },
  { prop: 'request_id', label: t('AgentCenter.request_id'), minWidth: 14 },
  { prop: 'username', label: t('AgentCenter.user'), minWidth: 10 },
  { prop: 'endpoint', label: t('AgentCenter.endpoint'), minWidth: 16 },
  { prop: 'model', label: t('AgentCenter.model'), minWidth: 15 },
  { prop: 'intent', label: t('AgentCenter.intent'), minWidth: 16 },
  { prop: 'llm_call_count', label: t('AgentCenter.llm_calls'), width: 9 },
  { label: t('AgentCenter.tokens_in_out'), minWidth: 14, render: (_c, row) => `${row.prompt_tokens.toLocaleString()} / ${row.completion_tokens.toLocaleString()}` },
  { prop: 'cache_hit_tokens', label: t('AgentCenter.cache_hit'), minWidth: 10 },
  { prop: 'elapsed_ms', label: t('AgentCenter.elapsed_ms'), width: 9 },
  { label: t('common.status'), width: 8, slot: 'status' },
  { label: t('AgentCenter.cost'), minWidth: 10, render: (_c, row) => (row.pricing_configured === false ? '未配置' : `¥ ${row.cost.total_cost.toFixed(4)}`) },
])

// 加载审计列表；仅拼接有值的筛选参数。
const loadList = async () => {
  loading.value = true
  try {
    const params: any = { page: pagination.page, page_size: pagination.page_size }
    // 后端 /api/usage/requests 的参数名是 kind/start_date/end_date，
    // 不是 endpoint/start/end；状态失败值是 failed，不是 error。
    if (filters.endpoint) params.kind = filters.endpoint
    if (filters.status) params.status = filters.status
    const [start, end] = filters.dateRange || []
    if (start && end) {
      params.start_date = String(start).slice(0, 10)
      params.end_date = String(end).slice(0, 10)
    }
    const res = await getUsageRequests(params)
    rows.value = res.data
    total.value = res.total
  } catch (error: any) {
    ElMessage.error(error?.msg || t('error.load_failed'))
  } finally {
    loading.value = false
  }
}

// 查询：回到第一页。
const search = () => {
  pagination.page = 1
  loadList()
}

// 重置筛选条件并查询。
const reset = () => {
  filters.endpoint = ''
  filters.status = ''
  filters.dateRange = null
  pagination.page = 1
  loadList()
}

// 分页切换。
const handlePaginationChange = (pager: any) => {
  pagination.page = pager.currentPage
  pagination.page_size = pager.pageSize
  loadList()
}

onMounted(() => {
  loadList()
})
</script>

<template>
  <div class="request-audit">
    <!-- 筛选工具栏 -->
    <div class="toolbar">
      <el-select v-model="filters.endpoint" class="filter-item" clearable :placeholder="t('AgentCenter.all_endpoint')">
        <el-option v-for="opt in endpointOptions" :key="opt.value" :label="opt.label" :value="opt.value" />
      </el-select>
      <el-select v-model="filters.status" class="filter-item" clearable :placeholder="t('AgentCenter.all_status')">
        <el-option v-for="opt in requestStatusOptions" :key="opt.value" :label="opt.label" :value="opt.value" />
      </el-select>
      <el-date-picker
        v-model="filters.dateRange"
        type="daterange"
        value-format="YYYY-MM-DD"
        :start-placeholder="t('common.start_date')"
        :end-placeholder="t('common.end_date')"
        class="filter-date"
      />
      <div>
        <el-button type="primary" :icon="Search" @click="search">{{ t('common.search') }}</el-button>
        <el-button :icon="Refresh" @click="reset">{{ t('common.reset') }}</el-button>
      </div>
    </div>

    <!-- 审计明细表格 -->
    <DataTable
      :loading="loading"
      :data="rows"
      :columns="tableColumns"
      show-index
      row-key="id"
      :pagination="{ currentPage: pagination.page, pageSize: pagination.page_size, total, pageSizes: [20, 50, 100, 200] }"
      @pagination-change="handlePaginationChange"
    >
      <template #status="{ row }">
        <el-tag :type="row.status === 'ok' ? 'success' : 'danger'">{{ row.status }}</el-tag>
      </template>
    </DataTable>
  </div>
</template>

<style scoped lang="scss">
:deep(.filter-date) {
  width: 20rem;
  flex-grow: 0;
}
.request-audit {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
  gap: var(--spac-sm);
}
</style>
