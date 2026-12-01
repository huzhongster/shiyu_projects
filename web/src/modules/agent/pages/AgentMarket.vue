<script setup lang="ts">
/**
 * AGENT-01 Agent 市场：把 6 个生产 Agent 摆成一页方格墙，一眼看到「谁在替我干活、
 * 它今天发现了什么、上次跑得怎么样」。
 *
 * 这一页是**入口**，不承载执行细节：点卡片进入各 Agent 的工作台。
 * 卡片右上角的状态（待处理预警 / 待决策建议）是行动号召 —— 有数字就先处理，
 * 没有数字说明当前没有需要人介入的事，可以直接让 Agent 跑一次拿结论。
 *
 * 方格的两种形态：静止时只留图标、名称与状态角标（干净、可扫视）；
 * hover / 键盘聚焦时整格浮起并展开详情层（能力、业务价值、标签、运行历史）。
 * 触屏没有 hover，详情层直接不渲染，改由格子内的裸文案承担说明。
 *
 * **分族**：后端给每个 Agent 的 `categoryLabel` 都是独立的（持续巡检 / 每日汇报 / …），
 * 按它分组会导致每组只有 1 张卡、网格永远退化成单列。所以筛选改成 3 个功能族，
 * 由已有的 `renderer` 字段派生，不动后端契约。
 *
 * 不可用的三种情况都在这里前置暴露（运行时缺失 / 系统开关关闭 / 大模型未配置），
 * 否则用户点进去只会看到一个「运行失败」，不知道去哪修。
 */
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'

import AgentGlyph from '@/modules/agent/components/AgentGlyph.vue'
import CfgButton from '@/modules/cfg/components/CfgButton.vue'
import CfgIcon from '@/modules/cfg/components/CfgIcon.vue'
import CfgLayout from '@/modules/cfg/components/CfgLayout.vue'
import {
  fetchAgentCatalog,
  fetchAgentStatus,
  type AgentCard,
  type AgentStatus,
} from '@/services/agentApi'
import { errorMessage } from '@/modules/cfg/composables/useAsyncData'

const router = useRouter()

const loading = ref(true)
const error = ref('')
const cards = ref<AgentCard[]>([])
const status = ref<AgentStatus | null>(null)

const reasons = computed(() => status.value?.reasons ?? [])
const available = computed(() => status.value?.available ?? false)
const patrolOn = computed(() => status.value?.patrolEnabled ?? false)
const todayRuns = computed(() => status.value?.todayRuns ?? 0)
const dailyLimit = computed(() => status.value?.dailyLimit ?? 0)
const totalOpen = computed(() =>
  cards.value.reduce((sum, card) => sum + (card.openFindings || 0), 0),
)
const totalPending = computed(() =>
  cards.value.reduce((sum, card) => sum + (card.pendingSuggestions || 0), 0),
)

/* ------------------------------------------------------------ 功能族筛选 */

/**
 * 功能族：按「用户想干什么」分，而不是按「Agent 内部叫什么」。
 * 每族 2 个 Agent，胶囊才有筛选价值（6 个分类各 1 张卡的筛选等于没筛）。
 */
type FamilyKey = 'all' | 'detect' | 'report' | 'decide' | 'other'

interface Family {
  key: FamilyKey
  label: string
  hint: string
}

const FAMILIES: Family[] = [
  { key: 'all', label: '全部', hint: '6 个 Agent 全景' },
  { key: 'detect', label: '主动发现', hint: '不等你开口，自己巡检并产出预警' },
  { key: 'report', label: '汇报问答', hint: '把结果讲清楚，也能追问单张工单' },
  { key: 'decide', label: '分析决策', hint: '给方案、给根因，人来拍板' },
  { key: 'other', label: '其他', hint: '尚未归类的 Agent' },
]

/** `renderer` → 功能族。新增 renderer 时在这里补一行，未知值落到「其他」。 */
const RENDERER_FAMILY: Record<string, FamilyKey> = {
  findings: 'detect',
  briefing: 'report',
  chat: 'report',
  markdown: 'report',
  suggestions: 'decide',
  rca: 'decide',
}

const activeFamily = ref<FamilyKey>('all')

function familyOf(card: AgentCard): FamilyKey {
  return RENDERER_FAMILY[card.renderer] ?? 'other'
}

const familyChips = computed(() => {
  const counts = new Map<FamilyKey, number>()
  for (const card of cards.value) {
    const key = familyOf(card)
    counts.set(key, (counts.get(key) ?? 0) + 1)
  }
  return FAMILIES.filter(
    (family) => family.key === 'all' || (counts.get(family.key) ?? 0) > 0,
  ).map((family) => ({
    ...family,
    count: family.key === 'all' ? cards.value.length : (counts.get(family.key) ?? 0),
  }))
})

/** 刷新后某个功能族可能整族消失，此时回落到「全部」，避免停在一个空筛选上。 */
const activeFamilyKey = computed<FamilyKey>(() =>
  familyChips.value.some((family) => family.key === activeFamily.value)
    ? activeFamily.value
    : 'all',
)

/** 固定按 registry 的 `seq` 排：P0 的 Agent 永远在前两格。 */
const visibleCards = computed(() => {
  const sorted = [...cards.value].sort((a, b) => a.seq - b.seq)
  if (activeFamilyKey.value === 'all') return sorted
  return sorted.filter((card) => familyOf(card) === activeFamilyKey.value)
})

/* ------------------------------------------------------------ 状态角标 */

/**
 * 一张格子只能挂一个角标，所以按「对用户下一步动作影响最大」的顺序取：
 * 停用 > 未配置 > 待处理预警 > 待决策建议 > 已运行 > 尚未运行。
 */
function statusText(card: AgentCard): string {
  if (!card.enabled) return '已停用'
  if (!available.value) return '去配置'
  if (card.openFindings > 0) return `${card.openFindings} 条待处理`
  if (card.pendingSuggestions > 0) return `${card.pendingSuggestions} 条待决策`
  if (card.lastRunAt) return '已运行'
  return '尚未运行'
}

function statusKind(card: AgentCard): string {
  if (!card.enabled) return 'off'
  if (!available.value) return 'setup'
  if (card.openFindings > 0) return 'alert'
  if (card.pendingSuggestions > 0) return 'warn'
  if (card.lastRunAt) return 'ok'
  return 'idle'
}

function dotClass(card: AgentCard): string {
  const kind = statusKind(card)
  if (kind === 'alert') return 'ag-dot ag-dot--bad'
  if (kind === 'ok' || kind === 'warn') return 'ag-dot ag-dot--ok'
  return 'ag-dot'
}

/** 整格是 `role="button"`，必须给读屏一句完整的话，否则只会念出名称。 */
function tileAria(card: AgentCard): string {
  const parts = [card.name, card.scene, statusText(card)]
  if (card.enabled) parts.push(available.value ? '进入工作台' : '前往配置大模型')
  return parts.filter(Boolean).join('，')
}

function ctaText(card: AgentCard): string {
  if (!card.enabled) return '已停用'
  return available.value ? '进入工作台 ›' : '去配置 ›'
}

async function load(): Promise<void> {
  loading.value = true
  error.value = ''
  try {
    const [nextCards, nextStatus] = await Promise.all([
      fetchAgentCatalog(),
      fetchAgentStatus(),
    ])
    cards.value = nextCards
    status.value = nextStatus
  } catch (err) {
    error.value = errorMessage(err)
  } finally {
    loading.value = false
  }
}

function open(card: AgentCard): void {
  if (!card.enabled) return
  if (!available.value) {
    void router.push('/sys/SYS-12')
    return
  }
  void router.push(card.path)
}

function openConfig(): void {
  void router.push('/sys/SYS-12')
}

function runHint(card: AgentCard): string {
  if (!card.lastRunAt) return '尚未运行'
  const status = card.lastRun?.status ?? ''
  return `${card.lastRunAt} · ${status || '已运行'} · 累计 ${card.runCount} 次`
}

onMounted(load)
</script>

<template>
  <CfgLayout
    page-id="AGENT-01"
    :loading="loading"
    :error="error"
    @retry="load"
  >
    <div class="ag-sections">
      <section class="ag-hero">
        <div>
          <div class="ag-hero__title">
            <CfgIcon name="grid" :size="20" />
            Agent 市场
            <span class="ag-chip ag-chip--brand">生产 Agent 集群</span>
          </div>
          <p class="ag-hero__desc">
            6 个 Agent 各自负责一类判断：主动巡检、每日汇报、单工单问答、派工打分、
            根因归因、异常升级。它们不是「查询工具」，会自己决定查哪些数据、给出结论，
            并把需要人确认的动作留成待办。
          </p>
        </div>
        <div class="ag-hero__chips">
          <span class="ag-chip">
            <i class="ag-dot" :class="available ? 'ag-dot--ok' : 'ag-dot--bad'" />
            {{ available ? '运行中就绪' : '需要配置' }}
          </span>
          <span v-if="status?.model" class="ag-chip">
            模型 {{ status.model }}
          </span>
          <span v-if="status?.version" class="ag-chip">deepagents {{ status.version }}</span>
          <span class="ag-chip">
            今日 {{ todayRuns }} / {{ dailyLimit || '不限' }} 次
          </span>
          <span class="ag-chip">
            <i class="ag-dot" :class="patrolOn ? 'ag-dot--ok' : ''" />
            巡检{{ patrolOn ? '已开启' : '未开启' }}
          </span>
          <CfgButton icon="refresh" size="sm" @click="load">刷新</CfgButton>
        </div>
      </section>

      <div v-if="reasons.length" class="ag-warnbar">
        <div v-for="reason in reasons" :key="reason">· {{ reason }}</div>
        <div class="ag-row" style="margin-top: 8px">
          <CfgButton size="sm" icon="sliders" @click="openConfig">去配置大模型</CfgButton>
          <span>配置完成后回到本页刷新即可。</span>
        </div>
      </div>

      <div class="ag-wallbar">
        <div class="ag-filters" role="group" aria-label="按功能族筛选 Agent">
          <button
            v-for="family in familyChips"
            :key="family.key"
            type="button"
            class="ag-filter"
            :aria-pressed="activeFamilyKey === family.key"
            :title="family.hint"
            @click="activeFamily = family.key"
          >
            {{ family.label }}
            <span class="ag-filter__count">{{ family.count }}</span>
          </button>
        </div>
        <div v-if="totalOpen || totalPending" class="ag-row">
          <span v-if="totalOpen" class="ag-chip ag-chip--danger">
            待处理预警 {{ totalOpen }} 条
          </span>
          <span v-if="totalPending" class="ag-chip ag-chip--warn">
            待决策建议 {{ totalPending }} 条
          </span>
        </div>
      </div>

      <div v-if="visibleCards.length" class="ag-wall">
        <article
          v-for="card in visibleCards"
          :key="card.code"
          class="ag-tile"
          :class="{
            'ag-tile--off': !card.enabled,
            'ag-tile--setup': card.enabled && !available,
          }"
          role="button"
          tabindex="0"
          :aria-label="tileAria(card)"
          @click="open(card)"
          @keydown.enter.prevent="open(card)"
          @keydown.space.prevent="open(card)"
        >
          <span class="ag-tile__watermark">
            <AgentGlyph :code="card.code" :size="132" />
          </span>

          <div class="ag-tile__top">
            <span class="ag-tile__family">{{ card.categoryLabel }}</span>
            <span
              class="ag-tile__status"
              :class="`ag-tile__status--${statusKind(card)}`"
            >
              <i :class="dotClass(card)" />
              {{ statusText(card) }}
            </span>
          </div>

          <div class="ag-tile__body">
            <span class="ag-tile__glyph">
              <AgentGlyph :code="card.code" :size="64" />
            </span>
            <div class="ag-tile__title">
              <div class="ag-tile__name">{{ card.name }}</div>
              <div class="ag-tile__scene">{{ card.scene }}</div>
            </div>
            <p class="ag-tile__inline-cap">{{ card.capability }}</p>
          </div>

          <!-- 详情层是静止态的视觉重复，读屏只念外层 aria-label，避免同一张卡被念两遍 -->
          <div class="ag-tile__detail" aria-hidden="true">
            <div class="ag-tile__detail-name">{{ card.name }}</div>
            <p class="ag-tile__cap">{{ card.capability }}</p>
            <p class="ag-tile__value">{{ card.value }}</p>
            <div class="ag-tile__tags">
              <span class="ag-chip">{{ card.priority }}</span>
              <span class="ag-chip">{{ card.reuse }}</span>
              <span v-if="card.patrol" class="ag-chip ag-chip--brand">定时巡检</span>
              <span v-if="card.chat" class="ag-chip ag-chip--brand">多轮对话</span>
            </div>
            <div class="ag-tile__foot">
              <span class="ag-tile__hint">{{ runHint(card) }}</span>
              <span class="ag-tile__cta">{{ ctaText(card) }}</span>
            </div>
          </div>
        </article>
      </div>

      <div v-else-if="cards.length" class="ag-empty">
        该功能族下暂无 Agent，换个筛选看看。
      </div>

      <div v-else class="ag-empty">
        暂无可用 Agent。请先执行初始化脚本：`python -m tools.seed_agent_catalog`。
      </div>
    </div>
  </CfgLayout>
</template>
