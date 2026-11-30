<script setup lang="ts">
/**
 * 调度器状态面板。
 *
 * ## 这个面板存在的唯一理由
 *
 * 「计划列表里有 `nextRunAt`」**不等于**「到点会跑」。`nextRunAt` 有两种来源：
 * 调度器注册表（真值）和 cron 推算（没人注册时就是假的）。`running=false` 时
 * 后端会回落到推算值，界面上看起来一切正常，实际上永远不会触发。所以状态必须
 * 单独、显眼地摆出来。
 *
 * ## 什么时候会 `running=false`
 *
 * - 环境变量 `INSPECT_SCHEDULER=0/false/off/no` 关掉了杀开关；
 * - 跑测试（`pytest` 在 `sys.modules` 里，防止用例真的去连 MES）；
 * - APScheduler 没装（`error` 里会写明）。
 *
 * 三种情况都在这里照实显示，不做「假装正常」的兜底。
 */
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { Refresh } from '@element-plus/icons-vue'
import { getScheduler, type InspectScheduler } from '@/api/inspect'
import { useRequestGuard } from '@/views/production/useRequestGuard.js'

const emit = defineEmits<{ (event: 'refresh'): void }>()

const guard = useRequestGuard()
const data = ref<InspectScheduler | null>(null)
const loading = ref(false)
const failed = ref('')

const load = async () => {
  const token = guard.begin()
  loading.value = true
  failed.value = ''
  try {
    const { data: payload } = await getScheduler()
    if (!guard.isCurrent(token)) return
    data.value = payload || null
  } catch (error: any) {
    if (!guard.isCurrent(token)) return
    failed.value = error?.msg || '接口不可用'
  } finally {
    if (guard.isCurrent(token)) loading.value = false
  }
}

const reload = () => {
  load()
  emit('refresh')
}

onBeforeUnmount(() => guard.invalidate())
onMounted(load)

/** 任务按下次执行时间排序；`null` 沉底。前端只排序，不改写任何时间。 */
const jobs = computed(() => {
  const list = [...(data.value?.jobs || [])]
  return list.sort((a, b) => {
    if (!a.nextRunAt && !b.nextRunAt) return a.taskId.localeCompare(b.taskId)
    if (!a.nextRunAt) return 1
    if (!b.nextRunAt) return -1
    return a.nextRunAt.localeCompare(b.nextRunAt)
  })
})
</script>

<template>
  <section class="prod-panel ins-sched">
    <div class="prod-panel__head">
      <div>
        <h3>调度器</h3>
        <p>进程内 APScheduler，每 {{ data?.syncSeconds ?? 60 }} 秒对齐一次计划表</p>
      </div>
      <div class="prod-panel__actions">
        <el-button :icon="Refresh" size="small" text :loading="loading" @click="reload">刷新</el-button>
      </div>
    </div>

    <el-alert
      v-if="failed"
      type="error"
      :closable="false"
      show-icon
      :title="`调度器状态不可用：${failed}`"
    />

    <template v-else-if="data">
      <div class="ins-sched-flags">
        <el-tag :type="data.running ? 'success' : 'warning'" effect="plain" size="small">
          {{ data.running ? '运行中' : '未运行' }}
        </el-tag>
        <el-tag :type="data.enabled ? 'info' : 'info'" effect="plain" size="small">
          {{ data.enabled ? '开关已开' : '开关已关' }}
        </el-tag>
        <el-tag type="info" effect="plain" size="small">{{ data.timezone }}</el-tag>
        <el-tag type="info" effect="plain" size="small">并发 {{ data.workers }}</el-tag>
      </div>

      <p v-if="data.error" class="ins-sched-err">{{ data.error }}</p>
      <p v-else-if="!data.running" class="ins-sched-warn">
        定时任务不会自动执行。计划里的「下次执行」只是 cron 推算值。
      </p>

      <dl class="ins-sched-meta">
        <div>
          <dt>已注册任务</dt>
          <dd class="mono">{{ data.jobCount }}</dd>
        </div>
        <div>
          <dt>最近下次执行</dt>
          <dd class="mono">{{ data.nextRunAt || '—' }}</dd>
        </div>
        <div>
          <dt>启动时间</dt>
          <dd class="mono">{{ data.startedAt ? data.startedAt.slice(5, 19) : '—' }}</dd>
        </div>
      </dl>

      <div class="ins-sched-jobs">
        <h4>注册表</h4>
        <ul v-if="jobs.length">
          <li v-for="job in jobs" :key="job.jobId">
            <span class="ins-sched-job-name">{{ job.name || job.taskId }}</span>
            <span class="mono muted">{{ job.nextRunAt || '—' }}</span>
          </li>
        </ul>
        <p v-else class="muted">没有注册任何计划：全部停用，或计划表为空。</p>
      </div>

      <p class="ins-sched-foot">
        改动计划（cron / 启用）后调度器会自动重载，不需要重启服务。环境变量
        <code>INSPECT_SCHEDULER=0</code> 可临时关掉定时执行，手工「执行」「预览」不受影响。
      </p>
    </template>
  </section>
</template>

<style scoped lang="scss">
@use '@/views/production/shared' as *;

.ins-sched {
  display: flex;
  flex-direction: column;
  gap: 8px;
  min-height: 0;
  overflow-y: auto;
}

.ins-sched-flags {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.ins-sched-err,
.ins-sched-warn {
  margin: 0;
  padding: 6px 8px;
  font-size: 12px;
  line-height: 1.6;
  border-radius: 4px;
}

.ins-sched-err {
  color: #8b2020;
  background: #fdf2f2;
  border: 1px solid #f3c9c9;
}

.ins-sched-warn {
  color: #775019;
  background: #fffaf1;
  border: 1px solid #f0d6a7;
}

.ins-sched-meta {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(96px, 1fr));
  gap: 6px 10px;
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
    font-size: 13px;
    font-weight: 600;
    color: #1f2d3d;
    overflow-wrap: anywhere;
  }
}

.ins-sched-jobs {
  h4 {
    margin: 0 0 4px;
    font-size: 12px;
    font-weight: 600;
    color: #1f2d3d;
  }

  ul {
    display: flex;
    flex-direction: column;
    gap: 2px;
    margin: 0;
    padding: 0;
    list-style: none;
  }

  li {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    padding: 3px 6px;
    font-size: 12px;
    background: #fafcff;
    border-radius: 3px;
  }
}

.ins-sched-job-name {
  min-width: 0;
  overflow: hidden;
  color: #1f2d3d;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.ins-sched-foot {
  margin: 0;
  font-size: 11px;
  line-height: 1.6;
  color: #9aa4ad;

  code {
    padding: 0 3px;
    font-size: 11px;
    background: #eef2f7;
    border-radius: 2px;
  }
}
</style>
