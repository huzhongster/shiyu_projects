<script setup lang="ts">
/**
 * 巡检告警闭环。
 *
 * ## 三条界面规则
 *
 * 1. **按钮来自 `nextStatuses`**，前端不推导状态机。后端 `TRANSITIONS` 改了，
 *    界面自动跟着变。
 * 2. **处置接口返回完整对象**，直接覆盖行，不做乐观更新。后端拒绝（`40901`
 *    非法跳转）时界面不会先变再退回。
 * 3. **关键词输入才防抖**，下拉立刻生效（生产运营 F2 的教训）。混在一起防抖，
 *    下拉会出现「选了但没查」的空窗。
 *
 * ## 汇总与列表分两个接口
 *
 * 顶部数字来自 `/alarms/stats`，**不受筛选影响**；表格来自 `/alarms`。
 * 如果共用一份数据，筛了「红灯」之后顶部就会显示 0 条待处理，看着像告警都没了。
 */
import { computed, inject, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { Bell, Refresh } from '@element-plus/icons-vue'
import {
  getAlarmStats,
  listAlarms,
  listPlans,
  type InspectAlarm,
  type InspectStats,
  type KindOption,
} from '@/api/inspect'
import { useRequestGuard } from '@/views/production/useRequestGuard.js'
import { STATUS_TAG_TYPE } from './constants'
import InspectLevelTag from './InspectLevelTag.vue'
import AlarmActionDialog from './AlarmActionDialog.vue'
import AlarmDrawer from './AlarmDrawer.vue'
import NotifyPanel from './NotifyPanel.vue'

type Mode = 'ack' | 'mute' | 'dispatch' | 'close'

const tick = inject('inspectTick', ref(0))
const route = useRoute()
const router = useRouter()

const guard = useRequestGuard()
const statsGuard = useRequestGuard()

const rows = ref<InspectAlarm[]>([])
const loading = ref(false)
const failed = ref('')

const stats = ref<InspectStats | null>(null)
const statsFailed = ref('')

const total = ref(0)
const page = ref(1)
const pageSize = ref(20)
const pages = ref(1)

const kind = ref('')
const level = ref('')
const status = ref('')
const keyword = ref('')

const kindOptions = ref<KindOption[]>([])
const planOptions = ref<{ taskId: string; name: string }[]>([])
const taskId = ref('')

const LEVEL_OPTIONS = ['红灯', '判异', '预警']
const STATUS_OPTIONS = ['待处理', '已确认', '已静默', '已派单', '已闭环']

/* ── 详情 / 处置弹窗 ─────────────────────────────────────────── */
const drawerVisible = ref(false)
const activeAlarmId = ref('')
const drawerRef = ref<InstanceType<typeof AlarmDrawer> | null>(null)

const actionVisible = ref(false)
const actionMode = ref<Mode>('ack')
const actionTarget = ref<InspectAlarm | null>(null)

const notifyVisible = ref(false)

/* ── 数据加载 ────────────────────────────────────────────────── */
const load = async () => {
  const token = guard.begin()
  loading.value = true
  failed.value = ''
  try {
    const result = await listAlarms({
      kind: kind.value,
      level: level.value,
      status: status.value,
      keyword: keyword.value.trim(),
      taskId: taskId.value,
      page: page.value,
      pageSize: pageSize.value,
    })
    if (!guard.isCurrent(token)) return
    rows.value = result.items
    total.value = result.total
    pages.value = result.pages
  } catch (error: any) {
    if (!guard.isCurrent(token)) return
    failed.value = error?.msg || '接口不可用'
  } finally {
    if (guard.isCurrent(token)) loading.value = false
  }
}

const loadStats = async () => {
  const token = statsGuard.begin()
  statsFailed.value = ''
  try {
    const { data } = await getAlarmStats()
    if (!statsGuard.isCurrent(token)) return
    stats.value = data || null
  } catch (error: any) {
    if (!statsGuard.isCurrent(token)) return
    statsFailed.value = error?.msg || '接口不可用'
  }
}

const loadOptions = async () => {
  try {
    const plans = await listPlans()
    kindOptions.value = plans.kinds
    planOptions.value = plans.items.map((plan) => ({ taskId: plan.taskId, name: plan.name }))
  } catch {
    // 下拉是辅助信息，报错由列表接口统一显示
  }
}

/** 关键词：300ms 防抖，避免每敲一个字打一次后端。 */
let keywordTimer: ReturnType<typeof setTimeout> | null = null
watch(keyword, () => {
  if (keywordTimer) clearTimeout(keywordTimer)
  keywordTimer = setTimeout(() => {
    page.value = 1
    load()
  }, 300)
})

watch([kind, level, status, taskId, pageSize], () => {
  page.value = 1
  load()
})
watch(page, load)

/** 任一筛选变化都重拉一次汇总？不必：汇总本来就不看筛选。只在刷新时拉。 */
const refreshAll = () => {
  load()
  loadStats()
}

watch(tick, refreshAll)

onBeforeUnmount(() => {
  guard.invalidate()
  statsGuard.invalidate()
  if (keywordTimer) clearTimeout(keywordTimer)
})

/** 顶部汇总条。缺的键显示 0，但**不伪造**：真取不到就整条不显示。 */
const chips = computed(() => {
  const data = stats.value
  if (!data) return []
  return [
    { label: '告警总数', value: data.total, hint: '所有状态' },
    { label: '待处理', value: data.byStatus?.待处理 ?? data.pending, hint: '待处理状态；待闭环含已确认/已派单' },
    { label: '红灯', value: data.byLevel?.红灯 || 0, hint: '最高等级' },
    { label: '判异', value: data.byLevel?.判异 || 0, hint: 'SPC / CPK 判异' },
    { label: '已派单', value: data.byStatus?.已派单 || 0, hint: '整改中' },
    { label: '已闭环', value: data.byStatus?.已闭环 || 0, hint: '已结束' },
  ]
})

/* ── 交互 ────────────────────────────────────────────────────── */
const statusType = (value: string) => (STATUS_TAG_TYPE as any)[value] || 'info'
const shortTime = (value: string | null) => (value ? value.slice(5, 16) : '—')

/** 顶部汇总里涉及报警/红灯/判异的数字用红色强调。 */
const alarmChip = (label: string) => ['待处理', '红灯', '判异'].includes(label)

/** 红灯、判异行给整行浅红底，扫表时先看到最严重的那几条。 */
const alarmRowClass = ({ row }: { row: InspectAlarm }) => {
  if (row.level === '红灯') return 'ins-alarm-row--red'
  if (row.level === '判异') return 'ins-alarm-row--abnormal'
  return ''
}

const openDetail = (row: InspectAlarm) => {
  activeAlarmId.value = row.alarmId
  drawerVisible.value = true
  // 让地址栏记住当前告警：刷新 / 分享都能回到同一条
  if (String(route.query.alarm || '') !== row.alarmId) {
    router.replace({ path: '/inspect/alarms', query: { ...route.query, alarm: row.alarmId } })
  }
}

const openAction = (row: InspectAlarm, mode: Mode) => {
  actionTarget.value = row
  actionMode.value = mode
  actionVisible.value = true
}

/** 行内快捷按钮：只放「确认」和「派单」，静默 / 闭环进详情页操作。 */
const QUICK: { mode: Mode; label: string; status: string }[] = [
  { mode: 'ack', label: '确认', status: '已确认' },
  { mode: 'dispatch', label: '派单', status: '已派单' },
  { mode: 'close', label: '闭环', status: '已闭环' },
]

const quickOf = (row: InspectAlarm) => {
  const allowed = new Set(row.nextStatuses || [])
  return QUICK.filter((item) => allowed.has(item.status))
}

/** 处置完成：覆盖行 + 刷新汇总 + 刷新抽屉（`nextStatuses` 变了）。 */
const onSaved = async (updated: InspectAlarm) => {
  const index = rows.value.findIndex((item) => item.alarmId === updated.alarmId)
  if (index >= 0) rows.value[index] = { ...rows.value[index], ...updated }
  loadStats()
  tick.value += 1
  const drawer = drawerRef.value
  if (drawer && drawerVisible.value) drawer.reload()
  // 行不在当前页（例如状态筛选后已不匹配）时只更新抽屉，不必强行重排列表
  if (index < 0) ElMessage.info('这条告警已不在当前筛选结果里，列表下次刷新会同步')
}

/** 抽屉里点按钮：把详情拿到的完整对象交给弹窗。 */
const onDrawerAction = (payload: { alarm: InspectAlarm; mode: Mode }) => {
  openAction(payload.alarm, payload.mode)
}

/** 从执行台账跳过来时带 `?alarm=`，直接打开那一条。 */
const consumeQuery = () => {
  const id = String(route.query.alarm || '').trim()
  if (!id) return
  activeAlarmId.value = id
  drawerVisible.value = true
}

watch(
  () => route.query.alarm,
  () => consumeQuery(),
)

onMounted(() => {
  refreshAll()
  loadOptions()
  consumeQuery()
})
</script>

<template>
  <section class="prod-page">
    <!-- ── 汇总条 ───────────────────────────────────────────────── -->
    <ul v-if="chips.length" class="ins-chips">
      <li
        v-for="chip in chips"
        :key="chip.label"
        :class="{ 'ins-chip--alarm': alarmChip(chip.label) }"
      >
        <span class="ins-chip-label">{{ chip.label }}</span>
        <strong class="mono ins-chip-value">{{ chip.value }}</strong>
        <span class="ins-chip-hint">{{ chip.hint }}</span>
      </li>
    </ul>
    <el-alert
      v-if="statsFailed"
      type="error"
      :closable="false"
      show-icon
      :title="`告警汇总不可用：${statsFailed}`"
    />

    <!-- ── 筛选条 ───────────────────────────────────────────────── -->
    <div class="prod-filter-bar">
      <el-input
        v-model="keyword"
        placeholder="搜标题 / 对象 / 规则"
        clearable
        size="small"
        style="width: 190px"
      />

      <el-select v-model="level" placeholder="全部等级" clearable size="small" style="width: 110px">
        <el-option v-for="item in LEVEL_OPTIONS" :key="item" :label="item" :value="item" />
      </el-select>

      <el-select v-model="status" placeholder="全部状态" clearable size="small" style="width: 110px">
        <el-option v-for="item in STATUS_OPTIONS" :key="item" :label="item" :value="item" />
      </el-select>

      <el-select v-model="kind" placeholder="全部种类" clearable size="small" style="width: 120px">
        <el-option v-for="item in kindOptions" :key="item.kind" :label="item.name" :value="item.kind" />
      </el-select>

      <el-select v-model="taskId" placeholder="全部计划" clearable size="small" style="width: 170px">
        <el-option v-for="item in planOptions" :key="item.taskId" :label="item.name" :value="item.taskId" />
      </el-select>

      <span class="filter-spacer" />

      <el-button :icon="Bell" size="small" @click="notifyVisible = true">通知通道</el-button>
      <el-button :icon="Refresh" size="small" :loading="loading" @click="refreshAll">刷新</el-button>
    </div>

    <!-- ── 告警列表 ─────────────────────────────────────────────── -->
    <div class="prod-grid">
      <el-alert
        v-if="failed"
        type="error"
        :closable="false"
        show-icon
        :title="`告警列表不可用：${failed}`"
      />

      <section class="prod-panel ins-panel--fill">
        <div class="prod-panel__head">
          <div>
            <h3>告警台账</h3>
            <p>共 {{ total }} 条；同一指纹重复命中只累加次数，不重复开单</p>
          </div>
        </div>

        <div class="ins-table">
          <el-table
            v-if="rows.length || loading"
            v-loading="loading"
            :data="rows"
            size="small"
            row-key="alarmId"
            :row-class-name="alarmRowClass"
            border
            height="100%"
            empty-text="没有符合条件的告警"
            @row-click="openDetail"
          >
            <el-table-column label="等级" width="72" align="center">
              <template #default="{ row }">
                <InspectLevelTag :level="row.level" />
              </template>
            </el-table-column>

            <el-table-column label="告警" min-width="260">
              <template #default="{ row }">
                <div class="ins-cell">
                  <strong>{{ row.title }}</strong>
                  <div class="ins-cell-sub">
                    <el-tag size="small" effect="plain">{{ row.kindName }}</el-tag>
                    <span class="mono muted">{{ row.subject }}</span>
                  </div>
                </div>
              </template>
            </el-table-column>

            <el-table-column label="指标" min-width="150">
              <template #default="{ row }">
                <div class="ins-cell">
                  <span class="mono">{{ row.value || '—' }}<span v-if="row.unit" class="muted"> {{ row.unit }}</span></span>
                  <span class="muted ins-small">阈值 {{ row.threshold || '—' }}</span>
                </div>
              </template>
            </el-table-column>

            <el-table-column label="状态" width="86" align="center">
              <template #default="{ row }">
                <el-tag size="small" :type="statusType(row.status)" effect="dark">{{ row.status }}</el-tag>
              </template>
            </el-table-column>

            <el-table-column label="次数" width="66" align="right">
              <template #default="{ row }"><span class="mono">{{ row.occurCount }}</span></template>
            </el-table-column>

            <el-table-column label="首次 / 最近" width="118">
              <template #default="{ row }">
                <div class="ins-cell">
                  <span class="mono ins-small">{{ shortTime(row.firstSeenAt) }}</span>
                  <span class="mono ins-small muted">{{ shortTime(row.lastSeenAt) }}</span>
                </div>
              </template>
            </el-table-column>

            <el-table-column label="整改号" width="132">
              <template #default="{ row }">
                <span v-if="row.rectifyNo" class="mono ins-small">{{ row.rectifyNo }}</span>
                <span v-else class="muted">—</span>
              </template>
            </el-table-column>

            <el-table-column label="操作" width="150" align="right">
              <template #default="{ row }">
                <el-button
                  v-for="item in quickOf(row)"
                  :key="item.mode"
                  link
                  type="primary"
                  size="small"
                  @click.stop="openAction(row, item.mode)"
                >
                  {{ item.label }}
                </el-button>
                <el-button link size="small" @click.stop="openDetail(row)">详情</el-button>
              </template>
            </el-table-column>
          </el-table>
        </div>

        <div v-if="total > pageSize" class="ins-pager">
          <el-pagination
            v-model:current-page="page"
            v-model:page-size="pageSize"
            :total="total"
            :page-sizes="[20, 50, 100]"
            layout="total, sizes, prev, pager, next"
            background
            small
          />
          <span class="muted">共 {{ pages }} 页</span>
        </div>
      </section>
    </div>

    <AlarmDrawer
      ref="drawerRef"
      v-model="drawerVisible"
      :alarm-id="activeAlarmId"
      @action="onDrawerAction"
    />
    <AlarmActionDialog
      v-model="actionVisible"
      :alarm="actionTarget"
      :mode="actionMode"
      @saved="onSaved"
    />
    <NotifyPanel v-model="notifyVisible" />
  </section>
</template>

<style scoped lang="scss">
@use '@/views/production/shared' as *;

.ins-chips {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(112px, 1fr));
  gap: 8px;
  margin: 0;
  padding: 0;
  list-style: none;
  flex: 0 0 auto;

  li {
    min-width: 0;
    padding: 6px 9px;
    background: #fff;
    border: 1px solid var(--el-border-color-lighter);
    border-radius: 4px;
  }
}

.ins-chip-label {
  display: block;
  font-size: 11px;
  color: #6b7785;
}

.ins-chip-value {
  display: block;
  margin-top: 1px;
  font-size: 17px;
  font-weight: 600;
  line-height: 1.2;
  color: #1f2d3d;
}

.ins-chip-hint {
  display: block;
  margin-top: 1px;
  overflow: hidden;
  font-size: 11px;
  color: #9aa4ad;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.ins-chip--alarm {
  border-color: #f0b4ae !important;
  background: #fff5f4 !important;
  box-shadow: inset 3px 0 0 #d92d20;

  .ins-chip-label {
    color: #b42318;
    font-weight: 600;
  }

  .ins-chip-value {
    color: #c62828;
  }

  .ins-chip-hint {
    color: #c2685f;
  }
}

.prod-grid {
  grid-template-columns: minmax(0, 1fr);
}

.ins-panel--fill {
  display: flex;
  flex-direction: column;
  min-height: 0;
}

.ins-table {
  flex: 1;
  min-height: 240px;
  overflow: hidden;

  :deep(.el-table__row) {
    cursor: pointer;
  }

  :deep(.ins-alarm-row--red) > td {
    background: #fff1f0 !important;
  }

  :deep(.ins-alarm-row--red:hover) > td {
    background: #ffe4e1 !important;
  }

  :deep(.ins-alarm-row--red > td:first-child) {
    box-shadow: inset 3px 0 0 #c62828;
  }

  :deep(.ins-alarm-row--red .ins-cell strong) {
    color: #b42318;
  }

  :deep(.ins-alarm-row--abnormal) > td {
    background: #fff4f0 !important;
  }

  :deep(.ins-alarm-row--abnormal:hover) > td {
    background: #ffe9e1 !important;
  }

  :deep(.ins-alarm-row--abnormal > td:first-child) {
    box-shadow: inset 3px 0 0 #d92d20;
  }

  :deep(.ins-alarm-row--abnormal .ins-cell strong) {
    color: #b42318;
  }
}

.ins-cell {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}

.ins-cell-sub {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  font-size: 12px;
}

.ins-small {
  font-size: 11px;
}

.ins-pager {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: flex-end;
  gap: 8px;
  padding-top: 8px;
  flex: 0 0 auto;
}
</style>
