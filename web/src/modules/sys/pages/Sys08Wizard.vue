<script setup lang="ts">
/**
 * SYS-08 初始化向导
 *
 * 数据来自 `GET /init-status`：steps[{key,title,desc,done,doneCount,totalCount,link}]，
 * 汇总 doneCount / totalCount / percent。
 */
import { computed, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'

import AppTag from '@/components/ui/AppTag.vue'
import { useAppStore } from '@/app/store'
import { initApi } from '@/services/sysApi'
import type { InitStatus } from '@/services/sysApi'
import CfgButton from '@/modules/cfg/components/CfgButton.vue'
import CfgIcon from '@/modules/cfg/components/CfgIcon.vue'
import CfgLayout from '@/modules/cfg/components/CfgLayout.vue'
import { useAsyncData } from '@/modules/cfg/composables/useAsyncData'
import '@/modules/cfg/cfg.css'
import '@/modules/sys/sys.css'

const router = useRouter()
const store = useAppStore()

const blank: InitStatus = { steps: [], doneCount: 0, totalCount: 0, percent: 0 }
const { data, loading, error, reload } = useAsyncData(() => initApi.status(), blank)

const activeKey = ref('')

watch(
  data,
  (value) => {
    if (activeKey.value && value.steps.some((step) => step.key === activeKey.value)) return
    const pending = value.steps.find((step) => !step.done) ?? value.steps[0]
    activeKey.value = pending?.key ?? ''
  },
  { immediate: true },
)

const activeStep = computed(() => data.value.steps.find((step) => step.key === activeKey.value) ?? null)
const activeIndex = computed(() => data.value.steps.findIndex((step) => step.key === activeKey.value))

const allDone = computed(() => data.value.totalCount > 0 && data.value.doneCount >= data.value.totalCount)
const pendingSteps = computed(() => data.value.steps.filter((step) => !step.done))

function stepPercent(done: number, total: number): number {
  if (!total) return 0
  return Math.min(100, Math.round((done / total) * 100))
}

function go(link: string): void {
  if (!link) {
    store.notify('该步骤暂不支持跳转', 'info')
    return
  }
  void router.push(link)
}

function next(): void {
  const index = activeIndex.value
  const nextStep = data.value.steps[index + 1]
  if (nextStep) activeKey.value = nextStep.key
  else store.notify('已经是最后一步', 'info')
}

const STEP_ICONS: Record<string, 'factory' | 'layers' | 'user' | 'check' | 'sliders' | 'hash' | 'grid' | 'inbox'> = {
  factory: 'factory',
  dept: 'layers',
  user: 'user',
  role: 'check',
  customField: 'sliders',
  numberRule: 'hash',
  layout: 'grid',
  notify: 'inbox',
}

onMounted(reload)
</script>

<template>
  <CfgLayout page-id="SYS-08" :loading="loading" :error="error" @retry="reload">
    <template #head>
      <AppTag :tone="allDone ? 'done' : 'warning'" dot>
        {{ allDone ? '初始化已完成' : `${pendingSteps.length} 项待完成` }}
      </AppTag>
      <AppTag tone="neutral">{{ data.doneCount }} / {{ data.totalCount }} 步</AppTag>
      <span class="cfg-muted">按顺序完成配置，可随时退出，完成进度会自动保留。</span>
    </template>
    <template #head-actions>
      <CfgButton variant="ghost" icon="refresh" @click="reload">重新检测</CfgButton>
      <CfgButton v-if="activeStep?.link" variant="primary" icon="arrow-up" @click="go(activeStep.link)">
        前往配置
      </CfgButton>
    </template>

    <template #left>
      <div class="cfg-panel">
        <div class="cfg-panel__head">
          初始化步骤
          <span class="cfg-muted">{{ data.percent }}%</span>
        </div>
        <div class="cfg-panel__body cfg-panel__body--tight">
          <div class="sys-steps">
            <button
              v-for="(step, index) in data.steps"
              :key="step.key"
              type="button"
              class="sys-step"
              :class="{ 'is-active': activeKey === step.key }"
              @click="activeKey = step.key"
            >
              <span class="sys-step__dot" :class="{ 'is-done': step.done }">
                <CfgIcon v-if="step.done" name="check" :size="12" />
                <template v-else>{{ index + 1 }}</template>
              </span>
              <span class="sys-step__body">
                <span class="sys-step__title">{{ step.title }}</span>
                <span class="sys-step__desc">
                  {{ step.doneCount }} 项 · {{ step.desc }}
                </span>
              </span>
            </button>
            <div v-if="data.steps.length === 0" class="cfg-empty">未获取到初始化步骤</div>
          </div>
        </div>
      </div>
    </template>

    <div class="cfg-panel">
      <div class="cfg-panel__head">
        整体进度
        <span class="cfg-muted">{{ data.doneCount }} / {{ data.totalCount }} 步已完成</span>
      </div>
      <div class="cfg-panel__body">
        <div class="cfg-meter" style="height: 10px">
          <div class="cfg-meter__bar" :style="{ width: `${data.percent}%` }" />
        </div>
        <div class="cfg-inline" style="justify-content: space-between; margin-top: var(--sp-2)">
          <span class="cfg-muted" style="font-size: var(--fs-12)">完成度 {{ data.percent }}%</span>
          <span v-if="!allDone" class="cfg-muted" style="font-size: var(--fs-12)">
            建议先完成：{{ pendingSteps[0]?.title ?? '-' }}
          </span>
        </div>
        <div v-if="allDone" class="cfg-alert" style="margin-top: var(--sp-3); background: var(--cfg-soft-bg); border-color: var(--cfg-soft-border)">
          <span class="cfg-alert__icon"><CfgIcon name="check" :size="14" /></span>
          <span class="cfg-alert__text">所有初始化步骤已完成，可以直接开始生产报工。</span>
        </div>
      </div>
    </div>

    <div class="cfg-panel">
      <div class="cfg-panel__head">
        步骤详情
        <AppTag v-if="activeStep" :tone="activeStep.done ? 'done' : 'warning'" size="sm" dot>
          {{ activeStep.done ? '已完成' : '待完成' }}
        </AppTag>
      </div>
      <div class="cfg-panel__body">
        <div v-if="!activeStep" class="cfg-empty">请选择左侧步骤</div>
        <div v-else class="cfg-stack">
          <div class="cfg-inline" style="gap: var(--sp-2)">
            <span class="cfg-stat__icon">
              <CfgIcon :name="STEP_ICONS[activeStep.key] ?? 'grid'" :size="16" />
            </span>
            <div class="cfg-stack" style="gap: 2px">
              <span class="cfg-strong" style="font-size: var(--fs-14)">{{ activeStep.title }}</span>
              <span class="cfg-muted" style="font-size: var(--fs-12)">{{ activeStep.desc }}</span>
            </div>
          </div>

          <div class="sys-progress-row">
            <span class="sys-progress-row__label">完成度</span>
            <div class="cfg-meter">
              <div
                class="cfg-meter__bar"
                :style="{ width: `${stepPercent(activeStep.doneCount, activeStep.totalCount)}%` }"
              />
            </div>
            <span class="sys-progress-row__value">
              {{ activeStep.doneCount }} 项
            </span>
          </div>

          <div class="sys-kv-grid">
            <div class="cfg-kv">
              <span class="cfg-kv__label">步骤标识</span>
              <span class="cfg-kv__value cfg-mono">{{ activeStep.key }}</span>
            </div>
            <div class="cfg-kv">
              <span class="cfg-kv__label">状态</span>
              <span class="cfg-kv__value">{{ activeStep.done ? '已完成' : '待完成' }}</span>
            </div>
            <div class="cfg-kv">
              <span class="cfg-kv__label">已配置项</span>
              <span class="cfg-kv__value">{{ activeStep.doneCount }}</span>
            </div>
            <div class="cfg-kv">
              <span class="cfg-kv__label">最低要求</span>
              <span class="cfg-kv__value">≥ {{ activeStep.totalCount }}</span>
            </div>
            <div class="cfg-kv">
              <span class="cfg-kv__label">跳转地址</span>
              <span class="cfg-kv__value cfg-mono">{{ activeStep.link || '-' }}</span>
            </div>
          </div>

          <div class="cfg-inline">
            <CfgButton
              variant="primary"
              icon="arrow-up"
              :disabled="!activeStep.link"
              @click="go(activeStep.link)"
            >
              {{ activeStep.done ? '查看该页' : '去完成这一步' }}
            </CfgButton>
            <CfgButton variant="secondary" icon="refresh" @click="reload">重新检测</CfgButton>
            <CfgButton variant="ghost" icon="arrow-down" @click="next">下一步</CfgButton>
          </div>
        </div>
      </div>
    </div>

    <template #right>
      <div class="cfg-panel">
        <div class="cfg-panel__head">待完成</div>
        <div class="cfg-panel__body cfg-panel__body--tight">
          <div v-if="pendingSteps.length === 0" class="cfg-empty">全部完成 🎉</div>
          <div v-for="step in pendingSteps" :key="step.key" class="cfg-list__item" style="cursor: default">
            <span class="cfg-list__icon"><CfgIcon name="arrow-down" :size="14" /></span>
            <span class="cfg-list__item-main">
              <span class="cfg-list__group">{{ step.title }}</span>
              <span class="cfg-list__item-sub">{{ step.doneCount }} 项</span>
            </span>
            <CfgButton variant="ghost" size="sm" @click="activeKey = step.key">查看</CfgButton>
          </div>
        </div>
      </div>

      <div class="cfg-panel">
        <div class="cfg-panel__head">快捷入口</div>
        <div class="cfg-panel__body">
          <div class="cfg-row">
            <span>工厂信息</span>
            <RouterLink class="cfg-link" to="/sys/SYS-01">前往</RouterLink>
          </div>
          <div class="cfg-row">
            <span>部门与班组</span>
            <RouterLink class="cfg-link" to="/sys/SYS-02">前往</RouterLink>
          </div>
          <div class="cfg-row">
            <span>用户与角色</span>
            <RouterLink class="cfg-link" to="/sys/SYS-04">前往</RouterLink>
          </div>
          <div class="cfg-row">
            <span>通知规则</span>
            <RouterLink class="cfg-link" to="/sys/SYS-06">前往</RouterLink>
          </div>
        </div>
      </div>

      <div class="cfg-panel">
        <div class="cfg-panel__head">说明</div>
        <div class="cfg-panel__body">
          <span class="cfg-muted" style="font-size: var(--fs-12); line-height: 1.6">
            步骤完成状态由后端实时统计（部门数、用户数、角色数、自定义字段数等）。
            配置完成后回到本页点「重新检测」即可刷新进度。
          </span>
        </div>
      </div>
    </template>
  </CfgLayout>
</template>
