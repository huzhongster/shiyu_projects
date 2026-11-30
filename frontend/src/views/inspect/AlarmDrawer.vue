<script setup lang="ts">
/**
 * 告警详情抽屉。
 *
 * ## 正文与时间线都来自后端
 *
 * `title` / `detail` / `metric` / `value` / `threshold` 是巡检在**命中那一刻**
 * 写进库的观测快照。所以这里不做任何再加工：不回查 MES、不重新格式化数字，
 * 否则「台账里的数和详情里的数」会随数据变化而分叉，事后追责说不清。
 *
 * ## 按钮只按 `nextStatuses` 渲染
 *
 * 状态机在后端（`TRANSITIONS`）。前端如果自己写「已闭环就不显示按钮」，后端
 * 加了新状态就会漏；反过来漏了限制就会点出 409。所以这里**完全照抄**后端给的
 * 出口集合，多一个不显示，少一个也不自作聪明。
 */
import { computed, ref, watch } from 'vue'
import { getAlarm, type InspectAlarm } from '@/api/inspect'
import { STATUS_TAG_TYPE } from './constants'
import InspectLevelTag from './InspectLevelTag.vue'

type Mode = 'ack' | 'mute' | 'dispatch' | 'close'

const props = defineProps<{
  modelValue: boolean
  alarmId: string
}>()

const emit = defineEmits<{
  (event: 'update:modelValue', value: boolean): void
  (event: 'action', payload: { alarm: InspectAlarm; mode: Mode }): void
}>()

const visible = computed({
  get: () => props.modelValue,
  set: (value: boolean) => emit('update:modelValue', value),
})

const alarm = ref<InspectAlarm | null>(null)
const loading = ref(false)
const failed = ref('')

const load = async () => {
  if (!props.alarmId) return
  loading.value = true
  failed.value = ''
  try {
    alarm.value = await getAlarm(props.alarmId)
  } catch (error: any) {
    alarm.value = null
    failed.value = error?.msg || '接口不可用'
  } finally {
    loading.value = false
  }
}

watch(
  () => [props.modelValue, props.alarmId] as const,
  ([open]) => {
    if (open) load()
  },
  { immediate: true },
)

/** 父组件处置完成后调这个刷新（返回值是旧的，抽屉要拿最新的 `nextStatuses`）。 */
defineExpose({ reload: load })

const ACTIONS: { mode: Mode; label: string; status: string }[] = [
  { mode: 'ack', label: '确认', status: '已确认' },
  { mode: 'mute', label: '静默', status: '已静默' },
  { mode: 'dispatch', label: '派单', status: '已派单' },
  { mode: 'close', label: '闭环', status: '已闭环' },
]

/** 只保留后端允许的目标状态对应的按钮。 */
const buttons = computed(() => {
  const allowed = new Set(alarm.value?.nextStatuses || [])
  return ACTIONS.filter((item) => allowed.has(item.status))
})

const statusType = (value: string) => (STATUS_TAG_TYPE as any)[value] || 'info'

/** 流转动作 → 中文。未知动作原样显示（后端新加动作时不会变成空白）。 */
const ACTION_TEXT: Record<string, string> = {
  created: '巡检命中，自动建单',
  ack: '确认',
  mute: '静默',
  dispatch: '派单',
  close: '闭环',
  auto_resolve: '巡检判定已恢复，自动闭环',
  notify: '已发送通知',
  notify_failed: '通知发送失败',
  plan_update: '计划变更',
}

const actionText = (value: string) => ACTION_TEXT[value] || value

const shortTime = (value: string | null) => (value ? value.slice(5, 19) : '—')

const trigger = (mode: Mode) => {
  if (alarm.value) emit('action', { alarm: alarm.value, mode })
}
</script>

<template>
  <el-drawer v-model="visible" size="680px" :with-header="false" append-to-body>
    <div class="ins-drawer">
      <header class="ins-drawer-head">
        <div>
          <h3>告警详情</h3>
          <p class="mono">{{ alarmId }}</p>
        </div>
        <el-tag v-if="alarm" size="small" :type="statusType(alarm.status)" effect="dark">
          {{ alarm.status }}
        </el-tag>
      </header>

      <el-alert v-if="failed" type="error" :closable="false" show-icon :title="`详情不可用：${failed}`" />

      <div v-else-if="alarm" v-loading="loading" class="ins-drawer-body">
        <!-- 标题区 -->
        <div
          class="ins-title"
          :class="alarm.level === '红灯' ? 'is-red' : alarm.level === '判异' ? 'is-abnormal' : ''"
        >
          <div class="ins-title-head">
            <InspectLevelTag :level="alarm.level" />
            <strong>{{ alarm.title }}</strong>
            <el-tag v-if="alarm.autoResolved" size="small" type="success" effect="plain">自动闭环</el-tag>
          </div>
          <p class="ins-title-detail">{{ alarm.detail }}</p>
          <div class="ins-title-tags">
            <el-tag size="small" effect="plain">{{ alarm.kindName }}</el-tag>
            <span class="mono ins-muted">对象 {{ alarm.subject }}</span>
            <span class="mono ins-muted">规则 {{ alarm.ruleCode }}</span>
            <span v-if="alarm.ruleName" class="ins-muted">{{ alarm.ruleName }}</span>
          </div>
        </div>

        <!-- 处置按钮：完全由 nextStatuses 决定 -->
        <div class="ins-actions">
          <el-button
            v-for="item in buttons"
            :key="item.mode"
            size="small"
            :type="item.mode === 'close' ? 'success' : item.mode === 'dispatch' ? 'primary' : 'default'"
            @click="trigger(item.mode)"
          >
            {{ item.label }}
          </el-button>
          <span v-if="!buttons.length" class="ins-muted">已闭环，没有可执行的状态流转</span>
        </div>

        <!-- 观测值 -->
        <dl class="ins-kv">
          <div><dt>指标</dt><dd>{{ alarm.metric || '—' }}</dd></div>
          <div><dt>实测值</dt><dd class="mono">{{ alarm.value || '—' }}<span v-if="alarm.unit" class="ins-muted"> {{ alarm.unit }}</span></dd></div>
          <div><dt>阈值</dt><dd class="mono">{{ alarm.threshold || '—' }}</dd></div>
          <div><dt>去重桶</dt><dd class="mono">{{ alarm.bucket || '—' }}</dd></div>
          <div><dt>命中次数</dt><dd class="mono">{{ alarm.occurCount }}</dd></div>
          <div><dt>首次命中</dt><dd class="mono">{{ shortTime(alarm.firstSeenAt) }}</dd></div>
          <div><dt>最近命中</dt><dd class="mono">{{ shortTime(alarm.lastSeenAt) }}</dd></div>
          <div><dt>通知次数</dt><dd class="mono">{{ alarm.notifyCount }}</dd></div>
          <div><dt>最近通知</dt><dd class="mono">{{ shortTime(alarm.lastNotifyAt) }}</dd></div>
          <div><dt>整改号</dt><dd class="mono">{{ alarm.rectifyNo || '—' }}</dd></div>
        </dl>

        <!-- 人工处置痕迹 -->
        <section v-if="alarm.ackBy || alarm.dispatchPerson || alarm.closedBy || alarm.muteUntil" class="ins-section">
          <h4>处置情况</h4>
          <dl class="ins-kv">
            <div v-if="alarm.ackAt"><dt>确认</dt><dd>{{ alarm.ackBy }} · {{ shortTime(alarm.ackAt) }}</dd></div>
            <div v-if="alarm.muteUntil"><dt>静默至</dt><dd class="mono">{{ shortTime(alarm.muteUntil) }}<span v-if="alarm.muteBy" class="ins-muted"> · {{ alarm.muteBy }}</span></dd></div>
            <div v-if="alarm.dispatchPerson"><dt>责任人</dt><dd>{{ alarm.dispatchDept ? `${alarm.dispatchDept} · ` : '' }}{{ alarm.dispatchPerson }}</dd></div>
            <div v-if="alarm.planFinish"><dt>计划完成</dt><dd class="mono">{{ alarm.planFinish }}</dd></div>
            <div v-if="alarm.dispatchMeasure"><dt>整改措施</dt><dd>{{ alarm.dispatchMeasure }}</dd></div>
            <div v-if="alarm.closedAt"><dt>闭环</dt><dd>{{ alarm.closedBy || '—' }} · {{ shortTime(alarm.closedAt) }}</dd></div>
            <div v-if="alarm.closeNote"><dt>闭环说明</dt><dd>{{ alarm.closeNote }}</dd></div>
            <div v-if="alarm.ackNote"><dt>确认备注</dt><dd>{{ alarm.ackNote }}</dd></div>
          </dl>
        </section>

        <!-- 时间线：只增不改 -->
        <section class="ins-section">
          <h4>流转记录（{{ alarm.actions?.length || 0 }}）</h4>
          <ul v-if="alarm.actions?.length" class="ins-timeline">
            <li v-for="item in alarm.actions" :key="item.id">
              <span class="ins-timeline-dot" />
              <div class="ins-timeline-body">
                <div class="ins-timeline-head">
                  <strong>{{ actionText(item.action) }}</strong>
                  <span class="mono ins-muted">{{ shortTime(item.at) }}</span>
                  <span v-if="item.operator" class="ins-muted">{{ item.operator }}</span>
                </div>
                <p v-if="item.note" class="ins-timeline-note">{{ item.note }}</p>
                <p v-if="item.action === 'notify_failed' && item.meta?.error" class="ins-timeline-note is-error">
                  {{ item.meta.error }}
                </p>
              </div>
            </li>
          </ul>
          <p v-else class="ins-muted">没有流转记录</p>
        </section>

        <!-- 原始快照 -->
        <section v-if="alarm.payload" class="ins-section">
          <h4>命中快照</h4>
          <pre class="ins-meta">{{ JSON.stringify(alarm.payload, null, 2) }}</pre>
        </section>
      </div>

      <el-empty v-else description="没有告警详情" />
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

.ins-title {
  padding: 8px 10px;
  background: #fafcff;
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 4px;

  &.is-red {
    border-color: #f0b4ae;
    background: #fff5f4;
    box-shadow: inset 3px 0 0 #c62828;
  }

  &.is-abnormal {
    border-color: #f2b8a8;
    background: #fff6f2;
    box-shadow: inset 3px 0 0 #d92d20;
  }
}

.ins-title-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  font-size: 14px;
  color: #1f2d3d;
}

.ins-title-detail {
  margin: 6px 0 0;
  font-size: 12px;
  line-height: 1.65;
  color: #4a5b6d;
}

.ins-title-tags {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px 12px;
  margin-top: 6px;
  font-size: 12px;
}

.ins-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.ins-kv {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(140px, 1fr));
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

.ins-section {
  h4 {
    margin: 0 0 6px;
    font-size: 13px;
    font-weight: 600;
    color: #1f2d3d;
  }
}

.ins-timeline {
  display: flex;
  flex-direction: column;
  gap: 8px;
  margin: 0;
  padding: 0 0 0 4px;
  list-style: none;

  li {
    display: flex;
    gap: 8px;
  }
}

.ins-timeline-dot {
  flex: 0 0 auto;
  width: 7px;
  height: 7px;
  margin-top: 5px;
  background: var(--el-color-primary);
  border-radius: 50%;
}

.ins-timeline-body {
  min-width: 0;
}

.ins-timeline-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px 10px;
  font-size: 12px;
  color: #1f2d3d;
}

.ins-timeline-note {
  margin: 2px 0 0;
  font-size: 12px;
  line-height: 1.6;
  color: #4a5b6d;

  &.is-error {
    color: #d43030;
  }
}

.ins-meta {
  margin: 0;
  padding: 8px 10px;
  max-height: 240px;
  overflow: auto;
  font-family: var(--el-font-family-mono, monospace);
  font-size: 12px;
  line-height: 1.55;
  color: #4a5b6d;
  background: #f7f9fc;
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 4px;
}

.ins-muted {
  font-size: 12px;
  color: #9aa4ad;
}
</style>
