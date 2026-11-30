<script setup lang="ts">
/**
 * 例行化巡检中心 —— 三个子页的公共外壳。
 *
 * 结构对齐 `views/production/index.vue`：一级菜单落在这里，子页各自一条路由
 * （`/inspect/plan`、`/inspect/runs`、`/inspect/alarms`），**不用「一条路由 +
 * store 切状态」**。原因是这三页都带筛选条件（种类 / 等级 / 状态 / 分页），
 * 走路由 + query 才能分享链接、刷新后还停在原地。
 *
 * ## 头部 KPI 只读 `/overview` 一个接口
 *
 * 三个页面都要显示「6 条计划 / 今日命中 / 待处理告警 / 下次执行」，如果每页
 * 各拉一次就是三份口径。这里统一拉一次，子页通过 `inject('inspectTick')`
 * 触发刷新 —— 子页里点了「试跑」，通知外壳把 KPI 一起刷新，不用父子互传
 * 事件。
 *
 * ## `scheduler.running=false` 不是「没数据」
 *
 * 它是「定时任务不会自己跑」。这种情况必须显式提示，否则用户看到计划列表
 * 里的 `nextRunAt` 会以为到点就会执行 —— 那是 cron 推算值，进程内没有注册
 * 任何 job 时它永远不会发生。
 */
import { computed, onBeforeUnmount, onMounted, provide, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { Bell, Calendar, Refresh, Tickets } from '@element-plus/icons-vue'
import { getOverview, type InspectOverview } from '@/api/inspect'
import { useRequestGuard } from '@/views/production/useRequestGuard.js'

const route = useRoute()
const router = useRouter()
// 切到别的菜单时这一发 `/overview` 可能还在路上，回来不许写状态
const guard = useRequestGuard()

const overview = ref<InspectOverview | null>(null)
const loading = ref(false)
const failed = ref('')

/**
 * 手动刷新计数器。子页 `inject` 它并 `watch` —— 子页写完数据后 `tick += 1`，
 * 外壳重新拉 KPI。**不用 provide 一个函数**：那样父子生命周期绑太死，子页
 * 卸载后外壳还持有它的闭包。
 */
const tick = ref(0)
provide('inspectTick', tick)

const TABS = [
  { key: 'plan', label: '巡检计划与调度', icon: Calendar },
  { key: 'runs', label: '巡检执行台账', icon: Tickets },
  { key: 'alarms', label: '巡检告警闭环', icon: Bell },
]

/** 头部「待处理告警」使用严格待处理状态，不把已确认/已派单算进来。 */
const alarmPending = computed(() => {
  const alerts = overview.value?.alarms
  if (!alerts) return 0
  return alerts.byStatus?.['待处理'] ?? alerts.pending ?? 0
})

/** 涉及报警的汇总数字用红色强调。 */
const chipClass = (label: string) => (label.includes('告警') ? 'ins-chip--alarm' : '')

/** 当前子页。取路径最后一段，未知段落回落 `plan`（与路由默认重定向一致）。 */
const active = computed(() => {
  const seg = String(route.path || '').split('/').filter(Boolean).pop() || 'plan'
  return TABS.some((tab) => tab.key === seg) ? seg : 'plan'
})

const onTab = (key: string | number) => {
  if (String(key) === active.value) return
  router.push(`/inspect/${key}`)
}

/** 头部四个 KPI。取不到就是 `—`，**不补 0**。 */
const chips = computed(() => {
  const o = overview.value
  if (!o) return []
  const next = o.nextRun
  return [
    { label: '启用计划', value: `${o.tasks.enabled}/${o.tasks.total}`, hint: `覆盖 ${o.tasks.kinds} 类巡检` },
    { label: '24h 执行', value: String(o.runs24h.total), hint: `${o.runs24h.ok} 成功 · ${o.runs24h.skipped} 跳过` },
    { label: '24h 命中', value: String(o.runs24h.hits), hint: `其中新增 ${o.runs24h.newHits} 条` },
    { label: '待处理告警', value: String(o.alarms.byStatus?.['待处理'] ?? o.alarms.pending), hint: `待闭环 ${o.alarms.pending} · 共 ${o.alarms.total} 条` },
    {
      label: '下次执行',
      value: next?.at ? String(next.at).slice(11, 16) : '—',
      hint: next?.name || '没有启用的计划',
    },
  ]
})

const load = async () => {
  const token = guard.begin()
  loading.value = true
  failed.value = ''
  try {
    const { data } = await getOverview()
    if (!guard.isCurrent(token)) return
    overview.value = data || null
  } catch (error: any) {
    if (!guard.isCurrent(token)) return
    failed.value = error?.msg || '接口不可用'
  } finally {
    if (guard.isCurrent(token)) loading.value = false
  }
}

const refresh = () => {
  tick.value += 1
  load()
}

onMounted(load)
onBeforeUnmount(() => guard.invalidate())
</script>

<template>
  <div class="ins-page">
    <!-- ── 头部：标题 + 调度器状态 + KPI ───────────────────────────── -->
    <header class="ins-head">
      <div class="ins-head-main">
        <div>
          <h2>例行化巡检中心</h2>
          <p>按 cron 定时跑 6 类巡检，命中的异常进告警台账，由人确认 / 静默 / 派单 / 闭环</p>
        </div>
        <div class="ins-head-side">
          <el-tag
            v-if="overview?.scheduler?.running"
            type="success"
            effect="plain"
            size="small"
          >
            调度器运行中 · {{ overview.scheduler.jobCount }} 个任务
          </el-tag>
          <el-tooltip
            v-else
            :content="overview?.scheduler?.error || '调度器未启动：定时任务不会自动执行（INSPECT_SCHEDULER=0 或进程内未启用）'"
            placement="bottom"
          >
            <el-tag type="warning" effect="plain" size="small">调度器未运行</el-tag>
          </el-tooltip>
          <span v-if="loading" class="ins-hint">加载中…</span>
          <el-button :icon="Refresh" size="small" :loading="loading" @click="refresh">刷新</el-button>
        </div>
      </div>

      <ul v-if="chips.length" class="ins-chips">
        <li
          v-for="chip in chips"
          :key="chip.label"
          :class="chipClass(chip.label)"
        >
          <span class="ins-chip-label">{{ chip.label }}</span>
          <strong class="ins-chip-value mono">{{ chip.value }}</strong>
          <span class="ins-chip-hint">{{ chip.hint }}</span>
        </li>
      </ul>

      <el-alert
        v-if="failed"
        class="ins-alert"
        type="error"
        :closable="false"
        show-icon
        :title="`总览不可用：${failed}`"
      />
    </header>

    <!-- ── 子页切换 ─────────────────────────────────────────────── -->
    <nav class="ins-tabs" role="tablist" aria-label="巡检中心页面">
      <button
        v-for="tab in TABS"
        :key="tab.key"
        type="button"
        class="ins-tab"
        :class="{
          'is-active': active === tab.key,
          'is-alarm': tab.key === 'alarms',
        }"
        role="tab"
        :aria-selected="active === tab.key"
        @click="onTab(tab.key)"
      >
        <el-icon class="ins-tab__icon"><component :is="tab.icon" /></el-icon>
        <span>{{ tab.label }}</span>
        <span
          v-if="tab.key === 'alarms' && alarmPending > 0"
          class="ins-tab__badge"
        >
          {{ alarmPending }}
        </span>
      </button>
    </nav>

    <div class="ins-body">
      <router-view />
    </div>
  </div>
</template>

<style scoped lang="scss">
@use '@/views/production/shared' as *;

.ins-page {
  display: flex;
  flex-direction: column;
  width: 100%;
  height: 100%;
  min-width: 0;
  min-height: 0;
  overflow: hidden;
  background: #f4f7fb;
}

.ins-head {
  flex: 0 0 auto;
  padding: 12px 14px 0;
  background: #fff;
  border-bottom: 1px solid var(--el-border-color-lighter);
}

.ins-head-main {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-start;
  justify-content: space-between;
  gap: 8px 16px;

  h2 {
    margin: 0;
    font-size: 17px;
    font-weight: 600;
    color: #1f2d3d;
  }

  p {
    margin: 4px 0 0;
    font-size: 12px;
    line-height: 1.6;
    color: #6b7785;
  }
}

.ins-head-side {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.ins-hint {
  font-size: 12px;
  color: #9aa4ad;
}

/* KPI 条：等价于卡片的紧凑版，一行放下五个 */
.ins-chips {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
  gap: 8px 12px;
  margin: 10px 0 0;
  padding: 0;
  list-style: none;

  li {
    min-width: 0;
    padding: 8px 10px;
    border: 1px solid var(--el-border-color-lighter);
    border-radius: 5px;
    background: #fafcff;
  }
}

.ins-chip-label {
  display: block;
  font-size: 11px;
  color: #6b7785;
}

.ins-chip-value {
  display: block;
  margin-top: 2px;
  font-size: 19px;
  font-weight: 600;
  line-height: 1.2;
  color: #1f2d3d;
}

.ins-chip-hint {
  display: block;
  margin-top: 2px;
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

.ins-alert {
  margin: 10px 0 0;
}

.ins-tabs {
  flex: 0 0 auto;
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  padding: 10px 14px;
  overflow-x: auto;
  background: #fff;
  border-bottom: 1px solid var(--el-border-color-lighter);
}

.ins-tab {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  padding: 8px 16px;
  border: 1px solid #cfdced;
  border-radius: 8px;
  background: #f8fbff;
  color: #3e5366;
  font-size: 13px;
  font-weight: 600;
  white-space: nowrap;
  cursor: pointer;
  transition:
    color 0.18s ease,
    background 0.18s ease,
    border-color 0.18s ease,
    box-shadow 0.18s ease,
    transform 0.18s ease;

  &:hover {
    color: #1d6fbf;
    border-color: #7eb6ec;
    background: #edf6ff;
    box-shadow: 0 3px 10px rgb(47 126 216 / 12%);
    transform: translateY(-1px);
  }

  &:focus-visible {
    outline: 2px solid var(--c-primary);
    outline-offset: 2px;
  }

  &.is-active {
    color: #fff;
    border-color: #2f7ed8;
    background: linear-gradient(135deg, #2f7ed8 0%, #1f5fa8 100%);
    box-shadow: 0 4px 14px rgb(47 126 216 / 28%);
  }

  &.is-alarm {
    color: #b42318;
    border-color: #efb1aa;
    background: #fff4f2;

    &:hover {
      color: #a5150b;
      border-color: #e07a72;
      background: #ffe9e6;
    }

    &.is-active {
      color: #fff;
      border-color: #c62828;
      background: linear-gradient(135deg, #d92d20 0%, #a5150b 100%);
      box-shadow: 0 4px 14px rgb(217 45 32 / 30%);
    }
  }
}

.ins-tab__icon {
  font-size: 15px;
}

.ins-tab__badge {
  min-width: 18px;
  padding: 0 5px;
  border-radius: 999px;
  background: #d92d20;
  color: #fff;
  font-size: 11px;
  font-weight: 700;
  line-height: 18px;
  text-align: center;
}

.ins-tab.is-alarm.is-active .ins-tab__badge {
  background: #fff;
  color: #b42318;
}

/* 子页自己滚：外壳只负责分配高度 */
.ins-body {
  flex: 1;
  min-width: 0;
  min-height: 0;
  display: flex;
  overflow: hidden;

  > :deep(*) {
    flex: 1;
    min-width: 0;
    min-height: 0;
  }
}
</style>
