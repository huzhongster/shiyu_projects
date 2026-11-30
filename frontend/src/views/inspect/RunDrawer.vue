<script setup lang="ts">
/**
 * 单次执行详情抽屉。
 *
 * 台账里一行只有数字，看不出「到底命中了什么」。这里把 `meta` 里的计数和各条
 * 告警摊开，并且**只展示后端存下来的东西** —— 不在前端重算命中数，避免台账和
 * 详情对不上。
 *
 * 点告警行会跳到告警闭环页并自动打开那条告警（`?alarm=` 走 query，刷新还在）。
 */
import { computed, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { getRun, type InspectRun } from '@/api/inspect'
import { RUN_STATUS_TEXT, RUN_TAG_TYPE } from './constants'
import InspectLevelTag from './InspectLevelTag.vue'

const props = defineProps<{
  modelValue: boolean
  runId: string
}>()

const emit = defineEmits<{ (event: 'update:modelValue', value: boolean): void }>()

const router = useRouter()

const visible = computed({
  get: () => props.modelValue,
  set: (value: boolean) => emit('update:modelValue', value),
})

const run = ref<InspectRun | null>(null)
const loading = ref(false)
const failed = ref('')

const load = async () => {
  if (!props.runId) return
  loading.value = true
  failed.value = ''
  try {
    run.value = await getRun(props.runId)
  } catch (error: any) {
    run.value = null
    failed.value = error?.msg || '接口不可用'
  } finally {
    loading.value = false
  }
}

watch(
  () => [props.modelValue, props.runId] as const,
  ([open]) => {
    if (open) load()
  },
  { immediate: true },
)

const statusType = (value: string) => (RUN_TAG_TYPE as any)[value] || 'info'
const statusText = (value: string) => (RUN_STATUS_TEXT as any)[value] || value

const alarmRowClass = ({ row }: { row: { level?: string } }) => {
  if (row.level === '红灯') return 'ins-alarm-row--red'
  if (row.level === '判异') return 'ins-alarm-row--abnormal'
  return ''
}

const triggerText = (value: string) => {
  if (value === 'cron') return '定时'
  if (value === 'manual') return '手工'
  if (value === 'preview') return '预览'
  return value || '—'
}

/** 计数格。`0` 也显示（0 命中是有意义的信息）。 */
const counters = computed(() => {
  const data = run.value
  if (!data) return []
  return [
    { label: '扫描', value: data.scanned },
    { label: '命中', value: data.hits },
    { label: '新建告警', value: data.newHits },
    { label: '自动解决', value: data.resolved },
    { label: '已通知', value: data.notified },
  ]
})

const metaText = computed(() => (run.value?.meta ? JSON.stringify(run.value.meta, null, 2) : ''))

/** 跳转告警闭环并打开这一条。用 `replace: false` 保证浏览器返回能回到台账。 */
const openAlarm = (alarmId: string) => {
  if (!alarmId) {
    ElMessage.warning('这条记录没有告警编号')
    return
  }
  visible.value = false
  router.push({ path: '/inspect/alarms', query: { alarm: alarmId } })
}
</script>

<template>
  <el-drawer v-model="visible" size="720px" :with-header="false" append-to-body>
    <div class="ins-drawer">
      <header class="ins-drawer-head">
        <div>
          <h3>执行详情</h3>
          <p class="mono">{{ runId }}</p>
        </div>
        <el-tag v-if="run" size="small" :type="statusType(run.status)" effect="plain">
          {{ statusText(run.status) }}
        </el-tag>
      </header>

      <el-alert v-if="failed" type="error" :closable="false" show-icon :title="`详情不可用：${failed}`" />

      <div v-else-if="run" v-loading="loading" class="ins-drawer-body">
        <dl class="ins-kv">
          <div><dt>计划</dt><dd class="mono">{{ run.taskId }}</dd></div>
          <div><dt>种类</dt><dd>{{ run.kindName }}</dd></div>
          <div><dt>触发</dt><dd>{{ triggerText(run.trigger) }}</dd></div>
          <div><dt>槽位</dt><dd class="mono">{{ run.scheduledAt || '—' }}</dd></div>
          <div><dt>开始</dt><dd class="mono">{{ run.startedAt || '—' }}</dd></div>
          <div><dt>结束</dt><dd class="mono">{{ run.finishedAt || '—' }}</dd></div>
          <div><dt>耗时</dt><dd class="mono">{{ run.elapsedMs == null ? '—' : `${run.elapsedMs} ms` }}</dd></div>
        </dl>

        <ul class="ins-counters">
          <li v-for="item in counters" :key="item.label">
            <span>{{ item.label }}</span>
            <strong class="mono">{{ item.value }}</strong>
          </li>
        </ul>

        <el-alert
          v-if="run.error"
          type="error"
          :closable="false"
          show-icon
          :title="run.error"
        />
        <el-alert
          v-else-if="run.meta?.note"
          type="info"
          :closable="false"
          show-icon
          :title="run.meta.note"
        />

        <section v-if="run.alarms?.length" class="ins-section">
          <h4>本轮命中的告警（{{ run.alarms.length }}）</h4>
          <el-table :data="run.alarms" size="small" border row-key="alarmId" :row-class-name="alarmRowClass" @row-click="(row: any) => openAlarm(row.alarmId)">
            <el-table-column label="等级" width="72" align="center">
              <template #default="{ row }">
                <InspectLevelTag :level="row.level" />
              </template>
            </el-table-column>
            <el-table-column label="标题" min-width="220" show-overflow-tooltip>
              <template #default="{ row }">{{ row.title }}</template>
            </el-table-column>
            <el-table-column label="状态" width="86" align="center">
              <template #default="{ row }">{{ row.status }}</template>
            </el-table-column>
            <el-table-column label="次数" width="66" align="right">
              <template #default="{ row }"><span class="mono">{{ row.occurCount }}</span></template>
            </el-table-column>
          </el-table>
        </section>

        <section v-if="metaText" class="ins-section">
          <h4>过程明细</h4>
          <pre class="ins-meta">{{ metaText }}</pre>
        </section>
      </div>

      <el-empty v-else description="没有执行详情" />
    </div>
  </el-drawer>
</template>

<style scoped lang="scss">
.ins-drawer {
  display: flex;
  flex-direction: column;
  gap: 10px;
  height: 100%;
  min-height: 0;
}

.ins-drawer-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 8px;

  h3 {
    margin: 0;
    font-size: 15px;
    font-weight: 600;
    color: #1f2d3d;
  }

  p {
    margin: 2px 0 0;
    font-size: 12px;
    color: #9aa4ad;
  }
}

.ins-drawer-body {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.ins-kv {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
  gap: 6px 12px;
  margin: 0;

  div {
    min-width: 0;
  }

  dt {
    font-size: 11px;
    color: #6b7785;
  }

  dd {
    margin: 2px 0 0;
    font-size: 12px;
    color: #1f2d3d;
    overflow-wrap: anywhere;
  }
}

.ins-counters {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(90px, 1fr));
  gap: 8px;
  margin: 0;
  padding: 0;
  list-style: none;

  li {
    padding: 6px 8px;
    text-align: center;
    background: #fafcff;
    border: 1px solid var(--el-border-color-lighter);
    border-radius: 4px;
  }

  span {
    display: block;
    font-size: 11px;
    color: #6b7785;
  }

  strong {
    display: block;
    margin-top: 2px;
    font-size: 16px;
    color: #1f2d3d;
  }
}

.ins-section {
  h4 {
    margin: 0 0 6px;
    font-size: 13px;
    font-weight: 600;
    color: #1f2d3d;
  }
}

.ins-meta {
  margin: 0;
  padding: 8px 10px;
  overflow: auto;
  font-family: var(--el-font-family-mono, monospace);
  font-size: 12px;
  line-height: 1.55;
  color: #4a5b6d;
  background: #f7f9fc;
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 4px;
}

:deep(.el-table__row) {
  cursor: pointer;
}

:deep(.ins-alarm-row--red) > td {
  background: #fff1f0 !important;
}

:deep(.ins-alarm-row--red > td:first-child) {
  box-shadow: inset 3px 0 0 #c62828;
}

:deep(.ins-alarm-row--abnormal) > td {
  background: #fff4f0 !important;
}

:deep(.ins-alarm-row--abnormal > td:first-child) {
  box-shadow: inset 3px 0 0 #d92d20;
}
</style>
