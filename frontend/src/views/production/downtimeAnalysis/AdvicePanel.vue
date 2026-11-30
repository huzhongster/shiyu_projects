<script setup lang="ts">
/**
 * 改善建议面板（8 条规则现算 + 账本状态）。
 *
 * ## 三条不能省的文案
 *
 * 1. **收益不可相加**：`summary.potentialSavedSec` 是各条建议分别测算后相加的，
 *    但「换型」和「帕累托首位」可能指向同一段停机。后端给了 `nettedNote`，必须
 *    原样展示，否则用户会把 30.19 h 当成可以累计省下的时间。
 * 2. **规则不是模型**：全部是阈值判定，`caliber.note` 原样展示。
 * 3. **状态流转以后端为准**：前端只根据 `ADVICE_STATUS_META[status].next` 决定
 *    显示哪些按钮，不做本地校验；非法跳转由后端返回 `40001` + `error.hint`，
 *    前端把 hint 弹出来。这样后端改规则前端不会静默失效。
 */
import { computed, reactive, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import type { AdviceBoard, AdviceItem, AdviceStatus } from '@/api/production'
import { updateAdviceStatus } from '@/api/production'
import { ADVICE_STATUS_META, SEVERITY_META, numberText } from '@/config/production'

const props = defineProps<{
  board: AdviceBoard | null
  loading?: boolean
  /** 加载失败的信息；有值时列表区不显示空态，而是提示 + 重试。 */
  error?: { msg: string; hint: string } | null
  /** 工位编码 → 中文名；建议接口的 `stationName` 目前是空串。 */
  stationNames?: Record<string, string>
  /** 报警/呼叫整表为空时，不说“规则没触发”，而说“数据源不可用”。 */
  sourceEmpty?: boolean
}>()

const emit = defineEmits<{
  (event: 'refresh'): void
  (event: 'retry'): void
}>()

const severity = ref('')
const status = ref('')
const expanded = ref<Record<string, boolean>>({})
const notes = reactive<Record<string, string>>({})
const pending = ref('')
const errorText = ref('')
/** 默认只展开前 6 条：12 条卡片堆起来会占满整屏，具体条目不看她也能先看结论。 */
const limit = ref(6)

const items = computed(() => {
  const source = props.board?.items || []
  return source.filter((item) => {
    if (severity.value && item.severity !== severity.value) return false
    if (status.value && item.status !== status.value) return false
    return true
  })
})

const shown = computed(() => items.value.slice(0, limit.value))
const hiddenCount = computed(() => Math.max(0, items.value.length - shown.value.length))

const summary = computed(() => props.board?.summary)

const severityChips = computed(() => {
  const counts = summary.value?.bySeverity || ({} as Record<string, number>)
  return Object.entries(SEVERITY_META).map(([key, meta]) => ({
    key,
    text: meta.text,
    tag: meta.tag,
    count: counts[key] || 0,
  }))
})

/** 重建备注草稿：切窗口后 items 是新对象，旧草稿必须丢。 */
watch(
  () => props.board?.items,
  (list) => {
    Object.keys(notes).forEach((key) => delete notes[key])
    ;(list || []).forEach((item) => {
      notes[item.id] = item.note || ''
    })
    expanded.value = {}
    errorText.value = ''
    limit.value = 6
  },
  { immediate: true },
)

const stationLabel = (item: AdviceItem) => {
  if (!item.station) return '全线'
  const name = item.stationName || props.stationNames?.[item.station] || ''
  return name ? `${item.station} ${name}` : item.station
}

const nextStatuses = (item: AdviceItem): AdviceStatus[] => {
  const meta = ADVICE_STATUS_META[item.status]
  return (meta?.next || []) as AdviceStatus[]
}

const toggle = (id: string) => {
  expanded.value = { ...expanded.value, [id]: !expanded.value[id] }
}

const change = async (item: AdviceItem, next: AdviceStatus) => {
  pending.value = item.id
  errorText.value = ''
  try {
    const result = await updateAdviceStatus(item.id, {
      status: next,
      note: notes[item.id] || '',
      owner: item.owner,
    })
    ElMessage.success(`${item.title.slice(0, 18)}… → ${result.statusText}`)
    emit('refresh')
  } catch (err: any) {
    const hint = err?.body?.error?.hint || err?.body?.error?.message || err?.msg || '状态更新失败'
    errorText.value = hint
    ElMessage.error(hint)
  } finally {
    pending.value = ''
  }
}
</script>

<template>
  <section class="prod-panel">
    <div class="prod-panel__head">
      <div>
        <h3>改善建议</h3>
        <p>8 条规则现算 + 人工账本；状态变更会写进 conf/improvement_advices.json</p>
      </div>
      <div class="prod-panel__actions">
        <el-select v-model="severity" size="small" placeholder="严重度" style="width: 96px">
          <el-option label="全部严重度" value="" />
          <el-option v-for="chip in severityChips" :key="chip.key" :label="`${chip.text}（${chip.count}）`" :value="chip.key" />
        </el-select>
        <el-select v-model="status" size="small" placeholder="状态" style="width: 96px">
          <el-option label="全部状态" value="" />
          <el-option v-for="(meta, key) in ADVICE_STATUS_META" :key="key" :label="meta.text" :value="key" />
        </el-select>
      </div>
    </div>

    <div v-if="summary" class="ad-sum">
      <span class="ad-sum__item">
        <b class="mono">{{ numberText(summary.count) }}</b> 条建议
      </span>
      <span v-for="chip in severityChips.filter((c) => c.count > 0)" :key="chip.key" class="ad-sum__item">
        <el-tag :type="chip.tag" size="small" effect="plain">{{ chip.text }} {{ chip.count }}</el-tag>
      </span>
      <span class="ad-sum__item">
        潜在收益 <b class="mono">{{ summary.potentialSavedText }}</b> /
        <b class="mono">{{ numberText(summary.potentialSavedPacks) }}</b> 包
      </span>
      <span v-if="board?.store" class="ad-sum__item muted">
        账本 r{{ board.store.revision }} · 已处理 {{ numberText(board.store.tracked) }}
      </span>
    </div>

    <el-alert
      v-if="summary?.nettedNote"
      class="ad-note"
      type="warning"
      :closable="false"
      show-icon
      :title="summary.nettedNote"
    />
    <el-alert v-if="errorText" class="ad-note" type="error" :closable="false" show-icon :title="errorText" />

    <!--
      建议接口失败必须**说出来**：以前失败时 parent 直接把 board 置 null，
      面板就露出下面那句「当前筛选下没有建议」，把「请求挂了」读成了「规则没触发」，
      两个完全不同的结论长得一模一样。
    -->
    <div v-if="error" class="ad-error">
      <el-alert
        type="error"
        :closable="false"
        show-icon
        :title="error.msg"
        :description="error.hint"
      />
      <el-button size="small" @click="emit('retry')">重试</el-button>
    </div>

    <div v-loading="loading" class="ad-list">
      <article v-for="item in shown" :key="item.id" class="ad-card">
        <header class="ad-card__head">
          <el-tag :type="SEVERITY_META[item.severity]?.tag || 'info'" size="small" effect="dark">
            {{ item.severityText }}
          </el-tag>
          <span class="ad-card__title">{{ item.title }}</span>
          <span class="ad-card__prio mono muted">P{{ numberText(item.priority) }}</span>
          <el-tag :type="ADVICE_STATUS_META[item.status]?.tag || 'info'" size="small" effect="plain">
            {{ item.statusText }}
          </el-tag>
        </header>

        <p class="ad-card__detail">{{ item.detail }}</p>

        <div class="ad-card__meta">
          <span><span class="muted">{{ item.metric.label }}</span> <b class="mono">{{ item.metric.text }}</b></span>
          <span><span class="muted">工位</span> {{ stationLabel(item) }}</span>
          <span v-if="item.code"><span class="muted">报警码</span> <span class="mono">{{ item.code }}</span></span>
          <span><span class="muted">责任</span> {{ item.owner }}</span>
          <span>
            <span class="muted">预计收益</span>
            <b class="mono">{{ item.expected.savedText }}</b>
            <span class="muted">/ {{ numberText(item.expected.savedPacks) }} 包</span>
          </span>
          <span class="muted">{{ item.expected.basis }}</span>
        </div>

        <div class="ad-card__actions">
          <el-button
            v-for="next in nextStatuses(item)"
            :key="next"
            size="small"
            :loading="pending === item.id"
            @click="change(item, next)"
          >
            {{ ADVICE_STATUS_META[next]?.text || next }}
          </el-button>
          <el-button link type="primary" size="small" @click="toggle(item.id)">
            {{ expanded[item.id] ? '收起证据' : '证据 / 动作' }}
          </el-button>
          <span v-if="item.updatedAt" class="muted ad-card__time">{{ item.updatedAt }}</span>
        </div>

        <div v-if="expanded[item.id]" class="ad-card__more">
          <div class="ad-more__grid">
            <div v-for="ev in item.evidence" :key="ev.label" class="ad-ev">
              <span class="ad-ev__label muted">{{ ev.label }}</span>
              <span class="ad-ev__value mono">{{ ev.value }}</span>
            </div>
          </div>
          <ol class="ad-actions">
            <li v-for="action in item.actions" :key="action">{{ action }}</li>
          </ol>
          <p class="ad-more__note muted">{{ item.expected.note }}</p>
          <el-input
            v-model="notes[item.id]"
            size="small"
            type="textarea"
            :rows="2"
            maxlength="200"
            show-word-limit
            placeholder="处置备注（随状态一并写入账本）"
          />
        </div>
      </article>

      <div v-if="!items.length && !loading && !error" class="prod-empty">
        {{ sourceEmpty
          ? '当前库没有报警事件/呼叫记录，无法生成停机改善建议'
          : '当前筛选下没有建议（换窗口或工位再看，规则未触发就不会有建议）' }}
      </div>
    </div>

    <div v-if="hiddenCount > 0 || limit > 6" class="ad-more">
      <el-button v-if="hiddenCount > 0" size="small" plain @click="limit = items.length">
        展开剩余 {{ hiddenCount }} 条
      </el-button>
      <el-button v-else size="small" plain @click="limit = 6">收起</el-button>
    </div>

    <p v-if="board?.caliber?.note" class="ad-caliber muted">{{ board.caliber.note }}</p>
  </section>
</template>

<style scoped lang="scss">
@use '@/views/production/shared' as *;

.ad-error {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 10px;

  :deep(.el-alert) {
    flex: 1;
  }
}

.ad-sum {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px 12px;
  padding: 8px 10px;
  border-radius: 4px;
  background: #f6f8fb;
  font-size: 12px;

  &__item {
    display: inline-flex;
    align-items: center;
    gap: 4px;
  }
}

.ad-note {
  margin-top: 8px;

  :deep(.el-alert__title) {
    font-size: 12px;
    line-height: 1.7;
    word-break: break-word;
  }
}

.ad-list {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 10px;
  margin-top: 10px;
  min-height: 60px;

  @media (min-width: 1280px) {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

.ad-more {
  display: flex;
  justify-content: center;
  margin-top: 10px;
}

.ad-card {
  padding: 10px 12px;
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 5px;
  background: #fff;
  min-width: 0;

  &__head {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 8px;
  }

  &__title {
    flex: 1;
    min-width: 160px;
    font-size: 13px;
    font-weight: 600;
    color: #1f2d3d;
    line-height: 1.5;
  }

  &__prio {
    font-size: 11px;
  }

  &__detail {
    margin: 6px 0 0;
    font-size: 12px;
    line-height: 1.75;
    color: #4a5662;
  }

  &__meta {
    display: flex;
    flex-wrap: wrap;
    gap: 4px 14px;
    margin-top: 8px;
    font-size: 12px;
    color: #1f2d3d;
  }

  &__actions {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 8px;
    margin-top: 10px;
  }

  &__time {
    font-size: 11px;
  }

  &__more {
    margin-top: 10px;
    padding-top: 10px;
    border-top: 1px dashed #e6ebf1;
  }
}

.ad-more__grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(150px, 1fr));
  gap: 4px 12px;
}

.ad-ev {
  display: flex;
  gap: 6px;
  min-width: 0;
  font-size: 11px;
  line-height: 1.6;

  &__label {
    flex: 0 0 auto;
  }

  &__value {
    overflow: hidden;
    color: #1f2d3d;
    text-overflow: ellipsis;
  }
}

.ad-actions {
  margin: 8px 0 0;
  padding-left: 18px;
  font-size: 12px;
  line-height: 1.75;
  color: #4a5662;
}

.ad-more__note {
  margin: 8px 0;
  font-size: 11px;
  line-height: 1.6;
}

.ad-caliber {
  margin: 10px 0 0;
  font-size: 11px;
  line-height: 1.7;
}
</style>
