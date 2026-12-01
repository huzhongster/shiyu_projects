<script setup lang="ts">
/**
 * KIO-03 PDA 扫码（手持机 / 蓝牙扫码枪）。
 *
 * 交互要点：
 * - 手持机的扫码枪等价于键盘输入 + Enter，所以唯一的输入框要 `autofocus`，
 *   回车即提交，成功后清空并重新聚焦，方便连续扫；
 * - `TerminalLayout` 只有 `<main>`，本页自带顶栏；
 * - 解析结果里的 `actions` 由后端按对象状态给出（工单只有未结案才有「报工」），
 *   前端只负责按名字映射成路由，不在前端重复判断状态；
 * - 「报工」跳到 KIO-01 工位机工作台：那里有卡片流 + 一键报工，比让操作工
 *   在 PDA 小屏上填表单靠谱。
 */
import { computed, nextTick, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'

import AppTag from '@/components/ui/AppTag.vue'
import { useAppStore } from '@/app/store'
import { ApiError } from '@/services/http'
import { scanApi } from '@/services/scanApi'
import type { ScanKind, ScanResult } from '@/services/scanApi'
import CfgButton from '@/modules/cfg/components/CfgButton.vue'
import { errorMessage } from '@/modules/cfg/composables/useAsyncData'
import '@/modules/cfg/cfg.css'

const router = useRouter()
const store = useAppStore()

const content = ref('')
const loading = ref(false)
const error = ref('')
const result = ref<ScanResult | null>(null)
const history = ref<ScanResult[]>([])
const inputEl = ref<HTMLInputElement>()

const KIND_TONE: Record<ScanKind, 'running' | 'done' | 'warning' | 'neutral'> = {
  WORK_ORDER: 'running',
  EMPLOYEE: 'neutral',
  BATCH: 'warning',
  PRODUCT: 'done',
}

/** 后端状态码 → 工单状态中文（与 WO 模块一致）。 */
const WO_STATUS_LABEL: Record<string, string> = {
  DRAFT: '草稿',
  PLANNED: '已计划',
  DISPATCHED: '已派工',
  RUNNING: '生产中',
  PAUSED: '已暂停',
  FINISHED: '已完工',
  RECEIVED: '已收货',
  CANCELLED: '已取消',
}

const qtyText = computed(() => {
  const row = result.value
  if (!row) return ''
  const value = row.qty ?? row.planQty
  if (value === null || value === undefined) return ''
  const unit = row.unitName || ''
  return `${Number(value)} ${unit}`.trim()
})

const subtitle = computed(() => {
  const row = result.value
  if (!row) return ''
  return [row.productName, row.spec].filter(Boolean).join(' · ')
})

async function focusInput(): Promise<void> {
  await nextTick()
  inputEl.value?.focus()
}

async function submit(): Promise<void> {
  const text = content.value.trim()
  if (!text || loading.value) return
  loading.value = true
  error.value = ''
  try {
    const data = await scanApi.resolve(text)
    result.value = data
    history.value = [data, ...history.value.filter((item) => item.code !== data.code)].slice(0, 8)
    content.value = ''
  } catch (err) {
    result.value = null
    error.value = scanErrorMessage(err)
  } finally {
    loading.value = false
    await focusInput()
  }
}

function scanErrorMessage(err: unknown): string {
  if (err instanceof ApiError && err.code === 40401) {
    return '未找到对应业务对象，请确认条码是否属于本工厂'
  }
  return errorMessage(err)
}

/** 动作 → 目标路由。未收录的动作只提示，不做跳转。 */
function runAction(action: string): void {
  const row = result.value
  if (!row) return
  if (action === '查看' && row.type === 'WORK_ORDER') {
    router.push({ path: '/wo/WO-04', query: { id: String(row.id) } })
    return
  }
  if (action === '报工') {
    router.push('/terminal/KIO-01')
    return
  }
  if (action === '打印标签') {
    if (row.type === 'WORK_ORDER') {
      router.push({
        path: '/inv/INV-13',
        query: { scene: 'WORK_ORDER', ids: String(row.id) },
      })
    } else if (row.type === 'PRODUCT') {
      router.push({
        path: '/inv/INV-13',
        query: { scene: 'PRODUCT', productId: String(row.id) },
      })
    }
    return
  }
  if (action === '追溯') {
    router.push({ path: '/qc/QC-04', query: { batchNo: row.code } })
    return
  }
  if (action === '查看库存') {
    router.push('/inv/INV-01')
    return
  }
  store.notify(`「${action}」请到对应业务页面操作`, 'info')
}

function recall(row: ScanResult): void {
  result.value = row
  error.value = ''
  void focusInput()
}

onMounted(() => {
  void focusInput()
})
</script>

<template>
  <div class="kio-pda" data-testid="kio-pda">
    <header class="kio-pda__bar">
      <div class="kio-pda__brand">
        <span class="kio-pda__dot" />
        <div>
          <div class="kio-pda__title">{{ store.factoryName }}</div>
          <div class="kio-pda__sub">手持终端 · 扫码作业</div>
        </div>
      </div>
      <CfgButton variant="ghost" icon="arrow-up" @click="router.push('/wo/WO-01')">
        返回工单
      </CfgButton>
    </header>

    <section class="kio-pda__scan">
      <form class="kio-pda__form" @submit.prevent="submit">
        <input
          ref="inputEl"
          v-model="content"
          class="kio-pda__input"
          type="text"
          inputmode="text"
          autocomplete="off"
          autocapitalize="characters"
          placeholder="扫描或输入单号 / 工号 / 批次号，回车确认"
          data-testid="pda-input"
        />
        <CfgButton
          variant="primary"
          size="lg"
          icon="hash"
          :loading="loading"
          type="submit"
        >
          解析
        </CfgButton>
      </form>
      <p class="kio-pda__hint">
        支持带校验位的二维码（WO: / EMP: 前缀）与明文单号；扫到即查，查完自动清空输入框。
      </p>
    </section>

    <p v-if="error" class="kio-pda__error" data-testid="pda-error">{{ error }}</p>

    <div class="kio-pda__body">
      <section class="kio-pda__panel">
        <div class="kio-pda__panel-head">
          <span>解析结果</span>
          <AppTag v-if="result" :tone="KIND_TONE[result.type] ?? 'neutral'" size="sm">
            {{ result.label }}
          </AppTag>
        </div>
        <div v-if="!result" class="kio-pda__empty">
          尚未扫码。将光标放在上方输入框，按扫码枪扳机即可。
        </div>
        <template v-else>
          <div class="kio-pda__card" data-testid="pda-result">
            <div class="kio-pda__code">{{ result.code }}</div>
            <div v-if="subtitle" class="kio-pda__name">{{ subtitle }}</div>
            <dl class="kio-pda__meta">
              <div v-if="result.type === 'WORK_ORDER'">
                <dt>工单状态</dt>
                <dd>
                  {{ WO_STATUS_LABEL[result.woStatus ?? ''] ?? result.woStatus ?? '—' }}
                </dd>
              </div>
              <div v-if="result.type === 'WORK_ORDER'">
                <dt>计划数量</dt>
                <dd>{{ qtyText || '—' }}</dd>
              </div>
              <div v-if="result.type === 'BATCH'">
                <dt>批次数量</dt>
                <dd>{{ qtyText || '—' }}</dd>
              </div>
              <div v-if="result.type === 'EMPLOYEE' && result.extra?.position">
                <dt>岗位</dt>
                <dd>{{ result.extra.position }}</dd>
              </div>
              <div>
                <dt>对象 ID</dt>
                <dd>#{{ result.id }}</dd>
              </div>
            </dl>
          </div>
          <div class="kio-pda__actions">
            <CfgButton
              v-for="action in result.actions"
              :key="action"
              :variant="action === '报工' ? 'primary' : 'soft'"
              size="lg"
              block
              @click="runAction(action)"
            >
              {{ action }}
            </CfgButton>
          </div>
        </template>
      </section>

      <section class="kio-pda__panel">
        <div class="kio-pda__panel-head">
          <span>最近扫描</span>
          <span class="cfg-muted">本次会话最近 8 条</span>
        </div>
        <ul v-if="history.length" class="kio-pda__history" data-testid="pda-history">
          <li v-for="item in history" :key="`${item.type}-${item.code}`">
            <button type="button" class="kio-pda__history-item" @click="recall(item)">
              <AppTag :tone="KIND_TONE[item.type] ?? 'neutral'" size="sm">
                {{ item.label }}
              </AppTag>
              <span class="kio-pda__history-code">{{ item.code }}</span>
              <span class="kio-pda__history-name">{{ item.name ?? '' }}</span>
            </button>
          </li>
        </ul>
        <div v-else class="kio-pda__empty">暂无记录</div>
      </section>
    </div>
  </div>
</template>

<style scoped>
.kio-pda {
  display: flex;
  flex-direction: column;
  gap: 16px;
  padding: 18px 20px 32px;
  min-height: 100%;
  background: var(--c-bg, #FAF9F8);
  color: var(--c-text, #211C19);
}

.kio-pda__bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.kio-pda__brand {
  display: flex;
  align-items: center;
  gap: 10px;
}

.kio-pda__dot {
  width: 10px;
  height: 10px;
  border-radius: 50%;
  background: var(--brand-500, #F2681F);
  box-shadow: 0 0 0 4px color-mix(in srgb, var(--brand-500, #F2681F) 18%, transparent);
}

.kio-pda__title {
  font-size: 17px;
  font-weight: 700;
}

.kio-pda__sub {
  font-size: 12px;
  color: var(--c-muted, #5B5551);
}

.kio-pda__scan {
  padding: 16px 18px;
  border-radius: 14px;
  background: var(--c-surface, #fff);
  border: 1px solid var(--c-line, #E7E3E0);
}

.kio-pda__form {
  display: flex;
  gap: 10px;
}

.kio-pda__input {
  flex: 1;
  min-width: 0;
  height: 52px;
  padding: 0 14px;
  font-size: 20px;
  font-weight: 600;
  letter-spacing: 0.4px;
  border-radius: 10px;
  border: 1.5px solid var(--c-line-strong, #D9D5D1);
  background: var(--c-surface, #fff);
  color: inherit;
}

.kio-pda__input:focus {
  outline: none;
  border-color: var(--brand-500, #F2681F);
  box-shadow: 0 0 0 3px color-mix(in srgb, var(--brand-500, #F2681F) 16%, transparent);
}

.kio-pda__hint {
  margin: 8px 0 0;
  font-size: 12px;
  color: var(--c-muted, #5B5551);
}

.kio-pda__error {
  margin: 0;
  padding: 10px 14px;
  border-radius: 10px;
  font-size: 13px;
  color: var(--c-danger, #dc2626);
  background: color-mix(in srgb, var(--c-danger, #dc2626) 10%, transparent);
}

.kio-pda__body {
  display: grid;
  grid-template-columns: minmax(0, 1.35fr) minmax(0, 1fr);
  gap: 16px;
  align-items: start;
}

@media (max-width: 900px) {
  .kio-pda__body {
    grid-template-columns: minmax(0, 1fr);
  }
}

.kio-pda__panel {
  border-radius: 14px;
  background: var(--c-surface, #fff);
  border: 1px solid var(--c-line, #E7E3E0);
  overflow: hidden;
}

.kio-pda__panel-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 12px 16px;
  font-weight: 700;
  border-bottom: 1px solid var(--c-line, #E7E3E0);
}

.kio-pda__empty {
  padding: 28px 16px;
  text-align: center;
  font-size: 13px;
  color: var(--c-muted, #5B5551);
}

.kio-pda__card {
  padding: 16px;
}

.kio-pda__code {
  font-family: var(--c-font-mono, ui-monospace, monospace);
  font-size: 24px;
  font-weight: 700;
  letter-spacing: 0.5px;
  word-break: break-all;
}

.kio-pda__name {
  margin-top: 4px;
  font-size: 13px;
  color: var(--c-muted, #5B5551);
}

.kio-pda__meta {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(120px, 1fr));
  gap: 10px 16px;
  margin: 14px 0 0;
}

.kio-pda__meta dt {
  font-size: 12px;
  color: var(--c-muted, #5B5551);
}

.kio-pda__meta dd {
  margin: 2px 0 0;
  font-size: 15px;
  font-weight: 600;
}

.kio-pda__actions {
  display: flex;
  gap: 10px;
  padding: 0 16px 16px;
  flex-wrap: wrap;
}

.kio-pda__actions > * {
  flex: 1;
  min-width: 120px;
}

.kio-pda__history {
  list-style: none;
  margin: 0;
  padding: 6px;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.kio-pda__history-item {
  display: flex;
  align-items: center;
  gap: 8px;
  width: 100%;
  padding: 9px 10px;
  border: 0;
  border-radius: 9px;
  background: transparent;
  text-align: left;
  cursor: pointer;
  color: inherit;
  font: inherit;
}

.kio-pda__history-item:hover {
  background: var(--c-surface-soft, #FAF8F6);
}

.kio-pda__history-code {
  font-family: var(--c-font-mono, ui-monospace, monospace);
  font-size: 13px;
  font-weight: 600;
}

.kio-pda__history-name {
  margin-left: auto;
  font-size: 12px;
  color: var(--c-muted, #5B5551);
}
</style>
