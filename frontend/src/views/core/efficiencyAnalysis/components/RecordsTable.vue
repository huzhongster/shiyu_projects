<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import DataTable, { type DataTableColumn } from '@/components/DataTable.vue'
import { getEfficiencyRecords, getConversationEfficiency, type EfficiencyRecord } from '../api'

// 会话下钻数据。
interface ConversationEfficiency {
  thread_id: string
  total_events: number
  total_ai_elapsed_ms: number
  total_ai_hours: number
  total_saved_hours: number
  total_saved_value: number
  avg_multiplier: number
  currency: string
  by_skill: Array<{ skill_name: string; event_count: number; saved_hours: number }>
}

// 明细查询日期范围。
const props = defineProps<{ startDate: string; endDate: string }>()

// 明细表格列配置。
const columns = computed<DataTableColumn[]>(() => [
  { prop: 'created_at', label: '时间', width: 12 },
  { prop: 'source_type', label: '来源', width: 9, slot: 'source' },
  { prop: 'username', label: '用户', width: 9 },
  { prop: 'intent', label: '意图', minWidth: 10 },
  { prop: 'skill_name', label: '技能', minWidth: 12 },
  { prop: 'ai_elapsed_ms', label: 'AI 耗时', width: 8, align: 'right', render: (_column, row) => `${(row.ai_elapsed_ms / 1000).toFixed(1)} s` },
  { prop: 'multiplier', label: '系数', width: 6, align: 'right', render: (_column, row) => `${row.multiplier} x` },
  { prop: 'saved_hours', label: '节省工时', width: 8, align: 'right', render: (_column, row) => `${row.saved_hours.toFixed(2)} h` },
  { prop: 'saved_value', label: '节省价值', width: 8, align: 'right', render: (_column, row) => `¥${row.saved_value.toFixed(2)}` },
  { prop: 'status', label: '状态', width: 7, slot: 'status' },
  { label: '操作', width: 9, slot: 'action' },
])
// 明细列表及分页。
const records = ref<EfficiencyRecord[]>([])
const loading = ref(false)
const total = ref(0)
const pager = reactive({ page: 1, page_size: 20 })

// 会话溯源弹窗。
const traceVisible = ref(false)
const traceLoading = ref(false)
const trace = ref<ConversationEfficiency>()

// 按筛选日期加载人效明细。
const loadRecords = async () => {
  loading.value = true
  try {
    const res = await getEfficiencyRecords({ start_date: props.startDate, end_date: props.endDate, page: pager.page, page_size: pager.page_size })
    records.value = res.items
    total.value = res.total
  } catch {
    ElMessage.error('获取数据失败')
  } finally {
    loading.value = false
  }
}
// 更新分页并重新查询。
const handlePaginationChange = (value: { currentPage: number; pageSize: number }) => {
  pager.page = value.currentPage
  pager.page_size = value.pageSize
  void loadRecords()
}
// 打开会话溯源弹窗。
const openTrace = async (row: EfficiencyRecord) => {
  traceVisible.value = true
  trace.value = undefined
  traceLoading.value = true
  try {
    const res = await getConversationEfficiency(row.thread_id)
    trace.value = res.data
  } finally {
    traceLoading.value = false
  }
}

watch(() => [props.startDate, props.endDate], () => { pager.page = 1; void loadRecords() })
onMounted(() => void loadRecords())
</script>
<template>
  <section class="panel">
    <div><h2>人效明细</h2><p>共 {{ total }} 条审计记录</p></div>
    <DataTable :loading="loading" :data="records" :columns="columns" row-key="id" height="29rem" :pagination="{ currentPage: pager.page, pageSize: pager.page_size, total, pageSizes: [20, 50, 100, 200] }" @pagination-change="handlePaginationChange">
      <template #source="{ row }"><el-tag :type="row.source_type === 'conversation' ? 'primary' : 'info'" effect="plain">{{ row.source_type }}</el-tag></template>
      <template #status="{ row }"><el-tag :type="row.status === 'ok' ? 'success' : 'danger'" effect="light">{{ row.status }}</el-tag><el-tag v-if="row.capped" class="cap-tag" type="warning">封顶</el-tag></template>
      <template #action="{ row }">
        <el-button v-if="row.source_type === 'conversation' && row.thread_id" link type="primary" @click="openTrace(row)">会话溯源</el-button>
      </template>
    </DataTable>
    <el-dialog v-model="traceVisible" title="会话溯源" width="720px">
      <div v-loading="traceLoading">
        <div v-if="trace" class="trace">
          <div class="trace-head"><span>线程</span><strong>{{ trace.thread_id }}</strong></div>
          <div class="metrics">
            <div><span>全部事件</span><b>{{ trace.total_events }}</b></div>
            <div><span>AI 耗时</span><b>{{ trace.total_ai_hours.toFixed(2) }} h</b></div>
            <div><span>节省工时</span><b>{{ trace.total_saved_hours.toFixed(2) }} h</b></div>
            <div><span>节省价值</span><b>¥{{ trace.total_saved_value.toFixed(2) }}</b></div>
            <div><span>平均系数</span><b>{{ trace.avg_multiplier.toFixed(2) }} x</b></div>
          </div>
          <div class="skills"><el-tag v-for="item in trace.by_skill" :key="item.skill_name" effect="plain">{{ item.skill_name }} · {{ item.saved_hours.toFixed(2) }} h</el-tag></div>
        </div>
        <el-empty v-else-if="!traceLoading" :image-size="60" />
      </div>
    </el-dialog>
  </section>
</template>
<style scoped lang="scss">
.panel { padding: var(--spac-sm); border: 1px solid var(--el-border-color-lighter); border-radius: 6px; background: #fff; }
h2 { margin: 0; font-size: 1.05rem; } p { margin: .25rem 0 .75rem; color: var(--el-text-color-secondary); font-size: .8rem; }
.cap-tag { margin-left: .3rem; }
.trace { min-height: 8rem; padding: .85rem 1rem; border: 1px dashed #cad8e8; border-radius: 5px; background: #f8fbff; }
.trace-head { display: flex; gap: .5rem; min-width: 0; color: var(--el-text-color-secondary); font-size: .8rem; }
.trace-head strong { overflow: hidden; color: var(--el-text-color-primary); text-overflow: ellipsis; white-space: nowrap; }
.metrics { display: grid; grid-template-columns: repeat(5, minmax(0, 1fr)); gap: .75rem; margin: .8rem 0; }
.metrics div { padding-left: .65rem; border-left: 2px solid #3478d4; } .metrics span { display: block; color: var(--el-text-color-secondary); font-size: .75rem; } .metrics b { display: block; margin-top: .15rem; }
.skills { display: flex; flex-wrap: wrap; gap: .45rem; }
@media (max-width: 700px) { .metrics { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
</style>
